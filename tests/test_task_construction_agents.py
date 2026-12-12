"""Offline tests for finder/rubrics adapters; no model or sandbox is started."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from src.agents import task_construction as agents
from src.contracts.models.task_construction.eval.find_reproduction_results import (
    FindReproductionResultsInput,
    FindReproductionResultsResult,
)
from src.contracts.models.task_construction.eval.judge_rubrics import (
    JudgeRubricsConstructionInput,
    JudgeRubricsConstructionResult,
)
from src.contracts.models.task_construction.reproducibility_report_context import (
    ReproducibilityReportContext,
)
from src.runtime.codex_runner import CodexRunControl


class TaskConstructionAgentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.finder_input = FindReproductionResultsInput.model_validate({
            "input_id": "finder-test",
            "task_prompt": {"title": "Example experiment", "objective": "Locate existing results"},
            "workspace_roots": [{"repo_id": "source", "path": "/stage5/source"}],
        })
        self.rubrics_input = JudgeRubricsConstructionInput.model_validate({
            "input_id": "rubrics-test",
            "task_prompt_ref": {"ref": "/private/task_prompt.json"},
            "stage5_result_ref": {"ref": "/private/find_reproduction_results.json"},
            "reference_roots": [{"path": "/stage5/source", "description": "Read-only reference"}],
        })

    def cases(self):
        return (
            (agents.find_reproduction_results, self.finder_input,
             FindReproductionResultsResult, "find_reproduction_results_result.schema.json",
             {"input_id": "finder-test", "result_files": [{
                 "repo_id": "source", "path": "/stage5/source/reproduction/table.csv",
                 "role": "final_result", "scope": "Example summary table",
                 "description": "Entry point for the found result", "selection_basis": "Actual reference in the report",
             }], "issues": [{"scope": "Curve", "description": "Not found", "needed_information": "Curve entry point"}]}),
            (agents.write_judge_rubrics, self.rubrics_input,
             JudgeRubricsConstructionResult, "judge_rubrics_construction_result.schema.json",
             {"input_id": "rubrics-test", "rubrics": None,
              "issues": [{"description": "Reference results still have gaps", "needed_information": "Provide existing artifact entry points"}]}),
        )

    def test_defaults_pass_complete_input_and_return_partial_results(self) -> None:
        for function, request, result_type, schema_name, payload in self.cases():
            with self.subTest(agent=function.__name__):
                before = request.model_dump(mode="json")
                result_file = self.root / "response.json"
                result_file.write_text(json.dumps(payload, ensure_ascii=False))
                with patch.object(agents, "run_codex", return_value=result_file) as runner:
                    result = function(request, self.workspace, self.root / "logs", 120)
                kwargs = runner.call_args.kwargs
                self.assertEqual(runner.call_count, 1)
                self.assertEqual(result, result_type.model_validate(payload))
                self.assertTrue(result.issues)
                self.assertEqual(request.model_dump(mode="json"), before)
                self.assertIn(request.model_dump_json(indent=2), kwargs["prompt"])
                self.assertEqual(kwargs["schema_path"].name, schema_name)
                self.assertTrue(kwargs["schema_path"].is_file())
                self.assertEqual(kwargs["sandbox"], "read-only")
                self.assertTrue(kwargs["skip_git_repo_check"])
                self.assertEqual(kwargs["web_search"], "disabled")
                self.assertEqual(kwargs["model"], "gpt-6-sol")
                self.assertEqual(kwargs["reasoning_effort"], "xhigh")
                self.assertEqual(kwargs["output_validator"](result_file.read_text()), result)
                self.assertIsNone(kwargs["execution"])
                self.assertEqual(list(self.workspace.iterdir()), [])

    def test_overrides_and_borrowed_session_are_forwarded_without_path_remapping(self) -> None:
        prompt_file = self.root / "custom_prompt.md"
        prompt_file.write_text("CUSTOM INSTRUCTIONS")
        schema_file = self.root / "custom_schema.json"
        schema_file.write_text('{"type":"object"}')
        control = CodexRunControl(max_concurrent=1)
        session = object()  # Only tests adapter forwarding; the real runner owns session checks.
        environment = {"EXAMPLE_SETTING": "value"}
        for function, request, _, _, payload in self.cases():
            with self.subTest(agent=function.__name__):
                result_file = self.root / "response.json"
                result_file.write_text(json.dumps(payload))
                with patch.object(agents, "run_codex", return_value=result_file) as runner:
                    function(
                        request, str(self.workspace), str(self.root / "logs"), 17,
                        prompt_path=prompt_file, schema_path=schema_file,
                        model="custom-model", reasoning_effort="high", web_search="cached",
                        run_control=control, profile="custom-profile", codex_bin="guest-codex",
                        env=environment, execution=session,
                    )
                kwargs = runner.call_args.kwargs
                self.assertTrue(kwargs["prompt"].startswith("CUSTOM INSTRUCTIONS"))
                self.assertIn("/stage5/source", kwargs["prompt"])
                self.assertEqual(kwargs["schema_path"], schema_file)
                self.assertEqual(kwargs["workspace"], self.workspace)
                self.assertEqual(kwargs["run_dir"], self.root / "logs")
                self.assertEqual(kwargs["timeout_s"], 17)
                self.assertEqual(kwargs["model"], "custom-model")
                self.assertEqual(kwargs["reasoning_effort"], "high")
                self.assertEqual(kwargs["web_search"], "cached")
                self.assertEqual(kwargs["profile"], "custom-profile")
                self.assertEqual(kwargs["codex_bin"], "guest-codex")
                self.assertIs(kwargs["run_control"], control)
                self.assertIs(kwargs["env"], environment)
                self.assertIs(kwargs["execution"], session)
                self.assertEqual(kwargs["sandbox"], "read-only")

    def test_runner_errors_propagate_without_retry(self) -> None:
        for function, request, _, _, _ in self.cases():
            with self.subTest(agent=function.__name__):
                error = RuntimeError("runner failed")
                with patch.object(agents, "run_codex", side_effect=error) as runner:
                    with self.assertRaises(RuntimeError) as caught:
                        function(request, self.workspace, self.root / "logs", 120)
                self.assertIs(caught.exception, error)
                self.assertEqual(runner.call_count, 1)

    def test_invalid_output_is_not_replaced_by_a_success_result(self) -> None:
        result_file = self.root / "invalid.json"
        result_file.write_text('{"unexpected": true}')
        for function, request, _, _, _ in self.cases():
            with self.subTest(agent=function.__name__):
                with patch.object(agents, "run_codex", return_value=result_file):
                    with self.assertRaises(ValidationError):
                        function(request, self.workspace, self.root / "logs", 120)

    def test_existing_task_prompt_adapter_still_returns_its_result(self) -> None:
        result_file = self.root / "task_prompt_result.json"
        result_file.write_text('{"input_id":"prompt-test","task_prompt":null}')
        with patch.object(agents, "run_codex", return_value=result_file) as runner:
            result = agents.write_eval_task_prompt(
                ReproducibilityReportContext(), self.workspace, self.root / "logs", 120,
                input_id="prompt-test",
            )
        self.assertEqual(result.input_id, "prompt-test")
        self.assertIsNone(result.task_prompt)
        self.assertEqual(runner.call_args.kwargs["schema_path"].name, "eval_task_prompt_result.schema.json")

    def test_real_runner_with_fake_cli_collects_host_result(self) -> None:
        executable = self.root / "fake-codex"
        executable.write_text(
            f"#!{sys.executable}\n"
            "import json, os, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "assert args[args.index('--sandbox') + 1] == 'read-only'\n"
            "schema = json.loads(pathlib.Path(args[args.index('--output-schema') + 1]).read_text())\n"
            "assert schema['title'] == os.environ['EXPECTED_RESULT_TYPE']\n"
            "prompt = sys.stdin.read()\n"
            "assert os.environ['EXPECTED_INPUT_ID'] in prompt\n"
            "destination = pathlib.Path(args[args.index('--output-last-message') + 1])\n"
            "destination.write_text(os.environ['FAKE_RESULT'])\n"
            "print(json.dumps({'type': 'turn.completed'}))\n"
        )
        executable.chmod(0o755)
        for function, request, result_type, _, payload in self.cases():
            with self.subTest(agent=function.__name__):
                logs = self.root / function.__name__
                result = function(
                    request, self.workspace, logs, 10, codex_bin=str(executable),
                    env={"EXPECTED_INPUT_ID": request.input_id,
                         "EXPECTED_RESULT_TYPE": result_type.__name__,
                         "FAKE_RESULT": json.dumps(payload)},
                )
                self.assertEqual(result, result_type.model_validate(payload))
                host_results = list(logs.glob("codex-*/result.json"))
                self.assertEqual(len(host_results), 1)
                self.assertEqual(result_type.model_validate_json(host_results[0].read_text()), result)
                self.assertEqual(list(self.workspace.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
