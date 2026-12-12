from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.contracts.models.task_construction.harbor_env_requirement import HarborEnvRequirementResult
from src.sandbox.resources import SandboxLimits
from src.stages.ablation.taskspace import _environment


class AblationEnvironmentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.public = root / "public"
        self.repo = self.public / "repos/source"
        self.repo.mkdir(parents=True)
        self.task = root / "task"
        self.guest = Path("/guest/public")

    def collect(self, copies):
        proposal = HarborEnvRequirementResult(
            files=[dict(path="Dockerfile", content="FROM scratch\n")],
            copy_files=copies, summary="Public environment inputs")
        return _environment(self.task, proposal, self.public, self.guest, SandboxLimits())

    def test_directory_and_file_use_the_frozen_inputs(self):
        (self.repo / "empty").mkdir()
        (self.repo / "source.c").write_text("source")
        (self.repo / "source-link").symlink_to("source.c")
        (self.public / "paper.txt").write_text("paper")
        files, directories = self.collect([
            dict(source=str(self.guest / "repos/source"), path="vendor/source"),
            dict(source="paper.txt", path="paper.txt"),
            dict(source="paper.txt", path="vendor/source/note.txt"),
        ])
        env = self.task / "environment"
        dest = env / "vendor/source"
        self.assertEqual(files, [str(env / "Dockerfile"), str(env / "paper.txt")])
        self.assertEqual(directories, [str(dest)])
        self.assertEqual((dest / "source.c").read_text(), "source")
        self.assertEqual((dest / "source-link").readlink(), Path("source.c"))
        self.assertTrue((dest / "empty").is_dir())
        self.assertEqual((dest / "note.txt").read_text(), "paper")

    def test_directory_cannot_reference_a_private_sibling(self):
        private = self.public.parent / "private.txt"
        private.write_text("private")
        (self.repo / "link").symlink_to(private)
        with self.assertRaisesRegex(ValueError, "escapes its source tree"):
            self.collect([dict(source="repos/source", path="source")])
        self.assertFalse((self.task / "environment/source/link").is_symlink())
