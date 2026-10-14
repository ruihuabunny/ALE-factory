"""Real subprocess/queue checks using a local fake Codex executable."""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest

from src.runtime.codex_runner import CodexRunControl, run_codex


@unittest.skipUnless(os.name == "posix" and Path("/proc").is_dir(), "Linux process-group lifecycle")
class RuntimeLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="baseline-runtime-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.schema = self.root / "schema.json"
        self.schema.write_text('{"type":"object","properties":{},"additionalProperties":false}')
        self.executable = self.root / "codex-fixture"
        self.executable.write_text(f"#!{sys.executable}\n" + '''import json, os, signal, sys
from pathlib import Path
Path("launched").touch()
output = Path(sys.argv[sys.argv.index("--output-last-message") + 1])
read_fd, write_fd = os.pipe()
pid = os.fork()
if pid == 0:
    os.close(read_fd)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    os.write(write_fd, b"ready")
    os.close(write_fd)
    while True:
        signal.pause()
os.close(write_fd)
os.read(read_fd, 5)
os.close(read_fd)
Path("child.pid").write_text(str(pid))
output.write_text("{}")
print(json.dumps(dict(type="turn.completed", usage=dict(input_tokens=3, output_tokens=2))), flush=True)
''')
        self.executable.chmod(0o700)

    def call(self, control=None):
        return run_codex("Offline fixture", self.schema, self.root, self.root / "logs", 5,
            codex_bin=str(self.executable), run_control=control, model=None,
            reasoning_effort=None, skip_git_repo_check=True)

    def test_success_cleans_remaining_tool_children_before_return(self):
        result = self.call()
        pid = int((self.root / "child.pid").read_text())
        def cleanup():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.addCleanup(cleanup)
        def running():
            try:
                return Path(f"/proc/{pid}/stat").read_text().split(") ", 1)[1][0] != "Z"
            except FileNotFoundError:
                return False
        deadline = time.monotonic() + 1
        while running() and time.monotonic() < deadline:
            Event().wait(0.01)
        self.assertFalse(running(), "A tool child can still write after normal Codex return")
        self.assertEqual(result.read_text(), "{}")
        receipt = json.loads((result.parent / "run.json").read_text())
        self.assertEqual(receipt["status"], "completed")
        self.assertEqual(receipt["usage"]["input_tokens"], 3)

    def test_inherited_admission_check_runs_after_queue_and_releases_slot_on_rejection(self):
        control = CodexRunControl(1)
        exhausted = False
        checks = []
        def admit():
            checks.append(exhausted)
            if exhausted:
                raise ValueError("Allocation consumed while queued")
        child = control.child(before_start=admit).child()
        entered, errors = Event(), []
        def queued():
            entered.set()
            try:
                self.call(child)
            except Exception as exc:
                errors.append(exc)
        with control.slot():
            worker = Thread(target=queued)
            worker.start()
            self.assertTrue(entered.wait(2))
            exhausted = True
            self.assertEqual(checks, [])
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(checks, [True])
        self.assertEqual(len(errors), 1)
        self.assertIn("Allocation consumed", str(errors[0]))
        self.assertFalse((self.root / "launched").exists())
        with control.slot():
            pass
        receipt = json.loads(next((self.root / "logs").glob("codex-*/run.json")).read_text())
        self.assertNotIn("process_started_at", receipt)


if __name__ == "__main__":
    unittest.main()
