"""Exercise real subprocess isolation/limits/cancellation with an offline CLI."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl, CodexRunError, run_codex


FAKE_CLI = r'''
import json, os, signal, subprocess, sys, time
from pathlib import Path
options = json.load(sys.stdin)
marker = Path(options['marker'])
marker.with_suffix('.started').write_text(str(time.monotonic()))
if options.get('child'):
    child = subprocess.Popen([sys.executable, '-c',
        'import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(60)'])
    marker.with_suffix('.child').write_text(str(child.pid))
while not marker.with_suffix('.release').exists():
    time.sleep(0.01)
result = Path(sys.argv[sys.argv.index('--output-last-message') + 1])
result.write_text(json.dumps({'label': options['label']}))
marker.with_suffix('.finished').write_text(str(time.monotonic()))
print(json.dumps({'type': 'thread.started', 'thread_id': options['label']}))
print(json.dumps({'type': 'turn.completed', 'usage': {'input_tokens': 1}}))
'''


@unittest.skipUnless(os.name == "posix", "Runner targets Linux/WSL")
class RunnerConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cli = self.root / "fake-codex"
        self.cli.write_text(f"#!{sys.executable}\n" + FAKE_CLI, encoding="utf-8")
        self.cli.chmod(0o755)
        self.schema = self.root / "schema.json"
        self.schema.write_text('{"type":"object","properties":{"label":{"type":"string"}}}')

    def wait_for(self, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("Timed out waiting for subprocess synchronization")
            time.sleep(0.01)

    def launch(self, label, control=None, timeout: float=4, child=False):
        marker = self.root / label
        return run_codex(
            prompt=json.dumps(dict(label=label, marker=str(marker), child=child)),
            schema_path=self.schema, workspace=self.root, run_dir=self.root / "logs",
            timeout_s=timeout, codex_bin=str(self.cli), run_control=control,
            output_validator=lambda text: self.assertEqual(json.loads(text), {"label": label}),
        )

    def release(self, label):
        (self.root / f"{label}.release").touch()

    def records(self):
        return [json.loads(path.read_text()) for path in (self.root / "logs").glob("*/run.json")]

    def test_existing_callers_can_omit_control(self):
        self.release("existing")
        path = self.launch("existing")
        self.assertEqual(json.loads(path.read_text()), {"label": "existing"})
        self.assertEqual(self.records()[0]["status"], "completed")

    def test_shared_process_limit_and_attempt_files_do_not_collide(self):
        control = CodexRunControl(2)
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(self.launch, str(i), control.child()) for i in range(4)]
            try:
                self.wait_for(lambda: len(list(self.root.glob("*.started"))) == 2)
                time.sleep(0.1)
                self.assertEqual(len(list(self.root.glob("*.started"))), 2)
                for i in range(4):
                    self.release(str(i))
                paths = [future.result(timeout=4) for future in futures]
            finally:
                control.cancel()
        self.assertEqual(len({path.parent for path in paths}), 4)
        self.assertEqual({json.loads(path.read_text())["label"] for path in paths}, {"0", "1", "2", "3"})
        self.assertTrue(all(record["status"] == "completed" for record in self.records()))
        self.assertTrue(any(record["queue_wait_s"] >= 0.1 for record in self.records()))
        self.assertEqual(self.schema.read_text(), '{"type":"object","properties":{"label":{"type":"string"}}}')

    def test_queue_wait_does_not_consume_timeout(self):
        control = CodexRunControl(1)
        self.release("queued")
        with ThreadPoolExecutor(max_workers=1) as pool:
            with control.slot():
                future = pool.submit(self.launch, "queued", control, 0.2)
                self.wait_for(lambda: bool(list((self.root / "logs").glob("*/run.json"))))
                time.sleep(0.3)
                self.assertFalse((self.root / "queued.started").exists())
            self.assertEqual(json.loads(future.result(timeout=3).read_text()), {"label": "queued"})
        self.assertGreaterEqual(self.records()[0]["queue_wait_s"], 0.3)

    def assert_child_stopped(self, marker):
        pid = int((self.root / f"{marker}.child").read_text())
        def stopped():
            try:
                # An orphaned zombie has exited; init may reap it asynchronously.
                return Path(f"/proc/{pid}/stat").read_text().split()[2] == "Z"
            except (FileNotFoundError, ProcessLookupError):
                return True
        self.wait_for(stopped)

    def test_parent_cancel_stops_active_process_group_and_queued_run(self):
        control = CodexRunControl(1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            active = pool.submit(self.launch, "active", control.child(), 10, True)
            self.wait_for(lambda: (self.root / "active.child").exists())
            queued = pool.submit(self.launch, "queued", control.child(), 10)
            self.wait_for(lambda: len(list((self.root / "logs").glob("*/run.json"))) == 2)
            control.cancel()
            for future in (active, queued):
                with self.assertRaises(CodexRunCancelled):
                    future.result(timeout=3)
        self.assertFalse((self.root / "queued.started").exists())
        self.assertTrue(all(record["status"] == "cancelled" for record in self.records()))
        self.assert_child_stopped("active")

    def test_timeout_cleans_children_and_releases_slot_for_next_run(self):
        control = CodexRunControl(1)
        with self.assertRaises(CodexRunError) as raised:
            self.launch("timeout", control, 0.2, True)
        self.assertEqual(raised.exception.kind, "timeout")
        self.assert_child_stopped("timeout")
        self.release("next")
        self.assertEqual(json.loads(self.launch("next", control).read_text()), {"label": "next"})

    def test_local_cancel_does_not_cancel_sibling_workflow(self):
        parent = CodexRunControl(2)
        first, second = parent.child(), parent.child()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.launch, "a", first)
            b = pool.submit(self.launch, "b", second)
            try:
                self.wait_for(lambda: len(list(self.root.glob("*.started"))) == 2)
                first.cancel()
                with self.assertRaises(CodexRunCancelled):
                    a.result(timeout=3)
                self.release("b")
                self.assertEqual(json.loads(b.result(timeout=3).read_text()), {"label": "b"})
            finally:
                parent.cancel()


if __name__ == "__main__":
    unittest.main()
