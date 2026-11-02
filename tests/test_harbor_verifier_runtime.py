"""Regression checks for applying and probing the common verifier policy."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.stages.harbor_export import verifier_runtime as runtime


class VerifierRuntimeTests(unittest.TestCase):
    def test_policy_is_portable_and_repeatable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp)
            runtime.install(tests)
            first = (tests / "docker-compose.yaml").read_bytes()
            runtime.install(tests)
            self.assertEqual(first, (tests / "docker-compose.yaml").read_bytes())
            service = json.loads(first)["services"]["main"]
            self.assertIn("seccomp=${CONTEXT_DIR}/" + runtime.SECCOMP, service["security_opt"])
            self.assertIn("no-new-privileges:true", service["security_opt"])
            self.assertIn("SYS_ADMIN", service["cap_drop"])
            self.assertEqual(json.loads((tests / runtime.SECCOMP).read_bytes())["defaultAction"],
                             "SCMP_ACT_ERRNO")

    def test_custom_compose_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            tests = Path(tmp)
            compose = tests / "docker-compose.yaml"
            compose.write_text("services:\n  custom: {}\n")
            with self.assertRaisesRegex(ValueError, "custom verifier Compose"):
                runtime.install(tests)
            self.assertEqual(compose.read_text(), "services:\n  custom: {}\n")
            self.assertFalse((tests / runtime.SECCOMP).exists())

    def test_exports_root_excludes_candidate_tasks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            task = root / "batch-one/tasks/example"
            nested = task / "environment/ale-public/candidate/nested"
            nested.mkdir(parents=True)
            (task / "task.toml").touch()
            (nested / "task.toml").touch()
            self.assertEqual(runtime.exported_tasks(root), [task])
            self.assertEqual(runtime.exported_tasks(root / "batch-one/tasks"), [task])

    def test_namespace_failure_keeps_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            log = work / "preflight.log"
            result = subprocess.CompletedProcess([], 1, "", "bwrap: No permissions to create a new namespace")
            with patch.object(runtime.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, "before model call"):
                    runtime.check_read_only(work, work, work, work, log=log)
            self.assertIn("bwrap", log.read_text())
            self.assertFalse(list(work.glob(".ale-write-probe-*")))

    def test_success_requires_the_probe_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            result = subprocess.CompletedProcess([], 0, "Usage: codex sandbox", "")
            with patch.object(runtime.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, "preflight failed"):
                    runtime.check_read_only(work, work, work, work)

    def test_timeout_stops_before_judge(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            log = work / "preflight.log"
            with patch.object(runtime.subprocess, "run", side_effect=subprocess.TimeoutExpired([], 30)):
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    runtime.check_read_only(work, work, work, work, log=log)
            self.assertIn("30 seconds", log.read_text())
