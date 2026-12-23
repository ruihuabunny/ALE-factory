import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.config.sandbox_options import BaselineSandboxOptions
from src.stages.ablation import single_rollout_synth as stage


class AblationPathsTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.project = base / "project"
        self.parent = base / "paper2ale-anon-workspaces"
        self.project.mkdir()
        self.parent.mkdir()

    def test_ab_stage_passes_physical_mounts_to_controller(self):
        for name in ("workspaces-ablation", "taskspaces-ablation", "harbor-exports-ablation"):
            (self.parent / name).mkdir()
            (self.parent / name.replace("-", "_")).symlink_to(name)
        (self.project / "paper.txt").write_text("public paper")
        (self.project / "harbor.yaml").write_text("reference_extras: {}")
        config = {"paper": {"ref": "paper.txt"}, "target_experiment": {"target_id": "demo"},
                  "repository_and_revision": []}
        sandbox = BaselineSandboxOptions()

        for arm in ("A", "B"):
            input_id = f"demo-{arm}-001"
            with self.subTest(arm=arm), patch.object(stage, "sandbox_session") as launch:
                launch.side_effect = InterruptedError("stop before launch")
                with self.assertRaisesRegex(InterruptedError, "stop before launch"):
                    stage.run_single_rollout_stage(
                        config, arm=arm, input_id=input_id, sandbox=sandbox, timeout_s=60,
                        model="test", reasoning_effort="low", network_access=False,
                        project_root=self.project, harbor_config=Path("harbor.yaml"))
                launch.assert_called_once()
                spec = launch.call_args.args[0]
                call = self.project / "runs" / "ablation" / "demo" / input_id
                work = self.parent / "workspaces-ablation" / "demo" / input_id / "work"
                public = work.parent / "public"
                spec.validate_paths(private_directory=call)
                self.assertEqual([(m.host_path, m.mode) for m in spec.all_mounts],
                                 [(work, "rw"), (public, "ro")])
                paper = public / "inputs" / "paper" / "paper.txt"
                self.assertEqual(paper.read_text(), "public paper")
                self.assertEqual(spec.guest_path(paper, sandbox.controller().paths), str(paper))
                record = json.loads((call / "run.json").read_text())
                self.assertEqual(record["workspace"], str(work))
                self.assertEqual(record["taskspace"], str(self.parent / "taskspaces-ablation" / "demo" / input_id))
                self.assertEqual(record["harbor_output_root"], str(self.parent / "harbor-exports-ablation"))

    def test_preflight_plans_new_roots_and_uses_existing_legacy_directories(self):
        names = ("workspaces-ablation", "taskspaces-ablation", "harbor-exports-ablation")
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                roots = [self.parent / (name.replace("-", "_") if legacy else name) for name in names]
                if legacy:
                    for root in roots:
                        root.mkdir()
                call, attempt, task, exports = stage.ablation_paths("demo", "id", project_root=self.project)
                self.assertEqual((attempt, task, exports), (roots[0] / "demo/id", roots[1] / "demo/id", roots[2]))
                self.assertFalse(any(path.exists() for path in (call, attempt, task)))
                self.assertEqual(set(self.parent.iterdir()), set(roots) if legacy else set())

    def test_conflicting_roots_and_linked_targets_are_rejected_before_reservation(self):
        physical = self.parent / "workspaces-ablation"
        physical.mkdir()
        legacy = self.parent / "workspaces_ablation"
        legacy.mkdir()
        with self.assertRaisesRegex(ValueError, "Two different ablation roots"):
            stage.ablation_paths("demo", "id", project_root=self.project)
        legacy.rmdir()
        legacy.symlink_to(physical.name)
        (physical / "demo").symlink_to(self.project)
        with self.assertRaisesRegex(ValueError, "symbolic link"):
            stage.ablation_paths("demo", "id", project_root=self.project)
        self.assertFalse((self.project / "runs").exists())
