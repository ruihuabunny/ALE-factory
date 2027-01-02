"""Post-call capture binding, using real storage/registry/history/finalisation."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Literal
import unittest

from workflow_workspace_fixtures import WorkflowFixture

from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    ReproductionAttemptRecord, ReproductionBudgetSnapshot, ReproductionLoopState, ReproductionResumeContext,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import validate_attempt_output_state_binding
from src.stages.env_building_and_baseline_reproduction import attempt_history as attempts
from src.stages.env_building_and_baseline_reproduction import finalise, registry
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader


def ref(value: Any) -> DocumentRef:
    return DocumentRef.model_validate(value)


class AttemptOutputBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.f = WorkflowFixture(self, count=3)
        attempts.RUNS_ROOT.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="attempt-binding-test-", dir=attempts.RUNS_ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = WorkspaceRef.model_validate(self.f.ws)
        self.after = self.f.state("after-worker")
        self.registry_dir = self.root / "registry"
        self.head = registry.initialize_registry(self.registry_dir,
            stage_input_ref=ref(self.f.history["stage_input_ref"]), workspace=self.workspace,
            constraints_ref=ref(self.f.history["budget"]["constraints_ref"]), read_document=self.reader)

    def reader(self, reference: DocumentRef) -> bytes:
        return (self.f.reader(reference) if reference.ref.startswith("fixture:")
                else local_reader(self.root)(reference))

    def raw_candidate(self) -> dict[str, Any]:
        value = self.f.attempt()
        value["output_state_ref"] = None
        for row in value["repository_states"]:
            row["output_state_ref"] = None
            row["capture_gaps"] = ["Intermediate checkpoints unavailable; terminal capture belongs to stage."]
        return value

    def save(self, value: dict[str, Any] | bytes | None = None) -> attempts.SavedAttemptOutput:
        raw = value if isinstance(value, bytes) else json.dumps(
            self.raw_candidate() if value is None else value, indent=3).encode()
        return attempts.save_attempt_output(output_dir=self.root / "raw", raw_output=raw)

    def bind(self, saved: attempts.SavedAttemptOutput) -> attempts.SavedAttemptOutput:
        return attempts.bind_attempt_output_state(saved, workspace=self.workspace,
            output_state_ref=WorkspaceStateRef.model_validate(self.after),
            output_dir=self.root / "assembled", read_document=self.reader)

    def candidate(self, saved: attempts.SavedAttemptOutput) -> BaselineReproductionAttemptResult:
        assert saved.candidate_result_ref is not None
        return BaselineReproductionAttemptResult.model_validate_json(self.reader(saved.candidate_result_ref))

    def start(self, input_ref: DocumentRef | None = None) -> None:
        self.head = registry.register_attempt_start(self.registry_dir,
            input_ref=input_ref or ref(self.f.save({"worker_request": self.f.request()})),
            request_pointer="/worker_request", expected_registry_ref=self.head, read_document=self.reader)

    def record(self, saved: attempts.SavedAttemptOutput, runtime: BaselineReproductionAttemptResult,
               *, status: Literal["valid", "needs_revision", "unavailable"] = "valid") -> ReproductionAttemptRecord:
        # Runtime facts are passed explicitly; accepting the candidate is separate.
        return attempts.build_attempt_record(self.head, saved_output=saved,
            contract_status=status, validation_ref=ref(self.f.save({"status": status})),
            diagnostics=[], execution_status=runtime.execution_status,
            input_state_ref=runtime.input_state_ref, output_state_ref=runtime.output_state_ref,
            repository_states=runtime.repository_states, execution_log_ref=runtime.execution_log_ref,
            summary="Observed worker endpoint", read_document=self.reader)

    def test_raw_null_endpoint_passes_agent_gate_and_assembly_preserves_bytes(self) -> None:
        raw = self.raw_candidate()
        self.f.check(raw, materials=True)
        saved = self.save(raw)
        assert saved.raw_output_ref is not None
        original_bytes = self.reader(saved.raw_output_ref)
        assembled = self.bind(saved)
        candidate = self.candidate(assembled)
        self.assertEqual(assembled.raw_output_ref, saved.raw_output_ref)
        self.assertEqual(self.reader(saved.raw_output_ref), original_bytes)
        self.assertNotEqual(assembled.candidate_result_ref, saved.candidate_result_ref)
        self.assertEqual(candidate.output_state_ref, WorkspaceStateRef.model_validate(self.after))
        self.assertEqual(len(candidate.repository_states), 3)
        for row in candidate.repository_states:
            assert row.output_state_ref is not None
            self.assertEqual(row.output_state_ref.workspace_state_ref, candidate.output_state_ref)
            self.assertEqual(row.output_state_ref.repo_id, row.repository.repo_id)
        self.assertIsNone(candidate.milestone_executions[0].output_state_ref)
        self.assertEqual(candidate.model_dump(mode="json")["issues"], raw["issues"])
        self.assertIsNotNone(assembled.binding_ref)
        assert assembled.binding_ref is not None
        receipt = json.loads(self.reader(assembled.binding_ref))
        self.assertEqual(receipt["raw_output_ref"], saved.raw_output_ref.model_dump(mode="json"))

    def test_complete_record_history_and_finalise_handoff(self) -> None:
        saved = self.save()
        assembled = self.bind(saved)
        candidate = self.candidate(assembled)
        self.start()
        # Runtime endpoint observations need not equal the earlier raw report.
        self.record(saved, candidate)
        record = self.record(assembled, candidate)
        self.head = registry.register_attempt_end(self.registry_dir, record=record,
            expected_registry_ref=self.head, read_document=self.reader)
        budget = deepcopy(self.f.history["budget"])
        budget.update(attempts_started=1, attempts_remaining=3)
        loop = deepcopy(self.f.history["loop"])
        loop.update(decision="stop", reason="Test execution ended")
        history = attempts.prepare_attempt_history(self.head,
            resume=ReproductionResumeContext.model_validate(self.f.resume(self.after)),
            budget=ReproductionBudgetSnapshot.model_validate(budget),
            loop=ReproductionLoopState.model_validate(loop), read_document=self.reader)
        self.assertEqual(history.latest_result, candidate)
        assert history.latest is not None
        self.assertEqual(history.latest.raw_output_ref, saved.raw_output_ref)
        terminal = {key: candidate.model_dump(mode="json")[key] for key in (
            "workspace", "input_state_ref", "output_state_ref", "repository_states",
            "execution_status", "stop_reason", "execution_log_ref")}
        outcome = finalise.finalise_baseline(registry_dir=self.registry_dir, expected_registry_ref=self.head,
            history_context_ref=ref(self.f.save(history.model_dump(mode="json"))),
            terminal_ref=ref(self.f.save(terminal)), run_dir=self.root / "finalise", read_document=self.reader,
            runtime_workspace=self.f.workspace, runtime_context=self.f.runtime(),
            max_finalise_calls=0, timeout_s=1, remaining_time_s=0)
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.result_origin, "fallback")
        assert outcome.result is not None
        self.assertEqual(outcome.result.output_state_ref, candidate.output_state_ref)
        self.assertIsNone(outcome.result.milestone_executions[0].output_state_ref)
        self.assertEqual(outcome.result.sequences[0].reproduction.status, "unknown")
        assert assembled.candidate_result_ref is not None
        self.assertIn(assembled.candidate_result_ref, outcome.result.source_attempt_refs)

    def test_existing_root_checkpoint_is_replaced_without_rewriting_raw(self) -> None:
        saved = self.save(self.f.attempt())
        assert saved.raw_output_ref is not None
        before = self.reader(saved.raw_output_ref)
        assembled = self.bind(saved)
        self.assertEqual(self.reader(saved.raw_output_ref), before)
        self.assertEqual(self.candidate(assembled).output_state_ref.model_dump(mode="json"), self.after)

    def test_binding_preserves_existing_repo_selector_and_fills_only_missing_ones(self) -> None:
        raw = self.raw_candidate()
        old = self.f.selector(self.f.repos[0], self.f.initial)
        raw["repository_states"][0]["output_state_ref"] = old
        saved = self.save(raw)
        before = self.reader(saved.raw_output_ref)
        assembled = self.bind(saved)
        result = self.candidate(assembled)
        self.assertEqual(result.repository_states[0].output_state_ref.model_dump(mode="json"), old)
        self.assertEqual(result.output_state_ref, WorkspaceStateRef.model_validate(self.after))
        self.assertEqual(result.repository_states[1].output_state_ref.workspace_state_ref, result.output_state_ref)
        self.assertEqual(self.reader(saved.raw_output_ref), before)
        self.f.check(result.model_dump(mode="json"), materials=True)

    def test_binding_compares_call_identity_without_comparing_copied_content(self) -> None:
        raw = BaselineReproductionAttemptResult.model_validate(self.raw_candidate())
        assembled = self.candidate(self.bind(self.save()))
        for name in ("identity", "summary", "assessment", "nested_state", "environment", "gaps", "input", "repo"):
            with self.subTest(name=name):
                body = assembled.model_dump(mode="json")
                if name == "identity":
                    body["attempt_id"] = "another-attempt"
                elif name == "summary":
                    body["summary"] = "changed scientific narrative"
                elif name == "assessment":
                    body["sequences"][0]["reproduction"]["reason"] = "Changed conclusion"
                elif name == "nested_state":
                    body["milestone_executions"][0]["output_state_ref"] = self.after
                elif name == "environment":
                    body["repository_states"][0]["environment"]["manifest_ref"] = self.f.save({"replacement": True})
                elif name == "gaps":
                    body["repository_states"][0]["capture_gaps"] = []
                elif name == "input":
                    body["input_state_ref"] = self.after
                else:
                    body["repository_states"].pop()
                candidate = BaselineReproductionAttemptResult.model_validate(body)
                if name == "identity":
                    with self.assertRaises(ValueError):
                        validate_attempt_output_state_binding(raw, candidate)
                else:
                    validate_attempt_output_state_binding(raw, candidate)

    def test_registry_and_history_accept_updated_assembled_text(self) -> None:
        saved = self.save()
        assembled = self.bind(saved)
        enriched = self.candidate(assembled).model_dump(mode="json")
        enriched["summary"] = "Stage retained the terminal checkpoint observation"
        enriched["repository_states"][0]["capture_gaps"].append("Optional Git observation was unavailable")
        enriched["repository_states"].reverse()
        record = self.f.retain(enriched)
        assert saved.raw_output_ref is not None
        record["raw_output_ref"] = saved.raw_output_ref.model_dump(mode="json")
        self.start(ref(record["input_ref"]))
        registry.register_attempt_end(self.registry_dir, record=ReproductionAttemptRecord.model_validate(record),
            expected_registry_ref=self.head, read_document=self.reader)
        self.f.history["history_index_ref"] = self.f.save([record])
        self.f.history["latest"] = record
        validation.prepare_baseline_call(*self.f.inputs(), read_document=self.reader)

    def test_binding_copies_existing_git_record_without_reloading_inventory(self) -> None:
        saved = self.save()
        content = {"commit": "a" * 40, "patch_ref": "retained:patch", "reverse_ref": "retained:reverse"}
        reference = self.f.save(content)
        state = WorkspaceStateRef(workspace_id="ws", state_id="git-record",
            manifest_ref=reference["ref"], manifest_sha256="0" * 64)
        assembled = attempts.bind_attempt_output_state(saved, workspace=self.workspace,
            output_state_ref=state, output_dir=self.root / "git-reference", read_document=self.reader)
        candidate = self.candidate(assembled)
        self.assertEqual(candidate.output_state_ref, state)
        self.f.check(candidate.model_dump(mode="json"), materials=True)
        self.assertEqual(json.loads(self.f.reader(ref(reference))), content)

    def test_binding_rejects_missing_or_empty_checkpoint_documents(self) -> None:
        saved = self.save()
        for number, content in enumerate((b"", b" \n", b"{}", None)):
            reference = self.f.save(b"saved")
            if content is None:
                self.f.documents.pop(reference["ref"])
            else:
                self.f.documents[reference["ref"]] = content
            state = WorkspaceStateRef(workspace_id="ws", state_id="missing-state",
                manifest_ref=reference["ref"], manifest_sha256=reference["sha256"])
            with self.subTest(content=content):
                def bind():
                    return attempts.bind_attempt_output_state(saved, workspace=self.workspace,
                        output_state_ref=state, output_dir=self.root / f"checkpoint-{number}", read_document=self.reader)
                if content == b"{}":
                    self.assertEqual(self.candidate(bind()).output_state_ref, state)
                else:
                    with self.assertRaises(KeyError if content is None else ValueError):
                        bind()

    def test_rejected_candidate_keeps_original_errors_and_real_runtime_endpoint(self) -> None:
        raw = self.raw_candidate()
        raw["reproduction_id"] = "incorrect-agent-identity"
        saved = self.save(raw)
        runtime = BaselineReproductionAttemptResult.model_validate(self.f.attempt(after=self.after))
        self.start()
        record = self.record(saved, runtime, status="needs_revision")
        self.head = registry.register_attempt_end(self.registry_dir, record=record,
            expected_registry_ref=self.head, read_document=self.reader)
        self.assertEqual(record.result_ref, saved.candidate_result_ref)
        self.assertEqual(record.output_state_ref, runtime.output_state_ref)
        self.assertEqual(self.candidate(saved).reproduction_id, "incorrect-agent-identity")

    def test_unparseable_timeout_keeps_bytes_and_observed_state(self) -> None:
        saved = self.save(b"{not valid json")
        with self.assertRaises(ValueError):
            self.bind(saved)
        self.start()
        runtime = self.f.attempt(after=self.after)
        record = attempts.build_attempt_record(self.head, saved_output=saved, contract_status="unavailable",
            validation_ref=None, diagnostics=[], execution_status="timed_out",
            input_state_ref=WorkspaceStateRef.model_validate(self.f.initial),
            output_state_ref=WorkspaceStateRef.model_validate(self.after),
            repository_states=[RepositoryExecutionState.model_validate(row) for row in runtime["repository_states"]],
            execution_log_ref=None, summary="Worker timed out with malformed output", read_document=self.reader)
        self.head = registry.register_attempt_end(self.registry_dir, record=record,
            expected_registry_ref=self.head, read_document=self.reader)
        self.assertIsNone(record.result_ref)
        self.assertTrue(record.diagnostics)
        assert record.raw_output_ref is not None
        self.assertEqual(self.reader(record.raw_output_ref), b"{not valid json")
        self.assertEqual(record.output_state_ref, WorkspaceStateRef.model_validate(self.after))


if __name__ == "__main__":
    unittest.main()
