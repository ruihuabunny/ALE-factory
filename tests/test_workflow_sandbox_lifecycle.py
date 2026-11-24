"""Real Linux job supervision with a local sbx transport fixture, no Docker/model.

Only synthetic temp files/processes are used. This proves controller lifecycle
and descendant cleanup, not Docker mounts or the real Codex permission backend.
"""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from src.runtime.codex_runner import run_codex
from src.sandbox.resources import SandboxMount, SandboxSpec
from src.sandbox.runner import SbxOptions, SandboxCleanupError, SandboxTimeoutError, sandbox_session


TRANSPORT = '''import json, os, sys
from pathlib import Path
root = Path(__file__).parent
database = root / 'inventory.json'
args = sys.argv[1:]
with (root / 'transport.jsonl').open('a') as stream:
    stream.write(json.dumps(args[:1]) + '\\n')
rows = json.loads(database.read_text()) if database.exists() else []
if args[0] == 'ls':
    print(json.dumps(rows))
elif args[0] == 'create':
    rows.append(dict(name=args[args.index('--name') + 1], id='fixture-id',
        status='running', agent='codex', workspaces=args[args.index('codex') + 1:]))
    database.write_text(json.dumps(rows))
elif args[0] == 'stop':
    rows[0]['status'] = 'stopped'
    database.write_text(json.dumps(rows))
elif args[0] == 'exec':
    index = args.index('--workdir') + 2
    cwd = args[index - 1]
    while args[index] in ('--interactive', '--env'):
        if args[index] == '--env':
            key, value = args[index + 1].split('=', 1)
            os.environ[key] = value
            index += 2
        else:
            index += 1
    command = args[index + 1:]
    if (root / 'bad-receipt').exists():
        Path(command[command.index('--receipt') + 1]).write_text(json.dumps(dict(
            job_id=command[command.index('--job-id') + 1], idle=False)))
        sys.exit(125)
    rows[0]['status'] = 'running'
    database.write_text(json.dumps(rows))
    os.chdir(cwd)
    os.execvpe(command[0], command, os.environ)
else:
    raise RuntimeError('Unsupported fixture command: ' + str(args))
'''


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux child subreaper required")
class WorkflowLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="workflow-sandbox-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.exchange, self.repo = self.root / "exchange", self.root / "repo"
        self.exchange.mkdir()
        self.repo.mkdir()
        self.sbx = self.root / "sbx-fixture"
        self.sbx.write_text(f"#!{sys.executable}\n" + TRANSPORT)
        self.sbx.chmod(0o700)
        self.options = SbxOptions(sbx_bin=str(self.sbx), workflow_lifetime=True,
            operation_timeout_s=5, cleanup_timeout_s=2, poll_interval_s=0.02)
        self.spec = SandboxSpec(workspace_id="fixture", environment_id="fixture:sandbox",
            template="fixture:v1", primary_workspace=self.exchange,
            mounts=(SandboxMount(host_path=self.repo, mode="rw"),))

    def verbs(self):
        return [json.loads(line)[0] for line in (self.root / "transport.jsonl").read_text().splitlines()]

    def session(self):
        return sandbox_session(self.spec, state_dir=self.root / "control", options=self.options)

    def test_multiple_jobs_nonzero_and_timeout_keep_one_vm_until_close(self):
        with self.session() as execution:
            name = execution.name
            before = self.verbs()
            first = execution.run(["python3", "-c", "print('first')"], timeout_s=2)
            self.assertEqual(first.stdout_path.read_text().strip(), "first")
            failed = execution.run(["python3", "-c", "raise SystemExit(7)"], timeout_s=2)
            self.assertEqual(failed.returncode, 7)
            with self.assertRaises(SandboxTimeoutError):
                execution.run(["python3", "-c", "import time; time.sleep(20)"], timeout_s=0.15)
            execution.finish_operation()
            self.assertTrue(execution.quiescent)
            last = execution.run(["python3", "-c", "print('still alive')"], timeout_s=2)
            self.assertEqual(last.sandbox_name, name)
            self.assertEqual(self.verbs()[len(before):], ["exec"] * 4)
            self.assertNotIn("stop", self.verbs())
        self.assertEqual(self.verbs().count("create"), 1)
        self.assertEqual(self.verbs().count("stop"), 1)
        self.assertEqual(json.loads((self.root / "control/state.json").read_text())["status"], "stopped")

    def test_detached_double_fork_writer_is_reaped_before_return(self):
        program = '''import os, signal, time
from pathlib import Path
reader, writer = os.pipe()
pid = os.fork()
if pid == 0:
    os.close(reader)
    os.setsid()
    if os.fork():
        os._exit(0)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    Path('writer.pid').write_text(str(os.getpid()))
    os.write(writer, b'ready')
    os.close(writer)
    while True:
        Path('partial.txt').write_text('partial work')
        time.sleep(0.01)
os.close(writer)
os.read(reader, 5)
os.close(reader)
os.waitpid(pid, 0)
'''
        with self.session() as execution:
            result = execution.run(["python3", "-c", program], cwd=self.repo, timeout_s=2)
            self.assertEqual(result.returncode, 0)
            pid = int((self.repo / "writer.pid").read_text())
            with self.assertRaises(ProcessLookupError, msg="Detached writer survived the agent boundary"):
                os.kill(pid, 0)
            receipt = json.loads((result.record_path.parent / "guest_job.json").read_text())
            self.assertTrue(receipt["idle"])
            self.assertIsNone(receipt["cleanup_error"])
            self.assertNotIn("stop", self.verbs())

    def test_unsafe_receipt_stops_once_and_cannot_be_treated_as_completion(self):
        (self.root / "bad-receipt").touch()
        with self.assertRaises(SandboxCleanupError), self.session() as execution:
            execution.run(["python3", "-c", "pass"], timeout_s=2)
        self.assertEqual(self.verbs().count("stop"), 1)

    def test_owner_exception_still_closes_once(self):
        with self.assertRaisesRegex(ValueError, "workflow abort"), self.session():
            raise ValueError("workflow abort")
        self.assertEqual(self.verbs().count("create"), 1)
        self.assertEqual(self.verbs().count("stop"), 1)

    def test_codex_calls_keep_permissions_and_share_live_session(self):
        executable = self.exchange / "codex-fixture"
        executable.write_text(f"#!{sys.executable}\n" + '''import json, sys
from pathlib import Path
output = Path(sys.argv[sys.argv.index('--output-last-message') + 1])
output.write_text('{}')
output.with_name('argv.json').write_text(json.dumps(sys.argv))
print(json.dumps(dict(type='turn.completed', usage=dict(input_tokens=1, output_tokens=1))))
''')
        executable.chmod(0o700)
        schema = self.root / "schema.json"
        schema.write_text('{"type":"object","properties":{},"additionalProperties":false}')
        with self.session() as execution:
            for mode in ("read-only", "workspace-write"):
                result = run_codex("fixture", schema, self.exchange, self.root / "logs", 3,
                    execution=execution, codex_bin=str(executable), model=None, reasoning_effort=None,
                    sandbox=mode, writable_roots=[self.repo] if mode == "workspace-write" else [],
                    skip_git_repo_check=True)
                self.assertEqual(result.read_text(), "{}")
                metadata = json.loads((result.parent / "run.json").read_text())
                argv = json.loads((Path(metadata["sandbox_io_dir"]) / "argv.json").read_text())
                self.assertEqual(argv[argv.index("--sandbox") + 1], mode)
                self.assertEqual("--add-dir" in argv, mode == "workspace-write")
                if mode == "workspace-write":
                    self.assertEqual(argv[argv.index("--add-dir") + 1], str(self.repo))
                self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", argv)
                self.assertTrue(execution.quiescent)
                self.assertNotIn("stop", self.verbs())
        self.assertEqual(self.verbs().count("stop"), 1)
