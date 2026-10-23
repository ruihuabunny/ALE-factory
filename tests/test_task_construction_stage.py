"""Minimal Stage 6 end-to-end assembly tests, without a live model."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

import yaml

from src.contracts.models.task_construction.eval.task_prompt import EvalTaskPromptResult
from src.runtime.codex_runner import CodexRunCancelled, CodexRunError
from src.stages.task_construction import batch
from src.stages.task_construction.eval import eval_construction as stage


class EvalConstructionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / "ALE-factory"
        self.project.mkdir()
        self.original = self.root / "original"
        self.original.mkdir()
        (self.original / "README.md").write_text("Original Discovery repo")
        self.reference = self.root / "successful"
        self.reference.mkdir()
        (self.reference / "repaired.py").write_text("PRIVATE_REFERENCE_MARKER")
        (self.reference / ".gitignore").write_text("outputs/")
        (self.reference / "outputs").mkdir()
        (self.reference / "outputs/result.json").write_text('{"metric": 0.1}')
        self.report = self.root / "report.json"
        self.report.write_text(json.dumps({
            "analysis": {"plan": {
                "sequences": [
                    {"sequence_id": "s1", "milestones": [{
                        "milestone_id": "m1", "objective": "复现实验",
                        "operation": "PRIVATE_REFERENCE_MARKER: run the reference script",
                    }]},
                    {"sequence_id": "not-selected", "milestones": []},
                ],
                "acceptance_criteria": {"large-private-content": "omit from context"},
            }},
        }))
        self.baseline = self.root / "baseline.json"
        self.baseline.write_text('{"summary": "PRIVATE_BASELINE_MARKER"}')
        self.fixture = self.root / "fixture.json"
        self.response = {
            "schema_version": "0.2", "input_id": "fixture-input",
            "task_prompt": {
                "title": "复现实验", "objective": "复现实验并提供支持科学结论的结果。",
                "milestone_sequences": [{
                    "sequence_id": "public-s1", "objective": "获得可信结果",
                    "milestones": [{
                        "milestone_id": "public-m1", "objective": "复现所选实验结果",
                        "completion_criteria": ["结果和依据足以支持所要求的科学结论。"],
                        "depends_on": [],
                    }],
                }],
                "execution_constraints": [],
            },
            "supporting_documents": [{
                "path": "science.md", "description": "科学条件", "content": "公开科学定义",
            }],
            "source_mappings": [{
                "output_pointer": "/task_prompt", "source_refs": [],
                "note": "PRIVATE_LINEAGE_MARKER",
            }],
            "issues": [{
                "description": "PRIVATE_ISSUE_MARKER", "affected_output_pointers": [],
                "source_refs": [], "needed_information": "后续审阅此草案",
            }],
        }
        self.fixture.write_text(json.dumps(self.response, ensure_ascii=False))
        self.fake = self.root / "fake-codex"
        self.fake.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
prompt = sys.stdin.read()
Path(os.environ["CAPTURE_PROMPT"]).write_text(prompt)
response = json.loads(Path(os.environ["FIXTURE_PATH"]).read_text())
identity = json.loads(prompt.split("### 调用身份与 context 来源")[1].split("\x60\x60\x60json\\n")[1].split("\\n\x60\x60\x60")[0])
response["input_id"] = identity["input_id"]
if os.environ.get("FIXTURE_MODE") == "invalid":
    response = {}
args = sys.argv[1:]
Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps(response, ensure_ascii=False))
print(json.dumps({"type":"turn.completed"}))
''')
        self.fake.chmod(0o700)
        self.options = dict(
            report_path=self.report, workflow_id="workflow-1", task_id="task-1",
            repositories=[stage.TaskRepositoryInput("source", self.original, self.reference)],
            sequence_ids=["s1"], project_root=self.project, baseline_result_path=self.baseline,
            timeout_s=15, codex_bin=str(self.fake),
            env={"FIXTURE_PATH": str(self.fixture), "CAPTURE_PROMPT": str(self.root / "prompt.txt")},
        )

    def run_stage(self, **kwargs):
        return stage.run_eval_task_construction(**(self.options | kwargs))

    def test_real_runner_local_taskspace_assembly_and_private_boundary(self):
        before = self.report.read_bytes()
        result = self.run_stage(candidate_instructions=["使用调用方提供的运行环境。"])
        self.assertEqual(result.status, "constructed")
        candidate = result.taskspace_path / "candidate"
        self.assertTrue((candidate / "repos/source/reproduction").is_dir())
        self.assertEqual((candidate / "repos/source/README.md").read_text(), "Original Discovery repo")
        self.assertFalse((candidate / "repos/source/repaired.py").exists())
        self.assertTrue((result.taskspace_path / "verifier/reference/repos/source/outputs/result.json").is_file())
        self.assertTrue((result.taskspace_path / "verifier/reference/reports/baseline_result.json").is_file())
        self.assertEqual((candidate / "documents/science.md").read_text(), "公开科学定义")
        context = json.loads(result.context_path.read_text())
        self.assertEqual(set(context), {"schema_version", "sequence"})
        self.assertEqual([x["sequence_id"] for x in context["sequence"]], ["s1"])
        task = result.task_prompt_path.read_text()
        self.assertIn("repos/source/reproduction/", task)
        self.assertIn("使用调用方提供的运行环境", task)
        self.assertIn("documents/science.md", task)
        self.assertNotIn(str(self.root), task)
        for path in candidate.rglob("*"):
            if path.is_file():
                text = path.read_text()
                self.assertNotIn("PRIVATE_", text)
                self.assertNotIn("source_mappings", text)
                self.assertNotIn("issues", json.loads(text) if path.name == "task_prompt.json" else "")
        private = result.agent_result_path.read_text()
        self.assertIn("PRIVATE_LINEAGE_MARKER", private)
        self.assertEqual(self.report.read_bytes(), before)
        self.assertEqual((self.reference / "repaired.py").read_text(), "PRIVATE_REFERENCE_MARKER")
        self.assertEqual(json.loads(result.manifest_path.read_text())["status"], "constructed")
        self.assertFalse(list(candidate.rglob(".git")))
        self.assertFalse(list(result.taskspace_path.rglob("publication.json")))

    def test_multiple_repositories_and_archive_snapshot(self):
        second_original = self.root / "second"
        second_original.mkdir()
        (second_original / "code.txt").write_text("second repo")
        archive = self.root / "second.tar.gz"
        with tarfile.open(archive, "w:gz") as stream:
            stream.add(second_original, arcname="second-root")
        repositories = [*self.options["repositories"],
                        stage.TaskRepositoryInput("second", archive, self.reference)]
        result = self.run_stage(repositories=repositories)
        self.assertTrue((result.taskspace_path / "candidate/repos/second/code.txt").is_file())
        self.assertTrue((result.taskspace_path / "verifier/reference/repos/second/repaired.py").is_file())
        self.assertIn("repos/second/reproduction/", result.task_prompt_path.read_text())

    def test_null_prompt_retains_private_draft_and_clears_prior_public_task(self):
        first = self.run_stage()
        response = dict(self.response, task_prompt=None)
        self.fixture.write_text(json.dumps(response))
        result = self.run_stage()
        self.assertEqual(result.status, "draft")
        self.assertIsNone(result.task_prompt_path)
        self.assertTrue(result.agent_result_path.is_file())
        self.assertFalse((result.taskspace_path / "candidate/TASK.md").exists())
        self.assertFalse((result.taskspace_path / "candidate/task_prompt.json").exists())
        self.assertFalse((result.taskspace_path / "candidate/documents/science.md").exists())
        self.assertTrue((first.agent_result_path.parent / "TASK.md").is_file())

    def test_runner_failure_retains_materials_and_error(self):
        with self.assertRaises(CodexRunError):
            self.run_stage(env={**self.options["env"], "FIXTURE_MODE": "invalid"})
        task = self.root / "ALE-factory-workspaces/taskspaces/workflow-1/task-1"
        self.assertTrue((task / "candidate/repos/source/README.md").is_file())
        self.assertTrue((task / "verifier/reference/repos/source/repaired.py").is_file())
        manifest = json.loads((task / "construction_manifest.json").read_text())
        self.assertEqual(manifest["status"], "failed")
        self.assertEqual(manifest["error"]["type"], "CodexRunError")
        self.assertFalse((task / "candidate/TASK.md").exists())

    def test_document_traversal_is_rejected_before_public_writes(self):
        response = dict(self.response, supporting_documents=[
            {"path": "../repos/source/README.md", "description": "invalid", "content": "overwrite"},
        ])
        self.fixture.write_text(json.dumps(response))
        with self.assertRaises(ValueError):
            self.run_stage()
        task = self.root / "ALE-factory-workspaces/taskspaces/workflow-1/task-1"
        self.assertEqual((task / "candidate/repos/source/README.md").read_text(), "Original Discovery repo")
        self.assertFalse((task / "candidate/TASK.md").exists())
        self.assertTrue(list((task / "records/construction").rglob("task_prompt_agent_result.json")))

    def test_repository_cannot_overlap_stage_owned_public_files(self):
        source = stage.TaskRepositoryInput(
            "source", self.original, self.reference, candidate_relative_path="documents",
        )
        with self.assertRaises(ValueError):
            self.run_stage(repositories=[source])
        self.assertEqual((self.original / "README.md").read_text(), "Original Discovery repo")

    def test_logs_cannot_write_into_upstream_sources(self):
        before = sorted(path.relative_to(self.reference) for path in self.reference.rglob("*"))
        with self.assertRaises(ValueError):
            self.run_stage(run_dir=self.reference / "agent-logs")
        after = sorted(path.relative_to(self.reference) for path in self.reference.rglob("*"))
        self.assertEqual(before, after)

    def test_cli_entry(self):
        request = dict(self.options)
        request["repositories"] = [{
            "repo_id": "source", "snapshot_path": str(self.original),
            "reference_repository_path": str(self.reference),
        }]
        for key in ("report_path", "project_root", "baseline_result_path"):
            request[key] = str(request[key])
        config = self.root / "task_construction.yaml"
        config.write_text(yaml.safe_dump({
            "project_root": str(self.project),
            "inputs": [request, {**request, "task_id": "task-2"}],
            "runtime": {"output_root": "runs/batch-test"},
        }, allow_unicode=True))
        command = subprocess.run([
            sys.executable, "-m", "src.stages.task_construction.batch", "--config", str(config),
        ], capture_output=True, text=True)
        self.assertEqual(command.returncode, 0, command.stderr)
        output = json.loads(command.stdout)
        self.assertEqual(output["status"], "completed")
        self.assertEqual(output["counts"], {"constructed": 2})
        record = json.loads(Path(output["batch_path"]).read_text())
        self.assertEqual([item["task_id"] for item in record["items"]], ["task-1", "task-2"])
        self.assertNotEqual(record["items"][0]["run_dir"], record["items"][1]["run_dir"])
        for item in record["items"]:
            self.assertTrue(Path(item["task_prompt_path"]).is_file())
            self.assertTrue(Path(item["agent_result_path"]).is_file())

    def test_batch_keeps_failure_and_continues_with_next_task(self):
        bad = {**self.options, "task_id": "missing-source", "repositories": [
            stage.TaskRepositoryInput("source", self.root / "missing-snapshot", self.reference),
        ]}
        result = batch.run_task_construction_batch([bad, self.options], project_root=self.project)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.exit_code, 1)
        self.assertEqual([item["status"] for item in result.items], ["failed", "constructed"])
        self.assertEqual(result.items[0]["error"]["type"], "FileNotFoundError")
        self.assertTrue(Path(result.items[1]["task_prompt_path"]).is_file())
        self.assertEqual(json.loads(result.batch_path.read_text())["counts"], {"failed": 1, "constructed": 1})

    def test_batch_draft_is_not_reported_as_completed(self):
        self.fixture.write_text(json.dumps({**self.response, "task_prompt": None}))
        result = batch.run_task_construction_batch([self.options], project_root=self.project)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.items[0]["status"], "draft")
        self.assertIsNone(result.items[0]["task_prompt_path"])
        self.assertTrue(Path(result.items[0]["agent_result_path"]).is_file())

    def test_batch_cancellation_stops_dispatch_and_records_pending_tasks(self):
        with patch.object(stage, "run_eval_task_construction", side_effect=CodexRunCancelled("cancelled")) as run:
            result = batch.run_task_construction_batch(
                [self.options, {**self.options, "task_id": "task-2"}], project_root=self.project,
            )
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(result.exit_code, 130)
        self.assertEqual([item["status"] for item in result.items], ["cancelled", "cancelled"])
        self.assertEqual(json.loads(result.batch_path.read_text())["status"], "cancelled")

    def test_batch_records_cannot_write_into_upstream_sources(self):
        before = sorted(path.relative_to(self.original) for path in self.original.rglob("*"))
        with self.assertRaisesRegex(ValueError, "Batch records"):
            batch.run_task_construction_batch(
                [self.options], project_root=self.project, output_root=self.original / "batch-logs",
            )
        after = sorted(path.relative_to(self.original) for path in self.original.rglob("*"))
        self.assertEqual(before, after)

    def test_automatic_sandbox_uses_only_task_material_mounts_and_guest_refs(self):
        calls = {}
        class Session:
            def guest_path(self, host):
                return "/guest" + str(host)

        @contextmanager
        def opened(spec, *, state_dir):
            calls["spec"] = spec
            calls["state_dir"] = state_dir
            try:
                yield Session()
            finally:
                calls["closed"] = True

        def writer(context, **kwargs):
            calls["writer"] = kwargs
            return EvalTaskPromptResult.model_validate(self.response)

        with patch("src.sandbox.runner.sandbox_session", side_effect=opened), \
             patch.object(stage, "write_eval_task_prompt", side_effect=writer):
            result = self.run_stage(sandbox_template="fixture-template:latest")
        self.assertTrue(calls["closed"])
        spec = calls["spec"]
        self.assertEqual(len(spec.mounts), 2)
        self.assertTrue(all(m.mode == "ro" for m in spec.mounts))
        self.assertTrue(all(m.host_path.is_relative_to(result.taskspace_path) for m in spec.mounts))
        self.assertTrue(calls["writer"]["context_ref"].startswith("/guest"))
        self.assertTrue(calls["writer"]["material_context"]["repositories"][0]["private_reference_repository"].startswith("/guest"))
        self.assertNotIn("/guest", result.task_prompt_path.read_text())
        self.assertTrue(all(not m.host_path.is_relative_to(self.project) for m in spec.mounts))


if __name__ == "__main__":
    unittest.main()
