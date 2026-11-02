"""Config-only path resolution; no materials or model runtime required."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import yaml

from src.config import task_construction as config
from src.config.task_construction_options import TaskRepositoryInput


class TaskConstructionConfigTests(unittest.TestCase):
    def test_batch_merges_shared_runtime_and_resolves_each_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "batch.yaml"
            task = {
                "report_path": "report.json", "workflow_id": "workflow", "task_id": "first",
                "repositories": [{"repo_id": "source", "snapshot_path": "snapshot",
                                  "reference_repository_path": "success"}],
            }
            source.write_text(yaml.safe_dump({
                "inputs": [task, {**task, "task_id": "second", "timeout_s": 20}],
                "runtime": {"timeout_s": 60, "model": "fixture-model", "output_root": "runs/batch"},
            }))
            loaded = config.load_task_construction_batch_config(
                source, project_root=root, output_root="runs/override",
            )
            self.assertEqual(loaded["output_root"], root / "runs/override")
            self.assertEqual([item["task_id"] for item in loaded["inputs"]], ["first", "second"])
            self.assertEqual([item["timeout_s"] for item in loaded["inputs"]], [60, 20])
            for item in loaded["inputs"]:
                self.assertEqual(item["model"], "fixture-model")
                self.assertNotIn("output_root", item)
                self.assertEqual(item["report_path"], root / "report.json")
                self.assertEqual(item["repositories"][0].snapshot_path, root / "snapshot")
            source.write_text(yaml.safe_dump(task))
            single = config.load_task_construction_config(source, project_root=root)
            legacy = config.load_task_construction_batch_config(source, project_root=root)
            self.assertEqual(legacy["inputs"], [single])

    def test_yaml_paths_use_project_root_and_keep_repo_relative_options(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "external-config.yaml"
            source.write_text(yaml.safe_dump({
                "project_root": "project", "report_path": "runs/stage4/report.json",
                "workflow_id": "workflow", "task_id": "task", "run_dir": "runs/task",
                "taskspaces_root": "../taskspaces", "schema_path": "schemas/task.json",
                "prompt_path": "prompts/task.md", "baseline_result_path": None,
                "finder_prompt_path": "prompts/finder.md", "finder_schema_path": "schemas/finder.json",
                "rubrics_prompt_path": "prompts/rubrics.md", "rubrics_schema_path": "schemas/rubrics.json",
                "finder_timeout_s": 25, "rubrics_timeout_s": 80,
                "repositories": [{
                    "repo_id": "source", "snapshot_path": "snapshots/source.tar.gz",
                    "reference_repository_path": "workspaces/success",
                    "candidate_relative_path": "repos/source",
                    "reference_relative_path": "repos/source",
                    "reference_exclude_paths": [".venv"],
                }],
            }))
            with patch.object(config, "_PROJECT_ROOT", root):
                loaded = config.load_task_construction_config("external-config.yaml")
            project = root / "project"
            self.assertEqual(loaded["project_root"], project)
            self.assertEqual(loaded["report_path"], project / "runs/stage4/report.json")
            self.assertEqual(loaded["run_dir"], project / "runs/task")
            self.assertEqual(loaded["taskspaces_root"], root / "taskspaces")
            self.assertEqual(loaded["schema_path"], project / "schemas/task.json")
            self.assertEqual(loaded["prompt_path"], project / "prompts/task.md")
            for key, relative in (("finder_prompt_path", "prompts/finder.md"),
                                  ("finder_schema_path", "schemas/finder.json"),
                                  ("rubrics_prompt_path", "prompts/rubrics.md"),
                                  ("rubrics_schema_path", "schemas/rubrics.json")):
                self.assertEqual(loaded[key], project / relative)
            self.assertEqual(loaded["finder_timeout_s"], 25)
            self.assertEqual(loaded["rubrics_timeout_s"], 80)
            self.assertIsNone(loaded["baseline_result_path"])
            repository = loaded["repositories"][0]
            self.assertIsInstance(repository, TaskRepositoryInput)
            self.assertEqual(repository.snapshot_path, project / "snapshots/source.tar.gz")
            self.assertEqual(repository.reference_repository_path, project / "workspaces/success")
            self.assertEqual(repository.candidate_relative_path, "repos/source")
            self.assertEqual(repository.reference_relative_path, "repos/source")
            self.assertEqual(repository.reference_exclude_paths, [".venv"])
            # Input materials do not exist: loading configuration must not read them.
            self.assertFalse(project.exists())

    def test_explicit_project_root_overrides_yaml_from_another_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "external.yaml"
            absolute_snapshot = root / "snapshot"
            source.write_text(yaml.safe_dump({
                "project_root": "ignored", "report_path": "report.json",
                "workflow_id": "workflow", "task_id": "task",
                "repositories": [{
                    "repo_id": "source", "snapshot_path": str(absolute_snapshot),
                    "reference_repository_path": "success",
                }],
            }))
            project = root / "chosen-project"
            loaded = config.load_task_construction_config(source, project_root=project)
            self.assertEqual(loaded["project_root"], project)
            self.assertEqual(loaded["report_path"], project / "report.json")
            self.assertEqual(loaded["repositories"][0].snapshot_path, absolute_snapshot)
            self.assertEqual(loaded["repositories"][0].reference_repository_path, project / "success")


if __name__ == "__main__":
    unittest.main()
