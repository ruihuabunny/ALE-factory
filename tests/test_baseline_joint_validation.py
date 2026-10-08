"""Offline regressions for baseline context/history/attempt joint validation."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.agents import env_building_and_baseline_reproduction as agent
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.stages.env_building_and_baseline_reproduction.connect_reproduction_context import (
    project_reproduction_context,
)


def model(name, value):
    return CONTRACT_MODELS[name].model_validate(value)


class BaselineJointValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="baseline-joint-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.snapshot = self.root / "snapshot"
        self.workspace = self.root / "workspace"
        self.snapshot.mkdir()
        self.workspace.mkdir()
        self.documents = {}
        self.ws = dict(workspace_id="workspace", workspace_ref=str(self.workspace),
            source_id="source", source_commit_sha="a" * 40,
            source_snapshot_ref=str(self.snapshot), parent_state_ref=None)
        scope = dict(source_id="source", commit_sha="a" * 40, snapshot_ref=str(self.snapshot),
                     workflow_id="workflow", sequence_ids=["s", "t"], inspection_scope="fixture")
        self.build = dict(schema_version="0.1", input_id="build-input", build_id="build",
            inspection_ref=self.save({}), scope=scope, workspace=self.ws,
            input_state_ref=None, output_state_ref=None, execution_status="blocked",
            execution_log_ref=None, selected_recipe_ids=[], environment=None, checks=[],
            readiness=[dict(sequence_id=seq, status="unknown", check_ids=[], reason="Not run")
                       for seq in ("s", "t")], changes=[], issues=[], summary="Synthetic fixture")
        milestone = dict(milestone_id="m", objective="fixture", kind="reproduce",
            purpose="reference_preparation", target_refs=[], protocol_refs=[], depends_on=[],
            inputs=[], precondition_refs=[], operation="Original operation", expected_output_refs=[],
            acceptance_criteria_refs=[], editable_targets=[], rationale="Fixture method step")
        # Context 0.2 carries explicit source/evidence lineage, and the document
        # gate verifies its projection against real saved Stage 4 report bytes.
        # Derive this fixture from that source instead of a hand-written 0.1
        # body whose report_ref pointed at an unrelated empty JSON object.
        upstream_ref = self.save({"fixture": "upstream source"})
        report = ReproducibilityReport.model_validate(dict(
            report_id="report", created_at="2026-10-08T09:00:00Z",
            input=dict(input_id="planning-input", upstream_triage=dict(
                **upstream_ref, report_id="triage", decision="allow"), source_id="source",
                commit_sha="a" * 40, snapshot_ref=str(self.snapshot),
                scope=dict(scope_id="scope", workflow_id="workflow", paper_ids=["paper"],
                    dataset_ids=[], description="fixture"), selected_source_sequence_ids=[],
                execution_constraints={}, budget_profile=upstream_ref),
            status="completed", stop_reason="fixture",
            analysis=dict(input_id="planning-input", plan=dict(plan_id="plan", objective="fixture",
                sequences=[dict(sequence_id=seq, objective="fixture", rationale="Fixture sequence",
                    milestones=[deepcopy(milestone)]) for seq in ("s", "t")],
                sequence_groups=[dict(group_id="group", target_refs=[], sequence_ids=["s", "t"],
                    completion_mode="all", reason="fixture")]),
                plan_changes=[], coverage=dict(status="unknown", scope="Fixture planning",
                    reason="Not run", pending_checks=["Not run"]), summary="Synthetic fixture"),
            context_ref=upstream_ref, materials_ref=upstream_ref, feedback_ref=upstream_ref,
            pending_result_refs=[], deferred_items=[], open_issue_refs=[], error=None))
        self.context = project_reproduction_context(report,
            report_ref=DocumentRef.model_validate(self.save(report.model_dump(mode="json"))),
            sequence_ids=["s", "t"]).model_dump(mode="json")
        self.fixed = dict(stage_input_id="stage-input", reproduction_id="reproduction",
            context_ref=self.save(self.context), env_build_ref=self.save(self.build),
            sequence_ids=["s", "t"], reference_criteria_refs={"s": [], "t": []})
        self.history = dict(schema_version="0.1", reproduction_id="reproduction",
            stage_input_id="stage-input", stage_input_ref=self.save(self.fixed), next_attempt_index=1,
            context_ref=self.fixed["context_ref"], env_build_ref=self.fixed["env_build_ref"],
            history_index_ref=self.save([]), latest=None, latest_result=None, history=[], history_results={},
            resume=dict(workspace=self.ws, state_ref=None, environment=None, source_state_refs=[],
                preparation_log_ref=None, effective_spec_sources=[], pending_checks=["State not captured"]),
            artifact_bindings=[], repair_targets=[], budget=dict(constraints_ref=self.save({}),
                ledger_ref=self.save({}), snapshot_at="2026-10-08T09:00:00Z", attempt_limit=4,
                attempts_started=0, attempts_remaining=4, resources=[], dispatch_status="available",
                reason="fixture"), loop=dict(consecutive_no_progress=0, no_progress_limit=3,
                consecutive_repeated_attempts=0, repeated_attempt_limit=3, decision="continue",
                reason="fixture", decision_ref=self.save({})), summary="Synthetic fixture")

    def save(self, value):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode()
        reference = dict(ref="fixture://document-" + str(len(self.documents)), sha256=sha256(raw).hexdigest())
        self.documents[reference["ref"]] = raw
        return reference

    def reader(self, reference):
        return self.documents[reference.ref]

    def request(self, seq="s", index=1, action="reproduce_sequence"):
        return dict(input_id=f"input-{index}", attempt_id=f"attempt-{index}", attempt_index=index,
            action=action, sequence_ids=[seq], milestone_refs=(
                [dict(sequence_id=seq, milestone_id="m")] if action.endswith("milestone") else []),
            work_ids=[], instructions=["Synthetic fixture"], id_namespace=f"round-{index}")

    def attempt(self, seq="s", index=1):
        assessment = dict(status="unknown", scope="fixture", reason="Not run", evidence=[], pending_checks=["Not run"])
        execution = dict(execution_id="execution", milestone_ref=dict(sequence_id=seq, milestone_id="m"),
            attempt_index=None, execution_status="not_run", input_state_ref=None, output_state_ref=None,
            input_artifact_instance_ids=[], output_artifact_instance_ids=[], evaluation_ids=[],
            execution_log_ref=None, reused_from=[], summary="Not run")
        return dict(schema_version="0.1", stage_input_id="stage-input", reproduction_id="reproduction",
            input_id=f"input-{index}", attempt_id=f"attempt-{index}", attempt_index=index,
            context_ref=self.fixed["context_ref"], env_build_ref=self.fixed["env_build_ref"],
            workspace=deepcopy(self.ws), input_state_ref=None, output_state_ref=None, environment=None,
            execution_status="blocked", stop_reason="Not run", execution_log_ref=None, artifacts=[],
            milestone_executions=[execution], criterion_evaluations=[], sequences=[dict(sequence_id=seq,
                selected_execution_ids=["execution"], reference_artifact_instance_ids=[],
                reference_criteria_refs=[], evaluation_ids=[], reproduction=deepcopy(assessment),
                completion=deepcopy(assessment))], checkers=[], changes=[], issues=[], plan_progress=None,
            summary="Synthetic fixture")

    def retain(self, result=None, *, status="valid", request=None, inline=True):
        result = deepcopy(self.attempt() if result is None else result)
        request = self.request() if request is None else request
        record = dict(attempt_index=request["attempt_index"], reproduction_id="reproduction",
            stage_input_id="stage-input", attempt_id=request["attempt_id"], input_id=request["input_id"],
            input_ref=self.save({"worker_request": request}), result_ref=self.save(result), raw_output_ref=None,
            validation_ref=self.save({"status": status}), contract_status=status, diagnostics=[],
            execution_status="blocked", input_state_ref=None, output_state_ref=result["output_state_ref"],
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
                model("env_build_result", self.build), model("baseline_reproduction_history_context", self.history))

    def gate(self, *, documents=False, **kwargs):
        return validation.prepare_baseline_call(*self.inputs(),
            read_document=self.reader if documents else None, **kwargs)

    def output_check(self, seq="s"):
        return validation.make_reproduction_output_check(self.inputs()[1], sequence_ids=[seq],
            reference_criteria_refs=self.fixed["reference_criteria_refs"], history=self.inputs()[3])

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

    def test_valid_history_reuses_attempt_semantic_validation(self):
        result = self.attempt()
        result["sequences"][0]["selected_execution_ids"] = []
        self.retain(result)
        with self.assertRaisesRegex(ValueError, "every original milestone"):
            self.gate()

    def test_valid_history_keeps_fixed_reference_criteria(self):
        result = self.attempt()
        result["sequences"][0]["reference_criteria_refs"] = ["changed-criterion"]
        self.retain(result)
        with self.assertRaisesRegex(ValueError, "frozen reference scope"):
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

    def test_needs_revision_still_requires_unchanged_stored_body(self):
        self.retain(status="needs_revision")
        self.history["latest_result"]["summary"] = "Silently rewritten"
        with self.assertRaisesRegex(ValueError, "stored candidate"):
            self.gate(documents=True)

    def test_context_body_must_match_fixed_document(self):
        self.context["sequences"][0]["milestones"][0]["operation"] = "Changed operation"
        with self.assertRaisesRegex(ValueError, "inline body differs"):
            self.gate(documents=True)

    def test_hash_tampering_is_rejected(self):
        self.documents[self.fixed["context_ref"]["ref"]] = b"{}"
        with self.assertRaisesRegex(ValueError, "document.hash"):
            self.gate(documents=True)

    def test_old_and_new_round_can_select_different_sequences(self):
        self.retain()
        self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})
        self.output_check("t")(model("baseline_reproduction_attempt_result", self.attempt("t", 2)))

    def test_original_request_selection_is_used_when_available(self):
        self.retain(self.attempt("t"), request=self.request("s"))
        self.gate()  # Internal closure alone cannot recover the old request scope.
        with self.assertRaisesRegex(ValueError, "fixed call selection"):
            self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})

    def test_noninline_valid_history_is_checked_when_loaded(self):
        result = self.attempt()
        result["env_build_ref"] = self.save({"wrong": True})
        self.retain(result, inline=False)
        with self.assertRaisesRegex(ValueError, "fixed stage binding"):
            self.gate(documents=True)

    def test_complete_index_cannot_be_replaced_by_retained_summary(self):
        self.retain()
        self.history["latest"]["summary"] = "Different runtime record"
        with self.assertRaisesRegex(ValueError, "complete stored index"):
            self.gate(documents=True)

    def test_artifact_binding_must_equal_source_record(self):
        result = self.attempt()
        artifact = dict(instance_id="artifact", artifact_id=None, content_kind="file",
            content_ref=self.save(b"original bytes"), captured_state_ref=None,
            source_record_ref=None, description="Original artifact")
        result["artifacts"] = [artifact]
        record = self.retain(result)
        self.history["artifact_bindings"] = [dict(binding_id="binding", source_record_ref=dict(
            document_ref=record["result_ref"], pointer="/artifacts/0"), artifact=deepcopy(artifact),
            availability="unverified", workspace_paths=[], checked_state_ref=None, evidence=[], usage_note="Inspect")]
        self.gate(documents=True)
        self.history["artifact_bindings"][0]["artifact"]["content_ref"] = self.save(b"replacement bytes")
        with self.assertRaisesRegex(ValueError, "artifact copy differs"):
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
        def state(identifier):
            reference = self.save({"state": identifier})
            return dict(workspace_id="workspace", state_id=identifier,
                        manifest_ref=reference["ref"], manifest_sha256=reference["sha256"])
        old, restored = state("old"), state("restored")
        previous = self.attempt()
        previous["output_state_ref"] = old
        self.retain(previous)
        self.history["resume"].update(state_ref=restored, source_state_refs=[old],
            preparation_log_ref=self.save({"operation": "restore"}), pending_checks=[])
        current = self.attempt(index=2)
        current["input_state_ref"] = restored
        self.output_check()(model("baseline_reproduction_attempt_result", current))
        current["input_state_ref"] = old
        with self.assertRaisesRegex(ValueError, "actual resume"):
            self.output_check()(model("baseline_reproduction_attempt_result", current))

    def test_output_callback_freezes_history(self):
        check = self.output_check()
        self.history["next_attempt_index"] = 99
        check(model("baseline_reproduction_attempt_result", self.attempt()))

    def test_reader_is_required_for_request_pointers(self):
        with self.assertRaisesRegex(ValueError, "require a document reader"):
            self.gate(attempt_request_pointers={})

    def test_workers_forward_reader_and_call_external_check_once(self):
        baseline = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"), self.inputs()))
        calls, callbacks = [], []
        def run(**kwargs):
            calls.append(kwargs)
            kwargs["output_validator"](json.dumps(self.attempt()))
            return self.root / "unused-output.json"
        with patch.object(agent, "run_codex", side_effect=run):
            for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
                result = getattr(agent, action)(**baseline, request=self.request(action=action),
                    runtime_context={"snapshot_root": str(self.snapshot)}, workspace=self.workspace,
                    run_dir=self.root / (action + "-logs"), timeout_s=1, read_document=self.reader,
                    output_check=callbacks.append)
                self.assertEqual(result.attempt_id, "attempt-1")
        self.assertEqual(len(calls), 4)
        self.assertEqual(len(callbacks), 4)

    def test_reader_rejects_before_worker_runtime(self):
        self.context["objective"] = "Changed fixed context"
        baseline = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"), self.inputs()))
        with patch.object(agent, "run_codex") as run:
            with self.assertRaisesRegex(ValueError, "inline body differs"):
                agent.reproduce_sequence(**baseline, request=self.request(),
                    runtime_context={"snapshot_root": str(self.snapshot)}, workspace=self.workspace,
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
        with self.assertRaisesRegex(ValueError, "retained record differs"):
            self.gate(documents=True, attempt_request_pointers={"attempt-1": "/worker_request"})

    def test_finalisation_index_is_bound_to_history_and_saved_document(self):
        record = self.retain()
        request = dict(attempt_index_ref=self.history["history_index_ref"], workspace=self.ws,
            input_state_ref=None, output_state_ref=None, environment=None, execution_status="blocked",
            stop_reason="fixture", execution_log_ref=None, instructions=["Summarise fixture"])
        validation.prepare_finalisation_call(*self.inputs(), request, [record], {}, read_document=self.reader)
        changed = deepcopy(record)
        changed["summary"] = "Rewritten runtime history"
        with self.assertRaisesRegex(ValueError, "retained history record"):
            validation.prepare_finalisation_call(*self.inputs(), request, [changed], {})
        request["attempt_index_ref"] = self.save([])
        with self.assertRaisesRegex(ValueError, "stored complete index"):
            validation.prepare_finalisation_call(*self.inputs(), request, [record], {}, read_document=self.reader)

    def test_router_checks_saved_history_before_runtime(self):
        history_ref = self.save(self.history)
        self.history["summary"] = "Changed inline history"
        baseline = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"), self.inputs()))
        with patch.object(agent, "run_codex") as run:
            with self.assertRaisesRegex(ValueError, "history_context_ref"):
                agent.route_baseline_reproduction(**baseline, request=dict(request_id="route",
                    history_context_ref=history_ref, allowed_actions=["stop"]),
                    runtime_context={"snapshot_root": str(self.snapshot)}, workspace=self.workspace,
                    run_dir=self.root / "route-logs", timeout_s=1, read_document=self.reader)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
