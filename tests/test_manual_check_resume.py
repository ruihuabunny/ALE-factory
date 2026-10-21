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
