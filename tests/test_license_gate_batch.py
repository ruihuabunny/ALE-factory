"""Offline batch integration tests for tests/test_license_gate_batch.py.

Reuse synthetic inputs from test_license_gate_integration.py; mock only the agent,
execute the real batch, single stage, connector, and evaluator without calling Codex.
"""

import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import test_license_gate_integration as fixtures
from src.stages.license_gate import batch
from src.stages.license_gate import license_gate as single


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.IntegrationTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.root = self.fixture.root
        self.output = self.root / "batch-output"
        second = fixtures.RepoManifest.model_validate_json(self.fixture.manifest_path.read_bytes())
        second.repo_identity = fixtures.RepoIdentity.model_validate({
            **second.repo_identity.model_dump(mode="json"),
            "source_id": "github:2", "name": "fixture2",
            "repo_url": "https://github.com/example/fixture2",
        })
        second.commit_sha = "c" * 40
        second.snapshot_ref = str(self.root / "snapshot2")
        Path(second.snapshot_ref).mkdir()
        second.analysis.candidate_workflows = [
            fixtures.WorkflowAnalysis(workflow_info=fixtures.WorkflowCandidate(
                workflow_id=wid, name=wid, summary="Synthetic batch test workflow"))
            for wid in ["w2", "w3"]
        ]
        self.second_path = self.root / "manifest2.json"
        self.second_path.write_text(second.model_dump_json(), encoding="utf-8")

    def run_batch(self, jobs, **kwargs):
        return batch.run_license_gate_batch(
            self.fixture.config_path, jobs, output_root=self.output, **kwargs,
        )

    def test_workflow_scope_is_per_manifest_and_outputs_are_separate(self):
        jobs = [batch.LicenseGateJob(self.fixture.manifest_path),
                batch.LicenseGateJob(self.second_path, ("w3",))]
        with patch.object(single, "analyze_license", side_effect=self.fixture.agent) as agent:
            report = self.run_batch(jobs)
        self.assertEqual(report["status"], "completed")
        self.assertEqual(report["counts"]["review"], 2)
        self.assertEqual([c.kwargs["license_info"].workflow_ids for c in agent.call_args_list],
                         [["w1"], ["w3"]])
        self.assertEqual(len({i["output_root"] for i in report["items"]}), 2)
        for item in report["items"]:
            data = json.loads(Path(item["decision_ref"]).read_text())
            self.assertEqual(data["license_info"]["manifest_ref"], item["manifest_ref"])
            self.assertEqual(data["license_info"]["workflow_ids"], item["workflow_ids"])
        saved = json.loads((Path(report["batch_dir"]) / "batch.json").read_text())
        self.assertEqual(saved, report)

    def test_failure_and_reject_do_not_prevent_later_jobs(self):
        calls = 0
        def agent(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("Synthetic first-job failure")
            info = self.fixture.agent(**kwargs)
            if calls == 2:
                info.repo_licenses[0].permissions[0].status = "prohibited"
            return info
        jobs = [batch.LicenseGateJob(self.fixture.manifest_path),
                batch.LicenseGateJob(self.second_path),
                batch.LicenseGateJob(self.second_path, ("w3",))]
        with patch.object(single, "analyze_license", side_effect=agent):
            report = self.run_batch(jobs)
        self.assertEqual(calls, 3)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["counts"], {"allow": 0, "review": 1, "reject": 1, "failed": 1})
        self.assertEqual([i["decision"] for i in report["items"]], [None, "reject", "review"])
        self.assertTrue((Path(report["items"][0]["output_root"]) / "error.json").is_file())

    def test_bad_input_is_isolated_and_empty_selection_is_not_all(self):
        broken = self.root / "broken.json"
        broken.write_text("invalid JSON", encoding="utf-8")
        jobs = [batch.LicenseGateJob(broken),
                batch.LicenseGateJob(self.root / "missing.json"),
                batch.LicenseGateJob(self.second_path, ()),
                batch.LicenseGateJob(self.second_path)]
        with patch.object(single, "analyze_license", side_effect=self.fixture.agent) as agent:
            report = self.run_batch(jobs)
        agent.assert_called_once()
        self.assertEqual(agent.call_args.kwargs["license_info"].workflow_ids, ["w2", "w3"])
        self.assertEqual(report["counts"]["failed"], 3)
        self.assertEqual(report["counts"]["review"], 1)

    def test_shared_config_snapshot_survives_source_config_change(self):
        def agent(**kwargs):
            self.assertEqual(kwargs["policy"].policy_id, "test")
            self.fixture.config_path.write_text("runtime: []\n", encoding="utf-8")
            return self.fixture.agent(**kwargs)
        with patch.object(single, "analyze_license", side_effect=agent) as model:
            report = self.run_batch([batch.LicenseGateJob(self.fixture.manifest_path),
                                     batch.LicenseGateJob(self.second_path)], timeout_s=77)
        self.assertEqual(report["counts"]["failed"], 0)
        self.assertTrue(all(c.kwargs["timeout_s"] == 77 for c in model.call_args_list))

    def test_discovery_index_selection_and_cli(self):
        run = self.root / "discovery-run.json"
        run.write_text(json.dumps({"candidates": [
            {"status": "completed", "manifest_ref": str(self.fixture.manifest_path)},
            {"status": "failed", "manifest_ref": "ignored.json"},
            {"status": "skipped"},
            {"status": "completed", "manifest_ref": str(self.second_path)},
        ]}), encoding="utf-8")
        self.assertEqual(len(batch.jobs_from_discovery_run(run)), 2)
        with patch.object(single, "analyze_license", side_effect=self.fixture.agent) as agent:
            with contextlib.redirect_stdout(io.StringIO()):
                code = batch.main(["--config", str(self.fixture.config_path),
                                   "--discovery-run", str(run), "--output-root", str(self.output)])
        self.assertEqual(code, 0)
        self.assertEqual(agent.call_count, 2)

    def test_single_cli_passes_review_and_keeps_original_decision(self):
        output = io.StringIO()
        with patch.object(single, "analyze_license", side_effect=self.fixture.agent), \
                contextlib.redirect_stdout(output):
            code = single.main(["--config", str(self.fixture.config_path),
                "--manifest", str(self.fixture.manifest_path), "--workflow-id", "w1"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["decision"], "review")

    def test_batch_cli_still_reports_rejects_and_execution_failures(self):
        for counts, expected in (({"allow": 0, "review": 1, "reject": 1, "failed": 0}, 3),
                                 ({"allow": 0, "review": 1, "reject": 1, "failed": 1}, 1)):
            with self.subTest(counts=counts), \
                    patch.object(batch, "jobs_from_discovery_run", return_value=[]), \
                    patch.object(batch, "run_license_gate_batch", return_value={"counts": counts}), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = batch.main(["--config", str(self.fixture.config_path),
                    "--discovery-run", str(self.root / "unused-discovery.json")])
            self.assertEqual(code, expected)

    def test_output_inside_snapshot_rejected_before_writing(self):
        unsafe = self.fixture.workspace / "batch-output"
        with patch.object(single, "analyze_license") as agent:
            with self.assertRaisesRegex(ValueError, "outside"):
                batch.run_license_gate_batch(self.fixture.config_path,
                    [batch.LicenseGateJob(self.fixture.manifest_path)], output_root=unsafe)
        agent.assert_not_called()
        self.assertFalse(unsafe.exists())

    def test_empty_batch_has_no_allow_decisions(self):
        with patch.object(single, "analyze_license") as agent:
            report = self.run_batch([])
        agent.assert_not_called()
        self.assertEqual(report["total"], 0)
        self.assertEqual(report["items"], [])
        self.assertEqual(report["counts"], {"allow": 0, "review": 0, "reject": 0, "failed": 0})


if __name__ == "__main__":
    unittest.main()