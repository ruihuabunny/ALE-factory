"""Offline lifecycle regressions: real collection, routing, validation and disk IO.

Only agent adapters are replaced. The completed-path test injects an explicit
validation outcome to isolate orchestration from scientific-plan validation.
"""

from typing import Any
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_triage_concurrency as fixtures

from src.contracts.models.quality_suitability_triage.agent_context import TriageAgentContext
from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.reproducibility_analysis.agent_context import RoutingFeedback
from src.contracts.models.reproducibility_analysis.planning_result import SequencePlanningResult
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis, ReproducibilityReport
from src.contracts.models.reproducibility_analysis.router import ReproductionRoutingDecision
from src.contracts.validation.reproducibility_analysis import run as validation
from src.runtime.codex_runner import CodexRunCancelled, CodexRunError
from src.stages.reproducibility_analysis import batch
from src.stages.reproducibility_analysis import reproducibility_analysis as stage
from src.stages.reproducibility_analysis.collection import collect_reproducibility_input


class TerminalReportTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.TriageConcurrencyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root = fixture.root
        upstream = TriageReport(
            report_id="triage-terminal-test", created_at=datetime.now(timezone.utc),
            triage_input=fixture.prepared.triage_input, quality_analyses=[],
            suitability_analysis=fixture.suitability(
                context=TriageAgentContext.from_inputs(fixture.prepared.triage_input, fixture.manifest),
                quality_analyses=None),
            sequence_decisions=[], viable_sequence_ids=[], decision="reject",
            reason_summary="Synthetic incomplete planning", decision_reasons=[], deferred_checks=[],
        )
        path = self.root / "triage.json"
        path.write_text(upstream.model_dump_json(), encoding="utf-8")
        self.prepared = collect_reproducibility_input(path, input_id="terminal-test",
            selected_source_sequence_ids=[], budget_path=self.root / "budget.json")
        self.runtime = dict(output_root=self.root / "reports", workspace=self.root,
            max_calls=20, max_rounds=8, max_attempts=1, max_no_progress=3, max_repeated_task=2)
        self.validators = validation.build_stage_validators()
        self.actions = []
        self.routes = 0
        self.worker_calls = 0
        self.finalizer_calls = 0

    def route(self, **kwargs):
        request, materials = kwargs["request"], kwargs["materials"]
        action = self.actions[min(self.routes, len(self.actions) - 1)]
        self.routes += 1
        return ReproductionRoutingDecision.model_validate(dict(
            input_id=materials.reproducibility_input.input_id, request_id=request.request_id,
            base_plan_ref=materials.base_plan_ref, action=action, sequence_id=None,
            source_milestone_refs=[], base_milestone_ids=[], source_sequence_refs=[], base_sequence_ids=[],
            writable_objects=[], selected_result_request_ids=[], feedback_ids=[],
            instructions=[] if action == "stop" else ["Retain the fixed scope and outstanding gaps."],
            reason="Synthetic lifecycle dispatch", expected_progress=None if action == "stop" else "A planning candidate",
            stop_reason="blocked" if action == "stop" else None,
        ))

    def local(self, **kwargs):
        self.worker_calls += 1
        request = kwargs["request"]
        return SequencePlanningResult.model_validate(dict(
            input_id=self.prepared.reproducibility_input.input_id, request_id=request.request_id,
            mode="plan", base_plan_ref=kwargs["materials"].base_plan_ref,
            definitions={name: [] for name in ("targets", "protocols", "artifacts", "oracles",
                "acceptance_criteria", "issue_resolutions")},
            change_proposals=[], followups=[], coverage=fixtures.unknown(), summary="Unintegrated candidate",
            source_sequence_refs=[], base_sequence_ids=[], sequences=[], retired_base_sequence_ids=[],
        ))

    def finalize(self, **kwargs):
        self.finalizer_calls += 1
        return ReproducibilityAnalysis.model_validate(dict(input_id=self.prepared.reproducibility_input.input_id,
            plan=dict(plan_id=kwargs["plan_id"], objective="Incomplete bounded reproduction",
                issue_resolutions=[dict(issue_id=kwargs["id_namespace"] + ":runtime-check",
                    category="evidence_gap", finding="Runtime remains unmeasured", action="handoff",
                    handling_reason="Requires execution", owner_stage="repo_env_building",
                    required_evidence=["Measured source baseline log"], disposition="open")]),
            plan_changes=[], coverage=fixtures.unknown(), summary="Preserve unresolved execution work"))

    def agents(self, **overrides):
        return {"route": self.route, "plan_milestone": self.local, "repair_milestone": self.local,
            "plan_sequence": self.local, "repair_sequence": self.local, "finalize": self.finalize, **overrides}

    def run_stage(self, actions, *, agents=None, **runtime):
        self.actions = actions
        return stage.run_reproducibility_analysis(self.prepared, validators=self.validators,
            runtime_config={**self.runtime, **runtime}, agents=self.agents(**(agents or {})))

    def saved(self, result):
        report = ReproducibilityReport.model_validate_json(result.report_path.read_bytes())
        self.assertEqual(report, result.report)
        record = json.loads((result.run_dir / "run.json").read_bytes())
        self.assertEqual((record["status"], record["stop_reason"]), (report.status, report.stop_reason))
        self.assertEqual(record["report_path"], str(result.report_path))
        refs = [report.context_ref, report.materials_ref, report.feedback_ref,
                *(item.result_ref for item in report.pending_result_refs)]
        for ref in refs:
            self.assertEqual(sha256(Path(ref.ref).read_bytes()).hexdigest(), ref.sha256)
        feedback = [RoutingFeedback(**item) for item in json.loads(Path(report.feedback_ref.ref).read_bytes())]
        self.assertEqual({item.source_id for item in report.deferred_items if item.source_kind == "feedback"},
                         {item.feedback_id for item in feedback if not item.resolved})
        return report

    def test_router_stop_without_analysis_still_reports_fixed_context_and_gaps(self):
        report = self.saved(self.run_stage(["stop"]))
        self.assertEqual((report.status, report.stop_reason), ("stopped", "blocked"))
        self.assertIsNone(report.analysis)
        self.assertEqual(report.input.upstream_triage.decision, "reject")
        self.assertTrue(any(item.source_kind == "planning" for item in report.deferred_items))
        planning = next(item for item in report.deferred_items if item.source_kind == "planning")
        self.assertTrue(planning.blocks_execution)
        self.assertIn("No globally validated analysis", planning.reason)
        self.assertEqual(self.finalizer_calls, 0)

    def test_round_budget_preserves_locally_validated_candidates(self):
        report = self.saved(self.run_stage(["plan_sequence"], max_rounds=1))
        self.assertEqual(report.stop_reason, "budget_exhausted")
        self.assertIsNone(report.analysis)
        self.assertEqual(len(report.pending_result_refs), 1)
        self.assertEqual(report.pending_result_refs[0].status, "available")
        self.assertEqual(self.finalizer_calls, 0)

    def test_call_budget_does_not_add_a_finalizer_call(self):
        report = self.saved(self.run_stage(["finalize"], max_calls=1))
        self.assertEqual(report.stop_reason, "budget_exhausted")
        self.assertEqual(self.finalizer_calls, 0)

    def test_duplicate_task_limit_retains_reason_and_feedback(self):
        def failed(**kwargs):
            self.worker_calls += 1
            raise CodexRunError("invalid_output", "Synthetic failure", self.root)
        result = self.run_stage(["plan_sequence"], agents={"plan_sequence": failed}, max_repeated_task=1)
        report = self.saved(result)
        self.assertEqual(report.stop_reason, "no_progress")
        self.assertEqual(self.worker_calls, 1)
        history = json.loads((result.run_dir / "history.json").read_bytes())
        self.assertTrue(any(item["status"] == "duplicate_task" for item in history))
        self.assertTrue(any("Repeated task" in item.reason for item in report.deferred_items))

    def test_router_no_progress_without_any_worker_result(self):
        def failed(**kwargs):
            raise CodexRunError("invalid_output", "Router output invalid", self.root)
        report = self.saved(self.run_stage(["stop"], agents={"route": failed}, max_no_progress=2))
        self.assertEqual(report.stop_reason, "no_progress")
        self.assertIsNone(report.analysis)

    def test_deadline_report_needs_no_remaining_model_budget(self):
        clock = [100.0]
        def expired(**kwargs):
            clock[0] += 2
            return self.route(**kwargs)
        with patch.object(stage, "monotonic", side_effect=lambda: clock[0]):
            result = self.run_stage(["stop"], agents={"route": expired}, max_seconds=1)
        self.assertEqual(self.saved(result).stop_reason, "budget_exhausted")

    def test_partial_analysis_keeps_newer_candidate_and_open_execution_issue(self):
        report = self.saved(self.run_stage(["finalize", "plan_sequence", "stop"]))
        assert report.analysis is not None
        self.assertEqual(report.analysis.coverage.status, "unknown")
        self.assertEqual(len(report.pending_result_refs), 1)
        self.assertEqual(len(report.open_issue_refs), 1)
        issue = report.analysis.plan.issue_resolutions[0]
        self.assertEqual((issue.owner_stage, issue.disposition), ("repo_env_building", "open"))
        self.assertEqual(report.open_issue_refs, [issue.issue_id])
        planning = next(item for item in report.deferred_items if item.source_kind == "planning")
        self.assertTrue(planning.blocks_execution)
        for pending_check in report.analysis.coverage.pending_checks:
            self.assertIn(pending_check, planning.reason)
        self.assertIn(report.pending_result_refs[0].request_id, planning.reason)

    def test_stale_candidate_keeps_original_base_and_requires_replanning(self):
        report = self.saved(self.run_stage(["plan_sequence", "finalize", "stop"]))
        assert report.analysis is not None
        self.assertEqual([item.status for item in report.pending_result_refs], ["stale"])
        self.assertIsNone(report.pending_result_refs[0].base_plan_ref)

    def test_runtime_error_and_cancellation_save_report_then_reraise_original(self):
        for error in (ValueError("Broken adapter"), CodexRunCancelled("User cancelled")):
            with self.subTest(error=type(error).__name__):
                def failed(**kwargs):
                    raise error
                with self.assertRaises(type(error)) as caught:
                    self.run_stage(["stop"], agents={"route": failed})
                self.assertIs(caught.exception, error)
                report = self.saved(getattr(error, "reproducibility_stage_result"))
                assert report.error is not None
                self.assertEqual(report.error.type, type(error).__name__)
                self.assertEqual(report.status, "cancelled" if isinstance(error, CodexRunCancelled) else "failed")

    def test_batch_indexes_stopped_failed_and_cancelled_reports(self):
        for error in (None, ValueError("Adapter bug"), CodexRunCancelled("Cancelled workflow")):
            with self.subTest(error=error):
                self.actions = ["stop"]
                def route(**kwargs):
                    if error is not None:
                        raise error
                    return self.route(**kwargs)
                result = batch.run_reproducibility_batch([self.prepared], validators=self.validators,
                    runtime_config={**self.runtime, "max_job_workers": 1}, agents=self.agents(route=route))
                item = result.items[0]
                self.assertTrue(Path(item["report_path"]).is_file())
                report = ReproducibilityReport.model_validate_json(Path(item["report_path"]).read_bytes())
                self.assertEqual(item["status"], report.status)
                self.assertNotEqual(result.status, "completed")

    def test_completed_path_preserves_open_execution_work(self):
        # This test isolates the terminal path using the supported injected
        # validator API; other tests above exercise the default semantic rules.
        def completed(result, context):
            return validation.ValidationOutcome(accepted=True, complete=True, semantic_key="complete-test",
                resolved_feedback={item.feedback_id: "Synthetic validator resolved planning evidence"
                    for item in context.routing.request.feedback})
        self.validators = replace(self.validators, analysis=completed)
        def finalizer(**kwargs):
            result = self.finalize(**kwargs)
            return result.model_copy(update={"coverage": result.coverage.model_copy(update={
                "status": "pass", "reason": "Synthetic completion", "pending_checks": []})})
        report = self.saved(self.run_stage(["finalize"], agents={"finalize": finalizer}))
        self.assertEqual(report.status, "completed")
        self.assertEqual(report.deferred_items, [])
        self.assertEqual(len(report.open_issue_refs), 1)

    def test_report_validation_rejects_forged_completion_or_lost_work(self):
        report = self.run_stage(["plan_sequence"], max_rounds=1).report
        feedback = [RoutingFeedback(**item) for item in json.loads(Path(report.feedback_ref.ref).read_bytes())]
        kwargs: dict[str, Any] = dict(fixed_input=report.input, last_analysis=report.analysis, planning_complete=False,
                      feedback=feedback, pending_results=report.pending_result_refs)
        bad_reports = [
            report.model_copy(update={"status": "completed", "stop_reason": "completed"}),
            report.model_copy(update={"deferred_items": []}),
            report.model_copy(update={"pending_result_refs": []}),
            report.model_copy(update={"open_issue_refs": ["invented-issue"]}),
            report.model_copy(update={"deferred_items": [
                item.model_copy(update={"blocks_execution": False})
                if item.source_kind == "planning" else item for item in report.deferred_items]}),
        ]
        for bad in bad_reports:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validation.validate_report(bad, **kwargs)

    def test_runtime_stop_after_validated_completion_does_not_create_planning_blocker(self):
        def completed(result, context):
            return validation.ValidationOutcome(accepted=True, complete=True, semantic_key="complete-test",
                resolved_feedback={item.feedback_id: "Synthetic planning validation"
                    for item in context.routing.request.feedback})
        self.validators = replace(self.validators, analysis=completed)

        def finalizer(**kwargs):
            result = self.finalize(**kwargs)
            return result.model_copy(update={"coverage": result.coverage.model_copy(update={
                "status": "pass", "reason": "Planning complete; execution remains open", "pending_checks": []})})

        original_accept = stage._Run.accept
        for error in (ValueError("Runtime error after plan persistence"), CodexRunCancelled("Cancelled after planning")):
            with self.subTest(error=type(error).__name__):
                def interrupt_after_accept(run, *args, **kwargs):
                    original_accept(run, *args, **kwargs)
                    raise error

                with patch.object(stage._Run, "accept", interrupt_after_accept):
                    with self.assertRaises(type(error)) as caught:
                        self.run_stage(["finalize"], agents={"finalize": finalizer})
                report = self.saved(getattr(caught.exception, "reproducibility_stage_result"))
                self.assertEqual(report.status, "cancelled" if isinstance(error, CodexRunCancelled) else "failed")
                self.assertFalse(any(item.source_kind == "planning" for item in report.deferred_items))
                self.assertEqual(len(report.open_issue_refs), 1)
                assert report.analysis is not None
                self.assertEqual(report.analysis.plan.issue_resolutions[0].disposition, "open")
                self.assertIsNotNone(report.error)

    def test_handoff_validation_rejects_completion_claim_with_pending_candidates(self):
        report = self.run_stage(["finalize", "plan_sequence", "stop"]).report
        assert report.analysis is not None
        analysis = report.analysis.model_copy(update={"coverage": report.analysis.coverage.model_copy(update={
            "status": "pass", "pending_checks": []})})
        forged = report.model_copy(update={"analysis": analysis})
        feedback = [RoutingFeedback(**item) for item in json.loads(Path(report.feedback_ref.ref).read_bytes())]
        with self.assertRaisesRegex(ValueError, "Planning completion requires"):
            validation.validate_report(forged, fixed_input=report.input, last_analysis=analysis,
                planning_complete=True, feedback=feedback, pending_results=report.pending_result_refs)

    def test_rejected_candidate_is_diagnostic_material_not_a_pending_plan(self):
        def invalid(**kwargs):
            return self.local(**kwargs).model_copy(update={"input_id": "wrong-input"})
        report = self.saved(self.run_stage(["plan_sequence"], agents={"plan_sequence": invalid}, max_rounds=1))
        self.assertIsNone(report.analysis)
        self.assertEqual(report.pending_result_refs, [])
        self.assertTrue(any(item.source_kind == "feedback" for item in report.deferred_items))


if __name__ == "__main__":
    unittest.main()
