"""Real stage/adapters/validators with only routing choices and Codex IO scripted."""
from hashlib import sha256
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

import test_reproducibility_terminal_reports as terminal_fixtures
from src.agents import reproducibility_analysis as agents
from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.models.reproducibility_analysis.revision_context import PlanningRevisionRecord
from src.contracts.models.reproducibility_analysis.router import ReproductionRoutingDecision
from src.stages.reproducibility_analysis import reproducibility_analysis as stage
from src.stages.reproducibility_analysis.revision_history import RevisionHistory


class RevisionIntegrationTests(unittest.TestCase):
    def setUp(self):
        fixture = terminal_fixtures.TerminalReportTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.prompts = []
        self.routes = []
        self.outputs = []
        self.revisions = []
        self.actions = []
        self.defects = []
        self.fresh_outputs = False
        self.route_hook = None
        self.use_base_targets = False
        self.select_available = False

    def route(self, **kwargs):
        request, materials = kwargs["request"], kwargs["materials"]
        self.routes.append(kwargs)
        if self.route_hook:
            self.route_hook(kwargs)
        action = self.actions[min(len(self.routes) - 1, len(self.actions) - 1)]
        base = materials.base_plan.sequences[0] if materials.base_plan and self.use_base_targets else None
        return ReproductionRoutingDecision(
            input_id=materials.reproducibility_input.input_id, request_id=request.request_id,
            base_plan_ref=materials.base_plan_ref, action=action,
            sequence_id=(base.sequence_id if base else next(iter(request.sequence_bindings)))
                if action.endswith("_milestone") else None,
            source_milestone_refs=[],
            base_milestone_ids=[m.milestone_id for m in base.milestones] if base and action.endswith("_milestone") else [],
            source_sequence_refs=[],
            base_sequence_ids=[base.sequence_id] if base and action.endswith("_sequence") else [],
            writable_objects=[],
            selected_result_request_ids=[r.request_id for r in request.available_results]
                if self.select_available and action == "finalize" else [],
            feedback_ids=[],
            instructions=[] if action == "stop" else ["Correct the remaining validation errors; preserve unaffected content."],
            reason="Offline targeted revision", expected_progress=None if action == "stop" else "Correct the dependency graph",
            stop_reason="blocked" if action == "stop" else None,
        )

    def runner(self, **kwargs):
        prompt = kwargs["prompt"]
        self.prompts.append(prompt)
        sections = {title: json.loads(raw) for title, raw in re.findall(
            r"### ([^\n]+)\n\n```json\n(.*?)\n```", prompt, flags=re.S)}
        revision = next((value for title, value in sections.items() if title.startswith("revision_context (")), None)
        self.revisions.append(revision)
        payload = sections.get("Logical request, selection, and writable scope for this invocation")
        final = sections.get("Final plan identity, integration scope, and selection rationale for this round")
        schema = Path(kwargs["schema_path"]).name
        model = (ReproducibilityAnalysis if final else MilestonePlanningResult
                 if schema.startswith("milestone_") else SequencePlanningResult)
        binding = final or payload
        assert binding is not None
        namespace = binding["id_namespace"]
        milestone = lambda suffix: dict(milestone_id=namespace + ":" + suffix,
            objective="Inspect supplied source", kind="prepare", purpose="reference_preparation",
            rationale="Retain bounded preparation", operation="Read the supplied source without execution")
        steps = [milestone("a"), milestone("b")]
        sequence = dict(sequence_id=namespace + ":sequence", objective="Bounded source preparation",
            rationale="Preserve dependencies", milestones=steps)
        base = sections["Fixed draft and complete shared catalog for this round"]["base_plan"]
        if base and payload and self.use_base_targets:
            sequence = base["sequences"][0]
            steps = sequence["milestones"]
        common = dict(input_id=sections["Fixed ReproducibilityInput"]["input_id"],
            coverage=dict(status="unknown", scope="Offline planning", reason="Execution remains unverified",
                          pending_checks=["Execute the bounded checks"]), summary="Unexecuted planning candidate")
        if final:
            body = dict(**common, plan=dict(plan_id=final["plan_id"], objective="Bounded plan", sequences=[sequence]),
                        plan_changes=[])
            selected = sections["Complete SequencePlanningResult selected this round"]
            if selected:
                body["plan"]["sequences"] = [s for candidate in selected for s in candidate["sequences"]]
        else:
            assert payload is not None
            body = dict(**common, request_id=payload["request_id"], mode=payload["mode"],
                base_plan_ref=payload["base_plan_ref"],
                definitions={name: [] for name in ("targets", "protocols", "artifacts", "oracles",
                                                   "acceptance_criteria", "issue_resolutions")},
                followups=[], change_proposals=[])
            if model is MilestonePlanningResult:
                body.update(sequence_id=payload["sequence_id"], source_milestone_refs=payload["source_milestone_refs"],
                    base_milestone_ids=payload["base_milestone_ids"], milestones=steps, retired_base_milestone_ids=[])
            else:
                body.update(source_sequence_refs=payload["source_sequence_refs"], base_sequence_ids=payload["base_sequence_ids"],
                            sequences=[sequence], retired_base_sequence_ids=[])
        if revision and not self.fresh_outputs:
            body = revision["latest_result"]
            if payload:
                body["request_id"], body["mode"] = payload["request_id"], payload["mode"]
        container = body.get("plan", body)
        steps = container.get("milestones") or container["sequences"][0]["milestones"]
        defect = self.defects[min(len(self.outputs), len(self.defects) - 1)]
        steps[0]["depends_on"] = [steps[1]["milestone_id"]] if defect == "cycle" else []
        steps[1]["depends_on"] = ["missing-step"] if defect == "dangling" else [steps[0]["milestone_id"]]
        body["summary"] = "Candidate wording " + str(len(self.outputs))
        output = model.model_validate(body)
        self.outputs.append(output)
        raw = output.model_dump_json()
        kwargs["output_validator"](raw)
        path = Path(kwargs["run_dir"]) / "result.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(raw, encoding="utf-8")
        return path

    def run_stage(self, actions, defects, **runtime):
        self.actions, self.defects = actions, defects
        adapters = stage._default_agents()
        adapters["route"] = self.route
        with patch.object(agents, "run_codex", side_effect=self.runner):
            return stage.run_reproducibility_analysis(self.fixture.prepared,
                validators=self.fixture.validators, agents=adapters,
                runtime_config={**self.fixture.runtime, **runtime})

    def records(self, result):
        return [PlanningRevisionRecord.model_validate(row) for row in
                json.loads((result.run_dir / "revision_history.json").read_bytes())]

    def test_all_five_adapters_receive_rejected_body_and_exact_diagnostics(self):
        for action in ("plan_milestone", "repair_milestone", "plan_sequence", "repair_sequence", "finalize"):
            with self.subTest(action=action):
                self.prompts, self.routes, self.outputs, self.revisions = [], [], [], []
                self.use_base_targets = action.startswith("repair_")
                prefix = ["finalize"] if self.use_base_targets else []
                result = self.run_stage(prefix + [action, action, "stop"],
                    (["fixed"] if prefix else []) + ["cycle", "fixed"])
                offset = len(prefix)
                records = self.records(result)[offset:]
                self.assertEqual([r.validation_status for r in records], ["rejected", "accepted"])
                self.assertIsNone(self.revisions[offset])
                revision = self.revisions[offset + 1]
                self.assertEqual(revision["latest"]["worker_request_id"], records[0].worker_request_id)
                original = json.loads(Path(records[0].validation_ref.ref).read_bytes())
                self.assertEqual(revision["latest"]["validation_issues"], original["issues"])
                self.assertTrue(any(i["details"]["code"] == "dependency_cycle" for i in original["issues"]))
                self.assertEqual(self.routes[offset + 1]["request"].available_results, ())
                self.assertEqual(self.routes[offset]["materials"], self.routes[offset + 1]["materials"])
                self.assertEqual(self.routes[offset + 1]["request"].history[-1]["revision"]["validation_status"], "rejected")
                self.assertEqual(records[1].revision_of_request_id, records[0].worker_request_id)
                self.assertNotEqual(records[0].id_namespace, records[1].id_namespace)
                catalog = json.loads((result.run_dir / "result_catalog.json").read_bytes())
                self.assertEqual(catalog[records[0].worker_request_id]["status"], "rejected")
                for record in records:
                    for ref in (record.request_ref, record.result_ref, record.validation_ref):
                        self.assertEqual(sha256(Path(ref.ref).read_bytes()).hexdigest(), ref.sha256)
                    args = json.loads(Path(record.request_ref.ref).read_bytes())["arguments"]
                    self.assertNotIn("revision_documents", args)
                self.assertNotIn("revision_documents", self.prompts[-1])

    def test_changed_diagnostics_allow_next_revision_and_inherit_ids_across_three_calls(self):
        result = self.run_stage(["plan_sequence"] * 3 + ["stop"], ["cycle", "dangling", "fixed"],
                                max_repeated_task=1)
        records = self.records(result)
        self.assertEqual([r.validation_status for r in records], ["rejected", "rejected", "accepted"])
        self.assertEqual(self.revisions[2]["latest"]["worker_request_id"], records[1].worker_request_id)
        self.assertEqual([r["worker_request_id"] for r in self.revisions[2]["history"]], [records[0].worker_request_id])
        self.assertEqual(self.revisions[2]["history_results"], {})
        self.assertFalse(self.routes[2]["request"].history[0]["revision"]["is_latest_for_scope"])
        self.assertTrue(self.routes[2]["request"].history[1]["revision"]["is_latest_for_scope"])
        self.assertEqual(self.outputs[0].sequences[0].sequence_id, self.outputs[-1].sequences[0].sequence_id)
        history = json.loads((result.run_dir / "history.json").read_bytes())
        self.assertFalse(history[0]["made_progress"])
        self.assertFalse(history[1]["made_progress"])
        self.assertTrue(history[2]["made_progress"])
        store = RevisionHistory()
        for record in records:
            store.add(record)
        latest_only, documents, _ = store.prepare(records[-1].scope, history_request_ids=())
        assert latest_only is not None
        self.assertEqual(latest_only.history, [])
        self.assertIn(records[0].request_ref.ref, documents)  # private transitive provenance
        partial, _, _ = store.prepare(records[-1].scope, history_request_ids=[records[0].worker_request_id])
        assert partial is not None
        self.assertEqual([r.worker_request_id for r in partial.history], [records[0].worker_request_id])

    def test_plan_to_repair_keeps_candidate_but_rebinds_new_mode_and_request(self):
        self.use_base_targets = True
        result = self.run_stage(["finalize", "plan_milestone", "repair_milestone", "stop"], ["fixed", "cycle", "fixed"])
        self.assertEqual([r.validation_status for r in self.records(result)], ["accepted", "rejected", "accepted"])
        self.assertEqual([r.mode for r in self.outputs[1:]], ["plan", "repair"])
        self.assertNotEqual(self.outputs[1].request_id, self.outputs[2].request_id)

    def test_identical_rejected_graph_with_new_ids_and_wording_cannot_evade_dedup(self):
        self.fresh_outputs = True
        result = self.run_stage(["plan_sequence"], ["cycle"], max_repeated_task=1, max_no_progress=5)
        self.assertEqual(len(self.outputs), 2)  # first attempt + first actual revision input
        self.assertEqual(result.stop_reason, "no_progress")
        history = json.loads((result.run_dir / "history.json").read_bytes())
        self.assertTrue(any(r["status"] == "duplicate_task" for r in history))

    def test_base_advance_excludes_prior_rejected_candidate(self):
        result = self.run_stage(["plan_sequence", "finalize", "plan_sequence", "stop"], ["cycle", "fixed", "fixed"])
        self.assertEqual(len(self.records(result)), 3)
        self.assertIsNone(self.revisions[1])  # another result level
        self.assertIsNone(self.revisions[2])  # same level, different fixed base
        self.assertFalse(self.routes[2]["request"].history[0]["revision"]["is_current_base"])

    def test_changed_target_does_not_receive_another_milestone_history(self):
        result = self.run_stage(["plan_milestone", "plan_sequence", "stop"], ["cycle", "fixed"])
        records = self.records(result)
        store = RevisionHistory()
        store.add(records[0])
        different = records[0].scope.model_copy(update={"sequence_id": "another-parent"})
        self.assertEqual(store.prepare(different), (None, {}, None))
        self.assertIsNone(self.revisions[1])

    def test_tampered_original_bytes_fail_before_second_worker_dispatch(self):
        def tamper(kwargs):
            if len(self.routes) == 2:
                ref = kwargs["request"].history[-1]["revision"]["validation_ref"]["ref"]
                with Path(ref).open("ab") as handle:
                    handle.write(b" ")
        self.route_hook = tamper
        with self.assertRaisesRegex(ValueError, "sha256 mismatch") as caught:
            self.run_stage(["plan_sequence"], ["cycle"])
        self.assertEqual(len(self.outputs), 1)
        self.assertEqual(getattr(caught.exception, "reproducibility_stage_result").status, "failed")

    def test_rejected_local_revision_can_be_validated_then_selected_by_finalizer(self):
        self.select_available = True
        result = self.run_stage(["plan_sequence", "plan_sequence", "finalize", "stop"],
                                ["cycle", "fixed", "fixed"])
        records = self.records(result)
        self.assertEqual([r.validation_status for r in records], ["rejected", "accepted", "accepted"])
        self.assertEqual([r.request_id for r in self.routes[2]["request"].available_results],
                         [records[1].worker_request_id])
        catalog = json.loads((result.run_dir / "result_catalog.json").read_bytes())
        self.assertEqual(catalog[records[0].worker_request_id]["status"], "rejected")
        self.assertEqual(catalog[records[1].worker_request_id]["status"], "absorbed")
        self.assertIsNotNone(result.report.analysis)
        self.assertEqual(result.report.pending_result_refs, [])

    def test_failed_finalization_reuses_original_selected_inputs_and_rejected_analysis(self):
        self.select_available = True
        result = self.run_stage(["plan_sequence", "finalize", "finalize", "stop"],
                                ["fixed", "cycle", "fixed"])
        records = self.records(result)
        self.assertEqual([r.validation_status for r in records], ["accepted", "rejected", "accepted"])
        self.assertEqual(self.routes[1]["request"].available_results, self.routes[2]["request"].available_results)
        self.assertEqual(self.revisions[2]["latest"]["worker_request_id"], records[1].worker_request_id)
        assert result.report.analysis is not None
        self.assertEqual(result.report.analysis.plan.sequences[0].sequence_id, self.outputs[0].sequences[0].sequence_id)


if __name__ == "__main__":
    unittest.main()
