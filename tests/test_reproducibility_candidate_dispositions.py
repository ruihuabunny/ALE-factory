"""Candidate correction regressions through real validation and stage persistence."""
from dataclasses import replace
import json
from pathlib import Path
import unittest

from pydantic import ValidationError

import test_reproducibility_revision_context as revision_fixtures
import test_reproducibility_terminal_reports as terminal_fixtures
from src.contracts.models.reproducibility_analysis.agent_context import RoutingFeedback
from src.contracts.models.reproducibility_analysis.candidate_disposition import CandidateDisposition
from src.contracts.models.reproducibility_analysis.common import CheckResult, EvidenceRef
from src.contracts.models.reproducibility_analysis.plan import ReproductionPlan
from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, PlanningFollowup, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.models.reproducibility_analysis.sequence import MilestoneSequence
from src.contracts.validation.reproducibility_analysis import run as validation


def evidence(**updates):
    return EvidenceRef.model_validate({**dict(evidence_id="e1", location="solver.py:20",
        summary="The source declares the old bound", basis="declared", source_version="v1"), **updates})


def unknown():
    return CheckResult(status="unknown", scope="Bounded static planning", reason="Execution remains pending",
                       pending_checks=["Validate runtime feasibility"])


def disposition(old, refs=(), *, action="revise", **updates):
    payload = dict(request_id=old.request_id, action=action, replacement_refs=list(refs),
        reason="Rechecked the fixed source; replace the unsupported earlier claim",
        evidence=[dict(evidence_id="correction", location="solver.py:40",
                       summary="This is the actual source of the bound", basis="observed")])
    return CandidateDisposition.model_validate({**payload, **updates})


def sequence_ref(sequence):
    return dict(object_kind="sequence", object_id=sequence.sequence_id)


class CandidateDispositionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = revision_fixtures.RevisionContextTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.old_context = self.fixture.context("old")
        old = self.fixture.candidate(self.old_context)
        assert isinstance(old, SequencePlanningResult)
        self.old = old
        self.old.sequences[0].evidence = [evidence()]
        self.assertTrue(validation.validate_run_output(self.old, self.old_context).accepted)

    def context(self, candidates=None, *, selected=True):
        candidates = (self.old,) if candidates is None else tuple(candidates)
        context = self.fixture.context("final", "finalize")
        request = replace(context.routing.request, available_results=candidates)
        decision = context.routing.decision.model_copy(update={
            "selected_result_request_ids": [c.request_id for c in candidates] if selected else []})
        return replace(context, routing=replace(context.routing, request=request, decision=decision))

    def analysis(self, context, candidates=None):
        candidates = [self.old] if candidates is None else candidates
        return ReproducibilityAnalysis(input_id=context.triage_context.input_id,
            plan=ReproductionPlan(plan_id=context.plan_id, objective="Bounded corrected plan",
                sequences=[s.model_copy(deep=True) for c in candidates for s in c.sequences]),
            plan_changes=[], coverage=unknown(), summary="Preserve scope and correct unsupported evidence")

    def check(self, result, context):
        return validation.validate_run_output(result, context)

    def codes(self, outcome):
        return {i.details.get("code") for i in outcome.issues}

    def test_evidence_renumbering_is_still_plain_absorption(self):
        context = self.context()
        result = self.analysis(context)
        result.plan.sequences[0].evidence[0].evidence_id = "final:e8"
        outcome = self.check(result, context)
        self.assertTrue(outcome.accepted, outcome.issues)
        self.assertEqual(outcome.superseded_results, {})

    def test_corrected_evidence_is_allowed_with_explicit_disposition(self):
        for name, value in (("location", "solver.py:40"), ("basis", "observed"),
                            ("summary", "The source contradicts the old bound"), ("source_version", "v2")):
            with self.subTest(field=name):
                before = self.old.model_dump_json()
                context = self.context()
                unchanged = self.check(self.analysis(context), context)
                result = self.analysis(context)
                setattr(result.plan.sequences[0].evidence[0], name, value)
                missing = self.check(result, context)
                self.assertFalse(missing.accepted)
                self.assertIn("candidate_absorption", self.codes(missing))
                result.candidate_dispositions = [disposition(self.old, [sequence_ref(result.plan.sequences[0])])]
                outcome = self.check(result, context)
                self.assertTrue(outcome.accepted, outcome.issues)
                self.assertIn(self.old.request_id, outcome.superseded_results)
                self.assertNotEqual(outcome.semantic_key, unchanged.semantic_key)
                self.assertEqual(self.old.model_dump_json(), before)

    def test_independent_candidates_can_reuse_local_evidence_ids(self):
        other = self.fixture.candidate(self.fixture.context("other"))
        assert isinstance(other, SequencePlanningResult)
        other.sequences[0].evidence = [evidence().model_copy(update={"location": "another.py:10"})]
        context = self.context([self.old, other])
        result = self.analysis(context, [self.old, other])
        self.assertIn("check_evidence", self.codes(self.check(result, context)))
        for index, sequence in enumerate(result.plan.sequences):
            sequence.evidence[0].evidence_id = f"final:{index}"
        self.assertTrue(self.check(result, context).accepted)

    def test_replacement_does_not_bypass_graph_validation_or_retire_on_failure(self):
        context = self.context()
        result = self.analysis(context)
        sequence = result.plan.sequences[0]
        sequence.milestones[0].depends_on = [sequence.milestones[1].milestone_id]
        result.candidate_dispositions = [disposition(self.old, [sequence_ref(sequence)])]
        outcome = self.check(result, context)
        self.assertFalse(outcome.accepted)
        self.assertIn("dependency_cycle", self.codes(outcome))
        self.assertEqual(outcome.superseded_results, {})
        self.assertEqual(outcome.resolved_feedback, {})

    def test_new_ids_can_replace_or_merge_selected_candidate_objects(self):
        other = self.fixture.candidate(self.fixture.context("other"))
        assert isinstance(other, SequencePlanningResult)
        context = self.context([self.old, other])
        result = self.fixture.candidate(context)
        assert isinstance(result, ReproducibilityAnalysis)
        replacement = sequence_ref(result.plan.sequences[0])
        result.candidate_dispositions = [disposition(c, [replacement]) for c in (self.old, other)]
        outcome = self.check(result, context)
        self.assertTrue(outcome.accepted, outcome.issues)
        self.assertEqual(set(outcome.superseded_results), {self.old.request_id, other.request_id})

    def test_unknown_unselected_and_duplicate_dispositions_are_rejected(self):
        for selected, request_id, duplicate in ((False, "old", False), (True, "foreign", False), (True, "old", True)):
            with self.subTest(selected=selected, request_id=request_id, duplicate=duplicate):
                context = self.context(selected=selected)
                result = self.analysis(context)
                d = disposition(self.old, [sequence_ref(result.plan.sequences[0])], request_id=request_id)
                result.candidate_dispositions = [d, d] if duplicate else [d]
                outcome = self.check(result, context)
                self.assertFalse(outcome.accepted)
                self.assertEqual(outcome.superseded_results, {})

    def test_replacement_must_exist_and_have_correct_kind_and_parent(self):
        for refs in ([], [dict(object_kind="sequence", object_id="missing")],
                     [dict(object_kind="sequence", object_id=self.old.sequences[0].sequence_id, sequence_id="bad-parent")],
                     [dict(object_kind="milestone", object_id=self.old.sequences[0].milestones[0].milestone_id,
                           sequence_id=self.old.sequences[0].sequence_id)]):
            with self.subTest(refs=refs):
                context = self.context()
                result = self.analysis(context)
                result.candidate_dispositions = [disposition(self.old, refs)]
                self.assertFalse(self.check(result, context).accepted)

    def test_withdrawal_requires_evidence_and_preserves_followup_obligations(self):
        with self.assertRaises(ValidationError):
            disposition(self.old, action="discard", evidence=[])
        context = self.context()
        result = self.analysis(context, [])
        result.candidate_dispositions = [disposition(self.old, action="discard")]
        self.assertTrue(self.check(result, context).accepted)
        self.old.followups = [PlanningFollowup(target_scope="workflow", reason="Needs source verification",
            required_action="Verify the unresolved source claim", related_issue_refs=[],
            affected_object_refs=[], source_object_refs=[], blocks_integration=True)]
        context = self.context()
        outcome = self.check(result, context)
        self.assertFalse(outcome.accepted)
        self.assertIn("followup_disposition", self.codes(outcome))
        self.assertEqual(outcome.superseded_results, {})

    def test_local_revision_retires_only_an_eligible_bound_previous_version(self):
        revision = self.fixture.archive(self.old_context, self.old)
        current = self.fixture.attach(self.fixture.context("new"), revision)
        current = replace(current, routing=replace(current.routing,
            request=replace(current.routing.request, available_results=(self.old,))))
        result = self.old.model_copy(deep=True, update={"request_id": "new"})
        result.sequences[0].evidence[0].summary = "The corrected claim uses the actual bound"
        result.candidate_dispositions = [disposition(self.old, [sequence_ref(result.sequences[0])])]
        outcome = self.check(result, current)
        self.assertTrue(outcome.accepted, outcome.issues)
        self.assertIn(self.old.request_id, outcome.superseded_results)
        unavailable = replace(current, routing=replace(current.routing,
            request=replace(current.routing.request, available_results=())))
        self.assertIn("candidate_disposition_source", self.codes(self.check(result, unavailable)))

    def test_milestone_to_sequence_integration_can_correct_selected_steps(self):
        old_context = self.fixture.context("old-step", "plan_milestone")
        old = self.fixture.candidate(old_context)
        assert isinstance(old, MilestonePlanningResult)
        current = self.fixture.context("new-sequence")
        request = replace(current.routing.request, available_results=(old,))
        decision = current.routing.decision.model_copy(update={"selected_result_request_ids": [old.request_id]})
        current = replace(current, routing=replace(current.routing, request=request, decision=decision))
        result = self.fixture.candidate(current)
        assert isinstance(result, SequencePlanningResult)
        sequence = result.sequences[0]
        result.candidate_dispositions = [disposition(old, [dict(object_kind="milestone",
            object_id=sequence.milestones[0].milestone_id, sequence_id=sequence.sequence_id)])]
        outcome = self.check(result, current)
        self.assertTrue(outcome.accepted, outcome.issues)
        self.assertIn(old.request_id, outcome.superseded_results)

    def test_stale_candidate_requires_explicitly_supplied_feedback(self):
        context = self.context([])
        feedback = RoutingFeedback(feedback_id="stale-1", source="stale_result", message="Replan stale result",
            blocks_planning=True, details={"request_id": self.old.request_id, "result": self.old.model_dump(mode="json")})
        request = replace(context.routing.request, feedback=(feedback,))
        decision = context.routing.decision.model_copy(update={"feedback_ids": [feedback.feedback_id]})
        context = replace(context, routing=replace(context.routing, request=request, decision=decision))
        result = self.fixture.candidate(context)
        assert isinstance(result, ReproducibilityAnalysis)
        result.candidate_dispositions = [disposition(self.old, [sequence_ref(result.plan.sequences[0])])]
        outcome = self.check(result, context)
        self.assertTrue(outcome.accepted, outcome.issues)
        self.assertIn(feedback.feedback_id, outcome.resolved_feedback)
        self.assertEqual(outcome.superseded_results, {})
        missing = replace(context, routing=replace(context.routing,
            decision=decision.model_copy(update={"feedback_ids": []})))
        self.assertFalse(self.check(result, missing).accepted)


class CandidateDispositionStageTests(unittest.TestCase):
    def setUp(self):
        self.fixture = terminal_fixtures.TerminalReportTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.locals = []
        self.routes = []

    def local(self, **kwargs):
        output = self.fixture.local(**kwargs)
        revision = kwargs.get("revision_context")
        if revision is None:
            output.sequences = [MilestoneSequence(sequence_id=kwargs["request"].id_namespace + ":s",
                objective="Inspect the fixed source", rationale="Bounded static preparation", evidence=[evidence()])]
        else:
            old = revision.latest_result
            output.sequences = [s.model_copy(deep=True) for s in old.sequences]
            output.sequences[0].evidence[0].summary = "The corrected source claim"
            output.candidate_dispositions = [disposition(old, [sequence_ref(output.sequences[0])])]
        self.locals.append(output.model_copy(deep=True))
        return output

    def route(self, **kwargs):
        decision = self.fixture.route(**kwargs)
        self.routes.append(kwargs["request"])
        if decision.action == "finalize":
            decision.selected_result_request_ids = [r.request_id for r in kwargs["request"].available_results]
        return decision

    def finalize(self, **kwargs):
        selected = kwargs["sequence_results"]
        sequence = selected[0].sequences[0].model_copy(deep=True)
        sequence.evidence[0].location = "solver.py:40"
        return ReproducibilityAnalysis(input_id=kwargs["triage_context"].input_id,
            plan=ReproductionPlan(plan_id=kwargs["plan_id"], objective="Corrected plan", sequences=[sequence]),
            plan_changes=[], coverage=unknown(), summary="Correct the source location",
            candidate_dispositions=[disposition(selected[0], [sequence_ref(sequence)])])

    def test_revised_candidate_leaves_pending_and_keeps_original_output(self):
        result = self.fixture.run_stage(["plan_sequence", "finalize", "stop"],
            agents={"route": self.route, "plan_sequence": self.local, "finalize": self.finalize})
        report = self.fixture.saved(result)
        self.assertIsNotNone(report.analysis)
        assert report.analysis is not None
        self.assertEqual(report.pending_result_refs, [])
        catalog = json.loads((result.run_dir / "result_catalog.json").read_bytes())
        old = self.locals[0]
        entry = catalog[old.request_id]
        self.assertEqual(entry["status"], "superseded")
        self.assertIn("resolved_by", entry)
        self.assertEqual(json.loads(Path(entry["result_ref"]["ref"]).read_bytes()), old.model_dump(mode="json"))
        self.assertEqual(report.analysis.plan.sequences[0].evidence[0].location, "solver.py:40")

    def test_accepted_local_revision_replaces_old_available_version(self):
        result = self.fixture.run_stage(["plan_sequence", "plan_sequence", "finalize", "stop"],
            agents={"route": self.route, "plan_sequence": self.local, "finalize": self.finalize})
        self.assertEqual([c.request_id for c in self.routes[2].available_results], [self.locals[1].request_id])
        catalog = json.loads((result.run_dir / "result_catalog.json").read_bytes())
        self.assertEqual(catalog[self.locals[0].request_id]["status"], "superseded")
        self.assertEqual(catalog[self.locals[0].request_id]["resolved_by"], self.locals[1].request_id)
        self.assertEqual(result.report.pending_result_refs, [])

    def test_rejected_finalization_cannot_consume_the_candidate(self):
        def broken(**kwargs):
            output = self.finalize(**kwargs)
            output.candidate_dispositions[0].replacement_refs[0].object_id = "missing"
            return output
        result = self.fixture.run_stage(["plan_sequence", "finalize", "stop"],
            agents={"route": self.route, "plan_sequence": self.local, "finalize": broken})
        self.assertIsNone(result.report.analysis)
        self.assertEqual([p.request_id for p in result.report.pending_result_refs], [self.locals[0].request_id])
        catalog = json.loads((result.run_dir / "result_catalog.json").read_bytes())
        self.assertEqual(catalog[self.locals[0].request_id]["status"], "available")
        self.assertNotIn("resolved_by", catalog[self.locals[0].request_id])

    def test_explicit_stale_disposition_updates_feedback_catalog_and_report(self):
        def route(**kwargs):
            decision = self.fixture.route(**kwargs)
            decision.feedback_ids = [f.feedback_id for f in kwargs["request"].feedback
                                     if f.source == "stale_result" and not f.resolved]
            return decision
        def finalize(**kwargs):
            output = ReproducibilityAnalysis(input_id=kwargs["triage_context"].input_id,
                plan=ReproductionPlan(plan_id=kwargs["plan_id"], objective="Preserve fixed scope"),
                plan_changes=[], coverage=unknown(), summary="Record the obsolete proposal's disposition")
            if kwargs["materials"].base_plan is not None:
                output.candidate_dispositions = [disposition(self.locals[0], action="discard")]
            return output
        result = self.fixture.run_stage(["plan_sequence", "finalize", "finalize", "stop"],
            agents={"route": route, "plan_sequence": self.local, "finalize": finalize})
        report = self.fixture.saved(result)
        catalog = json.loads((result.run_dir / "result_catalog.json").read_bytes())
        self.assertEqual(catalog[self.locals[0].request_id]["status"], "superseded")
        feedback = json.loads(Path(report.feedback_ref.ref).read_bytes())
        stale = [f for f in feedback if f["source"] == "stale_result"]
        self.assertEqual(len(stale), 1)
        self.assertTrue(stale[0]["resolved"])
        self.assertEqual(report.pending_result_refs, [])


if __name__ == "__main__":
    unittest.main()
