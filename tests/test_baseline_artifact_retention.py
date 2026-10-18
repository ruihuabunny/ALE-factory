"""A01-A03 regression tests: rejected reports must not hide readable artifacts.

Uses the existing offline stage and sandbox fixtures: real files, locks and
registry, without model calls, Docker or remote writes.
"""
from contextlib import contextmanager
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_baseline_reproduction_stage as fixture
from test_stage5_sandbox_wiring import FixtureSession
from src.config.sandbox_options import BaselineSandboxOptions
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.runtime.codex_runner import CodexRunError
from src.sandbox.resources import SbxPathMapping
from src.sandbox.runner import SandboxCleanupError
from src.stages.env_building_and_baseline_reproduction import sandbox_execution as sx
from src.stages.env_building_and_baseline_reproduction.stage_records import workspace_exclusive

stage = fixture.stage


class ArtifactRetentionTests(unittest.TestCase):
    # Reuse setup/helpers, without inheriting and rerunning the original suite.
    setUp = fixture.StageLoopTests.setUp
    capture = fixture.StageLoopTests.capture
    route = fixture.StageLoopTests.route
    candidate = fixture.StageLoopTests.candidate
    runtime_output = fixture.StageLoopTests.runtime_output
    worker = fixture.StageLoopTests.worker

    def artifact(self, name, raw=b"actual experiment output\n"):
        path = self.f.workspace / "repos/a" / name
        path.write_bytes(raw)
        return dict(instance_id=name, artifact_id=None, content_kind="file",
            content_ref=dict(ref=str(path), sha256=sha256(raw).hexdigest()),
            repository_ids=["a"], captured_state_ref=None, source_record_ref=None,
            description="Independently retained fixture output")

    def reports(self):
        reports = []
        for record in self.stage_run.records:
            validation = json.loads(self.stage_run.read(record.validation_ref))
            reference = DocumentRef.model_validate(validation["artifact_report_ref"])
            self.assertTrue(Path(reference.ref).is_file())
            reports.append(json.loads(self.stage_run.read(reference)))
        return reports

    def run_worker(self, callback, *, attempts=1):
        self.stage_run.options = fixture.options(attempt_limit=attempts)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=callback):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), attempts)

    def test_unrelated_structure_failure_preserves_each_attempt_version(self):
        def malformed(**kw):
            value = self.candidate(kw)
            value["summary"] = None
            value["artifacts"] = [self.artifact("output.txt", f"round {kw['request']['attempt_index']}\n".encode())]
            directory = self.runtime_output(kw, value)
            raise CodexRunError("invalid_output", "Unrelated summary structure failed", directory)

        self.run_worker(malformed, attempts=2)
        reports = self.reports()
        for number, (record, report) in enumerate(zip(self.stage_run.records, reports), 1):
            self.assertIsNone(record.result_ref)
            self.assertEqual(record.contract_status, "needs_revision")
            self.assertEqual(self.stage_run.read(record.raw_output_ref), self.raw[number - 1])
            item = report["items"][0]
            self.assertEqual(item["registration_status"], "registered", item["error"])
            self.assertEqual(Path(item["stored_ref"]["ref"]).read_bytes(), f"round {number}\n".encode())
        reader = stage.baseline_document_reader(self.root, materials_ref=self.stage_run.materials_ref,
            read_document=self.f.reader)
        original = DocumentRef.model_validate(reports[0]["items"][0]["artifact"]["content_ref"])
        self.assertEqual(reader(original), b"round 1\n")

    def test_bad_artifact_and_missing_file_do_not_hide_later_good_artifact(self):
        def mixed(**kw):
            value = self.candidate(kw)
            first, broken, missing, last = [self.artifact(name) for name in
                ("first.txt", "bad-shape.txt", "missing.txt", "last.txt")]
            broken["content_ref"]["sha256"] = "not-a-sha256"
            Path(missing["content_ref"]["ref"]).unlink()
            value["artifacts"] = [first, broken, missing, last]
            directory = self.runtime_output(kw, value)
            raise CodexRunError("invalid_output", "One artifact is malformed", directory)

        self.run_worker(mixed)
        report = self.reports()[0]
        self.assertEqual([row["index"] for row in report["items"]], [0, 1, 2, 3])
        self.assertEqual([row["registration_status"] for row in report["items"]],
            ["registered", "registered", "failed", "registered"])
        self.assertIsNone(report["items"][1]["error"])
        self.assertTrue(report["items"][2]["error"])
        self.assertEqual(Path(report["items"][3]["stored_ref"]["ref"]).read_bytes(), b"actual experiment output\n")
        self.assertIsNone(self.stage_run.records[0].result_ref)

    def test_preliminary_semantics_no_longer_gates_artifact_registration(self):
        def invalid_semantics(**kw):
            value = self.candidate(kw)
            value["sequences"][0]["selected_execution_ids"] = ["does-not-exist"]
            value["artifacts"] = [self.artifact("debug.csv", b"x,y\n1,2\n")]
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        self.run_worker(invalid_semantics)
        record = self.stage_run.records[0]
        self.assertIsNotNone(record.result_ref)
        self.assertEqual(record.contract_status, "needs_revision")
        self.assertTrue(record.diagnostics)
        item = self.reports()[0]["items"][0]
        self.assertEqual(item["registration_status"], "registered", item["error"])
        self.assertEqual(Path(item["stored_ref"]["ref"]).read_bytes(), b"x,y\n1,2\n")

    def sandbox(self):
        manager = sx.WorkflowSandbox(self.stage_run.workspace, directory=self.root / "sandbox",
            snapshots={r["repo_id"]: Path(r["snapshot_ref"]) for r in self.f.repos},
            options=BaselineSandboxOptions(sbx_bin="sbx"), read_document=self.stage_run.read)
        manager.controller = replace(manager.controller, paths=SbxPathMapping(wsl_distribution="Ubuntu"))

        @contextmanager
        def session(spec, *, state_dir, options, **kwargs):
            execution = FixtureSession(spec, state_dir, options)
            try:
                yield execution
            finally:
                execution.stop()

        self.enterContext(patch.object(sx, "sandbox_session", session))
        self.stage_run.sandbox = manager
        self.addCleanup(manager.close)
        return manager

    def test_adapter_rejection_retains_guest_path_after_sandbox_cleanup(self):
        manager = self.sandbox()

        def rejected(**kw):
            value = self.candidate(kw)
            artifact = self.artifact("guest-output.txt")
            artifact["content_ref"]["ref"] = str(manager.controller.paths.guest_path(Path(artifact["content_ref"]["ref"])))
            value["artifacts"] = [artifact]
            value["sequences"][0]["selected_execution_ids"] = ["missing-execution"]
            directory = self.runtime_output(kw, value)
            raise CodexRunError("invalid_output", "Adapter output_validator rejected the report", directory)

        self.run_worker(rejected)
        self.assertEqual(manager.output_copies, {}, "Normal result transfer should not have run")
        self.assertIsNone(manager._active)
        self.assertTrue(manager._execution.quiescent)
        item = self.reports()[0]["items"][0]
        self.assertEqual(item["registration_status"], "registered", item["error"])
        self.assertEqual(Path(item["stored_ref"]["ref"]).read_bytes(), b"actual experiment output\n")
        self.assertEqual(self.stage_run.records[0].contract_status, "needs_revision")

    def test_stale_hash_registers_observed_bytes(self):
        def mismatch(**kw):
            value = self.candidate(kw)
            value["summary"] = None
            artifact = self.artifact("mismatch.txt", b"observed bytes")
            artifact["content_ref"]["sha256"] = "0" * 64
            value["artifacts"] = [artifact, self.artifact("later.txt")]
            directory = self.runtime_output(kw, value)
            raise CodexRunError("invalid_output", "Report structure failed", directory)

        self.run_worker(mismatch)
        first, later = self.reports()[0]["items"]
        self.assertEqual(first["registration_status"], "registered", first["error"])
        self.assertEqual(Path(first["stored_ref"]["ref"]).read_bytes(), b"observed bytes")
        self.assertEqual(first["artifact"]["content_ref"]["sha256"], sha256(b"observed bytes").hexdigest())
        self.assertEqual(later["registration_status"], "registered")
        self.assertNotIn((first["artifact"]["content_ref"]["ref"], "0" * 64), self.stage_run.copies)

    def test_invalid_json_is_recorded_without_guessing_artifacts(self):
        def invalid_json(**kw):
            directory = self.runtime_output(kw, {})
            (directory / "result.json").write_bytes(b'{"artifacts": [')
            raise CodexRunError("invalid_output", "Incomplete JSON", directory)

        self.run_worker(invalid_json)
        report = self.reports()[0]
        self.assertEqual(report["items"], [])
        self.assertTrue(report["errors"])
        self.assertIsNone(self.stage_run.records[0].result_ref)

    def test_artifact_reader_keeps_cleanup_and_symlink_boundaries(self):
        manager = self.sandbox()
        artifact = self.artifact("safe.txt")
        reference = DocumentRef.model_validate(artifact["content_ref"])
        link = self.f.workspace / "repos/a/link.txt"
        link.symlink_to(Path(reference.ref))
        with workspace_exclusive(self.session) as access:
            with self.assertRaises((ValueError, OSError)):
                manager.read_artifact(reference.model_copy(update={"ref": str(link)}), access=access)
            error = SandboxCleanupError("Writers may still run", name="fixture", state_dir=manager.directory)
            manager._poisoned = error
            with self.assertRaises(SandboxCleanupError) as caught:
                manager.read_artifact(reference, access=access)
            self.assertIs(caught.exception, error)


if __name__ == "__main__":
    unittest.main()
