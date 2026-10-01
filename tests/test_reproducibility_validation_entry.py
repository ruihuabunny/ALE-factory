"""Offline regression checks for the stage validation boundary.

Rule callbacks are spies in dispatch tests. The upstream report is a metadata
stub: these tests exercise ownership/isolation, not upstream scientific claims.
"""
from contextlib import redirect_stdout
from copy import deepcopy
from dataclasses import replace
import io
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from pydantic import ValidationError

from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.reproducibility_analysis.agent_context import (
    MilestonePlanningRequest, ReproducibilityMaterials, ReproductionRoutingRequest,
    RoutingFeedback, RoutingHandoff, SequencePlanningRequest,
)
from src.contracts.models.reproducibility_analysis.context import TriageContext
from src.contracts.models.reproducibility_analysis.input import ReproducibilityInput
from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.models.reproducibility_analysis.router import ReproductionRoutingDecision
from src.contracts.validation.reproducibility_analysis import run, semantics, types
from src.stages.reproducibility_analysis import batch


class ValidationEntryTests(unittest.TestCase):
    def setUp(self):
        fixed = ReproducibilityInput.model_validate(dict(
            input_id="input-1",
            upstream_triage=dict(ref="triage.json", sha256="a" * 64,
                                 report_id="report-1", decision="reject"),
            source_id="source-1", commit_sha="b" * 40, snapshot_ref="/unused/source",
            scope=dict(scope_id="scope-1", workflow_id="workflow-1", paper_ids=["paper-1"],
                       dataset_ids=[], description="Offline boundary fixture"),
            selected_source_sequence_ids=[], execution_constraints={},
            budget_profile=dict(ref="budget.yaml", sha256="c" * 64),
        ))
        triage = TriageContext.model_validate(dict(
            input_id=fixed.input_id, upstream_triage=fixed.upstream_triage,
            papers=[], components=[], checks=[], decision_records=[], deferred_records=[],
            concerns=[], evidence=[], sequences=[],
            execution=dict(requirements=[], materials=[], resource_estimates=[],
                           check_refs=[], concern_refs=[]),
            planning_requirements=dict(source=dict(result_pointer="/policy"),
                allowed_grading_modes=["hard"], min_milestones=1, allowed_variant_axes=["problem_scale"],
                variants_required=False, min_feasible_variants=1),
            preparation_gaps=[],
        ))
        # No upstream pointers are inspected by these boundary fixtures.
        report = TriageReport.model_construct(report_id=fixed.upstream_triage.report_id)
        self.materials = ReproducibilityMaterials(
            reproducibility_input=fixed, source_dir="/unused/source",
            budget_profile={"limits": [{"phase": "experiment", "resource": "wall_time",
                                       "unit": "seconds", "maximum": 60}]},
        )
        self.context = run.ValidationContext(
            triage_report=report, triage_context=triage, materials=self.materials,
            routing=None, worker_request=None, plan_id="plan-1", id_namespace="worker:new",
        )
        self.coverage = dict(status="unknown", scope="Fixture", reason="Draft incomplete",
                             pending_checks=["Specify the plan"])
        self.accepted = run.ValidationOutcome(accepted=True, semantic_key="fixture")

    def candidate(self, action="finalize"):
        local = None
        if action == "finalize":
            output = ReproducibilityAnalysis(
                input_id="input-1", plan=dict(plan_id="plan-1", objective="Incomplete"),
                plan_changes=[], coverage=self.coverage, summary="Offline draft",
            )
        else:
            mode, level = action.split("_")
            values = dict(
                input_id="input-1", request_id="worker", mode=mode, base_plan_ref=None,
                definitions={k: [] for k in ("targets", "protocols", "artifacts", "oracles",
                                              "acceptance_criteria", "issue_resolutions")},
                change_proposals=[], followups=[], coverage=self.coverage, summary="Offline draft",
            )
            request = dict(request_id="worker", id_namespace="worker:new",
                           instructions=("Bounded repair",) if mode == "repair" else ())
            if level == "sequence":
                local = SequencePlanningRequest(**request)
                output = SequencePlanningResult(**values, source_sequence_refs=[],
                    base_sequence_ids=[], sequences=[], retired_base_sequence_ids=[])
            else:
                local = MilestonePlanningRequest(**request, sequence_id="current-seq")
                output = MilestonePlanningResult(**values, sequence_id="current-seq",
                    source_milestone_refs=[], base_milestone_ids=[], milestones=[],
                    retired_base_milestone_ids=[])
        request = ReproductionRoutingRequest(request_id="route", allowed_actions=(action,),
            remaining_calls=2, remaining_rounds=1, remaining_seconds=60)
        decision = ReproductionRoutingDecision(
            input_id="input-1", request_id="route", base_plan_ref=None, action=action,
            sequence_id=getattr(local, "sequence_id", None), source_milestone_refs=[],
            base_milestone_ids=[], source_sequence_refs=[], base_sequence_ids=[],
            writable_objects=[], selected_result_request_ids=[], feedback_ids=[],
            instructions=["Offline fixture"], reason="Fixture",
            expected_progress="Validate draft", stop_reason=None,
        )
        return output, replace(self.context, worker_request=local,
            routing=RoutingHandoff(request=request, decision=decision))

    def test_default_dispatch_uses_rules_for_all_five_actions(self):
        for action in ("finalize", "plan_sequence", "repair_sequence", "plan_milestone", "repair_milestone"):
            with self.subTest(action=action):
                output, context = self.candidate(action)
                with patch.object(semantics, "validate_local_result_semantics", return_value=self.accepted) as local, \
                     patch.object(semantics, "validate_analysis_semantics", return_value=self.accepted) as analysis:
                    self.assertEqual(run.validate_run_output(output, context), self.accepted)
                used, unused = (analysis, local) if action == "finalize" else (local, analysis)
                used.assert_called_once()
                unused.assert_not_called()
                self.assertEqual(used.call_args.args[0], output)
                self.assertIsNot(used.call_args.args[0], output)
                self.assertIsNot(used.call_args.args[1], context)

    def test_binding_failure_cannot_be_bypassed_by_injected_rules(self):
        for action, field, value in (
            ("finalize", "input_id", "other"), ("finalize", "plan_id", "other"),
            ("plan_sequence", "request_id", "other"), ("plan_sequence", "mode", "repair"),
            ("plan_milestone", "sequence_id", "other"),
        ):
            with self.subTest(action=action, field=field):
                output, context = self.candidate(action)
                setattr(output.plan if field == "plan_id" else output, field, value)
                rule = Mock(return_value=self.accepted)
                outcome = run.validate_run_output(output, context, run.StageValidators(local=rule, analysis=rule))
                self.assertFalse(outcome.accepted)
                self.assertTrue(all(i.details["code"] == "output_binding" for i in outcome.issues))
                rule.assert_not_called()

    def test_schema_reparse_catches_model_copy_before_dispatch(self):
        output, context = self.candidate()
        output = output.model_copy(update={"input_id": ""})
        rule = Mock(return_value=self.accepted)
        with self.assertRaises(ValidationError):
            run.validate_run_output(output, context, run.StageValidators(local=rule, analysis=rule))
        rule.assert_not_called()

    def test_callback_cannot_change_caller_objects_or_authorize_unknown_feedback(self):
        output, context = self.candidate()
        before = deepcopy(output)
        def mutate(candidate, snapshot):
            candidate.summary = "Changed"
            snapshot.materials.reproducibility_input.input_id = "changed"
            return self.accepted
        validators = run.StageValidators(local=mutate, analysis=mutate)
        run.validate_run_output(output, context, validators)
        self.assertEqual(output, before)
        self.assertEqual(context.materials.reproducibility_input.input_id, "input-1")

        def invent_feedback(candidate, snapshot):
            object.__setattr__(snapshot.routing, "request", replace(snapshot.routing.request,
                feedback=(RoutingFeedback(feedback_id="invented", source="validation",
                    message="Injected", blocks_planning=True),)))
            return replace(self.accepted, resolved_feedback={"invented": "Invented resolution"})
        with self.assertRaisesRegex(ValueError, "unknown feedback"):
            run.validate_run_output(output, context,
                run.StageValidators(local=invent_feedback, analysis=invent_feedback))

    def test_adapter_return_contract_is_checked_after_dispatch(self):
        output, context = self.candidate("plan_sequence")
        for outcome, error in ((None, TypeError), (replace(self.accepted, complete=True), ValueError)):
            with self.subTest(outcome=outcome):
                callback = Mock(return_value=outcome)
                with self.assertRaises(error):
                    run.validate_run_output(output, context,
                        run.StageValidators(local=callback, analysis=callback))

    def test_real_default_rules_keep_empty_analysis_incomplete(self):
        output, context = self.candidate()
        result = run.validate_run_output(output, context)
        self.assertTrue(result.accepted)
        self.assertFalse(result.complete)
        self.assertIn("plan_incomplete", {i.details["code"] for i in result.issues})

    def test_shared_types_and_cold_import_direction(self):
        for name in ("ValidationContext", "ValidationIssue", "ValidationOutcome", "StageValidators"):
            self.assertIs(getattr(run, name), getattr(types, name))
        code = """
import sys
from src.contracts.validation.reproducibility_analysis import semantics
assert "src.contracts.validation.reproducibility_analysis.run" not in sys.modules
assert not hasattr(semantics, "build_stage_validators")
from src.contracts.validation.reproducibility_analysis import run
assert run.build_stage_validators().analysis is semantics.validate_analysis_semantics
assert not any(name.startswith(("src.stages.", "src.agents.", "src.runtime.")) for name in sys.modules)
"""
        subprocess.run([sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parents[1], check=True, capture_output=True, text=True)

    def test_batch_cli_loads_default_or_configured_run_factory(self):
        spec = "src.contracts.validation.reproducibility_analysis.run:build_stage_validators"
        with TemporaryDirectory() as directory:
            config = Path(directory) / "config.json"
            result = batch.ReproducibilityBatchResult("completed", Path(directory), (), 0.0)
            for factory in ("omitted", None, spec):
                with self.subTest(factory=factory):
                    values = {"inputs": [], "runtime": {}}
                    if factory != "omitted":
                        values["validators_factory"] = factory
                    config.write_text(json.dumps(values), encoding="utf-8")
                    with patch.object(batch, "_prepare_config_inputs", return_value=[]), \
                         patch.object(batch, "run_reproducibility_batch", return_value=result) as launch, \
                         redirect_stdout(io.StringIO()):
                        self.assertEqual(batch.main(["--config", str(config)]), 0)
                    self.assertIs(launch.call_args.kwargs["validators"].analysis,
                                  semantics.validate_analysis_semantics)


if __name__ == "__main__":
    unittest.main()
