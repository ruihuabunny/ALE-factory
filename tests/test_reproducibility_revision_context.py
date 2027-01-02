"""Offline revision-input and full-output validation regressions.

Use real collection, router and semantic validators. Historical outcomes are
produced by those validators, then saved with the same envelope as stage files.
"""
from typing import Any
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import unittest

import test_triage_concurrency as fixtures

from src.contracts.models.quality_suitability_triage.agent_context import TriageAgentContext
from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.reproducibility_analysis.agent_context import (
    MilestonePlanningRequest, ReproductionRoutingRequest, RoutingHandoff, SequencePlanningRequest,
)
from src.contracts.models.reproducibility_analysis.artifact import ArtifactSpec
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.milestone import MilestonePlan
from src.contracts.models.reproducibility_analysis.plan import ReproductionPlan
from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, PlanningObjectRef, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.models.reproducibility_analysis.revision_context import (
    PlanningRevisionContext, PlanningRevisionRecord, PlanningRevisionScope,
)
from src.contracts.models.reproducibility_analysis.router import ReproductionRoutingDecision, RoutingAction
from src.contracts.models.reproducibility_analysis.sequence import MilestoneSequence
from src.contracts.validation.reproducibility_analysis import run as validation
from src.contracts.validation.reproducibility_analysis.common import json_value
from src.stages.reproducibility_analysis.collection import collect_reproducibility_input


class RevisionContextTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.TriageConcurrencyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        upstream = TriageReport(
            report_id="triage-revision-test", created_at=datetime.now(timezone.utc),
            triage_input=fixture.prepared.triage_input, quality_analyses=[],
            suitability_analysis=fixture.suitability(
                context=TriageAgentContext.from_inputs(fixture.prepared.triage_input, fixture.manifest),
                quality_analyses=None),
            sequence_decisions=[], viable_sequence_ids=[], decision="reject",
            reason_summary="Synthetic incomplete planning", decision_reasons=[], deferred_checks=[],
        )
        path = fixture.root / "triage.json"
        path.write_text(upstream.model_dump_json(), encoding="utf-8")
        self.prepared = collect_reproducibility_input(path, input_id="revision-test",
            selected_source_sequence_ids=[], budget_path=fixture.root / "budget.json")
        self.documents = {}

    def context(self, worker_id, action: RoutingAction="plan_sequence", *, materials=None, writable=()):
        materials = materials or self.prepared.materials
        request = ReproductionRoutingRequest(request_id="route-" + worker_id,
            allowed_actions=(action, "stop"), remaining_calls=10, remaining_rounds=10,
            remaining_seconds=100, sequence_bindings={"new-parent": ()}, writable_objects=writable)
        decision = ReproductionRoutingDecision.model_validate(dict(input_id=self.prepared.triage_context.input_id,
            request_id=request.request_id, base_plan_ref=materials.base_plan_ref, action=action,
            sequence_id="new-parent" if action.endswith("_milestone") else None,
            source_milestone_refs=[], base_milestone_ids=[], source_sequence_refs=[], base_sequence_ids=[],
            writable_objects=list(writable), selected_result_request_ids=[], feedback_ids=[],
            instructions=["Retain the fixed scope; correct the remaining defects."],
            reason="Offline revision", expected_progress="A corrected candidate", stop_reason=None))
        common: dict[str, Any] = dict(request_id=worker_id, id_namespace=worker_id + ":new",
            instructions=tuple(decision.instructions), writable_objects=writable)
        local = (None if action == "finalize" else
                 MilestonePlanningRequest(**common, sequence_id="new-parent") if action.endswith("_milestone")
                 else SequencePlanningRequest(**common))
        return validation.ValidationContext(triage_report=self.prepared.triage.triage_report,
            triage_context=self.prepared.triage_context, materials=materials,
            routing=RoutingHandoff(request=request, decision=decision), worker_request=local,
            worker_request_id=worker_id, plan_id="revision-plan", id_namespace=common["id_namespace"])

    def arguments(self, context) -> dict[str, Any]:
        args = dict(triage_context=context.triage_context, materials=context.materials, routing=context.routing)
        if context.revision_context is not None:
            args["revision_context"] = context.revision_context
        if context.worker_request is None:
            args.update(plan_id=context.plan_id, id_namespace=context.id_namespace,
                integration_instructions=tuple(context.routing.decision.instructions),
                sequence_results=(), milestone_results=())
        else:
            args.update(request=context.worker_request, sequence=None, current_milestone=(), milestone_results=())
        return args

    def candidate(self, context, *, cycle=False):
        ns = context.id_namespace
        milestones = [MilestonePlan(milestone_id=ns + ":a", objective="Prepare source",
            kind="prepare", purpose="reference_preparation", rationale="Preserve source context",
            operation="Prepare the supplied source", depends_on=[ns + ":b"] if cycle else []),
            MilestonePlan(milestone_id=ns + ":b", objective="Inspect source", kind="clarify",
                purpose="reference_preparation", rationale="Identify remaining gaps",
                operation="Inspect the prepared source", depends_on=[ns + ":a"])]
        sequence = MilestoneSequence(sequence_id=ns + ":sequence", objective="Bounded source preparation",
            rationale="Retain explicit dependencies", milestones=milestones)
        common: dict[str, Any] = dict(input_id=context.triage_context.input_id, coverage=fixtures.unknown(),
            summary="Unexecuted candidate with declared gaps")
        if context.worker_request is None:
            return ReproducibilityAnalysis.model_validate(dict(**common,
                plan=ReproductionPlan(plan_id=context.plan_id, objective="Bounded plan", sequences=[sequence]),
                plan_changes=[]))
        common.update(request_id=context.worker_request.request_id,
            mode=context.routing.decision.action.split("_", 1)[0], base_plan_ref=context.materials.base_plan_ref,
            definitions={name: [] for name in ("targets", "protocols", "artifacts", "oracles",
                "acceptance_criteria", "issue_resolutions")}, change_proposals=[], followups=[])
        if isinstance(context.worker_request, MilestonePlanningRequest):
            return MilestonePlanningResult.model_validate(dict(**common, sequence_id=context.worker_request.sequence_id,
                source_milestone_refs=[], base_milestone_ids=[], milestones=milestones, retired_base_milestone_ids=[]))
        return SequencePlanningResult.model_validate(dict(**common, source_sequence_refs=[], base_sequence_ids=[],
            sequences=[sequence], retired_base_sequence_ids=[]))

    def document(self, path, value):
        raw = json.dumps(json_value(value), ensure_ascii=False, allow_nan=False, default=str).encode()
        self.documents[path] = raw
        return DocumentRef(ref=path, sha256=sha256(raw).hexdigest())

    def archive(self, context, candidate):
        validation.validate_worker_call(context, self.arguments(context))
        outcome = validation.validate_run_output(candidate, context)
        level = "analysis" if context.worker_request is None else context.routing.decision.action.split("_", 1)[1]
        scope = PlanningRevisionScope(input_id=context.triage_context.input_id, plan_id=context.plan_id,
            result_type=level, base_plan_ref=context.materials.base_plan_ref,
            sequence_id=getattr(context.worker_request, "sequence_id", None),
            writable_objects=list(context.routing.decision.writable_objects))
        worker_id = context.worker_request_id
        record = PlanningRevisionRecord(worker_request_id=worker_id, scope=scope, id_namespace=context.id_namespace,
            request_ref=self.document(worker_id + "/request.json", dict(worker_request_id=worker_id,
                id_namespace=context.id_namespace, arguments=self.arguments(context))),
            result_ref=self.document(worker_id + "/output.json", candidate),
            validation_ref=self.document(worker_id + "/validation.json", outcome),
            validation_status="accepted" if outcome.accepted else "rejected",
            validation_issues=json_value(outcome.issues), summary=candidate.summary,
            revision_of_request_id=(context.revision_context.latest.worker_request_id
                if context.revision_context else None))
        return PlanningRevisionContext(latest=record, latest_result=candidate)

    def attach(self, context, revision):
        return replace(context, revision_context=revision, revision_documents=dict(self.documents))

    def reject_revision(self, context, message):
        with self.assertRaisesRegex((ValueError, TypeError), message):
            validation.validate_revision_context(context)

    @staticmethod
    def codes(outcome):
        return {issue.details.get("code") for issue in outcome.issues}

    def test_targeted_revision_preserves_ids_and_original_rejection_at_all_levels(self):
        for action in ("plan_milestone", "plan_sequence", "finalize"):
            with self.subTest(action=action):
                old = self.context("old-" + action, action)
                revision = self.archive(old, self.candidate(old, cycle=True))
                self.assertEqual(revision.latest.validation_status, "rejected")
                original = revision.model_dump_json()
                current = self.attach(self.context("new-" + action, action), revision)
                args = self.arguments(current)
                output_check = validation.validate_worker_call(current, args)
                corrected = self.candidate(old)
                if current.worker_request is not None:
                    corrected = corrected.model_copy(update={"request_id": current.worker_request.request_id})
                output_check(corrected.model_dump_json())
                outcome = validation.validate_run_output(corrected, current)
                self.assertTrue(outcome.accepted, outcome.issues)
                self.assertFalse(outcome.complete)
                self.assertEqual(revision.model_dump_json(), original)
                self.assertEqual(current.routing.request.available_results, ())
                self.assertIsNone(current.materials.base_plan)

    def test_unchanged_rejected_graph_still_fails_full_validation(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old, cycle=True))
        current = self.attach(self.context("new"), revision)
        candidate = revision.latest_result.model_copy(update={"request_id": "new"})
        outcome = validation.validate_run_output(candidate, current)
        self.assertFalse(outcome.accepted)
        self.assertIn("dependency_cycle", self.codes(outcome))
        self.assertNotIn("new_id_namespace", self.codes(outcome))
        self.assertEqual(outcome.resolved_feedback, {})
        self.assertEqual(outcome.superseded_results, {})

    def test_no_context_keeps_namespace_and_legacy_call_rules(self):
        old, current = self.context("old"), self.context("new")
        validation.validate_worker_call(current, self.arguments(current))
        candidate = self.candidate(old).model_copy(update={"request_id": "new"})
        self.assertIn("new_id_namespace", self.codes(validation.validate_run_output(candidate, current)))
        self.assertEqual(validation.validate_revision_context(current), frozenset())

    def test_history_can_restore_selected_older_content_without_inlining_every_body(self):
        first = self.context("first")
        older = self.archive(first, self.candidate(first, cycle=True))
        second = self.attach(self.context("second"), older)
        latest = self.archive(second, self.candidate(second))
        revision = latest.model_copy(update={"history": [older.latest]})
        current = self.attach(self.context("third"), revision)
        self.assertEqual(revision.history_results, {})
        merged = latest.latest_result.model_copy(deep=True, update={"request_id": "third"})
        earlier = self.candidate(first)
        assert isinstance(merged, SequencePlanningResult)
        assert isinstance(earlier, SequencePlanningResult)
        merged.sequences.append(earlier.sequences[0])
        self.assertTrue(validation.validate_run_output(merged, current).accepted)
        # Removing the older record removes its ID inheritance, even if files remain.
        only_latest = self.attach(self.context("third"), latest)
        self.assertIn("new_id_namespace", self.codes(validation.validate_run_output(merged, only_latest)))

    def test_latest_only_context_preserves_ids_across_multiple_revisions(self):
        old = self.context("first")
        revision = self.archive(old, self.candidate(old, cycle=True))
        for worker_id, cycle in (("second", True), ("third", False), ("fourth", False)):
            with self.subTest(worker_id=worker_id):
                current = self.attach(self.context(worker_id), revision)
                self.assertEqual(revision.history, [])
                candidate = self.candidate(old, cycle=cycle).model_copy(update={"request_id": worker_id})
                outcome = validation.validate_run_output(candidate, current)
                self.assertEqual(outcome.accepted, not cycle)
                self.assertNotIn("new_id_namespace", self.codes(outcome))
                revision = self.archive(current, candidate)

    def test_original_revision_chain_is_checked_even_when_omitted_from_prompt_history(self):
        first = self.context("first")
        older = self.archive(first, self.candidate(first, cycle=True))
        second = self.attach(self.context("second"), older)
        latest = self.archive(second, self.candidate(first).model_copy(update={"request_id": "second"}))
        raw = json.loads(self.documents[latest.latest.request_ref.ref])
        raw["arguments"]["revision_context"]["latest"]["validation_status"] = "accepted"
        edited_ref = self.document("edited-request.json", raw)
        revision = latest.model_copy(update={"latest": latest.latest.model_copy(update={"request_ref": edited_ref})})
        self.assertEqual(revision.history, [])
        self.reject_revision(self.attach(self.context("third"), revision), "original validator acceptance")

    def test_historical_prefix_does_not_authorize_unseen_or_originally_invalid_ids(self):
        for invalid_original in (False, True):
            with self.subTest(invalid_original=invalid_original):
                old = self.context("old")
                candidate = self.candidate(old)
                assert isinstance(candidate, SequencePlanningResult)
                candidate.sequences[0].sequence_id = "foreign:sequence" if invalid_original else "old:new:sequence"
                revision = self.archive(old, candidate)
                current = self.attach(self.context("new"), revision)
                candidate = candidate.model_copy(deep=True, update={"request_id": "new"})
                if not invalid_original:
                    candidate.sequences[0].milestones.append(candidate.sequences[0].milestones[0].model_copy(
                        update={"milestone_id": "old:new:invented"}))
                outcome = validation.validate_run_output(candidate, current)
                self.assertFalse(outcome.accepted)
                self.assertIn("new_id_namespace", self.codes(outcome))

    def test_inherited_milestone_id_is_bound_to_its_original_parent(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old))
        current = self.attach(self.context("new"), revision)
        moved = revision.latest_result.model_copy(deep=True, update={"request_id": "new"})
        assert isinstance(moved, SequencePlanningResult)
        moved.sequences[0].sequence_id = "new:new:moved"
        self.assertIn("new_id_namespace", self.codes(validation.validate_run_output(moved, current)))

    def test_history_does_not_grant_write_permission_to_fixed_base_objects(self):
        artifact = ArtifactSpec(artifact_id="base-artifact", kind="code", origin="provided",
            description="Read-only source", content_spec="Supplied source tree")
        base = ReproductionPlan(plan_id="revision-plan", objective="Fixed base", artifacts=[artifact])
        materials = replace(self.prepared.materials, base_plan=base,
            base_plan_ref=self.document("base.json", base))
        old = self.context("old", materials=materials)
        candidate = self.candidate(old)
        assert isinstance(candidate, SequencePlanningResult)
        candidate.definitions.artifacts = [artifact.model_copy(update={"content_spec": "Unauthorized changes"})]
        revision = self.archive(old, candidate)
        current = self.attach(self.context("new", materials=materials), revision)
        outcome = validation.validate_run_output(candidate.model_copy(update={"request_id": "new"}), current)
        self.assertFalse(outcome.accepted)
        self.assertIn("write_authorization", self.codes(outcome))

    def test_body_documents_and_diagnostics_must_match_their_exact_version(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old, cycle=True))
        current = self.attach(self.context("new"), revision)
        missing = dict(current.revision_documents)
        missing.pop(revision.latest.result_ref.ref)
        self.reject_revision(replace(current, revision_documents=missing), "Missing original document")
        corrupt = dict(current.revision_documents)
        corrupt[revision.latest.result_ref.ref] += b" "
        self.reject_revision(replace(current, revision_documents=corrupt), "sha256 mismatch")
        for field, value, error in (
            ("validation_status", "accepted", "original validator acceptance"),
            ("validation_issues", [], "validation issues"),
        ):
            with self.subTest(field=field):
                edited = revision.model_copy(update={"latest": revision.latest.model_copy(update={field: value})})
                self.reject_revision(self.attach(self.context("new"), edited), error)
        edited = revision.model_copy(update={"latest_result": self.candidate(old)})
        self.reject_revision(self.attach(self.context("new"), edited), "Inline revision body")

    def test_rejected_verdict_cannot_claim_completion_or_dispositions(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old, cycle=True))
        original = json.loads(self.documents[revision.latest.validation_ref.ref])
        for field, value in (("complete", True), ("resolved_feedback", {"f": "fixed"}),
                             ("superseded_results", {"r": "replaced"})):
            with self.subTest(field=field):
                ref = self.document("edited-validation.json", {**original, field: value})
                edited = revision.model_copy(update={"latest": revision.latest.model_copy(update={"validation_ref": ref})})
                self.reject_revision(self.attach(self.context("new"), edited), "Rejected revision|Only accepted global")

    def test_stale_foreign_scope_and_reused_worker_identity_are_rejected(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old))
        for field, value in (("input_id", "foreign"), ("plan_id", "foreign"),
                             ("result_type", "analysis"), ("base_sequence_ids", ["foreign"]),
                             ("base_plan_ref", DocumentRef(ref="other", sha256="a" * 64))):
            with self.subTest(field=field):
                scope = revision.latest.scope.model_copy(update={field: value})
                edited = revision.model_copy(update={"latest": revision.latest.model_copy(update={"scope": scope})})
                self.reject_revision(self.attach(self.context("new"), edited), "Revision scope changed")
        self.reject_revision(self.attach(old, revision), "fresh worker request_id")
        current = self.context("new")
        assert current.worker_request is not None
        current = replace(current, id_namespace=old.id_namespace,
            worker_request=replace(current.worker_request, id_namespace=old.id_namespace))
        self.reject_revision(self.attach(current, revision), "fresh namespace")

    def test_history_order_keys_and_original_parent_are_checked(self):
        first = self.context("first")
        older = self.archive(first, self.candidate(first))
        second = self.attach(self.context("second"), older)
        latest = self.archive(second, self.candidate(second))
        for revision, error in (
            (latest.model_copy(update={"history": [latest.latest]}), "duplicate selections"),
            (latest.model_copy(update={"history_results": {"unknown": older.latest_result}}), "Inline history keys"),
            (latest.model_copy(update={"latest": latest.latest.model_copy(update={"revision_of_request_id": None})}), "Revision parent"),
            (older.model_copy(update={"history": [latest.latest]}), "self/forward parent"),
        ):
            with self.subTest(error=error):
                self.reject_revision(self.attach(self.context("third"), revision), error)

    def test_original_request_cannot_be_relabelled_with_a_different_namespace(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old))
        edited = revision.model_copy(update={"latest": revision.latest.model_copy(update={"id_namespace": "other"})})
        self.reject_revision(self.attach(self.context("new"), edited), "original worker request/namespace")

    def test_older_write_authority_cannot_exceed_current_authority(self):
        artifact = ArtifactSpec(artifact_id="base-artifact", kind="code", origin="provided",
            description="Source", content_spec="Source tree")
        base = ReproductionPlan(plan_id="revision-plan", objective="Base", artifacts=[artifact])
        materials = replace(self.prepared.materials, base_plan=base, base_plan_ref=self.document("base.json", base))
        old = self.context("old", materials=materials,
            writable=(PlanningObjectRef(object_kind="artifact", object_id=artifact.artifact_id),))
        revision = self.archive(old, self.candidate(old))
        self.reject_revision(self.attach(self.context("new", materials=materials), revision), "authorization")

    def test_dispatch_and_custom_validators_cannot_bypass_revision_checks(self):
        old = self.context("old")
        revision = self.archive(old, self.candidate(old, cycle=True))
        current = self.attach(self.context("new"), revision)
        args = self.arguments(current)
        args.pop("revision_context")
        with self.assertRaisesRegex(ValueError, "Worker revision_context"):
            validation.validate_worker_call(current, args)
        bad = replace(current, revision_documents={})
        validators = validation.StageValidators(
            local=lambda *_: self.fail("Invalid revision reached the custom semantic validator"),
            analysis=lambda *_: self.fail("Invalid revision reached the custom semantic validator"))
        with self.assertRaisesRegex(ValueError, "Missing original document"):
            validation.validate_run_output(self.candidate(current), bad, validators)

    def test_finalizer_requires_fresh_stage_worker_identity(self):
        old = self.context("old", "finalize")
        revision = self.archive(old, self.candidate(old, cycle=True))
        current = self.attach(self.context("new", "finalize"), revision)
        self.reject_revision(replace(current, worker_request_id=None), "worker_request_id")


if __name__ == "__main__":
    unittest.main()