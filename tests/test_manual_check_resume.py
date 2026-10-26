"""CLI resume selection and read-only checks bypass upstream execution/credentials."""
from contextlib import ExitStack, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, Mock

from scripts.manual_checks import manual_check_first_five_stages as manual
from scripts.manual_checks import manual_check_baseline_resume as resume_cli


class ManualResumeTests(unittest.TestCase):
    def test_resume_updates_original_check_and_keeps_unselected_workflows(self):
        manual.PROJECT_ROOT.joinpath("runs").mkdir(exist_ok=True)
        with TemporaryDirectory(dir=manual.PROJECT_ROOT / "runs") as temporary, ExitStack() as stack:
            root = Path(temporary)
            baseline = root / "baseline"
            baseline.mkdir()
            progress = root / "progress"
            progress.mkdir()
            (progress / "check-0000.json").write_text('{"original": true}')
            (root / "integration_config.json").write_text('{"original_config": true}')
            config = root / "config.yaml"
            config.write_text("fixture: true")
            rows = []
            for label in ("a", "b"):
                report = root / (label + ".json")
                report.write_text(label)
                rows.append(dict(stage_input_id=label, run_dir=str(baseline / "workflows" / label / "run"),
                    source_report_ref=dict(ref=str(report)), status="completed", result_ref=None))
                directory = Path(rows[-1]["run_dir"])
                directory.mkdir(parents=True)
                context = directory / "context.json"
                context.write_text(json.dumps(dict(source=dict(report_ref=dict(ref=str(report))))))
                fixed = directory / "stage_input.json"
                fixed.write_text(json.dumps(dict(context_ref=dict(ref=str(context)))))
                (directory / "run.json").write_text(json.dumps(dict(stage_input_ref=dict(ref=str(fixed)))))
            batch_path = baseline / "batch.json"
            batch_path.write_text(json.dumps(dict(items=rows)))
            check = root / "manual_check.json"
            check.write_text(json.dumps(dict(check_dir=str(root), baseline_batch=str(batch_path), elapsed_seconds=2,
                errors=[dict(stage_input_id="a", status="failed")],
                baseline_checks=[dict(stage_input_id="b", checked=True, sequences=[])])))
            def configure(args):
                args.config = args.baseline_config = config
                args.output_root = root / "unused-output"
                args.workspaces_dir = root / "unused-workspaces"
            stack.enter_context(patch.object(manual, "apply_integration_config", side_effect=configure))
            stack.enter_context(patch.object(resume_cli.ReproducibilityReport, "model_validate_json", side_effect=lambda raw:
                NS(input=NS(source_id="source", scope=NS(workflow_id=raw.decode())))))
            stack.enter_context(patch.object(resume_cli, "load_baseline_reproduction_config", return_value=NS(sandbox=object())))
            stack.enter_context(patch.object(resume_cli, "baseline_runtime_snapshot", return_value={}))
            stack.enter_context(patch.object(resume_cli, "load_resume_source", side_effect=lambda directory, **kw: NS(
                directory=directory, prepared=NS(fixed_parameters=dict(stage_input_id="a")),
                workspace=NS(workflow=NS(workflow_id="a"), workspace_ref="/original/workspace"))))
            forbidden = Mock(side_effect=AssertionError("must not execute"))
            stack.enter_context(patch.object(manual, "preflight", forbidden))
            stack.enter_context(patch.object(manual, "github_token", forbidden))
            stack.enter_context(patch.object(manual, "check_baseline_item", side_effect=lambda item, job:
                dict(stage_input_id=item["stage_input_id"], checked=True, sequences=[])))
            def run_batch(jobs, *, run_dir, **kw):
                self.assertEqual(len(jobs), 1)
                self.assertTrue(jobs[0].resume_in_place)
                self.assertEqual(str(jobs[0].resume_from), rows[0]["run_dir"])
                self.assertTrue(run_dir.is_relative_to(root))
                run_dir.mkdir(parents=True)
                result = dict(rows[0], status="completed", result_ref=dict(ref="latest"))
                saved = run_dir / "batch.json"
                saved.write_text(json.dumps(dict(items=[result])))
                return NS(items=[result], batch_path=saved)
            run = stack.enter_context(patch.object(resume_cli, "run_baseline_reproduction_batch", side_effect=run_batch))
            for count in (1, 2, 3):
                with redirect_stdout(io.StringIO()):
                    flags = (["--resume-run", str(Path(rows[0]["run_dir"]) / "run.json")] if count == 2
                             else ["--resume-check", str(check)])
                    code = manual.main([*flags, "--workflow-id", "a"])
                self.assertEqual(code, 0)
                latest = json.loads(check.read_bytes())
                self.assertEqual(latest["check_dir"], str(root))
                self.assertEqual(latest["resume_count"], count)
                self.assertEqual(latest["baseline_batch"], str(batch_path))
                self.assertEqual({row["stage_input_id"] for row in latest["baseline_checks"]}, {"a", "b"})
                updated = json.loads(batch_path.read_bytes())
                self.assertEqual(updated["items"][1], rows[1])
                self.assertEqual(updated["items"][0]["run_dir"], rows[0]["run_dir"])
            self.assertEqual(run.call_count, 3)
            self.assertFalse((root / "unused-output").exists())
            self.assertEqual((progress / "check-0000.json").read_text(), '{"original": true}')
            self.assertEqual((root / "integration_config.json").read_text(), '{"original_config": true}')
            forbidden.assert_not_called()

    def test_resume_modes_are_exclusive_and_ignore_configured_reuse(self):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for flags in (["--resume-check", "/a", "--rerun-check", "/b"],
                          ["--resume-run", "/a", "--resume-check", "/b"]):
                with self.assertRaises(SystemExit):
                    manual.parser().parse_args(flags)
        args = manual.parser().parse_args(["--resume-check", "/old/check.json"])
        config = dict(stages={stage: dict(config=Path("/config")) for stage in manual.STAGE_CONFIG_ARGS},
            manual_check=dict(source_repo_only=True, baseline_bindings=None),
            reuse=dict(first_three_check=Path("/unrelated/check.json"), analysis_batch=Path("/unrelated/batch.json")))
        with patch.object(manual, "load_integration_config", return_value=config):
            manual.apply_integration_config(args)
        self.assertIsNone(args.first_three_check)
        self.assertIsNone(args.analysis_batch)

    def test_selected_resume_preflight_does_not_touch_unselected_workspace_or_token(self):
        with TemporaryDirectory() as temporary, ExitStack() as stack:
            root = Path(temporary)
            report_a, report_b = root / "a.json", root / "b.json"
            report_a.write_text("a")
            report_b.write_text("b")
            batch = root / "batch.json"
            batch.write_text(json.dumps(dict(items=[dict(run_dir=str(root / "run-a"), source_report_ref=dict(ref=str(report_a))),
                                                       dict(run_dir=str(root / "missing-run-b"), source_report_ref=dict(ref=str(report_b)))])))
            check = root / "manual_check.json"
            check.write_text(json.dumps(dict(baseline_batch=str(batch))))
            def config(args):
                args.output_root = manual.PROJECT_ROOT / "runs" / "never-created-by-resume-check"
                args.baseline_config = root / "config.yaml"
            stack.enter_context(patch.object(manual, "apply_integration_config", side_effect=config))
            stack.enter_context(patch.object(resume_cli.ReproducibilityReport, "model_validate_json", side_effect=lambda raw:
                NS(input=NS(source_id="source", scope=NS(workflow_id=raw.decode())))))
            stack.enter_context(patch.object(resume_cli, "load_baseline_reproduction_config"))
            load = stack.enter_context(patch.object(resume_cli, "load_resume_source", return_value=NS(
                workspace=NS(workflow=NS(workflow_id="a"), workspace_ref="/old/workspace"))))
            forbidden = Mock(side_effect=AssertionError("must not execute"))
            stack.enter_context(patch.object(manual, "preflight", forbidden))
            stack.enter_context(patch.object(manual, "github_token", forbidden))
            stack.enter_context(patch.object(resume_cli, "run_baseline_reproduction_batch", forbidden))
            with redirect_stdout(io.StringIO()):
                result = manual.main(["--resume-check", str(check), "--workflow-id", "a", "--check-only"])
            self.assertEqual(result, 0)
            self.assertEqual(load.call_count, 1)
            self.assertEqual(load.call_args.args[0], root / "run-a")
            forbidden.assert_not_called()
            self.assertFalse((manual.PROJECT_ROOT / "runs" / "never-created-by-resume-check").exists())
            load.reset_mock()
            with redirect_stdout(io.StringIO()):
                result = manual.main(["--resume-check", str(check), "--list-workflows"])
            self.assertEqual(result, 0)
            load.assert_not_called()
