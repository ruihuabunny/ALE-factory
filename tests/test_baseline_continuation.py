"""Offline continuations through real registry, history, worker and finaliser paths."""
from dataclasses import replace
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

import test_baseline_reproduction_stage as fixtures
from src.stages.env_building_and_baseline_reproduction import baseline_reproduction as stage, registry
from src.stages.env_building_and_baseline_reproduction.resume import load_resume_source, resume_baseline_reproduction
from src.stages.env_building_and_baseline_reproduction.batch import BaselineBatchJob, run_baseline_reproduction_batch
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import GitDocumentBytes


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.StageLoopTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.old = self.fixture.stage_run
        self.old.options = fixtures.options(attempt_limit=1)
        self.old.loop()
        for repo in self.old.workspace.repositories:
            root = Path(self.old.workspace.workspace_ref) / repo.repo_path
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "kept.txt").write_text("previous attempt output")
            (root / ".venv").mkdir()
            (root / ".venv" / "sentinel").write_text("keep environment")
            subprocess.run(["git", "-C", str(root), "add", "kept.txt"], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@local",
                            "commit", "-qm", "prior attempt"], check=True)
        self.fixture.session_context.__exit__(None, None, None)
        temporary = TemporaryDirectory(prefix="continuation-test-", dir=stage.RUNS_ROOT)
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)

    def save_source(self, *, legacy=False, finalised=False):
        # The old loop's stopped history is a pre-feature compatible resume source.
        if finalised:
            with stage.workspace_session(self.old.workspace, run_id=str(self.old.directory)) as session:
                self.old.session = session
                self.old.finish()
        self.old.save("preparation.json", dict(source_materials=self.old.prepared.source_materials, preparation_gaps=[]))
        self.old.save_materials()
        metadata = dict(status=self.old.status, stage_input_ref=self.old.fixed_ref,
            registry_ref=self.old.head, materials_ref=self.old.materials_ref,
            git_operation_batch_refs=self.old.git_operation_batch_refs,
            git_operation_followup_refs=self.old.git_operation_followup_refs)
        if not legacy:
            metadata.update(resume=self.old.resume, boundary_environments=self.old.boundary_environments)
        self.old.save("run.json", metadata)
        return self.old.directory

    def continue_run(self, directory):
        return resume_baseline_reproduction(directory, run_dir=self.output / "next",
            options=fixtures.options(attempt_limit=1), runtime_context={}, read_document=self.fixture.f.reader)

    def assert_success(self, result):
        self.assertEqual(result.status, "completed", result.stop_reason)
        self.assertIsNotNone(result.result, result.stop_reason)
        return registry.read_attempt_history(result.registry_ref, read_document=self.fixture.f.reader)[1]

    def test_finalised_run_continues_history_and_retains_real_git_and_environment(self):
        directory = self.save_source(finalised=True)
        old_bytes = (directory / "run.json").read_bytes()
        old_head = self.old.head
        source = load_resume_source(directory, read_document=self.fixture.f.reader)
        (Path(source.workspace.workspace_ref) / "repos/a/kept.txt").write_text("manual repair before resume")
        with patch.object(stage, "create_workspaces", side_effect=AssertionError("must not clone")), \
             patch.object(stage, "build_workflow_env", side_effect=AssertionError("must not rebuild")):
            result = self.continue_run(directory)
        records = self.assert_success(result)
        self.assertEqual([row.attempt_index for row in records], [1, 2])
        self.assertEqual(records[0], self.old.records[0])
        self.assertEqual((directory / "run.json").read_bytes(), old_bytes)
        self.assertEqual(registry.load_registry(directory / "registry", read_document=self.fixture.f.reader), old_head)
        self.assertEqual((Path(source.workspace.workspace_ref) / "repos/a/kept.txt").read_text(), "manual repair before resume")
        self.assertTrue((Path(source.workspace.workspace_ref) / "repos/a/.venv/sentinel").is_file())
        self.assertTrue((result.run_dir / "attempts/0002/input.json").is_file())
        self.assertFalse((result.run_dir / "attempts/0001").exists())
        routed = self.fixture.seen[-1]["history_context"]
        self.assertEqual(routed.budget.attempts_remaining, 1)
        self.assertEqual(routed.budget.attempt_limit, 2)
        self.assertEqual(routed.latest.attempt_index, 1)
        self.assertNotEqual(routed.resume.state_ref, self.old.resume.state_ref)

    def test_resume_manifest_failure_reaches_router_and_next_worker_recovers(self):
        directory = self.save_source()
        real_capture = stage._BaselineRun.capture
        calls = []

        def capture(run, *args, **kwargs):
            calls.append(run.directory)
            if len(calls) == 1:
                raise OSError("resume manifest write failed")
            return real_capture(run, *args, **kwargs)

        with patch.object(stage._BaselineRun, "capture", new=capture):
            result = self.continue_run(directory)
        records = self.assert_success(result)
        self.assertEqual(len(records), 2)
        self.assertIsNone(records[-1].input_state_ref)
        self.assertIsNotNone(records[-1].output_state_ref)
        routed = self.fixture.seen[-1]
        self.assertIsNone(routed["history_context"].resume.state_ref)
        self.assertTrue(all(row.state_ref is None for row in routed["history_context"].resume.repository_resumes))
        feedback = routed["runtime_context"]["capture_recovery_feedback"]
        self.assertEqual(feedback["role"], "resume")
        self.assertEqual(feedback["failed_step"], "capture")
        self.assertTrue(feedback["git_state_confirmed"])
        self.assertEqual(feedback["diagnostics"][0]["error"], "resume manifest write failed")
        saved = json.loads((result.run_dir / "resume-capture/git_capture.json").read_bytes())
        self.assertEqual(saved["request"]["phase"], "resume")
        self.assertEqual(saved["status"], "failed")
        self.assertIsNotNone(saved["git_checkpoint_ref"])
        with self.assertRaisesRegex(ValueError, "already continued"):
            load_resume_source(directory, read_document=self.fixture.f.reader)

    def test_unconfirmed_resume_checkpoint_keeps_error_and_stops(self):
        from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
        directory = self.save_source()
        routes = len(self.fixture.seen)
        with patch.object(GitCheckpointStore, "capture", side_effect=OSError("checkpoint failed")):
            result = self.continue_run(directory)
        self.assertEqual(result.status, "failed")
        self.assertEqual(len(self.fixture.seen), routes)
        saved = json.loads((result.run_dir / "resume-capture/git_capture.json").read_bytes())
        self.assertEqual(saved["diagnostics"][0]["step"], "checkpoint")
        self.assertIsNone(saved["state_ref"])
        self.assertIsNone(saved["git_checkpoint_ref"])

    def test_legacy_run_and_second_continuation(self):
        directory = self.save_source(legacy=True)
        first = self.continue_run(directory)
        self.assert_success(first)
        second = resume_baseline_reproduction(first.run_dir, run_dir=self.output / "again",
            options=fixtures.options(attempt_limit=1), runtime_context={}, read_document=self.fixture.f.reader)
        records = self.assert_success(second)
        self.assertEqual([row.attempt_index for row in records], [1, 2, 3])
        with self.assertRaisesRegex(ValueError, "already continued"):
            load_resume_source(directory, read_document=self.fixture.f.reader)

    def test_batch_resume_never_constructs_github_or_paper_clients(self):
        directory = self.save_source()
        source = load_resume_source(directory, read_document=self.fixture.f.reader)
        job = BaselineBatchJob(prepared=source.prepared, workspace_requests=[], verification_requirements={},
            read_document=self.fixture.f.reader, resume_from=directory)
        forbidden = Mock(side_effect=AssertionError("must not construct remote clients"))
        result = run_baseline_reproduction_batch([job], run_dir=self.output / "batch", options=fixtures.options(attempt_limit=1),
            github_factory=forbidden, paper_client_factory=forbidden)
        self.assertEqual(result.status, "completed", result.items)
        forbidden.assert_not_called()
        self.assertEqual(result.items[0]["workspace_ref"], self.old.workspace.workspace_ref)
        from scripts.manual_checks.manual_check_first_five_stages import check_baseline_item
        summary = check_baseline_item(result.items[0], job)
        self.assertEqual(summary["result_ref"], result.items[0]["result_ref"])
        self.assertEqual(summary["attempt_count"], 2)
        self.assertEqual({s["sequence_id"] for s in summary["sequences"]}, {"s", "t"})

    def test_archived_git_document_keeps_original_bytes_after_live_file_changes(self):
        from hashlib import sha256
        from src.stages.env_building_and_baseline_reproduction.stage_records import write_bytes
        original = DocumentRef(ref=str(Path(self.old.workspace.workspace_ref) / "repos/a/observation.json"), sha256="0" * 64)
        raw = b'{"previous": true}\n'
        stored = write_bytes(self.old.directory / "materials" / sha256(raw).hexdigest(), raw, record_root=self.old.directory)
        self.old.copies[(original.ref, original.sha256)] = stored
        self.old.inherited_git_bindings[(original.ref, original.sha256)] = dict(commit="historic")
        Path(original.ref).write_text("changed live bytes")
        source = self.save_source()
        result = self.continue_run(source)
        self.assert_success(result)
        reader = stage.baseline_document_reader(result.run_dir, materials_ref=result.materials_ref, read_document=self.fixture.f.reader)
        archived = reader(original)
        self.assertIsInstance(archived, GitDocumentBytes)
        self.assertEqual(archived, raw)

    def test_unexecuted_git_requests_survive_without_replay(self):
        selector = self.fixture.f.selector(self.fixture.f.repos[0], self.fixture.f.initial)
        request = dict(operation="reset", before_state_ref=selector, target_state_ref=selector)
        batch = self.old.event("git-operation-batch", dict(attempt_id=self.old.records[-1].attempt_id,
            attempt_result_ref=self.old.records[-1].result_ref, requests=[request], results=[], result_refs=[],
            error=dict(message="not dispatched"), unexecuted_request_indices=[0], unconfirmed_request_index=None,
            output_state_ref=None, git_state_confirmed=False, capture_ref=None))
        self.old.git_operation_batch_refs = [batch]
        directory = self.save_source()
        from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
        with patch.object(GitCheckpointStore, "execute_request", side_effect=AssertionError("must not replay")) as execute:
            result = self.continue_run(directory)
        self.assert_success(result)
        execute.assert_not_called()
        feedback = self.fixture.seen[-1]["runtime_context"]["git_checkpoints"]
        self.assertEqual(feedback["operation_feedback"]["requests"], [request])
        self.assertEqual(feedback["pending_operations"][0]["execution_status"], "not_executed")

    def test_pending_dispatch_is_not_dropped(self):
        self.save_source()
        # Register the next dispatch and interrupt before its worker is invoked.
        with stage.workspace_session(self.old.workspace, run_id=str(self.old.directory)) as session:
            self.old.session = session
            self.old.options = fixtures.options(attempt_limit=2)
            self.old.status = "completed"
            history, ref = self.old.history()
            decision = self.old.route(history, ref)
            with patch.object(stage.attempt_history, "save_attempt_output", side_effect=RuntimeError("process crash")):
                with self.assertRaisesRegex(RuntimeError, "process crash"):
                    self.old.worker(decision, history, ref)
        with self.assertRaises(registry.RegistryPendingAttemptError):
            self.continue_run(self.old.directory)
        self.assertFalse((self.output / "next").exists())

    def test_missing_workspace_or_quarantined_sandbox_fail_read_only(self):
        directory = self.save_source()
        quarantine = directory / "sandbox"
        quarantine.mkdir()
        (quarantine / "quarantine-test.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "cleanup is unconfirmed"):
            self.continue_run(directory)
        self.assertFalse((self.output / "next").exists())
        (quarantine / "quarantine-test.json").unlink()
        repo = Path(self.old.workspace.workspace_ref) / "repos/a/.git"
        repo.rename(repo.with_name("saved-git"))
        with self.assertRaisesRegex(ValueError, "repository is unavailable"):
            self.continue_run(directory)


if __name__ == "__main__":
    unittest.main()
