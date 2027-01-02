"""Stage 2 动态输入与原始许可交接格式的离线回归测试。"""

import json
import unittest
from unittest.mock import Mock, patch

import test_license_gate_integration as fixtures
import yaml

from src.contracts.models.license_gate.agent_context import LicenseAgentContext, LicenseManifestContext
from src.contracts.models.license_gate.common import LicenseGateDecision, LicenseGatePolicy
from src.contracts.models.license_gate.run import export_schemas, validate_json
from src.contracts.validation.license_gate.agent_context import validate_agent_context
from src.contracts.validation.license_gate.license_gate import LicenseGateSemanticError
from src.stages.license_gate.collection import collect, collect_prepared
from src.stages.license_gate.license_gate import PROMPT_PATH, SCHEMA_PATH, run_license_gate


class LicenseAgentContextTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.IntegrationTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_selected_workflows_and_shared_materials_follow_connector_order(self):
        path = self.fixture.manifest_path
        raw = json.loads(path.read_bytes())
        raw.update(license_files=["COPYING"], collection_status="partial",
                   collection_pending_checks=["Check vendor notices"])
        analysis = raw["analysis"]
        analysis["paper_hints"] = [
            dict(paper_id=pid, paper_identity=dict(title=pid, version="v2"))
            for pid in ("p2", "excluded-paper", "p1")
        ]
        analysis["dataset_hints"] = [
            dict(dataset_id="shared", dataset_identity=dict(name="data", version="1"),
                 paper_refs=["p1", "excluded-paper"], access_notes=["Registration required"]),
            dict(dataset_id="excluded-data", dataset_identity=dict(name="excluded")),
        ]
        analysis["candidate_workflows"] = [
            dict(workflow_info=dict(workflow_id=wid, name=wid, summary=wid,
                                    entrypoint=f"{wid}.py", paper_refs=[paper],
                                    dataset_refs=[dataset], inputs=["data.csv"]))
            for wid, paper, dataset in (
                ("w1", "p1", "shared"), ("excluded", "excluded-paper", "excluded-data"),
                ("w2", "p2", "shared"),
            )
        ]
        path.write_text(json.dumps(raw), encoding="utf-8")
        policy, _, info, manifest = collect(self.fixture.config_path, path, workflow_ids=["w2", "w1"])
        context = LicenseAgentContext.from_inputs(info, manifest, policy)
        validate_agent_context(context)
        _, _, prepared = collect_prepared(self.fixture.config_path, path, workflow_ids=["w2", "w1"])
        self.assertEqual(prepared.manifest_context, context.manifest)
        self.assertEqual(prepared.manifest, manifest)
        view = context.manifest
        self.assertEqual(context.license_info, info)
        self.assertEqual([w.workflow_id for w in view.workflows], ["w2", "w1"])
        self.assertEqual(view.workflows[0].entrypoint, "w2.py")
        self.assertEqual(view.workflows[0].inputs, ["data.csv"])
        self.assertEqual(view.workflows[0].paper_refs, ["p2"])
        self.assertEqual([p.paper_id for p in view.papers], ["p1", "p2"])
        self.assertEqual([d.dataset_id for d in view.datasets], ["shared"])
        self.assertEqual(view.datasets[0].paper_refs, ["p1"])
        self.assertEqual(view.datasets[0].access_notes, ["Registration required"])
        self.assertEqual(view.license_files, ["COPYING"])
        self.assertEqual(view.collection_pending_checks, ["Check vendor notices"])
        self.assertEqual(manifest.analysis.dataset_hints[0].paper_refs, ["p1", "excluded-paper"])
        for omitted in ("excluded", "discovery_config", "_probe", "venue_match", "year_match"):
            self.assertNotIn(omitted, context.model_dump_json())

    def test_only_selected_workflows_need_resolvable_materials(self):
        fixture = self.fixture
        raw = json.loads(fixture.manifest_path.read_bytes())
        raw["analysis"]["candidate_workflows"].append(dict(workflow_info=dict(
            workflow_id="other", name="other", summary="unselected", dataset_refs=["missing-data"],
        )))
        fixture.manifest_path.write_text(json.dumps(raw), encoding="utf-8")
        args = fixture.config_path, fixture.manifest_path
        policy, _, info, manifest = collect(*args, workflow_ids=["w1"])
        validate_agent_context(LicenseAgentContext.from_inputs(info, manifest, policy))
        with self.assertRaisesRegex(ValueError, "missing-data"):
            collect(*args, workflow_ids=["other"])

        raw["analysis"]["candidate_workflows"].append(raw["analysis"]["candidate_workflows"][0])
        fixture.manifest_path.write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Duplicate workflow ID"):
            collect(*args, workflow_ids=["w1"])

    def test_dangling_projected_references_fail_before_model_call(self):
        fixture = self.fixture
        args = fixture.config_path, fixture.manifest_path
        policy, _, info, manifest = collect(*args, workflow_ids=["w1"])
        context = LicenseAgentContext.from_inputs(info, manifest, policy)
        context.manifest.workflows[0].paper_refs.append("missing-paper")
        with patch.object(LicenseAgentContext, "from_inputs", return_value=context), \
                patch("src.agents.license_gate.run_codex") as runner:
            with self.assertRaisesRegex(LicenseGateSemanticError, "paper_refs.*missing-paper"):
                run_license_gate(*args, workflow_ids=["w1"])
        runner.assert_not_called()

    def test_changed_binding_is_rejected_with_or_without_provider(self):
        fixture = self.fixture
        args = fixture.config_path, fixture.manifest_path
        _, _, info, _ = collect(*args, workflow_ids=["w1"])
        info.commit_sha = "b" * 40
        provider = Mock()
        with patch("src.stages.license_gate.license_gate.analyze_license", return_value=info):
            for callback in (None, provider):
                with self.subTest(provider=callback is not None):
                    with self.assertRaisesRegex(LicenseGateSemanticError, "commit_sha"):
                        run_license_gate(*args, workflow_ids=["w1"], verification_provider=callback)
        provider.assert_not_called()

    def test_prompt_only_exposes_required_uses_and_preserves_full_decision(self):
        fixture = self.fixture
        config = yaml.safe_load(fixture.config_path.read_text(encoding="utf-8"))
        config.update(on_incomplete="reject", accepted_obligations=["attribution"])
        fixture.config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
        policy, _, info, _ = collect(fixture.config_path, fixture.manifest_path, workflow_ids=["w1"])
        result = fixture.agent(license_info=info)
        result_path = fixture.root / "result.json"
        result_path.write_text(result.model_dump_json(), encoding="utf-8")
        with patch.object(LicenseManifestContext, "from_inputs", side_effect=AssertionError("reselected manifest")), \
                patch("src.agents.license_gate.run_codex", return_value=result_path) as runner:
            decision = run_license_gate(fixture.config_path, fixture.manifest_path, workflow_ids=["w1"])

        call = runner.call_args.kwargs
        self.assertEqual(call["schema_path"], SCHEMA_PATH)
        self.assertEqual(call["output_validator"](result_path.read_text(encoding="utf-8")), result)
        prompt = call["prompt"]
        self.assertTrue(prompt.startswith(PROMPT_PATH.read_text(encoding="utf-8")))
        dynamic = prompt.split("## 本次运行输入", 1)[1]
        self.assertIn(str(fixture.workspace), dynamic)
        self.assertEqual(dynamic.count("```json"), 1)
        payload = dynamic.split("```json\n", 1)[1].split("\n```", 1)[0]
        context = validate_json("agent_context", payload)
        self.assertEqual(context.license_info, info)
        self.assertEqual(context.manifest.papers, [])
        self.assertEqual(context.manifest.datasets, [])
        self.assertEqual(context.policy.model_dump(), policy.model_dump(include={"required_uses"}))
        self.assertNotIn("on_incomplete", dynamic)
        self.assertNotIn("accepted_obligations", dynamic)

        stage_dir = call["run_dir"].parent
        self.assertEqual(LicenseGatePolicy.model_validate_json((stage_dir / "policy.json").read_bytes()), policy)
        saved = LicenseGateDecision.model_validate_json((stage_dir / "license_gate_decision.json").read_bytes())
        self.assertEqual(saved, decision)
        self.assertEqual(saved.policy, policy)
        self.assertEqual(saved.license_info, result)
        self.assertEqual(saved.decision, "reject")

    def test_context_schema_export(self):
        exported = export_schemas(self.fixture.root)
        schema = self.fixture.root / "license_gate" / "agent_context.schema.json"
        self.assertIn(schema, exported)
        self.assertEqual(schema.read_bytes(), SCHEMA_PATH.with_name(schema.name).read_bytes())
