"""Bound repo roots reach Codex without granting their common parent write access."""
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pydantic import BaseModel

from src.agents import env_building_and_baseline_reproduction as agent
from src.contracts.validation.env_building_and_baseline_reproduction.common import validate_call_files
from src.runtime.codex_runner import run_codex


class Marker(BaseModel):
    ok: bool


class MultiRepoAgentFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="baseline-multi-files-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.factory = self.root / "factory"
        self.factory.mkdir()
        self.prompt = self.factory / "prompt.md"
        self.prompt.write_text("Return the fixed marker.")
        self.schema = self.factory / "schema.json"
        self.schema.write_text(json.dumps(Marker.model_json_schema(mode="validation")))
        self.bindings, self.rows = [], []
        for index in range(2):
            workspace = self.root / "workspaces" / str(index)
            (workspace / "repo").mkdir(parents=True)
            snapshot = self.root / "snapshots" / str(index)
            snapshot.mkdir(parents=True)
            repository = dict(source_id=f"source-{index}", commit_sha=str(index) * 40,
                              snapshot_ref=str(snapshot))
            binding = dict(workspace_id=f"workspace-{index}", workspace_ref=str(workspace),
                source_id=repository["source_id"], source_commit_sha=repository["commit_sha"],
                source_snapshot_ref=repository["snapshot_ref"], parent_state_ref=None)
            self.bindings.append(dict(repository=repository, workspace=binding))
            self.rows.append(dict(repository=repository, workspace_id=binding["workspace_id"],
                                  workspace_root=str(workspace), snapshot_root=str(snapshot)))
        self.access = dict(snapshot_root=self.rows[0]["snapshot_root"], repository_runtime=self.rows)
        self.workspace = Path(self.rows[0]["workspace_root"])
        self.second = Path(self.rows[1]["workspace_root"])

    def check(self, **changes):
        kwargs = dict(runtime_context=self.access, workspace_binding=self.bindings[0]["workspace"],
            writable=True, workspace=self.workspace, run_dir=self.root / "logs",
            project_root=self.factory, prompt_path=self.prompt, schema_path=self.schema,
            output_model=Marker, repository_bindings=self.bindings,
            selected_repositories=[item["repository"] for item in self.bindings])
        kwargs.update(changes)
        return validate_call_files(**kwargs)

    def test_exact_roots_and_per_repo_entrypoints(self):
        access = self.check()[2]
        self.assertEqual(access["writable_roots"], [str(self.workspace), str(self.second)])
        self.assertEqual(access["repository_runtime"][1]["default_python_argv_prefix"],
                         [str(self.second / "repo/.venv/bin/python")])
        self.assertNotIn("writable_roots", self.access)
        self.assertNotIn("default_python_argv_prefix", self.rows[1])

    def test_only_selected_repository_gets_write_access(self):
        access = self.check(workspace=self.second,
            selected_repositories=[self.bindings[1]["repository"]])[2]
        self.assertEqual(access["writable_roots"], [str(self.second)])
        with self.assertRaisesRegex(ValueError, "selected bound"):
            self.check(selected_repositories=[self.bindings[1]["repository"]])

    def test_read_only_never_grants_extra_write_roots(self):
        self.assertEqual(self.check(writable=False)[2]["writable_roots"], [])

    def remove_secondary_workspace(self):
        (self.second / "repo").rmdir()
        self.second.rmdir()

    def test_readonly_call_keeps_saved_bindings_when_secondary_workspace_is_missing(self):
        self.remove_secondary_workspace()
        neutral = self.root / "readonly-runtime"
        neutral.mkdir()
        access = self.check(writable=False, workspace=neutral)[2]
        self.assertEqual(access["writable_roots"], [])
        self.assertEqual(access["repository_runtime"][1]["workspace_root"], str(self.second))
        self.assertFalse(access["repository_runtime"][1]["workspace_available"])

    def test_selected_anchor_can_run_when_unselected_secondary_workspace_is_missing(self):
        self.remove_secondary_workspace()
        access = self.check(selected_repositories=[self.bindings[0]["repository"]])[2]
        self.assertEqual(access["writable_roots"], [str(self.workspace)])
        self.assertFalse(access["repository_runtime"][1]["workspace_available"])

    def test_selected_missing_workspace_cannot_receive_write_access(self):
        self.remove_secondary_workspace()
        with self.assertRaises(NotADirectoryError):
            self.check()

    def test_missing_anchor_still_allows_selected_secondary(self):
        self.bindings[0]["workspace"] = None
        self.rows[0].update(workspace_id=None, workspace_root=None)
        access = self.check(workspace=self.second)[2]
        self.assertEqual(access["writable_roots"], [str(self.second)])

    def test_rejects_common_parent_and_forged_runtime_workspace(self):
        with self.assertRaisesRegex(ValueError, "selected bound"):
            self.check(workspace=self.workspace.parent)
        for replacement in [str(self.factory), str(self.workspace)]:
            access = deepcopy(self.access)
            access["repository_runtime"][1]["workspace_root"] = replacement
            with self.assertRaisesRegex(ValueError, "WorkspaceRef"):
                self.check(runtime_context=access)

    def test_rejects_unbound_repository_and_runtime_write_authorization(self):
        access = deepcopy(self.access)
        access["repository_runtime"][1]["repository"]["source_id"] = "unbound"
        with self.assertRaisesRegex(ValueError, "unbound"):
            self.check(runtime_context=access)
        with self.assertRaisesRegex(ValueError, "derived"):
            self.check(runtime_context={**self.access, "writable_roots": [str(self.root)]})

    def test_all_snapshots_protected_even_unselected_repository(self):
        snapshot = self.second / "source-copy"
        snapshot.mkdir()
        self.bindings[1]["repository"]["snapshot_ref"] = str(snapshot)
        self.rows[1]["snapshot_root"] = str(snapshot)
        with self.assertRaisesRegex(ValueError, "all snapshots"):
            self.check(selected_repositories=[self.bindings[0]["repository"]])

    def test_stage_may_relocate_snapshot_while_both_locations_stay_protected(self):
        mapped = self.root / "mapped-secondary-snapshot"
        mapped.mkdir()
        self.rows[1]["snapshot_root"] = str(mapped)
        self.assertEqual(self.check()[2]["repository_runtime"][1]["snapshot_root"], str(mapped))
        # A mapping outside the workspace cannot hide the original protected path.
        self.bindings[1]["repository"]["snapshot_ref"] = str(self.second / "original-snapshot")
        with self.assertRaisesRegex(ValueError, "all snapshots"):
            self.check(writable=False)

    def test_readonly_also_rejects_malformed_secondary_workspace_binding(self):
        self.rows[1]["workspace_root"] = str(self.workspace)
        with self.assertRaisesRegex(ValueError, "WorkspaceRef"):
            self.check(writable=False)

    def test_rejects_repository_symlink_escape(self):
        repo = self.second / "repo"
        repo.rmdir()
        repo.symlink_to(self.factory, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlinks"):
            self.check()

    def test_agent_passes_only_extra_bound_root_to_runner(self):
        def fake_run(**kwargs):
            self.assertEqual(kwargs["workspace"], self.workspace)
            self.assertEqual(kwargs["writable_roots"], [self.second])
            self.assertEqual(kwargs["sandbox"], "workspace-write")
            self.assertIn('"repository_bindings"', kwargs["prompt"])
            kwargs["output_validator"]('{"ok":true}')
            return self.root / "unused.json"
        with patch.object(agent, "_PROJECT_ROOT", self.factory), patch.object(agent, "run_codex", fake_run):
            result = agent._run_agent(prompt_path=self.prompt, schema_path=self.schema,
                output_model=Marker, sections=[], expected_bindings={}, runtime_context=self.access,
                workspace_binding=self.bindings[0]["workspace"], writable=True,
                repository_bindings=self.bindings,
                selected_repositories=[item["repository"] for item in self.bindings],
                workspace=self.workspace, run_dir=self.root / "logs", timeout_s=1,
                model=None, reasoning_effort=None, web_search="disabled", run_control=None,
                profile=None, codex_bin="unused", env=None, output_check=None)
        self.assertTrue(result.ok)

    def test_runner_emits_repeated_add_dir_and_retains_workspace_write(self):
        cli = self.root / "offline-codex"
        cli.write_text(f"#!{sys.executable}\n" + '''import json, sys
from pathlib import Path
Path(sys.argv[sys.argv.index('--output-last-message') + 1]).write_text(json.dumps({'argv': sys.argv}))
print(json.dumps({'type': 'turn.completed'}))
''')
        cli.chmod(0o755)
        third = self.root / "third"
        third.mkdir()
        result = run_codex("offline", self.schema, self.workspace, self.root / "logs", 3,
            sandbox="workspace-write", writable_roots=[self.second, third], codex_bin=str(cli))
        argv = json.loads(result.read_text())["argv"]
        self.assertEqual([argv[index + 1] for index, value in enumerate(argv) if value == "--add-dir"],
                         [str(self.second), str(third)])
        self.assertEqual(argv[argv.index("--sandbox") + 1], "workspace-write")
        self.assertNotIn(str(self.root), argv)
        metadata = json.loads((result.parent / "run.json").read_text())
        self.assertEqual(metadata["writable_roots"], [str(self.second), str(third)])

    def test_runner_rejects_extra_write_roots_for_readonly_calls(self):
        with self.assertRaisesRegex(ValueError, "workspace-write"):
            run_codex("offline", self.schema, self.workspace, self.root / "logs", 1,
                writable_roots=[self.second], codex_bin="unused")

    def test_runner_rejects_ancestor_as_extra_write_root(self):
        with self.assertRaisesRegex(ValueError, "disjoint"):
            run_codex("offline", self.schema, self.workspace, self.root / "logs", 1,
                sandbox="workspace-write", writable_roots=[self.workspace.parent], codex_bin="unused")


if __name__ == "__main__":
    unittest.main()
