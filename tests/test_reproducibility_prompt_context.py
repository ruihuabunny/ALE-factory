"""Offline Stage 3 -> Stage 4 handoff, including legacy reports and model views."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_triage_concurrency as fixtures

from src.contracts.models.repo_discovery.common import EvidenceRef
from src.contracts.models.reproducibility_analysis.prompt_context import (
    ReproducibilityAgentContext, RoutingAgentContext,
)
from src.contracts.models.reproducibility_analysis.run import export_schemas, validate_json
from src.stages.quality_suitability_triage import quality_suitability_triage as stage
from src.stages.reproducibility_analysis.collection import collect_reproducibility_input
from src.stages.reproducibility_analysis.connect_triage import connect_triage


class PromptContextTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.TriageConcurrencyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root = fixture.root

        def quality(**kwargs):
            analysis = fixture.quality(**kwargs)
            check = analysis.experiments[0].method_specification
            check.evidence = [EvidenceRef(evidence_id="e1", location="experiment.py:4",
                                          summary="Observed implementation", basis="observed")]
            return analysis

        with patch.object(stage, "analyze_research_quality", side_effect=quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=fixture.suitability):
            result = fixture.run_stage()
        assert result.report_path is not None
        self.path = result.report_path

    def collect(self, path: Path):
        return collect_reproducibility_input(
            path, input_id="offline", selected_source_sequence_ids=[],
            budget_path=self.root / "budget.json",
        ).triage_context

    def test_handoff_and_projection_preserve_original_evidence_and_scope(self):
        context = self.collect(self.path)
        before = context.model_dump_json()
        planning = ReproducibilityAgentContext.from_context(context)
        routing = RoutingAgentContext.from_context(context)
        for view in (planning, routing):
            self.assertEqual(view.workflow_context.workflow_info.workflow_id, "w1")
            self.assertEqual(view.sequences, [])
            self.assertEqual(view.preparation_gaps, context.preparation_gaps)
            for field in ("license_decision", "candidate_workflows", "repo_probe", "workflow_probe"):
                self.assertNotIn(field, view.model_dump_json())
        self.assertNotIn("Observed implementation", routing.model_dump_json())
        self.assertTrue(any(check.status == "unknown" for group in routing.concerns for check in group.checks))
        self.assertEqual(planning.checks, context.checks)
        self.assertTrue(planning.evidence)
        self.assertEqual(planning.evidence, {e.context_evidence_id: e.evidence for e in context.evidence})
        for check in planning.checks:
            for key in check.evidence_refs:
                self.assertEqual(planning.evidence[key].location, "experiment.py:4")
        self.assertEqual(context.model_dump_json(), before)

    def test_legacy_report_without_workflow_context(self):
        legacy = json.loads(self.path.read_bytes())
        del legacy["workflow_context"]
        path = self.root / "legacy.json"
        path.write_text(json.dumps(legacy))
        context = self.collect(path)
        self.assertIsNone(context.workflow_context)
        self.assertNotIn("workflow_context", context.model_dump())
        self.assertEqual([p.paper_id for p in context.papers], ["p2", "p1"])
        self.assertEqual(context.upstream_triage.report_id, legacy["report_id"])

    def test_connector_rejects_context_from_another_workflow(self):
        report = json.loads(self.path.read_bytes())
        report["workflow_context"]["workflow_info"]["workflow_id"] = "w2"
        self.path.write_text(json.dumps(report))
        with self.assertRaisesRegex(ValueError, "workflow_context"):
            connect_triage(self.path)

    def test_context_schemas_and_round_trip(self):
        context = self.collect(self.path)
        exported = export_schemas(self.root)
        for name, model in (
            ("triage_context", context),
            ("agent_context", ReproducibilityAgentContext.from_context(context)),
            ("routing_context", RoutingAgentContext.from_context(context)),
        ):
            with self.subTest(name=name):
                relative = Path("reproducibility_analysis") / f"{name}.schema.json"
                self.assertIn(self.root / relative, exported)
                self.assertEqual(json.loads((self.root / relative).read_bytes()),
                                 json.loads((stage.PROJECT_ROOT / "schemas" / relative).read_bytes()))
                self.assertEqual(validate_json(name, model.model_dump_json()), model)
