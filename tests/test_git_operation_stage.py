"""Attempt endpoint / Git preparation / next resume integration, without a model."""
import json
from unittest import TestCase
from unittest.mock import patch

import test_baseline_reproduction_stage as fixture
from src.contracts.models.env_building_and_baseline_reproduction.git_operations import GitOperationResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.workspace import RepositoryStateRef
from src.stages.env_building_and_baseline_reproduction import baseline_reproduction as stage
from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
from src.stages.env_building_and_baseline_reproduction.stage_records import workspace_exclusive

REAL_CAPTURE = stage.workspace_state.capture_workspace_state


class Checkpoints:
    """Only the Git process is substituted; stage/registry/contracts are real."""
    heads = {"a": "a" * 40, "b": "b" * 40, "helper": "c" * 40}
    timeout_s = 10

    def __init__(self, execute):
        self.execute_request = execute

    def read(self, ref):
        return None

    def binding(self, key):
        return None

    def ensure_current(self, access):
        pass

    def capture(self, access, **kwargs):
        return {"output_commits": self.heads}


class GitOperationStageTests(TestCase):
    def setUp(self):
        self.case = fixture.StageLoopTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.run = self.case.stage_run
        self.operations = []
        self.operation_fails = False
        self.fatal = False
        self.request_count = 1
        self.invalid = False
        self.request_state = self.case.f.initial
        self.worker_calls = []
        self.run.checkpoints = Checkpoints(self.execute)
        self.enterContext(patch.object(stage.agents, "reproduce_sequence", side_effect=self.worker))

    def worker(self, **kw):
        self.worker_calls.append(kw)
        value = self.case.candidate(kw)
        if not self.run.records:
            state = self.case.f.selector(self.case.f.repos[0], self.request_state)
            value["git_operation_requests"] = [dict(operation="reset", before_state_ref=state,
                target_state_ref=state) for _ in range(self.request_count)]
            if self.invalid:
                value["sequences"][0]["selected_execution_ids"] = ["nonexistent"]
        self.case.runtime_output(kw, value)
        return BaselineReproductionAttemptResult.model_validate(value)

    def execute(self, access, request, *, request_index, read_document, write_repo_ids, deadline):
        self.assertTrue(access.exclusive_workspace)
        self.assertEqual(write_repo_ids, ["a"])
        self.assertEqual(deadline, self.run.deadline)
        self.assertEqual(len(self.run.records), 1)
        record = self.run.records[0]
        self.assertEqual(record.contract_status, "valid")
        saved = BaselineReproductionAttemptResult.model_validate_json(read_document(record.result_ref))
        self.assertIsNotNone(saved.output_state_ref)
        self.assertEqual(self.run.resume.state_ref, record.output_state_ref)
        self.operations.append(request)
        if self.fatal:
            raise RuntimeError("rollback could not be confirmed")
        return GitOperationResult(request_index=request_index, request=request,
            status="failed" if self.operation_fails else "completed", input_commit_sha="a" * 40,
            output_commit_sha="a" * 40 if self.operation_fails else "b" * 40,
            input_tree_sha="c" * 40, output_tree_sha="c" * 40 if self.operation_fails else "d" * 40,
            parent_commit_shas=["a" * 40], error="merge conflict" if self.operation_fails else None)

    def test_operation_runs_after_accepted_attempt_and_next_worker_gets_new_resume(self):
        self.run.loop()
        self.assertEqual(len(self.operations), 1)
        first, second = self.run.records
        self.assertEqual(first.contract_status, "valid")
        self.assertEqual(second.contract_status, "valid", second.diagnostics)
        history = self.case.seen[1]["history_context"]
        self.assertNotEqual(history.resume.state_ref, first.output_state_ref)
        self.assertEqual(second.input_state_ref, history.resume.state_ref)
        log = json.loads(self.run.read(history.resume.preparation_log_ref))
        self.assertEqual(log["input_state_ref"], first.output_state_ref.model_dump(mode="json"))
        self.assertEqual(log["output_state_ref"], history.resume.state_ref.model_dump(mode="json"))
        self.assertEqual(log["results"][0]["status"], "completed")
        self.assertEqual(log["unexecuted_request_indices"], [])
        runtime_ref = self.case.seen[1]["runtime_context"]["git_checkpoints"]["operation_results_ref"]
        self.assertEqual(runtime_ref, history.resume.preparation_log_ref.model_dump(mode="json"))
        self.assertTrue(history.resume.pending_checks)
        self.run.finish()
        self.assertIsNotNone(self.case.final_result())

    def test_post_operation_missing_environment_retains_a_readable_history_record(self):
        self.run.boundary_environments = {repo_id: None for repo_id in self.run.boundary_environments}
        for row in self.run.resume.repository_resumes:
            row.environment = None
        self.run.loop()
        self.assertEqual(len(self.operations), 1)
        self.assertEqual([record.contract_status for record in self.run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.run.records])
        history = self.case.seen[1]["history_context"]
        for row in history.resume.repository_resumes:
            self.assertEqual(row.environment, history.resume.preparation_log_ref)
            self.assertTrue(self.run.read(row.environment).strip())
        self.assertTrue(all(environment is None for environment in self.run.boundary_environments.values()))
        self.run.finish()
        self.case.final_result()

    def test_worker_checkpoint_requests_and_capture_finish_before_next_router(self):
        order = []
        capture = self.run.capture
        checkpoint = self.run.checkpoints.capture
        execute = self.run.checkpoints.execute_request

        def route(**kw):
            order.append("router")
            return self.case.route(**kw)

        def worker(**kw):
            order.append("worker")
            return self.worker(**kw)

        def capture_checkpoint(*args, **kwargs):
            number = len(self.run.records) + 1
            self.assertTrue((self.case.root / f"attempts/{number:04d}/output/raw_output.json").is_file())
            order.append("checkpoint")
            return checkpoint(*args, **kwargs)

        def capture_state(*args, **kwargs):
            order.append("capture")
            return capture(*args, **kwargs)

        def operation(*args, **kwargs):
            order.append("request")
            return execute(*args, **kwargs)

        with patch.object(stage.agents, "route_baseline_reproduction", side_effect=route), \
                patch.object(stage.agents, "reproduce_sequence", side_effect=worker), \
                patch.object(self.run.checkpoints, "capture", side_effect=capture_checkpoint), \
                patch.object(self.run.checkpoints, "execute_request", side_effect=operation), \
                patch.object(self.run, "capture", side_effect=capture_state):
            self.run.loop()
        self.assertEqual(order, ["router", "worker", "checkpoint", "capture", "request", "capture",
                                 "router", "worker", "checkpoint", "capture"])
        log = json.loads(self.run.read(self.run.git_operation_results_ref))
        collected = json.loads(self.run.read(fixture.ref(log["capture_ref"])))
        self.assertEqual(collected["status"], "captured")
        self.assertEqual(collected["state_ref"], log["output_state_ref"])
        self.assertEqual(self.case.seen[1]["history_context"].resume.state_ref.model_dump(mode="json"),
                         collected["state_ref"])

    def test_last_attempt_collects_post_operation_state_before_finalise(self):
        self.run.options = fixture.options(attempt_limit=1)
        self.run.loop()
        self.assertEqual(len(self.run.records), 1)
        self.assertEqual(len(self.operations), 1)
        self.assertEqual(len(self.case.seen), 1)
        self.assertEqual(len(self.case.captured), 2)  # Attempt evidence plus post-request resume.
        ended_state = self.run.records[0].output_state_ref
        resumed_state = self.run.resume.state_ref
        self.assertIsNotNone(resumed_state)
        self.assertNotEqual(resumed_state, ended_state)
        log = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertEqual(log["output_state_ref"], resumed_state.model_dump(mode="json"))
        self.run.finish()
        self.assertEqual(self.case.final_result().output_state_ref, resumed_state)
        self.assertEqual(self.run.records[0].output_state_ref, ended_state)
        self.assertEqual(len(self.case.captured), 2)

    def test_failed_operation_keeps_receipt_and_skips_remaining_requests(self):
        self.operation_fails, self.request_count = True, 2
        self.run.loop()
        self.assertEqual(len(self.operations), 1)
        log = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertEqual(log["results"][0]["status"], "failed")
        self.assertEqual(log["unexecuted_request_indices"], [1])
        self.assertIsNone(log["unconfirmed_request_index"])
        self.assertEqual(len(self.run.records), 2)
        self.assertIn("failed", self.case.seen[1]["history_context"].resume.pending_checks[-1])
        for call in (self.case.seen[1], self.worker_calls[1]):
            feedback = call["runtime_context"]["git_checkpoints"]["operation_feedback"]
            self.assertEqual(feedback["results"][0]["error"], "merge conflict")
            self.assertEqual(feedback["unexecuted_request_indices"], [1])
            self.assertTrue(feedback["git_state_confirmed"])

    def test_post_operation_capture_failure_reaches_next_worker_without_stale_state(self):
        self.assert_capture_recovery(1)

    def test_first_worker_manifest_failure_allows_recovery_after_confirmed_git(self):
        capture = self.run.capture
        failed = []

        def missing_first_manifest(*args, **kwargs):
            if not failed:
                failed.append(True)
                raise OSError("first worker manifest unavailable")
            return capture(*args, **kwargs)

        with patch.object(self.run, "capture", side_effect=missing_first_manifest):
            self.run.loop()
        self.assertEqual(len(self.run.records), 2)
        self.assertIsNone(self.run.records[0].output_state_ref)
        self.assertEqual(self.run.records[0].contract_status, "needs_revision")
        self.assertIsNone(self.worker_calls[1]["history_context"].resume.state_ref)
        feedback = self.worker_calls[1]["runtime_context"]["capture_recovery_feedback"]
        self.assertTrue(feedback["git_state_confirmed"])
        self.assertIn("first worker manifest unavailable", json.dumps(feedback))
        self.assertIsNotNone(self.run.records[1].output_state_ref)
        self.assertEqual(self.operations, [])

    def test_real_git_recovery_worker_capture_failure_still_admits_next_worker(self):
        initial = self.prepare_real_git()
        self.request_state = initial.model_dump(mode="json")
        self.run.options = fixture.options(attempt_limit=3)
        self.assert_capture_recovery(2)

    def test_recovery_worker_capture_failure_retains_gaps_and_allows_another_attempt(self):
        self.run.options = fixture.options(attempt_limit=3)
        self.assert_capture_recovery(2)

    def assert_capture_recovery(self, failure_count):
        capture = self.run.capture
        failed = []

        def capture_after_operation(*args, **kwargs):
            if self.run.records and len(failed) < failure_count:
                failed.append(True)
                raise OSError("post-operation manifest could not be saved")
            return capture(*args, **kwargs)

        with patch.object(self.run, "capture", side_effect=capture_after_operation):
            self.run.loop()
        self.assertEqual(len(failed), failure_count)
        statuses = ["valid", "needs_revision", "valid"] if failure_count == 2 else ["valid", "valid"]
        self.assertEqual([row.contract_status for row in self.run.records], statuses,
                         [row.diagnostics for row in self.run.records])
        self.assertEqual(len(self.worker_calls), len(statuses))
        log = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertTrue(log["git_state_confirmed"])
        self.assertEqual(log["results"][0]["status"], "completed")
        self.assertIsNone(log["output_state_ref"])
        self.assertIsNone(self.run.records[1].input_state_ref)
        for call in (self.case.seen[1], self.worker_calls[1]):
            self.assertIsNone(call["history_context"].resume.state_ref)
            self.assertTrue(all(row.state_ref is None for row in call["history_context"].resume.repository_resumes))
            feedback = call["runtime_context"]["git_checkpoints"]["operation_feedback"]
            self.assertIsNone(feedback["current_resume_state_ref"])
            self.assertIn("post-operation manifest could not be saved", json.dumps(feedback))
        self.assertNotIn("capture_recovery_feedback", self.worker_calls[1]["runtime_context"])
        if failure_count == 2:
            # Read-only routing does not retry collection. The next writable
            # worker sees the failed prior worker's capture diagnostics.
            for call in (self.case.seen[2], self.worker_calls[2]):
                feedback = call["runtime_context"]["capture_recovery_feedback"]
                self.assertTrue(feedback["git_state_confirmed"])
                self.assertIn("post-operation manifest could not be saved", json.dumps(feedback))
            self.assertIsNone(self.run.records[1].output_state_ref)
            self.assertIsNone(self.worker_calls[2]["history_context"].resume.state_ref)
            self.assertTrue(self.run.records[1].diagnostics)
        self.assertIsNotNone(self.run.resume.state_ref)
        self.run.finish()
        self.assertIsNotNone(self.case.final_result())

    def test_unconfirmed_execution_blocks_without_claiming_old_state_current(self):
        self.fatal, self.request_count = True, 2
        self.run.loop()
        self.assertEqual(self.run.status, "blocked")
        self.assertEqual(len(self.run.records), 1)
        self.assertIsNone(self.run.resume.state_ref)
        self.assertTrue(all(row.state_ref is None for row in self.run.resume.repository_resumes))
        log = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertEqual(log["unconfirmed_request_index"], 0)
        self.assertFalse(log["git_state_confirmed"])
        self.assertEqual(log["unexecuted_request_indices"], [1])
        self.assertIsNotNone(self.run.records[0].output_state_ref)

    def test_post_operation_registry_failure_blocks_with_receipts_and_no_current_state(self):
        register = self.run.register_capture

        def publish(state):
            if self.run.records:
                raise ValueError("post-operation registry publication failed")
            return register(state)

        with patch.object(self.run, "register_capture", side_effect=publish):
            self.run.loop()
        self.assertEqual(len(self.operations), 1)
        self.assertEqual(len(self.run.records), 1)
        self.assertEqual(self.run.status, "blocked")
        self.assertIsNotNone(self.run.records[0].output_state_ref)
        self.assertIsNone(self.run.resume.state_ref)
        log = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertTrue(log["git_state_confirmed"])
        self.assertEqual(log["results"][0]["status"], "completed")
        self.assertEqual(len(log["result_refs"]), 1)
        self.assertIsNone(log["output_state_ref"])
        capture = json.loads(self.run.read(fixture.ref(log["capture_ref"])))
        self.assertEqual(capture["status"], "failed")
        self.assertIsNone(capture["state_ref"])
        self.assertEqual(capture["diagnostics"][-1]["step"], "registry")

    def test_invalid_candidate_never_executes_git_request(self):
        self.invalid = True
        self.run.loop()
        self.assertEqual(self.operations, [])
        self.assertEqual(self.run.records[0].contract_status, "needs_revision")
        batch = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertEqual(batch["results"], [])
        self.assertEqual(batch["unexecuted_request_indices"], [0])
        self.assertEqual(batch["error"]["type"], "GitRequestsNotDispatched")
        pending = self.worker_calls[1]["runtime_context"]["git_checkpoints"]["pending_operations"]
        self.assertEqual(pending[0]["execution_status"], "not_executed")

    def test_full_requests_survive_unrelated_attempt_and_empty_resume_checks(self):
        self.operation_fails, self.request_count = True, 2
        self.run.options = fixture.options(attempt_limit=3, no_progress_limit=None, repeated_attempt_limit=None)
        self.run.loop()
        for call in (self.case.seen[2], self.worker_calls[2]):
            history = call["history_context"]
            git = call["runtime_context"]["git_checkpoints"]
            self.assertEqual(history.latest_result.git_operation_requests, [])
            self.assertEqual(history.resume.pending_checks, [])
            self.assertEqual(len(git["operation_feedback"]["requests"]), 2)
            self.assertEqual([row["request_index"] for row in git["pending_operations"]], [0, 1])
            self.assertEqual(git["pending_operations"][1]["request"], git["operation_feedback"]["requests"][1])
            self.assertTrue(git["pending_operations"][1]["next_action"])
        self.assertEqual(len(self.operations), 1)  # Context retention never retries Git.

    def test_new_batch_keeps_old_pending_until_evidenced_resolution_or_withdrawal(self):
        self.operation_fails, self.request_count = True, 2
        self.run.options = fixture.options(attempt_limit=4, no_progress_limit=None, repeated_attempt_limit=None)
        original_worker = self.worker

        def worker(**kw):
            if not self.run.records:
                return original_worker(**kw)
            self.worker_calls.append(kw)
            value = self.case.candidate(kw)
            if len(self.run.records) == 1:
                state = self.case.f.selector(self.case.f.repos[0], self.request_state)
                value["git_operation_requests"] = [dict(operation="reset", before_state_ref=state, target_state_ref=state)]
            elif len(self.run.records) == 2:
                git = kw["runtime_context"]["git_checkpoints"]
                self.assertEqual(len(git["pending_operations"]), 2)  # A successful retry is not an implicit close.
                origin = self.run.records[0].attempt_id
                value["git_operation_followups"] = [
                    dict(attempt_id=origin, request_index=0, status="resolved", note="Retry receipt confirmed.",
                         evidence_refs=[git["operation_feedback"]["result_refs"][0]]),
                    dict(attempt_id=origin, request_index=1, status="withdrawn", note="Duplicate restore no longer needed.")]
            self.case.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        original_execute = self.run.checkpoints.execute_request

        def execute(*args, **kw):
            if len(self.run.records) == 1:
                return original_execute(*args, **kw)
            return GitOperationResult(request_index=kw["request_index"], request=args[1], status="completed")

        with patch.object(stage.agents, "reproduce_sequence", side_effect=worker), \
                patch.object(self.run.checkpoints, "execute_request", side_effect=execute):
            self.run.loop()
        third = self.case.seen[2]["runtime_context"]["git_checkpoints"]
        fourth = self.case.seen[3]["runtime_context"]["git_checkpoints"]
        self.assertEqual(len(third["operation_history"]), 1)
        self.assertEqual(third["operation_feedback"]["attempt_id"], self.run.records[1].attempt_id)
        self.assertEqual(len(third["pending_operations"]), 2)
        self.assertEqual(fourth["pending_operations"], [])
        summary = fourth["operation_history"][0]["operations"]
        self.assertEqual([row["execution_status"] for row in summary], ["failed", "not_executed"])
        self.assertEqual([row["handling_status"] for row in summary], ["resolved", "withdrawn"])
        self.assertNotIn("request", summary[0])
        self.assertNotIn("result", summary[0])
        self.assertTrue(fourth["operation_history"][0]["batch_ref"])
        self.assertTrue(summary[0]["disposition"]["source_ref"])

    def test_bad_followup_evidence_keeps_pending_without_rejecting_worker(self):
        self.operation_fails = True
        self.run.options = fixture.options(attempt_limit=3, no_progress_limit=None, repeated_attempt_limit=None)
        original = self.worker

        def worker(**kw):
            if not self.run.records:
                return original(**kw)
            self.worker_calls.append(kw)
            value = self.case.candidate(kw)
            if len(self.run.records) == 1:
                value["git_operation_followups"] = [dict(attempt_id=self.run.records[0].attempt_id,
                    request_index=0, status="resolved", note="Unsupported closure.",
                    evidence_refs=[dict(ref=str(self.case.f.workspace / "repos/a/missing-evidence.json"), sha256="0" * 64)])]
            self.case.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        with patch.object(stage.agents, "reproduce_sequence", side_effect=worker):
            self.run.loop()
        self.assertEqual(len(self.run.records), 3)
        self.assertEqual(self.run.records[1].contract_status, "valid")
        git = self.case.seen[2]["runtime_context"]["git_checkpoints"]
        self.assertEqual(len(git["pending_operations"]), 1)
        self.assertTrue(git["followup_feedback"]["errors"])

    def test_rejected_worker_does_not_close_pending_request(self):
        self.operation_fails = True
        self.run.options = fixture.options(attempt_limit=3, no_progress_limit=None, repeated_attempt_limit=None)
        original = self.worker

        def worker(**kw):
            if not self.run.records:
                return original(**kw)
            self.worker_calls.append(kw)
            value = self.case.candidate(kw)
            if len(self.run.records) == 1:
                value["sequences"][0]["selected_execution_ids"] = ["nonexistent"]
                value["git_operation_followups"] = [dict(attempt_id=self.run.records[0].attempt_id,
                    request_index=0, status="withdrawn", note="Must not apply a rejected result.")]
            self.case.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        with patch.object(stage.agents, "reproduce_sequence", side_effect=worker):
            self.run.loop()
        self.assertEqual(self.run.records[1].contract_status, "needs_revision")
        git = self.case.seen[2]["runtime_context"]["git_checkpoints"]
        self.assertEqual(len(git["pending_operations"]), 1)
        self.assertIsNone(git["followup_feedback"])

    def test_changed_git_content_clears_preparation_target_completion(self):
        # Stage must not stop on a pass claim made before a reset changed files.
        with patch.object(self.run, "update_progress", side_effect=lambda *args: setattr(self.run, "target_reached", True)):
            self.run.loop()
        self.assertEqual(len(self.operations), 1)
        self.assertEqual(len(self.run.records), 2)

    def prepare_real_git(self):
        import subprocess
        self.enterContext(patch.object(stage.workspace_state, "capture_workspace_state", REAL_CAPTURE))
        for row in self.run.workspace.repositories:
            root = self.case.f.workspace / row.repo_path
            for args in (("init", "-q"), ("config", "user.name", "Fixture"),
                         ("config", "user.email", "fixture@example.invalid")):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
            (root / ".gitignore").write_text(".venv/\n")
            (root / "source.txt").write_text("initial\n")
            subprocess.run(["git", "add", "."], cwd=root, check=True, capture_output=True)
            subprocess.run(["git", "commit", "-qm", "initial"], cwd=root, check=True, capture_output=True)
        self.run.checkpoints = GitCheckpointStore(self.run.workspace, self.case.root / "checkpoints")
        with workspace_exclusive(self.run.session) as access:
            self.run.checkpoints.capture(access, context={"role": "initial"})
            initial = self.run.capture(access, self.run.boundary_environments, None)
        self.resume_at(initial)
        return initial

    def resume_at(self, state):
        prep = self.run.event("test-preparation", {"output_state_ref": state})
        self.run.resume = self.run.resume.model_copy(update=dict(state_ref=state,
            source_state_refs=[state], preparation_log_ref=prep,
            repository_resumes=[row.model_copy(update=dict(
                state_ref=RepositoryStateRef(workspace_state_ref=state, repo_id=row.repository.repo_id),
                source_state_refs=[RepositoryStateRef(workspace_state_ref=state, repo_id=row.repository.repo_id)],
                preparation_log_ref=prep)) for row in self.run.resume.repository_resumes]))

    def test_real_git_reset_flows_through_capture_registry_and_next_attempt(self):
        initial = self.prepare_real_git()
        self.request_state = initial.model_dump(mode="json")
        source = self.case.f.workspace / "repos/a/source.txt"

        def worker(**kw):
            if not self.run.records:
                source.write_text("attempt change preserved before reset\n")
            else:
                self.assertEqual(source.read_text(), "initial\n")
            return self.worker(**kw)

        with patch.object(stage.agents, "reproduce_sequence", side_effect=worker):
            self.run.loop()
        self.assertEqual([row.contract_status for row in self.run.records], ["valid", "valid"],
                         [row.diagnostics for row in self.run.records])
        batch = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertEqual(batch["results"][0]["status"], "completed")
        self.assertNotEqual(batch["results"][0]["input_tree_sha"], batch["results"][0]["output_tree_sha"])
        checkpoint = json.loads(self.run.read(fixture.ref(batch["results"][0]["record_ref"])))
        self.assertTrue(checkpoint["patches"]["a"]["forward_checked"])
        self.assertTrue(checkpoint["patches"]["a"]["reverse_checked"])
        self.run.finish()
        self.assertIsNotNone(self.case.final_result())

    def test_real_git_merge_includes_uncommitted_attempt_without_current_ref_or_commit_request(self):
        initial = self.prepare_real_git()
        base_number = self.run.checkpoints.records[-1]["number"]
        repo = self.case.f.workspace / "repos/a"
        historical_file, current_file = repo / "historical.txt", repo / "current.txt"
        with workspace_exclusive(self.run.session) as access:
            historical_file.write_text("retained historical work\n")
            source_checkpoint = self.run.checkpoints.capture(access, context={"role": "historical-source"})
            historical = self.run.capture(access, self.run.boundary_environments, initial)
            self.run.checkpoints.restore(access, base_number)
            resumed = self.run.capture(access, self.run.boundary_environments, historical)
        self.resume_at(resumed)
        source_ref = RepositoryStateRef(workspace_state_ref=historical, repo_id="a")
        sources = [source_ref.model_dump(mode="json")]

        def worker(**kw):
            value = self.case.candidate(kw)
            if not self.run.records:
                self.assertFalse(historical_file.exists())
                current_file.write_text("current attempt work\n")
                # No current-state ref can be supplied: the stage has not yet
                # captured these edits. Only the saved other side is requested.
                value["git_operation_requests"] = [dict(operation="merge", repo_id="a",
                    source_state_refs=sources, message=None)]
                self.assertIsNone(value["output_state_ref"])
            else:
                self.assertEqual(current_file.read_text(), "current attempt work\n")
                self.assertEqual(historical_file.read_text(), "retained historical work\n")
            self.case.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        with patch.object(stage.agents, "reproduce_sequence", side_effect=worker):
            self.run.loop()
        self.assertEqual([row.contract_status for row in self.run.records], ["valid", "valid"],
                         [row.diagnostics for row in self.run.records])
        first = self.run.records[0]
        saved = BaselineReproductionAttemptResult.model_validate_json(self.run.read(first.result_ref))
        self.assertEqual([request.operation for request in saved.git_operation_requests], ["merge"])
        self.assertNotIn("before_state_ref", saved.git_operation_requests[0].model_dump())
        ended_manifest = json.loads(self.run.read(fixture.ref(dict(ref=first.output_state_ref.manifest_ref,
            sha256=first.output_state_ref.manifest_sha256))))
        endpoint_commit = next(row["git"]["head_commit_sha"] for row in ended_manifest["repositories"]
                               if row["repo_id"] == "a")
        batch = json.loads(self.run.read(self.run.git_operation_results_ref))
        self.assertEqual(len(batch["results"]), 1)
        result = batch["results"][0]
        self.assertEqual(result["status"], "completed", result["error"])
        self.assertEqual(result["input_commit_sha"], endpoint_commit)
        self.assertEqual(result["parent_commit_shas"],
                         [endpoint_commit, source_checkpoint["output_commits"]["a"]])
        checkpoint = json.loads(self.run.read(fixture.ref(result["record_ref"])))
        self.assertTrue(checkpoint["patches"]["a"]["forward_checked"])
        self.assertTrue(checkpoint["patches"]["a"]["reverse_checked"])
        next_resume = self.case.seen[1]["history_context"].resume
        self.assertNotEqual(next_resume.state_ref, first.output_state_ref)
        self.assertEqual(self.run.records[1].input_state_ref, next_resume.state_ref)
        self.run.finish()
        self.assertIsNotNone(self.case.final_result())
