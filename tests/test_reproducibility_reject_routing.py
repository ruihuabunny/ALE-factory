"""Offline regressions for rejected-report planning and its remaining boundaries.

Only the Codex runner is replaced; adapters, schemas and call validators are real.
Partial outputs deliberately retain unknown coverage, not execution success.
Run: python -m unittest discover -s tests -p 'test_reproducibility_reject_routing.py' -v
"""

from typing import Any
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.agents import reproducibility_analysis as agents
from src.contracts.models.reproducibility_analysis.agent_context import (
    MilestonePlanningRequest, ReproducibilityMaterials, ReproductionRoutingRequest,
    RoutingHandoff, SequencePlanningRequest,
)
from src.contracts.models.reproducibility_analysis.context import TriageContext
from src.contracts.models.reproducibility_analysis.input import ReproducibilityInput
from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.models.reproducibility_analysis.router import ReproductionRoutingDecision
from src.contracts.validation.reproducibility_analysis.planning import validate_materials
from src.contracts.validation.reproducibility_analysis.router import validate_routing_decision


class RejectedReportPlanningTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / "source"
        source.mkdir()
        self.inp = ReproducibilityInput.model_validate(dict(
            input_id="input-1",
            upstream_triage=dict(ref="triage.json", sha256="a" * 64,
                                 report_id="report-1", decision="reject"),
            source_id="source-1", commit_sha="b" * 40, snapshot_ref=str(source),
            scope=dict(scope_id="scope-1", workflow_id="workflow-1", paper_ids=["paper-1"],
                       dataset_ids=[], description="Synthetic fixed scope"),
            selected_source_sequence_ids=["source-seq"], execution_constraints={},
            budget_profile=dict(ref="budget.json", sha256="c" * 64),
        ))
        self.source_ref = dict(report_id="report-1", sequence_id="source-seq")
        self.step_ref = dict(**self.source_ref, milestone_id="source-step")
        pointer = "/suitability_analysis/task_construction/sequential_milestone_candidates/0"
        self.context = TriageContext.model_validate(dict(
            input_id=self.inp.input_id, upstream_triage=self.inp.upstream_triage,
            papers=[], components=[], checks=[], decision_records=[], deferred_records=[],
            concerns=[], evidence=[],
            sequences=[dict(source=dict(result_pointer=pointer), sequence_id="source-seq",
                objective="Repair the missing acceptance plan", component_refs=[],
                milestones=[dict(source=dict(result_pointer=pointer + "/milestones/0"),
                    milestone_id="source-step", objective="Specify bounded verification",
                    component_refs=[], depends_on=[], inputs=[], expected_outputs=[],
                    editable_targets=[], verification=None, check_refs=[], concern_refs=[])],
                final_outputs=[], completion_criteria=[], variant_probes=[],
                verification_source=None, protected_artifacts=[], randomness_controls=[],
                decision_source=dict(result_pointer="/sequence_decisions/0"),
                upstream_decision="reject", check_refs=[], concern_refs=[])],
            execution=dict(requirements=[], materials=[], resource_estimates=[],
                           check_refs=[], concern_refs=[]),
            planning_requirements=dict(source=dict(result_pointer="/triage_input/policy/suitability"),
                allowed_grading_modes=["hard"], min_milestones=1, allowed_variant_axes=["problem_scale"],
                variants_required=False, min_feasible_variants=1),
            preparation_gaps=[dict(kind="missing_verification",
                source_refs=[dict(result_pointer=pointer)], description="Verification still needs planning")],
        ))
        self.materials = ReproducibilityMaterials(reproducibility_input=self.inp,
            budget_profile={"wall_time_s": 60}, source_dir=source)
        self.instructions = ("Define verification for the selected rejected candidate; retain execution gaps.",)
        self.request = ReproductionRoutingRequest(request_id="route-1",
            allowed_actions=("plan_sequence", "repair_sequence", "repair_milestone", "finalize", "stop"),
            remaining_calls=4, remaining_rounds=3, remaining_seconds=60,
            sequence_bindings={"current-seq": ()})
        self.runtime: dict[str, Any] = dict(workspace=self.root, run_dir=self.root / "logs", timeout_s=1)
        self.coverage: dict[str, Any] = dict(status="unknown", scope="Synthetic planning scope",
            reason="Acceptance evidence is still missing", pending_checks=["Obtain acceptance evidence"])

    def decision(self, action="repair_sequence", **updates):
        values = dict(input_id=self.inp.input_id, request_id=self.request.request_id,
            base_plan_ref=None, action=action, sequence_id=None, source_milestone_refs=[],
            base_milestone_ids=[], source_sequence_refs=[self.source_ref], base_sequence_ids=[],
            writable_objects=[], selected_result_request_ids=[], feedback_ids=[],
            instructions=list(self.instructions), reason="Address the original rejection",
            expected_progress="A bounded acceptance plan for the selected candidate", stop_reason=None)
        if action != "repair_sequence":
            values["source_sequence_refs"] = []
        values.update(updates)
        return ReproductionRoutingDecision.model_validate(values)

    def runner(self, output):
        def run(**kwargs):
            prompt = kwargs["prompt"]
            self.assertNotIn("### TriageContext\n", prompt)
            if isinstance(output, ReproductionRoutingDecision):
                self.assertIn("### RoutingAgentContext\n", prompt)
                self.assertNotIn("### ReproducibilityAgentContext\n", prompt)
            else:
                self.assertIn("### ReproducibilityAgentContext\n", prompt)
                self.assertNotIn("### RoutingAgentContext\n", prompt)
            serialized = output.model_dump_json()
            kwargs["output_validator"](serialized)
            result_path = self.root / "result.json"
            result_path.write_text(serialized, encoding="utf-8")
            return result_path
        return patch.object(agents, "run_codex", side_effect=run)

    def local_result(self, level):
        common = dict(input_id=self.inp.input_id, request_id="worker-1", mode="repair",
            base_plan_ref=None, definitions={key: [] for key in (
                "targets", "protocols", "artifacts", "oracles", "acceptance_criteria", "issue_resolutions")},
            change_proposals=[], followups=[], coverage=self.coverage, summary="Partial repair planning")
        if level == "sequence":
            return SequencePlanningResult.model_validate(dict(**common, source_sequence_refs=[self.source_ref],
                base_sequence_ids=[], sequences=[], retired_base_sequence_ids=[]))
        return MilestonePlanningResult.model_validate(dict(**common, sequence_id="current-seq",
            source_milestone_refs=[self.step_ref], base_milestone_ids=[],
            milestones=[], retired_base_milestone_ids=[]))

    def validate_decision(self, decision, **overrides):
        validate_routing_decision(decision, request=overrides.get("request", self.request),
            context=overrides.get("context", self.context),
            materials=overrides.get("materials", self.materials))

    def test_all_three_decisions_pass_material_preparation(self):
        for decision in ("allow", "review", "reject"):
            with self.subTest(decision=decision):
                ref = self.inp.upstream_triage.model_copy(update={"decision": decision})
                inp = self.inp.model_copy(update={"upstream_triage": ref})
                context = self.context.model_copy(update={"upstream_triage": ref})
                validate_materials(context, replace(self.materials, reproducibility_input=inp))

    def test_custom_planning_prompt_keeps_license_policy_and_other_reject(self):
        prompt_path = self.root / "custom-plan.md"
        prompt_path.write_text("Use the supplied planning request.", encoding="utf-8")
        materials = replace(self.materials, source_materials={
            "license_decision": {"decision": "review", "pending_checks": ["Unverified license scope"]}})
        before = dict(materials.source_materials)
        expected = self.decision()
        with self.runner(expected) as runner:
            agents.route_reproduction_analysis(self.context, materials=materials,
                request=self.request, prompt_path=prompt_path, **self.runtime)
        prompt = runner.call_args.kwargs["prompt"]
        self.assertIn("license-review-pass-v1", prompt)
        self.assertIn('"decision": "review"', prompt)
        self.assertEqual(materials.source_materials, before)
        self.assertEqual(self.context.upstream_triage.decision, "reject")
        self.assertEqual(runner.call_args.kwargs["sandbox"], "read-only")

    def test_rejected_report_routes_to_both_repair_adapters(self):
        from src.contracts.models.reproducibility_analysis.common import SourceSequenceRef
        request = replace(self.request, sequence_bindings={
            "current-seq": (SourceSequenceRef(**self.source_ref),)})
        before = self.context.model_dump_json()
        for level in ("sequence", "milestone"):
            with self.subTest(level=level):
                decision = (self.decision() if level == "sequence" else self.decision(
                    "repair_milestone", sequence_id="current-seq", source_milestone_refs=[self.step_ref]))
                with self.runner(decision):
                    accepted = agents.route_reproduction_analysis(self.context, materials=self.materials,
                        request=request, **self.runtime)
                handoff = RoutingHandoff(decision=accepted, request=request)
                expected = self.local_result(level)
                common: dict[str, Any] = dict(request_id="worker-1", id_namespace="worker-1", instructions=self.instructions)
                with self.runner(expected):
                    if level == "sequence":
                        assert isinstance(expected, SequencePlanningResult)
                        worker = SequencePlanningRequest(**common, source_sequence_refs=tuple(expected.source_sequence_refs))
                        result = agents.repair_sequence_reproduction(None, self.context, self.root,
                            self.context.sequences[0], None, materials=self.materials, request=worker,
                            routing=handoff, run_dir=self.root / "logs", timeout_s=1)
                    else:
                        assert isinstance(expected, MilestonePlanningResult)
                        worker = MilestonePlanningRequest(**common, sequence_id="current-seq",
                            source_milestone_refs=tuple(expected.source_milestone_refs))
                        result = agents.repair_milestone_reproduction(None, self.context, self.root,
                            self.context.sequences[0], self.context.sequences[0].milestones[0], None,
                            materials=self.materials, request=worker, routing=handoff,
                            run_dir=self.root / "logs", timeout_s=1)
                self.assertEqual(result, expected)
        self.assertEqual(self.context.model_dump_json(), before)
        self.assertEqual(self.inp.upstream_triage.decision, "reject")

    def test_rejected_report_can_finalize_partial_repair_results(self):
        local = self.local_result("sequence")
        assert isinstance(local, SequencePlanningResult)
        request = replace(self.request, available_results=(local,))
        decision = self.decision("finalize", selected_result_request_ids=[local.request_id])
        expected = ReproducibilityAnalysis.model_validate(dict(input_id=self.inp.input_id,
            plan=dict(plan_id="plan-1", objective="Partial repair plan"),
            plan_changes=[], coverage=self.coverage, summary="Keep the outstanding evidence gap"))
        with self.runner(expected):
            result = agents.finalize_reproduction_plan(self.context, [local], materials=self.materials,
                plan_id="plan-1", id_namespace="final-1", integration_instructions=self.instructions,
                routing=RoutingHandoff(decision=decision, request=request), **self.runtime)
        self.assertEqual(result.coverage.status, "unknown")
        self.assertEqual(self.inp.upstream_triage.decision, "reject")

    def test_reject_does_not_relax_fixed_input_or_report_bindings(self):
        for field, value in (("report_id", "other"), ("sha256", "d" * 64), ("decision", "allow")):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "binding"):
                context = self.context.model_copy(update={"upstream_triage":
                    self.context.upstream_triage.model_copy(update={field: value})})
                validate_materials(context, self.materials)

    def test_reject_does_not_relax_budget_or_source_selection(self):
        with self.assertRaisesRegex(ValueError, "budget_profile"):
            validate_materials(self.context, replace(self.materials, budget_profile={}))
        inp = self.inp.model_copy(update={"selected_source_sequence_ids": []})
        with self.assertRaisesRegex(ValueError, "explicit source selection"):
            validate_materials(self.context, replace(self.materials, reproducibility_input=inp))
        for request in (replace(self.request, remaining_calls=0),
                        replace(self.request, no_progress_limit_reached=True)):
            with self.subTest(request=request), self.assertRaisesRegex(ValueError, "limits"):
                self.validate_decision(self.decision(), request=request)

    def test_repair_still_requires_existing_targets_and_instructions(self):
        with self.assertRaisesRegex(ValueError, "identifiable existing"):
            self.validate_decision(self.decision(source_sequence_refs=[]))
        with self.assertRaisesRegex(ValueError, "instructions"):
            self.validate_decision(self.decision(instructions=[]))

    def test_rejected_report_without_candidates_can_start_bounded_sequence_planning(self):
        context = self.context.model_copy(update={"sequences": []})
        inp = self.inp.model_copy(update={"selected_source_sequence_ids": []})
        self.validate_decision(self.decision("plan_sequence"), context=context,
            materials=replace(self.materials, reproducibility_input=inp))

    def test_reject_does_not_allow_unverified_completion(self):
        stop = self.decision("stop", instructions=[], expected_progress=None, stop_reason="completed")
        with self.assertRaisesRegex(ValueError, "completed requires"):
            self.validate_decision(stop)
        # Stopping for a real planning blocker remains available for rejected reports.
        self.validate_decision(stop.model_copy(update={"stop_reason": "blocked"}))


if __name__ == "__main__":
    unittest.main()
