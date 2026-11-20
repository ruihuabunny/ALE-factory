"""Reference-only env handoff and capture without ignored-file inspection."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import os
import subprocess
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.environment_capture import CACHE_DIRECTORY_NAMES
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.workspace_manifest import DirectoryEntry, DirectoryManifest, WorkspaceStateManifest
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    make_build_output_check, make_output_validator, validate_workspace_state,
)
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import validate_environment_history
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_state_semantics import repo_material_signature
from src.stages.env_building_and_baseline_reproduction import workspace_state as capture
from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader, workspace_exclusive, workspace_session, write_json


class EnvironmentAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.inspection = model("env_inspection_result", self.f.inspection["inspections"][0]["result"])
        self.candidate = model("env_build_result", self.f.build["builds"][0]["result"])

    def gate(self):
        return make_output_validator(EnvBuildResult, {}, output_check=make_build_output_check(
            self.inspection, environment_id="stage-assigned-id", read_document=self.f.reader))

    def test_report_has_no_environment_identity_path_or_coverage_gate(self):
        self.candidate.environment.environment_id = "reported-id"
        self.candidate.environment.environment_ref = "existing-env-reference"
        self.candidate.environment.managers = []
        self.candidate.environment.runtimes[0].argv_prefix = ["python"]
        self.candidate.environment.runtimes[0].working_directory = "legacy/cwd"
        self.candidate.environment.runtimes[0].evidence = []
        self.candidate.readiness = []
        self.candidate.checks = []
        self.candidate.issues = []
        for status in ("completed", "failed", "blocked"):
            self.candidate.execution_status = status
            result = self.gate()(self.candidate.model_dump_json())
            self.assertEqual(result, self.candidate)
            self.assertNotIn("report_validation", result.model_dump())

    def test_environment_log_and_state_refs_require_only_nonempty_content(self):
        for ref in (self.candidate.inspection_ref, self.candidate.environment.manifest_ref,
                    self.candidate.execution_log_ref):
            if ref is not None:
                ref.sha256 = "0" * 64
        state = self.candidate.output_state_ref.workspace_state_ref
        state.manifest_sha256 = "0" * 64
        self.f.documents[state.manifest_ref] = b"existing nonempty checkpoint record"
        self.assertEqual(self.gate()(self.candidate.model_dump_json()), self.candidate)
        target = self.candidate.environment.manifest_ref.ref
        for raw in (b"", b" \n"):
            self.f.documents[target] = raw
            with self.assertRaises(ValueError):
                self.gate()(self.candidate.model_dump_json())
        del self.f.documents[target]
        with self.assertRaises(KeyError):
            self.gate()(self.candidate.model_dump_json())

    def test_first_worker_environment_ref_is_opaque_nonempty(self):
        ref = DocumentRef(ref="saved-build", sha256="0" * 64)
        validate_environment_history(ref, read_document=lambda _: b"build handoff", first_attempt=True)
        with self.assertRaises(ValueError):
            validate_environment_history(ref, read_document=lambda _: b"", first_attempt=True)

    def test_saved_state_does_not_expand_environment_or_old_ignored_payloads(self):
        state = self.candidate.output_state_ref.workspace_state_ref
        raw = json.loads(self.f.documents[state.manifest_ref])
        raw["files_manifest_ref"] = dict(ref="must-not-open-directory", sha256="0" * 64)
        for repo in raw["repositories"]:
            repo["environment_manifest_ref"] = dict(ref="must-not-open-env", sha256="0" * 64)
            if repo["git"] is not None and repo["git"]["file_inventory"] is not None:
                repo["git"]["file_inventory"]["ignored_paths"] = {"legacy": "opaque"}
                repo["git"]["file_inventory"]["ignore_sources"] = "not validated"
        def reader(ref):
            self.assertEqual(ref.ref, state.manifest_ref)
            return json.dumps(raw).encode()
        value = validate_workspace_state(state, workspace=WorkspaceRef.model_validate(self.f.ws), read_document=reader)
        for repo in value.model_dump()["repositories"]:
            if repo["git"] is not None and repo["git"]["file_inventory"] is not None:
                self.assertNotIn("ignored_paths", repo["git"]["file_inventory"])
                self.assertNotIn("ignore_sources", repo["git"]["file_inventory"])


class CaptureExclusionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="simple-capture-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / "workspace"
        self.workspace.mkdir()
        (self.root / "states").mkdir()
        self.repos = {}
        repositories = []
        for repo_id in ("a", "b"):
            repo = self.workspace / "repos" / repo_id
            repo.mkdir(parents=True)
            for arguments in (("init", "-q"), ("config", "user.name", "Fixture"),
                              ("config", "user.email", "fixture@example.invalid")):
                self.git(repo, *arguments)
            (repo / "source.py").write_text("value = 1\n")
            (repo / ".gitignore").write_text("/build/\n/.venv/\n")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-qm", "source")
            head = self.git(repo, "rev-parse", "HEAD").decode().strip()
            self.git(repo, "update-ref", "refs/ale/checkpoints/fixture/1", head)
            self.repos[repo_id] = repo
            snapshot = self.root / ("snapshot-" + repo_id)
            snapshot.mkdir()
            repositories.append(dict(repo_id=repo_id, repo_path="repos/" + repo_id, source_id="source-" + repo_id,
                snapshot_ref=str(snapshot), commit_sha=head, paper_ids=["p"]))
        definition = write_json(self.root / "workflow.json", {"workflow_id": "workflow"}, record_root=self.root)
        self.ws = WorkspaceRef.model_validate(dict(workspace_id="ws", workspace_ref=str(self.workspace),
            workflow=dict(workflow_id="workflow", paper_ids=["p"], definition_ref=definition),
            repositories=repositories, parent_state_ref=None))
        self.owner = self.enterContext(workspace_session(self.ws, run_id="simple-capture"))
        self.access = self.enterContext(workspace_exclusive(self.owner))
        self.reader = local_reader(self.root)
        self.commands = []

    @staticmethod
    def git(repo, *arguments):
        return subprocess.run(["git", *arguments], cwd=repo, capture_output=True, check=True).stdout

    def runner(self, repo, arguments, *, input_bytes=None, **kwargs):
        self.commands.append((repo.name, list(arguments)))
        self.assertNotIn("--ignored", arguments)
        self.assertNotIn(arguments[0], {"check-ignore", "bundle"})
        return subprocess.run(["git", *arguments], cwd=repo, input=input_bytes, capture_output=True)

    def capture(self, name, **kwargs):
        return capture.capture_workspace_state(self.ws, self.access, state_id=name,
            state_dir=self.root / "states" / name, environment_manifest_refs={}, read_document=self.reader,
            git_runner=self.runner, timeout_s=30, **kwargs)

    def test_only_git_nonignored_files_are_opened_without_ignored_inventory(self):
        repo = self.repos["a"]
        for directory in (repo / "build/deep", repo / ".venv/lib"):
            directory.mkdir(parents=True)
            (directory / "large.bin").write_bytes(b"not read" * 500)
        (repo / "new_test.py").write_text("assert True\n")
        original = capture._directory
        def enter(path):
            self.assertFalse(Path(path).is_relative_to(repo / "build"))
            self.assertFalse(Path(path).is_relative_to(repo / ".venv"))
            return original(path)
        with patch.object(capture, "_directory", side_effect=enter):
            ref = self.capture("a-only", capture_repo_ids=["a"])
        manifest = WorkspaceStateManifest.model_validate_json(Path(ref.manifest_ref).read_bytes())
        files = DirectoryManifest.model_validate_json(Path(manifest.files_manifest_ref.ref).read_bytes())
        self.assertEqual([item.path for item in files.entries], ["repos/a/new_test.py"])
        inventory = manifest.repositories[0].git.file_inventory.model_dump()
        self.assertNotIn("ignored_paths", inventory)
        self.assertNotIn("ignore_sources", inventory)
        self.assertEqual(manifest.repositories[0].git.history.kind, "repository")
        self.assertEqual({repo for repo, _ in self.commands}, {"a"})

    def test_build_scope_reuses_peer_without_opening_its_repo_or_env(self):
        initial = self.capture("initial")
        old = WorkspaceStateManifest.model_validate_json(Path(initial.manifest_ref).read_bytes())
        self.commands.clear()
        self.repos["b"].rename(self.workspace / "repos/b-unavailable")
        result = self.capture("after-a", capture_repo_ids=["a"], previous_state_ref=initial)
        new = WorkspaceStateManifest.model_validate_json(Path(result.manifest_ref).read_bytes())
        self.assertEqual(new.repositories[1], old.repositories[1])
        self.assertEqual({repo for repo, _ in self.commands}, {"a"})

    def test_legacy_uv_cache_excluded_but_build_env_source_and_results_retained(self):
        repo = self.repos["a"]
        wheel = self.root / "cached-wheel"
        wheel.write_bytes(b"installed package")
        cache = repo / "build-env/uv-cache/archive-v0/wheel/pypdf"
        cache.mkdir(parents=True)
        os.link(wheel, cache / "__init__.py")
        for name in CACHE_DIRECTORY_NAMES:
            directory = repo / "tools/nested" / name
            directory.mkdir(parents=True)
            os.link(wheel, directory / "cache-data")
        (repo / "build-env/setup.sh").write_text("echo build\n")
        (repo / "src/cache").mkdir(parents=True)
        (repo / "src/cache/helpers.py").write_text("value = 1\n")
        (repo / "reproduction").mkdir()
        (repo / "reproduction/results.json").write_text('{"residual": 0.0}\n')

        ref = self.capture("legacy-cache", capture_repo_ids=["a"])
        manifest = WorkspaceStateManifest.model_validate_json(Path(ref.manifest_ref).read_bytes())
        files = DirectoryManifest.model_validate_json(Path(manifest.files_manifest_ref.ref).read_bytes())
        self.assertEqual({item.path for item in files.entries},
                         {"repos/a/build-env/setup.sh", "repos/a/reproduction/results.json",
                          "repos/a/src/cache/helpers.py"})
        store = GitCheckpointStore(self.ws, self.root / "checkpoints")
        store.capture(self.access, context={}, repo_ids=["a"])
        self.assertEqual(self.git(repo, "ls-files", "--", "build-env"), b"build-env/setup.sh\n")
        self.assertIn(b"reproduction/results.json", self.git(repo, "ls-files"))
        self.assertEqual(self.git(repo, "ls-files", "--", "tools"), b"")
        self.assertEqual((cache / "__init__.py").read_bytes(), b"installed package")

    def test_checkpoint_does_not_force_add_referenced_ignored_output(self):
        store = GitCheckpointStore(self.ws, self.root / "checkpoints")
        store.capture(self.access, context={})
        path = self.repos["a"] / "build/output.bin"
        path.parent.mkdir()
        path.write_bytes(b"generated bytes")
        saved = write_json(self.root / "saved-output.json", {"output": "metadata"}, record_root=self.root)
        store.capture(self.access, context={}, repo_ids=["a"], copies={(str(path), "0" * 64): saved})
        self.assertEqual(self.git(self.repos["a"], "ls-files", "--", "build"), b"")
        self.assertTrue(path.exists())

    def test_saved_cache_entries_are_outside_repo_material_comparison(self):
        ref = self.capture("saved-cache", capture_repo_ids=["a"])
        manifest = WorkspaceStateManifest.model_validate_json(Path(ref.manifest_ref).read_bytes())
        files = DirectoryManifest.model_validate_json(Path(manifest.files_manifest_ref.ref).read_bytes())
        before = repo_material_signature(manifest, files, "a", "repos/a")
        cache_path = "repos/a/build-env/nested/uv-cache/package.py"
        files.entries.append(DirectoryEntry(path=cache_path, kind="file", mode=0o644,
            content_ref=DocumentRef(ref="not-opened", sha256="0" * 64), symlink_target=None))
        files.omitted_paths[cache_path + ".old"] = "old cache capture gap"
        self.assertEqual(repo_material_signature(manifest, files, "a", "repos/a"), before)
        files.entries[-1] = files.entries[-1].model_copy(update={"path": "repos/a/reproduction/results.json"})
        self.assertNotEqual(repo_material_signature(manifest, files, "a", "repos/a"), before)


if __name__ == "__main__":
    unittest.main()
