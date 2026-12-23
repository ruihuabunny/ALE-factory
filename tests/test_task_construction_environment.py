"""Offline subprocess tests for the parallel inline environment branch."""

import json
from pathlib import Path
import time
import tomllib
import unittest
from unittest.mock import patch

import yaml

import test_task_construction_stage as existing
from src.agents import task_construction as agents
from src.config.task_construction import load_task_construction_config
from src.contracts.models.task_construction.env_inspection_context import EnvInspectionContext
from src.contracts.models.task_construction.harbor_env_requirement import HarborEnvRequirementResult
from src.runtime.codex_runner import CodexRunControl, CodexRunError
from src.runtime.codex_runner import _prepare_codex_output_schema
from src.stages.task_construction.eval import eval_construction as stage
from src.stages.task_construction import batch


class EnvironmentBranchTests(unittest.TestCase):
    def setUp(self):
        self.fixture = existing.EvalConstructionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        self.inspection = f.root / "inspection.json"
        self.payload = {"schema_version": "0.3", "inspection_status": "partial",
                        "inspections": [], "unknown_field": {"preserve": "  whole JSON  "}}
        self.inspection.write_text(json.dumps(self.payload))
        self.response = {
            "files": [{"path": "Dockerfile", "content": "FROM python:3.12-slim\n", "executable": False},
                      {"path": "setup/install.sh", "content": "#!/bin/sh\n  echo ready\n", "executable": True}],
            "copy_files": [], "environment_config": (
                '[environment]\ncpus = 24\nmemory_mb = 8192\n'
                'allowed_hosts = ["token.gurobi.com"]\n'
                '[environment.env]\nTOKEN = "${TOKEN}"\n'
            ),
            "issues": [], "summary": "Recipe only; not built.",
        }
        self.environment_fixture = f.root / "environment-response.json"
        self.environment_fixture.write_text(json.dumps(self.response))
        source = f.fake.read_text().replace(
            'else:\n    raise AssertionError(kind)',
            'elif kind == "HarborEnvRequirementResult":\n'
            '    if mode == "environment-fail":\n        sys.exit(9)\n'
            '    response = json.loads(Path(os.environ["ENVIRONMENT_FIXTURE"]).read_text())\n'
            'else:\n    raise AssertionError(kind)',
        )
        # Real subprocess barrier: serial scheduling cannot satisfy this handshake.
        source = source.replace('kind = schema["title"]', 'kind = schema["title"]\n' +
            'if os.environ.get("BARRIER_ROOT") and kind in ("EvalTaskPromptResult", "HarborEnvRequirementResult"):\n'
            '    import time\n'
            '    root = Path(os.environ["BARRIER_ROOT"])\n'
            '    (root / kind).touch()\n'
            '    other = "HarborEnvRequirementResult" if kind == "EvalTaskPromptResult" else "EvalTaskPromptResult"\n'
            '    deadline = time.monotonic() + 4\n'
            '    while not (root / other).exists():\n'
            '        assert time.monotonic() < deadline, "Branches did not overlap"\n'
            '        time.sleep(0.01)\n'
            'if os.environ.get("BLOCK_ENV") and kind == "HarborEnvRequirementResult":\n'
            '    import time\n'
            '    Path(os.environ["BLOCK_ENV"]).touch()\n'
            '    while True: time.sleep(0.01)')
        f.fake.write_text(source)

    def run_stage(self, **options):
        environment = self.fixture.options["env"] | {"ENVIRONMENT_FIXTURE": str(self.environment_fixture)}
        environment.update(options.pop("env", {}))
        return self.fixture.run_stage(env_inspection_path=self.inspection, env=environment, **options)

    def test_real_parallel_calls_and_host_environment_outputs(self):
        result = self.run_stage(env={"BARRIER_ROOT": str(self.fixture.root)})
        self.assertEqual(result.status, "constructed")
        order = (self.fixture.root / "call_order.txt").read_text().splitlines()
        self.assertEqual([name for name in order if name != "HarborEnvRequirementResult"],
                         ["EvalTaskPromptResult", "FindReproductionResultsResult", "JudgeRubricsConstructionResult"])
        self.assertEqual(order.count("HarborEnvRequirementResult"), 1)
        self.assertEqual((result.environment_path / "setup/install.sh").read_text(), "#!/bin/sh\n  echo ready\n")
        self.assertEqual((result.environment_path / "setup/install.sh").stat().st_mode & 0o777, 0o755)
        self.assertIn("[environment]", result.task_config_path.read_text())
        self.assertEqual(tomllib.loads(result.task_config_path.read_text())["environment"],
                         tomllib.loads(self.response["environment_config"])["environment"])
        self.assertEqual(json.loads(result.environment_result_path.read_text()), result.environment_result.model_dump(mode="json"))
        context = json.loads((result.environment_result_path.parent / "context.json").read_text())
        self.assertEqual(context["env_inspection_result"], self.payload)
        self.assertIsNone(context["env_build_result"])
        self.assertFalse((result.taskspace_path / "candidate/environment").exists())
        manifest = json.loads(result.manifest_path.read_text())
        self.assertEqual(manifest["environment_status"], "collected")
        runner = json.loads(next((result.run_dir / "calls/environment").glob("codex-*/run.json")).read_text())
        self.assertEqual(runner["status"], "completed")

    def test_agent_uses_only_inline_context_and_local_execution(self):
        path = self.fixture.root / "agent-result.json"
        path.write_text(json.dumps(self.response))
        context = EnvInspectionContext(env_inspection_result=self.payload)
        with patch.object(agents, "run_codex", return_value=path) as runner:
            result = agents.collect_env_requirement_as_harbor(context, self.fixture.root, self.fixture.root / "logs", 10)
        self.assertIsInstance(result, HarborEnvRequirementResult)
        options = runner.call_args.kwargs
        self.assertIsNone(options["execution"])
        self.assertEqual(options["web_search"], "disabled")
        supplied = json.loads(options["prompt"].split("### EnvInspectionContext")[1].split("```json\n")[1].split("\n```")[0])
        self.assertEqual(supplied, context.model_dump(mode="json"))

    def test_environment_failure_retains_finished_serial_results(self):
        with self.assertRaises(CodexRunError):
            self.run_stage(env={"FIXTURE_MODE": "environment-fail"})
        task = self.fixture.project.parent / "paper2ale-anon-workspaces/taskspaces/workflow-1/task-1"
        self.assertTrue((task / "candidate/TASK.md").exists())
        self.assertTrue((task / "verifier/judge_rubrics.json").exists())
        manifest = json.loads((task / "construction_manifest.json").read_text())
        self.assertEqual(manifest["status"], "failed")
        self.assertEqual(manifest["environment_status"], "failed")

    def test_serial_failure_cancels_environment_without_cancelling_parent(self):
        marker = self.fixture.root / "environment-started"
        parent = CodexRunControl(2)
        error = RuntimeError("serial failure")
        def fail(*args, **kwargs):
            deadline = time.monotonic() + 4
            while not marker.exists():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            raise error
        started = time.monotonic()
        with patch.object(stage, "write_eval_task_prompt", side_effect=fail):
            with self.assertRaises(RuntimeError) as caught:
                self.run_stage(run_control=parent, env={"BLOCK_ENV": str(marker)})
        self.assertIs(caught.exception, error)
        self.assertLess(time.monotonic() - started, 4)
        parent.raise_if_cancelled()
        records = list((self.fixture.project / "runs/task_construction").rglob("calls/environment/codex-*/run.json"))
        self.assertEqual(len(records), 1)
        self.assertEqual(json.loads(records[0].read_text())["status"], "cancelled")

    def test_retry_removes_old_managed_files_and_preserves_other_toml(self):
        result = self.run_stage()
        result.task_config_path.write_text(result.task_config_path.read_text() + "\n[verifier]\ntimeout_sec = 321\n")
        self.response["files"] = self.response["files"][:1]
        self.environment_fixture.write_text(json.dumps(self.response))
        result = self.run_stage()
        self.assertFalse((result.environment_path / "setup/install.sh").exists())
        self.assertEqual(tomllib.loads(result.task_config_path.read_text())["verifier"], {"timeout_sec": 321})

    def test_bad_output_path_is_not_written_and_raw_result_is_retained(self):
        self.response["files"][0]["path"] = "../escape"
        self.environment_fixture.write_text(json.dumps(self.response))
        with self.assertRaises(ValueError):
            self.run_stage()
        task = self.fixture.project.parent / "paper2ale-anon-workspaces/taskspaces/workflow-1/task-1"
        self.assertFalse((task / "escape").exists())
        self.assertTrue(list(task.glob("records/construction/*/environment/agent_result.json")))

    def test_copy_requests_stay_private_and_are_not_followed(self):
        self.response["copy_files"] = [{"source": str(self.fixture.reference / "repaired.py"), "path": "private.py"}]
        self.environment_fixture.write_text(json.dumps(self.response))
        result = self.run_stage()
        self.assertEqual(result.status, "draft")
        self.assertFalse((result.environment_path / "private.py").exists())

    def test_loader_resolves_new_paths_without_reading_materials(self):
        config = self.fixture.root / "env.yaml"
        config.write_text(yaml.safe_dump({
            "report_path": "report.json", "workflow_id": "wf", "task_id": "task",
            "repositories": [{"repo_id": "source", "snapshot_path": "source", "reference_repository_path": "reference"}],
            "env_inspection_path": "runs/inspection.json", "env_build_path": "runs/build.json",
            "env_requirement_prompt_path": "prompts/env.md", "env_requirement_schema_path": "schemas/env.json",
            "env_requirement_options": {"base_image": "example:tag"},
        }))
        result = load_task_construction_config(config, project_root=self.fixture.project)
        for field, relative in (("env_inspection_path", "runs/inspection.json"), ("env_build_path", "runs/build.json"),
                                ("env_requirement_prompt_path", "prompts/env.md"), ("env_requirement_schema_path", "schemas/env.json")):
            self.assertEqual(result[field], self.fixture.project / relative)
        self.assertEqual(result["env_requirement_options"], {"base_image": "example:tag"})

    def test_batch_index_includes_environment_outputs(self):
        options = self.fixture.options | {
            "env_inspection_path": self.inspection,
            "env": self.fixture.options["env"] | {"ENVIRONMENT_FIXTURE": str(self.environment_fixture)},
        }
        result = batch.run_task_construction_batch([options], project_root=self.fixture.project)
        self.assertEqual(result.status, "completed")
        for key in ("environment_path", "environment_result_path", "task_config_path"):
            self.assertTrue(Path(result.items[0][key]).exists())

    def test_actual_prepared_schema_contains_no_open_objects(self):
        schema = HarborEnvRequirementResult.model_json_schema()
        _prepare_codex_output_schema(schema)

        def check(node, path="schema"):
            if not isinstance(node, dict):
                return
            if node.get("type") == "object":
                self.assertIn("properties", node, path)
                self.assertIs(node.get("additionalProperties"), False, path)
                self.assertEqual(set(node["required"]), set(node["properties"]), path)
            for key in ("properties", "$defs"):
                for name, child in node.get(key, {}).items():
                    check(child, f"{path}.{key}.{name}")
            check(node.get("items"), path + ".items")
            for key in ("anyOf", "allOf", "oneOf"):
                for index, child in enumerate(node.get(key, [])):
                    check(child, f"{path}.{key}[{index}]")

        check(schema)
        self.assertEqual(schema["properties"]["environment_config"]["type"], "string")
        exported = json.loads((Path(agents.__file__).resolve().parents[2] /
            "schemas/task_construction/harbor_env_requirement_result.schema.json").read_text())
        _prepare_codex_output_schema(exported)
        self.assertEqual(exported, schema)

    def test_extra_toml_section_cannot_overwrite_verifier(self):
        result = self.run_stage()
        before = result.task_config_path.read_bytes()
        self.response["environment_config"] = "[environment]\ncpus = 2\n[verifier]\ntimeout_sec = 0\n"
        self.environment_fixture.write_text(json.dumps(self.response))
        with self.assertRaisesRegex(ValueError, "only a TOML"):
            self.run_stage()
        self.assertEqual(result.task_config_path.read_bytes(), before)

    def test_invalid_toml_retains_raw_result_without_replacing_config(self):
        result = self.run_stage()
        before = result.task_config_path.read_bytes()
        self.response["environment_config"] = "[environment\n"
        self.environment_fixture.write_text(json.dumps(self.response))
        with self.assertRaises(tomllib.TOMLDecodeError):
            self.run_stage()
        self.assertEqual(result.task_config_path.read_bytes(), before)
        responses = [json.loads(path.read_text()) for path in result.taskspace_path.glob(
            "records/construction/*/environment/agent_result.json")]
        self.assertTrue(any(row["environment_config"] == "[environment\n" for row in responses))


if __name__ == "__main__":
    unittest.main()
