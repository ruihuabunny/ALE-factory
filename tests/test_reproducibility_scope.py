"""Baseline planning need not instantiate later candidate packaging obligations."""
from dataclasses import replace
from pathlib import Path
import unittest

import test_reproducibility_revision_context as revision
import test_triage_concurrency as fixtures

from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.validation.reproducibility_analysis import run as validation
from src.stages.reproducibility_analysis.collection import collect_reproducibility_input


class ReproductionScopeTests(unittest.TestCase):
    def setUp(self):
        helper = revision.RevisionContextTests()
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        upstream = helper.prepared.triage.triage_report.model_dump(mode="json")
        upstream["suitability_analysis"]["task_construction"]["sequential_milestone_candidates"] = [dict(
            sequence_id="upstream-sequence", objective="Reproduce the solver, then package a candidate",
            milestones=[dict(milestone_id=identity, objective=objective, task_boundary_clarity=fixtures.unknown())
                        for identity, objective in (("solve", "Reproduce the solver"),
                                                    ("isolate", "Isolate candidate answers"))],
            **{name: fixtures.unknown() for name in ("scope_alignment", "sequence_boundary_clarity",
                "sequential_dependency_clarity", "substantive_work_potential", "variant_potential")})]
        report = TriageReport.model_validate(upstream)
        path = Path(helper.prepared.reproducibility_input.upstream_triage.ref)
        path.write_text(report.model_dump_json(), encoding="utf-8")
        helper.prepared = collect_reproducibility_input(path, input_id="scope-test",
            selected_source_sequence_ids=["upstream-sequence"], budget_path=path.parent / "budget.json")
        self.context = helper.context("scope", "finalize")
        self.report_id = report.report_id
        self.pointer = "/suitability_analysis/task_construction/sequential_milestone_candidates/0"
        self.evidence = dict(evidence_id="scope-basis", location="task-scope",
            summary="Baseline reproduction precedes candidate task packaging", basis="declared")
        ns = self.context.id_namespace
        self.ids = {key: ns + ":" + key for key in ("target", "protocol", "sequence", "group",
            "solve", "verify", "input", "result", "report", "correct", "verified", "remove")}

    def candidate(self):
        ids = self.ids
        criteria = [dict(criterion_id=ids[identity], role="artifact_correctness",
            target_artifact_refs=[ids[artifact]], observable="Solver result and residual",
            expected=dict(description="Result meets the fixed mathematical relation", determination="specified"),
            comparison=dict(kind="property", rule="Check the mathematical relation"),
            verification_method="Read the result and verify the relation", grading_mode="hard",
            required_evidence=["Result and residual log"]) for identity, artifact in
            (("correct", "result"), ("verified", "report"))]
        milestones = [dict(milestone_id=ids["solve"], objective="Reproduce the solver", kind="reproduce",
            purpose="reference_preparation", rationale="Produce a baseline result", operation="Run the solver",
            source_milestone_refs=[dict(report_id=self.report_id, sequence_id="upstream-sequence", milestone_id="solve")],
            target_refs=[ids["target"]], inputs=[dict(artifact_ref=ids["input"], description="Read the reference input")],
            expected_output_refs=[ids["result"]], acceptance_criteria_refs=[ids["correct"]]),
            dict(milestone_id=ids["verify"], objective="Verify the result", kind="verify",
                purpose="reference_preparation", rationale="Check baseline correctness", operation="Check residuals",
                target_refs=[ids["target"]], depends_on=[ids["solve"]],
                inputs=[dict(artifact_ref=ids["result"], producer_milestone_id=ids["solve"],
                    description="Use the solver result", required_criteria_refs=[ids["correct"]])],
                expected_output_refs=[ids["report"]], acceptance_criteria_refs=[ids["verified"]])]
        return ReproducibilityAnalysis.model_validate(dict(input_id=self.context.triage_context.input_id,
            coverage=dict(status="pass", scope="Baseline reproduction planning", reason="Scientific plan defined",
                evidence=[self.evidence], pending_checks=[]), summary="Baseline plan without candidate isolation",
            plan=dict(plan_id=self.context.plan_id, objective="Reproduce and verify the solver",
                targets=[dict(target_id=ids["target"], objective="Check the solver", target_kind="method_property",
                    scope="Fixed solver input", protocol_refs=[ids["protocol"]], acceptance_criteria_refs=[ids["verified"]])],
                protocols=[dict(protocol_id=ids["protocol"], description="Fixed solver protocol",
                    input_artifact_refs=[ids["input"]], procedure=["Run the solver", "Check residuals"],
                    evaluation_method="Verify the mathematical relation")],
                artifacts=[dict(artifact_id=ids["input"], kind="dataset", origin="provided",
                    description="Baseline reference input", content_spec="Fixed numerical input",
                    source=dict(location="reference/input.json"), intended_exposure="protected"),
                    *[dict(artifact_id=ids[name], kind="numerical_result", origin="milestone_output",
                        description=name, content_spec="Result and residual") for name in ("result", "report")]],
                acceptance_criteria=criteria,
                sequences=[dict(sequence_id=ids["sequence"], objective="Reproduce and verify", rationale="Scientific dependency",
                    source_sequence_refs=[dict(report_id=self.report_id, sequence_id="upstream-sequence")],
                    target_refs=[ids["target"]], protocol_refs=[ids["protocol"]], initial_input_refs=[ids["input"]],
                    milestones=milestones, final_output_refs=[ids["report"]], completion_criteria_refs=[ids["verified"]])],
                sequence_groups=[dict(group_id=ids["group"], sequence_ids=[ids["sequence"]],
                    target_refs=[ids["target"]], completion_mode="all", reason="One scientific workflow")],
                completion_criteria_refs=[ids["verified"]]),
            plan_changes=[dict(change_id=ids["remove"], operation="remove",
                before_refs=[dict(report_id=self.report_id, result_pointer=self.pointer + "/milestones/1",
                    object_kind="milestone", object_id="isolate")], after_refs=[], issue_refs=[],
                reason="Candidate isolation belongs to later task design", evidence=[self.evidence])]))

    def check(self, candidate, context=None):
        return validation.validate_run_output(candidate, context or self.context)

    @staticmethod
    def codes(outcome):
        return {issue.details.get("code") for issue in outcome.issues}

    def test_baseline_completes_without_packaging_issue_or_handoff(self):
        candidate = self.candidate()
        self.assertEqual(candidate.plan.issue_resolutions, [])
        outcome = self.check(candidate)
        self.assertTrue(outcome.accepted, outcome.issues)
        self.assertTrue(outcome.complete, outcome.issues)

    def test_variant_requirement_does_not_create_a_baseline_gap(self):
        for required in (False, True):
            with self.subTest(variants_required=required):
                requirements = self.context.triage_context.planning_requirements.model_copy(update={
                    "variants_required": required, "min_feasible_variants": 3})
                context = replace(self.context, triage_context=self.context.triage_context.model_copy(update={
                    "planning_requirements": requirements}))
                outcome = self.check(self.candidate(), context)
                self.assertTrue(outcome.complete, outcome.issues)

    def test_upstream_milestone_cannot_silently_disappear(self):
        candidate = self.candidate()
        candidate.plan_changes = []
        outcome = self.check(candidate)
        self.assertFalse(outcome.complete)
        self.assertIn("source_milestone_coverage", self.codes(outcome))

    def test_removal_still_requires_evidence_and_valid_source(self):
        for mutation, code in (("evidence", "removal_basis"), ("source", "source_binding"),
                               ("pointer", "source_pointer"), ("kind", "source_milestone_coverage")):
            with self.subTest(mutation=mutation):
                candidate = self.candidate()
                change = candidate.plan_changes[0]
                if mutation == "evidence":
                    change.evidence = []
                elif mutation == "source":
                    change.before_refs[0].report_id = "another-report"
                elif mutation == "pointer":
                    change.before_refs[0].result_pointer = self.pointer + "/milestones/99"
                else:
                    change.before_refs[0].object_kind = "criterion"
                    change.before_refs[0].object_id = None
                outcome = self.check(candidate)
                self.assertFalse(outcome.complete)
                self.assertIn(code, self.codes(outcome))

    def test_scientific_lineage_and_target_coverage_remain_required(self):
        for mutation, code in (("lineage", "source_milestone_coverage"), ("target", "milestone_target_coverage")):
            with self.subTest(mutation=mutation):
                candidate = self.candidate()
                milestones = candidate.plan.sequences[0].milestones
                if mutation == "lineage":
                    milestones[0].source_milestone_refs = []
                else:
                    for milestone in milestones:
                        milestone.target_refs = []
                outcome = self.check(candidate)
                self.assertFalse(outcome.complete)
                self.assertIn(code, self.codes(outcome))

    def test_cleanup_cannot_leave_dangling_or_cyclic_dependencies(self):
        for mutation, code in (("dependency", "dependency_reference"), ("precondition", "dangling_ref"),
                               ("cycle", "dependency_cycle")):
            with self.subTest(mutation=mutation):
                candidate = self.candidate()
                milestones = candidate.plan.sequences[0].milestones
                if mutation == "dependency":
                    milestones[0].depends_on = ["removed-isolation-step"]
                elif mutation == "precondition":
                    milestones[0].precondition_refs = ["removed-isolation-criterion"]
                else:
                    milestones[0].depends_on = [self.ids["verify"]]
                outcome = self.check(candidate)
                self.assertFalse(outcome.accepted)
                self.assertIn(code, self.codes(outcome))


if __name__ == "__main__":
    unittest.main()
