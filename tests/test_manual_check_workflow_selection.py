"""Offline checks for targeted Stage 5 reruns; no model, GitHub or sandbox calls."""
from __future__ import annotations

from contextlib import ExitStack, redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from scripts.manual_checks import manual_check_first_five_stages as manual


def plan(source: str, workflow: str, input_id: str):
    return Path(f"/{input_id}.json"), NS(
        input=NS(source_id=source, scope=NS(workflow_id=workflow), input_id=input_id),
        analysis=NS(plan=NS(sequences=["sequence-1"])),
    )


class WorkflowSelectionTests(unittest.TestCase):
    def setUp(self):
        self.plans = [plan("github:1", "main", "a"), plan("github:1", "comparison", "b"),
                      plan("github:2", "main", "c")]

    def test_default_preserves_all_and_source_selects_its_workflows(self):
        self.assertEqual(manual.select_baseline_plans(self.plans), self.plans)
        self.assertEqual(manual.select_baseline_plans(self.plans, source_id="github:1"), self.plans[:2])

    def test_exact_selection_and_repeated_ids_do_not_duplicate_jobs(self):
        selected = manual.select_baseline_plans(
            self.plans, workflow_ids=["comparison", "main", "comparison"], source_id="github:1")
        self.assertEqual(selected, self.plans[:2])
        self.assertEqual(manual.select_baseline_plans(self.plans, workflow_ids=["comparison"]), [self.plans[1]])

    def test_ambiguous_and_unknown_ids_fail_instead_of_running_everything(self):
        for kwargs, message in [({"workflow_ids": ["main"]}, "Ambiguous"),
                                ({"workflow_ids": ["mai"]}, "Unknown --workflow-id"),
                                ({"source_id": "github:9"}, "Unknown --source-id"),
                                ({"source_id": "github:2", "workflow_ids": ["comparison"]}, "Unknown")]:
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, message):
                manual.select_baseline_plans(self.plans, **kwargs)

    def test_rerun_check_reuses_all_four_stages_and_rejects_conflicting_refs(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            previous = {name: str(root / f"{name}.json") for name in
                        ("discovery_run", "license_batch", "triage_batch", "analysis_batch")}
            saved = root / "manual_check.json"
            saved.write_text(json.dumps(previous))
            args = manual.parser().parse_args(["--rerun-check", str(saved)])
            manual.resolve_reuse(args)
            for name, value in previous.items():
                self.assertEqual(getattr(args, name), Path(value))
            args.analysis_batch = root / "different.json"
            with self.assertRaisesRegex(ValueError, "Conflicting supplied analysis_batch"):
                manual.resolve_reuse(args)
            previous.pop("analysis_batch")
            saved.write_text(json.dumps(previous))
            args = manual.parser().parse_args(["--rerun-check", str(saved)])
            with self.assertRaisesRegex(ValueError, "Saved check has no analysis_batch"):
                manual.resolve_reuse(args)

    def test_rerun_check_takes_precedence_over_configured_reuse(self):
        args = manual.parser().parse_args(["--rerun-check", "/old/manual_check.json"])
        config = {"stages": {stage: {"config": Path("/config.yaml")} for stage in manual.STAGE_CONFIG_ARGS},
                  "manual_check": {"source_repo_only": True, "baseline_bindings": None},
                  "reuse": {"first_three_check": Path("/stale/check.json"),
                            "analysis_batch": Path("/stale/batch.json")}}
        with patch.object(manual, "load_integration_config", return_value=config):
            manual.apply_integration_config(args)
        self.assertIsNone(args.first_three_check)
        self.assertIsNone(args.analysis_batch)

    def test_listing_does_not_require_runtime_or_credentials(self):
        with TemporaryDirectory() as directory, ExitStack() as stack:
            root = Path(directory)
            report_path = root / "report.json"
            report_path.write_text("{}")
            batch = root / "batch.json"
            batch.write_text(json.dumps({"items": [
                {"input_id": "a", "status": "completed", "report_path": str(report_path)},
                {"input_id": "b", "status": "failed", "report_path": None}]}))
            stack.enter_context(patch.object(manual, "apply_integration_config"))
            stack.enter_context(patch.object(manual.ReproducibilityReport, "model_validate_json",
                                            return_value=self.plans[0][1]))
            preflight = stack.enter_context(patch.object(manual, "preflight", side_effect=AssertionError("preflight")))
            token = stack.enter_context(patch.object(manual, "github_token", side_effect=AssertionError("token")))
            output = stack.enter_context(redirect_stdout(io.StringIO()))
            self.assertEqual(manual.main(["--analysis-batch", str(batch), "--list-workflows"]), 0)
            self.assertIn("github:1\tmain\tcompleted\t1", output.getvalue())
            self.assertIn("b (failed)", output.getvalue())
            preflight.assert_not_called()
            token.assert_not_called()
            self.assertEqual({p.name for p in root.iterdir()}, {"report.json", "batch.json"})

    def test_unselected_analysis_failure_does_not_fail_selected_rerun(self):
        summary = {"errors": [], "incomplete": []}
        record = {"status": "cancelled", "items": [
            {"input_id": "a", "status": "completed"}, {"input_id": "b", "status": "cancelled"}]}
        manual.note_batch(summary, "analysis", record, input_ids={"a"})
        self.assertEqual(summary, {"errors": [], "incomplete": []})
        with self.assertRaises(manual.CodexRunCancelled):
            manual.note_batch(summary, "analysis", record, input_ids={"b"})

    def test_main_passes_only_selected_workflow_to_stage5(self):
        for workflow, expected_code in (("comparison", 0), ("missing", 1)):
            with self.subTest(workflow=workflow), TemporaryDirectory() as directory, ExitStack() as stack:
                root = Path(directory)
                config = root / "config.yaml"
                config.write_text("{}")
                prior_paths = {}
                for name in ("discovery_run", "license_batch", "triage_batch", "analysis_batch", "baseline_batch"):
                    file = root / f"{name}.json"
                    file.write_text(json.dumps({"status": "completed", "items": []}))
                    prior_paths[name] = file
                prior_paths["analysis_batch"].write_text(json.dumps({"status": "partial", "items": [
                    {"input_id": "a", "status": "failed"}, {"input_id": "b", "status": "completed"},
                    {"input_id": "c", "status": "failed"}]}))
                saved = root / "manual_check.json"
                saved.write_text(json.dumps({name: str(value) for name, value in prior_paths.items()}))

                def configure(args):
                    args.config = config
                    for name in manual.STAGE_CONFIG_ARGS.values():
                        setattr(args, name, config)
                    args.output_root = root / "runs"
                    args.workspaces_dir = root / "workspaces"
                    args.source_repo_only = True

                role = NS(codex_bin="codex")
                options = NS(inspection=role, build=role, router=role, finalise=role, workers={})
                patches = {
                    "apply_integration_config": Mock(side_effect=configure),
                    "preflight": Mock(return_value=NS(baseline=options, bindings={})),
                    "github_token": Mock(return_value="offline-test-token"),
                    "baseline_runtime_snapshot": Mock(return_value={}),
                    "verify_sources": Mock(return_value={}),
                    "checked_triage_reports": Mock(return_value=[("triage", "report")]),
                    "checked_plans": Mock(return_value=self.plans),
                    "prepare_baseline_job": Mock(side_effect=lambda file, report, **kwargs:
                        NS(prepared=NS(fixed_parameters={"stage_input_id": report.input.input_id}))),
                    "run_baseline_reproduction_batch": Mock(return_value=NS(
                        batch_path=prior_paths["baseline_batch"], items=[{"stage_input_id": "b", "status": "completed"}])),
                    "check_baseline_item": Mock(return_value={"checked": True, "sequences": []}),
                }
                for name, replacement in patches.items():
                    stack.enter_context(patch.object(manual, name, replacement))
                stack.enter_context(patch.object(manual.first, "discovery_jobs", return_value=(
                    {"status": "completed", "snapshot_root": str(root / "snapshots")}, ["license-job"], [])))
                stack.enter_context(patch.object(manual.first, "check_license_batch"))
                stack.enter_context(patch.object(manual.shutil, "which", return_value="/fake/bin"))
                upstream = [stack.enter_context(patch.object(manual, name, side_effect=AssertionError(name))) for name in
                            ("discover", "run_license_gate_batch", "run_quality_suitability_triage_batch", "run_reproducibility_batch")]
                stack.enter_context(redirect_stdout(io.StringIO()))
                code = manual.main(["--rerun-check", str(saved), "--workflow-id", workflow])
                self.assertEqual(code, expected_code)
                for mock in upstream:
                    mock.assert_not_called()
                prepare = patches["prepare_baseline_job"]
                batch = patches["run_baseline_reproduction_batch"]
                if expected_code:
                    prepare.assert_not_called()
                    batch.assert_not_called()
                else:
                    prepare.assert_called_once()
                    self.assertIs(prepare.call_args.args[1], self.plans[1][1])
                    self.assertEqual(len(batch.call_args.args[0]), 1)
                    summary_file = next((root / "runs").glob("check-*/manual_check.json"))
                    summary = json.loads(summary_file.read_text())
                    self.assertEqual(summary["status"], "passed")
                    self.assertEqual([row["input_id"] for row in summary["baseline_selection"]["selected"]], ["b"])
                    self.assertEqual(len(summary["baseline_selection"]["excluded"]), 2)


if __name__ == "__main__":
    unittest.main()
