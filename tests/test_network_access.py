"""Network option regression checks; no real Codex/API/network calls.

Run from the repository root:
    python -m unittest discover -s tests -p test_network_access.py -v
"""
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.agents import env_building_and_baseline_reproduction as agents
from src.config.baseline_options import EnvironmentAgentOptions, WORKER_ACTIONS
from src.config.config_loader import (
    baseline_runtime_snapshot, load_baseline_reproduction_config,
    read_config_mapping, resolve_baseline_runtime,
)
from src.runtime.codex_runner import run_codex


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "configs/_shared/baseline_reproduction.yaml"


class NetworkAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        self.logs = self.root / "logs"
        self.schema = self.root / "schema.json"
        self.schema.write_text('{"type":"object","properties":{}}')
        # A real subprocess records argv, consumes stdin and emits a valid turn.
        self.cli = self.root / "fake-codex"
        self.cli.write_text(
            f"#!{sys.executable}\n"
            "import json, pathlib, sys\n"
            "args = sys.argv[1:]\n"
            "sys.stdin.read()\n"
            "out = pathlib.Path(args[args.index('--output-last-message') + 1])\n"
            "out.write_text(json.dumps({'argv': args}))\n"
            "print(json.dumps({'type': 'turn.completed'}))\n"
        )
        self.cli.chmod(0o700)

    def run_cli(self, **overrides):
        kwargs = dict(prompt="test", schema_path=self.schema, workspace=self.workspace,
                      run_dir=self.logs, timeout_s=5, codex_bin=str(self.cli),
                      model=None, reasoning_effort=None)
        kwargs.update(overrides)
        result = run_codex(**kwargs)
        return (json.loads(result.read_text())["argv"],
                json.loads((result.parent / "run.json").read_text()))

    def assert_network_flag(self, argv, enabled):
        overrides = [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == "-c"]
        network = [arg for arg in overrides if arg.startswith("sandbox_workspace_write.network_access=")]
        self.assertEqual(network, [f"sandbox_workspace_write.network_access={json.dumps(enabled)}"])
        self.assertEqual(argv[-1], "-")
        self.assertIn('approval_policy="never"', overrides)

    def test_runner_network_and_search_are_independent(self):
        for enabled in (False, True):
            for search in ("disabled", "cached", "live"):
                with self.subTest(network=enabled, search=search):
                    argv, receipt = self.run_cli(sandbox="workspace-write",
                        network_access=enabled, web_search=search, profile="test-profile")
                    self.assert_network_flag(argv, enabled)
                    self.assertIn(f'web_search="{search}"', argv)
                    self.assertEqual(argv[argv.index("--sandbox") + 1], "workspace-write")
                    self.assertIs(receipt["network_access"], enabled)
                    self.assertEqual(receipt["status"], "completed")

    def test_runner_default_and_read_only(self):
        argv, receipt = self.run_cli(sandbox="workspace-write")
        self.assert_network_flag(argv, False)
        argv, receipt = self.run_cli()
        self.assertIs(receipt["network_access"], False)
        self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
        self.assertFalse(any("sandbox_workspace_write.network_access" in arg for arg in argv))

    def test_runner_rejects_invalid_options_before_process_launch(self):
        with patch("src.runtime.codex_runner.subprocess.Popen") as launch:
            for value in ("false", "true", None, 0, 1):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "boolean"):
                    self.run_cli(sandbox="workspace-write", network_access=value)
            with self.assertRaisesRegex(ValueError, "requires workspace-write"):
                self.run_cli(network_access=True)
            launch.assert_not_called()

    def test_config_defaults_overrides_and_snapshot(self):
        original = read_config_mapping(CONFIG)["runtime"]
        legacy = deepcopy(original)
        for role in ("inspection", "build", "router", "finalise"):
            legacy[role].pop("network_access")
        for settings in legacy["workers"].values():
            settings.pop("network_access")
        resolved = resolve_baseline_runtime(legacy)
        self.assertIs(resolved.build.network_access, False)
        self.assertTrue(all(not value.network_access for value in resolved.workers.values()))
        resolved = load_baseline_reproduction_config(CONFIG)
        snapshot = baseline_runtime_snapshot(resolved)["agents"]
        for role in ("inspection", "router", "finalise"):
            self.assertIs(snapshot[role]["network_access"], False)
        self.assertIs(snapshot["build"]["network_access"], True)
        for settings in snapshot["workers"].values():
            self.assertIs(settings["network_access"], True)
        overridden = load_baseline_reproduction_config(CONFIG, runtime_overrides={
            "build": {"network_access": False},
            "workers": {"repair_sequence": {"network_access": False}},
        })
        self.assertIs(overridden.build.arguments("build_environment")["network_access"], False)
        self.assertIs(overridden.workers["repair_sequence"].arguments("repair_sequence", 10)["network_access"], False)
        self.assertIs(overridden.workers["reproduce_sequence"].network_access, True)
        # EnvironmentAgentOptions predates keyword-only role options.
        positional = EnvironmentAgentOptions(5, None, None, "live", "profile", "codex", {"KEY": "value"})
        self.assertEqual(positional.profile, "profile")
        self.assertEqual(positional.env, {"KEY": "value"})
        self.assertIs(positional.network_access, False)

    def test_config_rejects_non_boolean_and_read_only_enablement(self):
        for value in ("false", "true", None, 0, 1):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "boolean"):
                load_baseline_reproduction_config(CONFIG, runtime_overrides={"build": {"network_access": value}})
        for role in ("inspection", "router", "finalise"):
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "read-only"):
                load_baseline_reproduction_config(CONFIG, runtime_overrides={role: {"network_access": True}})

    def test_config_to_all_writable_agents_to_real_runner(self):
        # Isolate unrelated business validation; execute real option conversion,
        # public adapters, prompt assembly, runner and subprocess argv handling.
        repo = {key: "test" for key in agents.WorkspaceRepositoryRef.model_fields}
        fixed = {"sequence_ids": ["seq"], "reference_criteria_refs": {"seq": []}}
        context = {"repositories": [repo], "sequence_repository_bindings": [
            {"sequence_id": "seq", "repositories": [repo]}]}
        history = {"resume": {"workspace": {"repositories": [repo]}}}
        inspection = {"scope": repo}
        build_task = {"workspace": {"repositories": [repo]}}
        worker_task = {"sequence_ids": ["seq"]}
        with ExitStack() as stack:
            stack.enter_context(patch.object(agents, "validate_call_files", return_value=(
                self.workspace, self.logs, {}, self.root, "Instructions", self.schema)))
            stack.enter_context(patch.object(agents, "make_output_validator", return_value=json.loads))
            stack.enter_context(patch.object(agents, "prepare_build_call", return_value=(build_task, inspection, {})))
            stack.enter_context(patch.object(agents, "prepare_worker_call", return_value=(
                fixed, context, {}, history, worker_task, None, {})))
            stack.enter_context(patch.object(agents, "make_build_output_check", return_value=None))
            stack.enter_context(patch.object(agents, "make_reproduction_output_check", return_value=None))
            for enabled in (False, True):
                options = load_baseline_reproduction_config(CONFIG, runtime_overrides={
                    "build": {"network_access": enabled, "codex_bin": str(self.cli), "web_search": "disabled"},
                    "workers": {role: {"network_access": enabled, "codex_bin": str(self.cli),
                                       "web_search": "disabled"} for role in WORKER_ACTIONS},
                })
                common = dict(runtime_context={}, workspace=self.workspace, run_dir=self.logs)
                result = agents.build_environment(inspection_result={}, request={}, **common,
                    **options.build.arguments("build_environment"))
                self.assert_network_flag(result["argv"], enabled)
                for role in WORKER_ACTIONS:
                    with self.subTest(network=enabled, role=role):
                        result = getattr(agents, role)(stage_input={}, reproduction_context={},
                            env_build_result={}, history_context={}, request={}, **common,
                            **options.workers[role].arguments(role, 5))
                        self.assert_network_flag(result["argv"], enabled)


if __name__ == "__main__":
    unittest.main()
