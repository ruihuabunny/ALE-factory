"""Offline regressions for baseline context/history/attempt joint validation."""
from typing import Any
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from src.agents import env_building_and_baseline_reproduction as agent
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionAttemptRecord
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from workflow_workspace_fixtures import WorkflowFixture


def model(name, value) -> Any:
    return CONTRACT_MODELS[name].model_validate(value)


class BaselineJointValidationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = WorkflowFixture(self, count=1)
        self.root = self.fixture.root
        self.snapshot = Path(self.fixture.repos[0]["snapshot_ref"])
        self.workspace = self.fixture.workspace
        self.documents = self.fixture.documents
        self.ws = self.fixture.ws
        self.build = self.fixture.build
        self.context = self.fixture.context
        self.fixed = self.fixture.fixed
        self.history = self.fixture.history

    def save(self, value):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        reference = dict(ref="fixture://document-" + str(len(self.documents)), sha256=sha256(raw).hexdigest())
        self.documents[reference["ref"]] = raw
        return reference

    def reader(self, reference):
        return self.documents[reference.ref]

    def request(self, seq="s", index=1, action="reproduce_sequence") -> dict[str, Any]:
        return dict(input_id=f"input-{index}", attempt_id=f"attempt-{index}", attempt_index=index,
            action=action, sequence_ids=[seq], milestone_refs=(
                [dict(sequence_id=seq, milestone_id="m")] if action.endswith("milestone") else []),
            work_ids=[], instructions=["Synthetic fixture"], id_namespace=f"round-{index}")

    def attempt(self, seq="s", index=1) -> dict[str, Any]:
        return self.fixture.attempt(seq, index)

    def retain(self, result=None, *, status="valid", request=None, inline=True) -> dict[str, Any]:
        result = deepcopy(self.attempt() if result is None else result)
        request = self.request() if request is None else request
        record: dict[str, Any] = dict(attempt_index=request["attempt_index"], reproduction_id="reproduction",
            stage_input_id="stage-input", attempt_id=request["attempt_id"], input_id=request["input_id"],
            input_ref=self.save({"worker_request": request}), result_ref=self.save(result), raw_output_ref=None,
            validation_ref=self.save({"status": status}), contract_status=status, diagnostics=[],
            execution_status="blocked", input_state_ref=result["input_state_ref"], output_state_ref=result["output_state_ref"],
            repository_states=deepcopy(result["repository_states"]),
            execution_log_ref=None, summary="Synthetic runtime record")
        if status == "needs_revision":
            record["diagnostics"] = [dict(category="semantics", source_ref=dict(
                document_ref=record["validation_ref"], pointer=""), message="Retain the original erroneous candidate")]
        self.history.update(next_attempt_index=2, latest=record,
            latest_result=result if inline else None, history_index_ref=self.save([record]))
        self.history["budget"].update(attempts_started=1, attempts_remaining=3)
        return record

    def inputs(self):
        return (self.fixed, model("reproduction_context", self.context),
                model("workflow_env_build_result", self.build), model("baseline_reproduction_history_context", self.history))

    def gate(self, *, documents=False, **kwargs):
        return validation.prepare_baseline_call(*self.inputs(),
            read_document=self.reader if documents else None, **kwargs)

    def output_check(self, seq="s"):
        return validation.make_reproduction_output_check(self.inputs()[1], sequence_ids=[seq],
            reference_criteria_refs=self.fixed["reference_criteria_refs"], history=self.inputs()[3],
            env_build_result=self.inputs()[2])

    def test_initial_context_and_history(self):
        self.gate(documents=True)
        self.output_check()(model("baseline_reproduction_attempt_result", self.attempt()))

    def test_valid_historical_fixed_references_are_checked(self):
        for field in ("context_ref", "env_build_ref"):
            with self.subTest(field=field):
                result = self.attempt()
                result[field] = self.save({"wrong": field})
                self.retain(result)
                with self.assertRaisesRegex(ValueError, "fixed stage binding"):
                    self.gate()

    def test_valid_history_allows_partial_milestone_coverage(self):
        result = self.attempt()
        result["sequences"][0]["selected_execution_ids"] = []
        self.retain(result)
        self.gate()

    def test_valid_history_rejects_unresolved_reference_criteria(self):
        result = self.attempt()
        result["sequences"][0]["reference_criteria_refs"] = ["changed-criterion"]
        self.retain(result)
        with self.assertRaisesRegex(ValueError, "reference_criteria_refs: unknown references"):
            self.gate()

    def test_needs_revision_preserves_identity_and_semantic_errors(self):
        result = self.attempt()
        result.update(input_id="wrong-input", stage_input_id="wrong-stage",
                      context_ref=self.save({"wrong": True}))
        result["sequences"][0]["selected_execution_ids"] = []
        self.retain(result, status="needs_revision")
        before = deepcopy(self.history)
        self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})
        self.assertEqual(self.history, before)
        next_result = self.attempt(index=2)
        self.output_check()(model("baseline_reproduction_attempt_result", next_result))

    def test_needs_revision_keeps_original_result_despite_reworded_inline_summary(self):
        record = self.retain(status="needs_revision")
        saved = self.documents[record["result_ref"]["ref"]]
        self.history["latest_result"]["summary"] = "Shorter inline summary"
        self.gate(documents=True)
        self.assertEqual(self.documents[record["result_ref"]["ref"]], saved)
        self.assertEqual(self.history["latest"]["contract_status"], "needs_revision")
        self.documents[record["result_ref"]["ref"]] = b" "
        with self.assertRaisesRegex(ValueError, "empty"):
            self.gate(documents=True)

    def test_context_description_can_be_reworded_without_changing_saved_plan(self):
        self.context["sequences"][0]["milestones"][0]["operation"] = "Restated operation"
        _, context, _, _ = self.gate(documents=True)
        self.assertEqual(context["sequences"][0]["milestones"][0]["operation"], "Restated operation")
        saved = json.loads(self.documents[self.fixed["context_ref"]["ref"]])
        self.assertEqual(saved["sequences"][0]["milestones"][0]["operation"], "Original operation")

    def test_saved_context_requires_valid_structure_without_byte_equality(self):
        self.documents[self.fixed["context_ref"]["ref"]] += b"\n"
        self.gate(documents=True)
        self.documents[self.fixed["context_ref"]["ref"]] = b"{}"
        with self.assertRaisesRegex(ValueError, "ReproductionContext"):
            self.gate(documents=True)

    def test_old_and_new_round_can_select_different_sequences(self):
        self.retain()
        self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})
        self.output_check("t")(model("baseline_reproduction_attempt_result", self.attempt("t", 2)))

    def test_original_request_binds_attempt_identity_but_not_historical_coverage(self):
        self.retain(self.attempt("t"), request=self.request("s"))
        self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})
        self.retain(self.attempt("t"), request=dict(self.request("s"), input_id="another-input"))
        self.history["latest"]["input_id"] = "input-1"
        self.history["history_index_ref"] = self.save([self.history["latest"]])
        with self.assertRaisesRegex(ValueError, "original request differs"):
            self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})

    def test_noninline_valid_history_is_checked_when_loaded(self):
        result = self.attempt()
        result["env_build_ref"] = self.save({"wrong": True})
        self.retain(result, inline=False)
        with self.assertRaisesRegex(ValueError, "fixed stage binding"):
            self.gate(documents=True)

    def test_complete_index_binds_status_independently_of_summary(self):
        self.retain()
        self.history["latest"]["summary"] = "Different runtime record"
        self.gate(documents=True)
        self.history["history_index_ref"] = self.save([dict(self.history["latest"], execution_status="failed")])
        with self.assertRaisesRegex(ValueError, "complete stored index"):
            self.gate(documents=True)

    def test_artifact_binding_can_cite_another_stored_copy_but_requires_bytes(self):
        result = self.attempt()
        artifact = dict(instance_id="artifact", artifact_id=None, content_kind="file",
            content_ref=self.save(b"original bytes"), captured_state_ref=None, repository_ids=[],
            source_record_ref=None, description="Original artifact")
        result["artifacts"] = [artifact]
        record = self.retain(result)
        binding: dict[str, Any] = dict(binding_id="binding", source_record_ref=dict(
            document_ref=record["result_ref"], pointer="/artifacts/0"), artifact=deepcopy(artifact),
            availability="unverified", repository_ids=[], workspace_paths=[], checked_state_ref=None, evidence=[], usage_note="Inspect")
        self.history["artifact_bindings"] = [binding]
        self.gate(documents=True)
        binding["availability"] = "stored"
        binding["artifact"]["content_ref"] = self.save(b"replacement bytes")
        self.gate(documents=True)
        self.documents[binding["artifact"]["content_ref"]["ref"]] = b""
        with self.assertRaisesRegex(ValueError, "empty"):
            self.gate(documents=True)

    def test_new_attempt_binds_history_identity(self):
        check = self.output_check()
        for changes in (dict(attempt_index=2), dict(context_ref=self.save({})), dict(workspace=None)):
            with self.subTest(changes=changes):
                result = self.attempt()
                result.update(changes)
                with self.assertRaises(ValueError):
                    check(model("baseline_reproduction_attempt_result", result))

    def test_new_attempt_cannot_reuse_retained_identity(self):
        self.retain()
        result = self.attempt(index=2)
        result["attempt_id"] = "attempt-1"
        with self.assertRaisesRegex(ValueError, "retained attempt/input identity"):
            self.output_check()(model("baseline_reproduction_attempt_result", result))

    def test_recorded_restore_may_differ_from_latest_output(self):
        old, restored = self.fixture.state("old"), self.fixture.state("restored")
        previous = self.fixture.attempt(after=old)
        self.retain(previous)
        self.history["resume"] = self.fixture.resume(restored)
        self.history["resume"].update(source_state_refs=[old],
            preparation_log_ref=self.save({"operation": "restore"}), pending_checks=[])
        self.history["resume"]["repository_resumes"][0]["source_state_refs"] = [self.fixture.selector(self.fixture.repos[0], old)]
        current = self.attempt(index=2)
        self.output_check()(model("baseline_reproduction_attempt_result", current))
        current["input_state_ref"] = old
        current["repository_states"][0]["input_state_ref"] = self.fixture.selector(self.fixture.repos[0], old)
        self.output_check()(model("baseline_reproduction_attempt_result", current))

    def test_output_callback_freezes_history(self):
        check = self.output_check()
        self.history["next_attempt_index"] = 99
        check(model("baseline_reproduction_attempt_result", self.attempt()))

    def test_reader_is_required_for_request_pointers(self):
        with self.assertRaisesRegex(ValueError, "require a document reader"):
            self.gate(attempt_request_pointers={})

    def test_workers_forward_reader_and_call_external_check_once(self):
        baseline: dict[str, Any] = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"), self.inputs()))
        calls, callbacks = [], []
        def run(**kwargs):
            calls.append(kwargs)
            kwargs["output_validator"](json.dumps(self.attempt()))
            return self.root / "unused-output.json"
        with patch.object(agent, "run_codex", side_effect=run):
            for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
                result = getattr(agent, action)(**baseline, request=self.request(action=action),
                    runtime_context=self.fixture.runtime(), workspace=self.workspace,
                    run_dir=self.root / (action + "-logs"), timeout_s=1, read_document=self.reader,
                    output_check=callbacks.append)
                self.assertEqual(result.attempt_id, "attempt-1")
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(callbacks), 4)

    def test_reader_rejects_before_worker_runtime(self):
        self.documents[self.fixed["context_ref"]["ref"]] = b" \n"
        baseline: dict[str, Any] = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"), self.inputs()))
        with patch.object(agent, "run_codex") as run:
            with self.assertRaisesRegex(ValueError, "empty"):
                agent.reproduce_sequence(**baseline, request=self.request(),
                    runtime_context=self.fixture.runtime(), workspace=self.workspace,
                    run_dir=self.root / "logs", timeout_s=1, read_document=self.reader)
            run.assert_not_called()

    def test_original_request_lookup_cannot_replace_a_retained_record(self):
        first_result = self.attempt()
        first = self.retain(first_result)
        second = self.retain(self.attempt("t", 2), request=self.request("t", 2))
        self.history.update(next_attempt_index=3, history=[deepcopy(first)],
            history_results={"attempt-1": first_result}, history_index_ref=self.save([first, second]))
        self.history["budget"].update(attempts_started=2, attempts_remaining=2)
        self.history["history"][0]["summary"] = "Changed old record"
        self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})
        self.history["history_index_ref"] = self.save([dict(first, execution_status="failed"), second])
        with self.assertRaisesRegex(ValueError, "retained record differs"):
            self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})

    def test_finalisation_index_is_bound_to_history_and_saved_document(self):
        record = ReproductionAttemptRecord.model_validate(self.retain())
        request = dict(attempt_index_ref=self.history["history_index_ref"], workspace=self.ws,
            input_state_ref=self.fixture.initial, output_state_ref=self.fixture.initial,
            repository_states=self.attempt()["repository_states"], execution_status="blocked",
            stop_reason="fixture", execution_log_ref=None, instructions=["Summarise fixture"])
        validation.prepare_finalisation_call(*self.inputs(), request, [record], {}, read_document=self.reader)
        changed = record.model_copy(update={"summary": "Rewritten runtime history"})
        validation.prepare_finalisation_call(*self.inputs(), request, [changed], {}, read_document=self.reader)
        changed = record.model_copy(update={"execution_status": "failed"})
        with self.assertRaisesRegex(ValueError, "retained history record"):
            validation.prepare_finalisation_call(*self.inputs(), request, [changed], {})
        request["attempt_index_ref"] = self.save([])
        with self.assertRaisesRegex(ValueError, "stored complete index"):
            validation.prepare_finalisation_call(*self.inputs(), request, [record], {}, read_document=self.reader)

    def test_router_checks_saved_history_before_runtime(self):
        history_ref = self.save(self.history)
        self.history["budget"].update(attempt_limit=6, attempts_remaining=6)
        baseline: dict[str, Any] = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"), self.inputs()))
        with patch.object(agent, "run_codex") as run:
            with self.assertRaisesRegex(ValueError, "history_context_ref"):
                agent.route_baseline_reproduction(**baseline, request=dict(request_id="route",
                    history_context_ref=history_ref, allowed_actions=["stop"]),
                    runtime_context=self.fixture.runtime(), workspace=self.workspace,
                    run_dir=self.root / "route-logs", timeout_s=1, read_document=self.reader)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
