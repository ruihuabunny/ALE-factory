"""Exercise the per-target C continuation with recorded inputs and offline agents."""

from hashlib import sha256
from importlib.util import find_spec
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import yaml

import test_task_construction_environment as fixtures


PROJECT = Path(__file__).resolve().parents[1]


def document(path, value):
    data = json.dumps(value).encode()
    path.write_bytes(data)
    return {"ref": str(path), "sha256": sha256(data).hexdigest()}


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        environment = fixtures.EnvironmentBranchTests()
        environment.setUp()
        self.addCleanup(environment.doCleanups)
        f = self.fixture = environment.fixture
        document(environment.environment_fixture, dict(environment.response, environment_config="[environment]\ncpus=2\n"))
        entry = f.project / "configs/ablation/demo/C-generated"
        entry.mkdir(parents=True)
        self.launcher = entry / "c_task_construction.sh"
        self.launcher.symlink_to(PROJECT / "configs/ablation/c_task_construction.sh")
        (f.project / ".venv").symlink_to(sys.prefix)
        self.preset = entry.parent / "harbor.yaml"
        (entry.parent / "ab.env").write_text("HARBOR_CONFIG=configs/ablation/demo/harbor.yaml\n")
        self.check = f.project / "runs/ablation/demo/C/check-one"
        self.check.mkdir(parents=True)
        (entry / "first_five_stages.yaml").write_text("manual_check: {output_root: runs/ablation/demo/C}")
        (entry.parent / "c.yaml").write_text("c_target: {workflow_id: workflow-1, source_id: repo-a}")
        self.template = entry.parent / "c_task_construction.yaml"
        self.config = {"inputs": [{"task_id": "demo-C", "repositories": [{"repo_id": "source"}]}],
                       "runtime": {"output_root": "runs/ablation/demo/C/task_construction", "taskspaces_root": "../tasks",
                                   "timeout_s": 15, "codex_bin": str(f.fake),
                                   "env": dict(f.options["env"], ENVIRONMENT_FIXTURE=str(environment.environment_fixture))}}
        self.template.write_text(yaml.safe_dump(self.config))
        self.export = {"output_root": str(f.project / "exports"), "verifier_base_image": "python:3.12",
                       "manifests": [str(f.root / "unrelated.json")]}
        self.preset.write_text(yaml.safe_dump(self.export))
        report = document(f.report, {**json.loads(f.report.read_bytes()), "input": {"source_id": "repo-a"}})
        inspection = document(environment.inspection, environment.payload)
        build = document(f.root / "build.json", {"inspection_ref": inspection})
        state = document(f.root / "checkpoint.json", {"repositories": [{"repo_id": "source", "git": None}]})
        workspace = f.root / "workspace"
        workspace.mkdir()
        f.reference.rename(workspace / "source")
        self.baseline = document(f.baseline, {
            "reproduction_id": "r1", "env_build_ref": build, "summary": "scientific result unknown",
            "output_state_ref": {"manifest_ref": state["ref"], "manifest_sha256": state["sha256"]},
            "workspace": {"workflow": {"workflow_id": "workflow-1"}, "workspace_ref": str(workspace),
                          "repositories": [{"repo_id": "source", "repo_path": "source", "snapshot_ref": str(f.original)}]}})
        batch = document(self.check / "batch.json", {"items": [
            {"workflow_id": "workflow-1", "source_report_ref": report, "result_ref": self.baseline,
             "sequence_ids": ["s1"], "reproduction_id": "r1", "status": "unknown"}]})
        document(self.check / "manual_check.json", {"status": "incomplete", "baseline_batch": batch["ref"]})

    def launch(self, *args):
        return subprocess.run([self.launcher, *args], cwd=self.fixture.root,
                              env=dict(os.environ, PYTHONPATH=str(PROJECT)), capture_output=True, text=True)

    def test_incomplete_and_draft_do_not_export(self):
        upstream = self.fixture.root / "other-checkout/runs/ablation/demo/C"
        (upstream / "check-new").mkdir(parents=True)
        (self.check.parent / "upstream-checks").symlink_to(upstream)
        os.utime(self.check / "manual_check.json", (1, 1))
        missing = self.launch()
        self.assertEqual(missing.returncode, 2, missing.stdout + missing.stderr)
        self.assertIn("check-new", missing.stderr)
        args = ("--check-dir", "check-one")
        probe = self.launch(*args, "--check-only")
        self.assertEqual(probe.returncode, 0, probe.stderr)
        task, = yaml.safe_load(probe.stdout.split("\n", 1)[1])["task_construction"]["inputs"]
        self.assertEqual((task["sequence_ids"], task["baseline_result_path"]), (["s1"], self.baseline["ref"]))
        self.assertFalse((self.fixture.root / "tasks").exists())
        self.config["runtime"]["env"]["FIXTURE_MODE"] = "rubrics-null"
        self.template.write_text(yaml.safe_dump(self.config))
        draft = self.launch(*args)
        self.assertEqual(draft.returncode, 1, draft.stdout + draft.stderr)
        manifest, = (self.fixture.root / "tasks").rglob("construction_manifest.json")
        self.assertEqual(json.loads(manifest.read_bytes())["status"], "draft")
        self.assertFalse((self.fixture.project / "exports").exists())

    def test_rejects_another_group(self):
        other = self.check.parent.parent / "D" / self.check.name
        other.mkdir(parents=True)
        wrong_group = self.launch("--check-dir", other, "--check-only")
        self.assertEqual(wrong_group.returncode, 2)
        self.assertIn("a C run directory for this task", wrong_group.stderr)

    def test_preview_reads_record_without_rechecking_digest_or_workspace(self):
        baseline = self.fixture.baseline
        baseline.write_text(baseline.read_text() + "\n")
        (self.fixture.root / "checkpoint.json").unlink()
        preview = self.launch("--check-only")
        self.assertEqual(preview.returncode, 0, preview.stderr)

    def test_retry_export_uses_the_same_constructed_manifest(self):
        f = self.fixture
        harbor = PROJECT / ".venv-harbor"
        if (harbor / "bin/python").is_file():
            (f.project / ".venv-harbor").symlink_to(harbor)
        elif find_spec("harbor") is None:
            self.skipTest("requires the Harbor export environment")
        # The fixture supplies one final-result criterion, with no intermediate groups.
        f.fake.write_text(f.fake.read_text().replace(
            '"summary": "PRIVATE_RUBRICS_MARKER",',
            '"score_allocation": {"final_result": 1, "intermediate_qualitative": 0, "intermediate_quantitative": 0},'
            ' "summary": "PRIVATE_RUBRICS_MARKER",'))
        self.preset.write_text(yaml.safe_dump(dict(self.export, verifier_base_image="invalid image")))
        first = self.launch()
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        manifest, = (f.root / "tasks").rglob("construction_manifest.json")
        state = json.loads(manifest.read_bytes())
        self.assertEqual(state["status"], "constructed")
        self.assertEqual(Path(state["baseline_result_copy"]).read_bytes(), f.baseline.read_bytes())
        calls = Path(f.options["env"]["CALL_ORDER"])
        before = calls.read_bytes()
        self.preset.write_text(yaml.safe_dump(self.export))
        retry = self.launch("--check-dir", self.check / "manual_check.json")
        self.assertEqual(retry.returncode, 0, retry.stdout + retry.stderr)
        self.assertEqual(calls.read_bytes(), before)
        batches = [json.loads(p.read_bytes()) for p in (f.project / "exports").glob("batch-*/batch.json")]
        self.assertCountEqual([b["counts"] for b in batches], [{"exported": 1}, {"failed": 1}])
        exported, = [b["items"][0] for b in batches if b["counts"].get("exported")]
        self.assertEqual(exported["manifest"], str(manifest))
        self.assertTrue((Path(exported["task"]) / "task.toml").is_file())
