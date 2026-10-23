"""Real Git over synthetic repos; no model, Docker, remote or user workspace."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
from pydantic import BaseModel

from workflow_workspace_fixtures import WorkflowFixture
from test_stage5_sandbox_wiring import FixtureSession
from src.config.sandbox_options import BaselineSandboxOptions
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    read_verified, validate_repository_state_references,
)
from src.sandbox.runner import SbxOptions
from src.sandbox import workspace as files
from src.stages.env_building_and_baseline_reproduction import sandbox_execution as sx
from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
from src.stages.env_building_and_baseline_reproduction.baseline_reproduction import baseline_document_reader
from src.stages.env_building_and_baseline_reproduction.stage_records import (
    workspace_session, workspace_exclusive, write_bytes, write_json, local_reader,
)
from src.stages.env_building_and_baseline_reproduction.workspace_state import capture_workspace_state


class CheckpointTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.ws = WorkspaceRef.model_validate(self.f.ws)
        self.owner = self.enterContext(workspace_session(self.ws, run_id="git-test"))
        self.access = self.enterContext(workspace_exclusive(self.owner))
        self.repos = {row.repo_id: self.f.workspace / row.repo_path for row in self.ws.repositories}
        self.branches = {}
        for repo_id, root in self.repos.items():
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Fixture")
            self.git(root, "config", "user.email", "fixture@example.invalid")
            (root / ".gitignore").write_text(".venv/\n.ale-papers/\nignored.json\n")
            (root / "solver.py").write_text("version = 0\n")
            (root / "delete.txt").write_text("old")
            self.git(root, "add", ".")
            self.git(root, "commit", "-qm", "initial source")
            self.branches[repo_id] = self.git(root, "branch", "--show-current")
        self.store = GitCheckpointStore(self.ws, self.f.root / "checkpoints")

    @staticmethod
    def git(root, *args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout

    def test_two_repos_local_commits_patch_json_and_restore_preserve_environment(self):
        first = self.store.capture(self.access, context={"role": "initial"})
        repo = self.repos["a"]
        (repo / "solver.py").write_text("version = 1\n")
        (repo / "new.bin").write_bytes(b"\x00\xffnew\n")
        (repo / "delete.txt").unlink()
        (repo / ".venv").mkdir()
        (repo / ".venv/runtime").write_text("preserve me")
        second = self.store.capture(self.access, context={"role": "repair", "result": {"status": "partial"}})
        self.assertEqual(second["input_commits"], first["output_commits"])
        self.assertNotEqual(first["trees"]["a"], second["trees"]["a"])
        self.assertEqual(first["trees"]["b"], second["trees"]["b"])
        for repo_id, root in self.repos.items():
            self.assertEqual(self.git(root, "branch", "--show-current"), self.branches[repo_id])
            self.assertEqual(self.git(root, "remote"), b"")
            message = self.git(root, "show", "-s", "--format=%B", "HEAD").decode()
            self.assertIn('"status": "partial"', message)
        delta = Path(second["directory"]) / "repo-0001.patch"
        self.assertIn(b"GIT binary patch", delta.read_bytes())
        self.store.restore(self.access, first["number"])
        self.assertEqual((repo / "solver.py").read_text(), "version = 0\n")
        self.assertFalse((repo / "new.bin").exists())
        self.assertTrue((repo / "delete.txt").exists())
        self.assertEqual((repo / ".venv/runtime").read_text(), "preserve me")
        # Applying the exported delta really reconstructs the second file tree.
        self.git(repo, "apply", str(delta))
        self.assertEqual((repo / "solver.py").read_text(), "version = 1\n")
        self.assertEqual((repo / "new.bin").read_bytes(), b"\x00\xffnew\n")
        self.assertFalse((repo / "delete.txt").exists())
        # A reset retains the discarded future checkpoint under a non-branch ref.
        refs = self.git(repo, "for-each-ref", "--format=%(objectname)", "refs/ale/checkpoints/")
        self.assertIn(second["output_commits"]["a"].encode(), refs)

    def test_history_alone_does_not_hide_uncommitted_or_new_files(self):
        self.store.capture(self.access, context={})
        repo = self.repos["a"]
        (repo / "solver.py").write_text("changed without commit\n")
        with self.assertRaisesRegex(ValueError, "workspace differs"):
            self.store.ensure_current(self.access)
        self.git(repo, "restore", "solver.py")
        (repo / "unexpected.py").write_text("new")
        with self.assertRaisesRegex(ValueError, "unexpected.py"):
            self.store.ensure_current(self.access)

    def test_ignored_artifact_copy_does_not_change_checkpoint(self):
        path = self.repos["a"] / "ignored.json"
        raw = b'{"existing": true}\n'
        path.write_bytes(raw)
        mode = path.stat().st_mode
        first = self.store.capture(self.access, context={"role": "worker"})
        states = self.f.root / "states"
        states.mkdir()
        disk = local_reader(self.f.root)
        def reader(ref):
            return self.f.reader(ref) if ref.ref.startswith("fixture:") else disk(ref)
        before = capture_workspace_state(self.ws, self.access, state_id="before-router",
            state_dir=states / "before", environment_manifest_refs={}, read_document=reader)
        saved = write_bytes(self.f.root / "late-copy.json", raw, record_root=self.f.root)
        second = self.store.capture(self.access, context={"role": "route_baseline_reproduction"},
            copies={(str(path), sha256(raw).hexdigest()): saved})
        after = capture_workspace_state(self.ws, self.access, state_id="after-router",
            state_dir=states / "after", environment_manifest_refs={}, read_document=reader,
            previous_state_ref=before)
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(path.stat().st_mode, mode)
        self.assertEqual(first["trees"]["a"], second["trees"]["a"])
        self.assertEqual(second["input_checkpoint"], first["number"])
        self.assertTrue(second["patches"]["a"]["forward_checked"])
        self.assertTrue(second["patches"]["a"]["reverse_checked"])
        validate_repository_state_references(before, after, repository_ids=["a", "b"],
            workspace=self.ws, read_document=reader)

    def test_roundtrip_covers_modes_symlinks_and_empty_call_without_touching_live_index(self):
        first = self.store.capture(self.access, context={"role": "initial"})
        repo = self.repos["a"]
        (repo / "solver.py").chmod(0o755)
        (repo / "solver-link").symlink_to("solver.py")
        second = self.store.capture(self.access, context={"role": "worker"})
        self.assertEqual(second["patches"]["a"]["input_tree"], first["trees"]["a"])
        self.assertEqual(second["patches"]["a"]["output_tree"], second["trees"]["a"])
        self.assertEqual(self.git(repo, "write-tree").decode().strip(), second["trees"]["a"])
        self.assertEqual((repo / "solver.py").stat().st_mode & 0o777, 0o755)
        self.assertTrue((repo / "solver-link").is_symlink())
        third = self.store.capture(self.access, context={"role": "finalise_baseline_reproduction"})
        self.assertEqual(third["trees"], second["trees"])
        self.assertNotEqual(third["output_commits"], second["output_commits"])
        self.assertTrue(all(row["empty"] for row in third["patches"].values()))

    def test_applicable_but_incomplete_patch_is_rejected_without_changing_worktree(self):
        first = self.store.capture(self.access, context={})
        repo = self.repos["a"]
        (repo / "solver.py").write_text("version = 1\n")
        (repo / "extra.txt").write_text("must be included\n")
        second = self.store.capture(self.access, context={})
        before, after = first["output_commits"]["a"], second["output_commits"]["a"]
        incomplete = self.git(repo, "diff", "--binary", before, after, "--", "solver.py")
        index_before = (repo / ".git/index").read_bytes()
        with self.store.commands(self.access, writable=True) as run:
            with self.assertRaisesRegex(ValueError, "forward patch produced a different Git tree"):
                self.store._verify_patch(run, "a", before, after, incomplete)
        self.assertEqual((repo / ".git/index").read_bytes(), index_before)
        self.assertEqual(self.git(repo, "rev-parse", "HEAD").decode().strip(), after)
        self.assertEqual((repo / "extra.txt").read_text(), "must be included\n")

    def test_capture_rejects_an_unrecorded_head(self):
        first = self.store.capture(self.access, context={})
        repo = self.repos["a"]
        self.git(repo, "commit", "--allow-empty", "-qm", "unexpected agent commit")
        with self.assertRaisesRegex(ValueError, "HEAD no longer references the input checkpoint"):
            self.store.capture(self.access, context={"role": "worker", "result": {"status": "partial"}})
        self.assertEqual(self.store.heads, first["output_commits"])
        partial = json.loads((self.store.directory / "00002/partial.json").read_text())
        self.assertEqual(partial["context"]["result"], {"status": "partial"})

    def test_capture_after_restore_references_restored_checkpoint(self):
        first = self.store.capture(self.access, context={})
        (self.repos["a"] / "solver.py").write_text("discarded future\n")
        future = self.store.capture(self.access, context={})
        self.store.restore(self.access, first["number"])
        (self.repos["a"] / "solver.py").write_text("new continuation\n")
        resumed = self.store.capture(self.access, context={})
        self.assertEqual(resumed["input_checkpoint"], first["number"])
        self.assertEqual(resumed["input_commits"], first["output_commits"])
        self.assertEqual(resumed["number"], future["number"] + 1)
        for repo_id, repo in self.repos.items():
            self.assertEqual(self.git(repo, "rev-parse", "HEAD^").decode().strip(), first["output_commits"][repo_id])

    def test_candidate_staging_does_not_commit_venv_and_bundle_keeps_reset_future(self):
        first = self.store.capture(self.access, context={})
        repo = self.repos["a"]
        (repo / ".venv").mkdir()
        (repo / ".venv/cache").write_bytes(b"runtime")
        self.git(repo, "add", "-f", ".venv/cache")
        (repo / "solver.py").write_text("future")
        future = self.store.capture(self.access, context={})
        self.assertEqual(self.git(repo, "ls-files", ".venv"), b"")
        self.store.restore(self.access, first["number"])
        bundle = self.f.root / "history.bundle"
        self.git(repo, "bundle", "create", str(bundle), "HEAD", "--glob=refs/ale/checkpoints/*")
        heads = self.git(repo, "bundle", "list-heads", str(bundle))
        self.assertIn(future["output_commits"]["a"].encode(), heads)
        self.assertEqual((repo / ".venv/cache").read_bytes(), b"runtime")

    def test_historical_json_survives_overwrite_and_deleted_original(self):
        self.store.capture(self.access, context={})
        path = self.repos["a"] / "report.json"
        path.write_bytes(b'{"version": 1}')
        source = DocumentRef(ref=str(path), sha256="0" * 64)  # legacy metadata, not the Git identity
        copied = write_bytes(self.f.root / "saved-v1.json", path.read_bytes(), record_root=self.f.root)
        self.store.capture(self.access, context={}, copies={(source.ref, source.sha256): copied})
        self.assertEqual(read_verified(source, self.store.read), b'{"version": 1}')
        version1 = self.store.binding((source.ref, source.sha256))
        path.write_bytes(b'{"version": 2}')
        self.store.capture(self.access, context={})
        path.unlink()
        self.assertEqual(read_verified(source, self.store.read), b'{"version": 1}')
        self.assertEqual(self.store.binding((source.ref, source.sha256)), version1)

    def test_document_reads_are_batched_per_commit(self):
        copies, expected = {}, {}
        # Reverse path order and binary bodies exercise cat-file's stream framing.
        for repo_id in ("a", "b"):
            for number in reversed(range(130 if repo_id == "a" else 3)):
                path = self.repos[repo_id] / f"report {number:03d}.json"
                raw = f"{repo_id}:{number}\n".encode() + b"\x00\xff\n"
                path.write_bytes(raw)
                source = DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())
                stored = write_bytes(self.f.root / f"copy-{repo_id}-{number}", raw,
                                     record_root=self.f.root)
                copies[(source.ref, source.sha256)] = stored
                expected[(source.ref, source.sha256)] = raw
        self.store.capture(self.access, context={})
        commands, original = [], self.store.commands

        @contextmanager
        def traced(access):
            with original(access) as run:
                def record(repo_id, arguments, **kwargs):
                    commands.append((repo_id, arguments))
                    return run(repo_id, arguments, **kwargs)
                yield record

        with patch.object(self.store, "commands", traced):
            self.store.bind_documents(self.access, copies)
        self.assertEqual([(repo, args[0]) for repo, args in commands], [
            ("a", "ls-tree"), ("a", "cat-file"),
            ("a", "ls-tree"), ("a", "cat-file"),
            ("b", "ls-tree"), ("b", "cat-file"),
        ])
        for key, stored in copies.items():
            self.assertEqual(self.store.read(DocumentRef(ref=key[0], sha256=key[1])), expected[key])
            self.assertEqual(self.store.read(stored), expected[key])
            repo_id = self.store.locate(key[0])[0]
            self.assertEqual(self.store.binding(key)["commit"], self.store.heads[repo_id])

    def test_reopen_reads_git_version_after_cache_removed_and_restores(self):
        first = self.store.capture(self.access, context={"role": "initial"})
        path = self.repos["a"] / "report.json"
        path.write_bytes(b'{"value":1}')
        source = DocumentRef(ref=str(path), sha256=sha256(path.read_bytes()).hexdigest())
        copied = write_bytes(self.f.root / "report-copy.json", path.read_bytes(), record_root=self.f.root)
        self.store.capture(self.access, context={}, copies={(source.ref, source.sha256): copied})
        Path(copied.ref).unlink()
        reopened = GitCheckpointStore.open(self.ws, self.store.directory, access=self.access,
            sandbox=self.store.sandbox)
        self.assertEqual(read_verified(source, reopened.read), b'{"value":1}')
        reopened.restore(self.access, first["number"])
        self.assertFalse(path.exists())
        again = GitCheckpointStore.open(self.ws, self.store.directory, access=self.access,
            sandbox=self.store.sandbox)
        self.assertEqual(again.heads, first["output_commits"])
        self.assertEqual(read_verified(source, again.read), b'{"value":1}')

    def test_published_catalog_retains_git_version_and_checks_exported_copy(self):
        path = self.repos["a"] / "report.json"
        raw = b'{"value":1}'
        path.write_bytes(raw)
        source = DocumentRef(ref=str(path), sha256="0" * 64)
        copied = write_bytes(self.f.root / "saved-report.json", raw, record_root=self.f.root)
        self.store.capture(self.access, context={}, copies={(source.ref, source.sha256): copied})
        catalog = write_json(self.f.root / "materials.json", dict(kind="baseline_material_copies",
            copies=[dict(source=source, stored=copied,
                         git_version=self.store.binding((source.ref, source.sha256)))]), record_root=self.f.root)
        reader = baseline_document_reader(self.f.root, materials_ref=catalog, read_document=self.f.reader)
        path.write_bytes(b'{"value":2}')
        self.assertEqual(read_verified(source, reader), raw)
        self.assertEqual(read_verified(copied, reader), raw)
        Path(copied.ref).write_bytes(b'corrupted export')
        for reference in (source, copied):
            with self.assertRaises(ValueError):
                read_verified(reference, reader)

    def test_failed_agent_is_committed_before_next_dispatch(self):
        self.store.capture(self.access, context={})
        def worker(**kwargs):
            (self.repos["a"] / "partial.py").write_text("partial work")
            raise RuntimeError("agent failed")
        def after(outcome):
            self.store.capture(outcome.access, context={"role": outcome.role, "error": str(outcome.error)})
        with self.assertRaisesRegex(RuntimeError, "agent failed"):
            sx.call_agent(worker, sandbox=None, access=self.access,
                before_call=self.store.ensure_current, after_call=after,
                write_repo_ids=["a"], run_dir=self.f.root / "call")
        self.store.ensure_current(self.access)
        self.assertEqual(self.git(self.repos["a"], "show", "HEAD:partial.py"), b"partial work")
        self.assertEqual(self.store.records[-1]["context"]["error"], "agent failed")


class SandboxCheckpointTests(CheckpointTests):
    def setUp(self):
        super().setUp()
        self.sessions = []
        @contextmanager
        def session(spec, *, state_dir, options=None, reuse=False):
            execution = FixtureSession(spec, state_dir, options or SbxOptions())
            self.sessions.append(execution)
            try:
                yield execution
            finally:
                execution.stop()
        self.enterContext(patch.object(sx, "sandbox_session", session))
        self.enterContext(patch.object(files, "sandbox_session", session))
        self.sandbox = sx.WorkflowSandbox(self.ws, directory=self.f.root / "sandbox",
            snapshots={}, options=BaselineSandboxOptions(sbx_bin="fixture"), read_document=self.f.reader)
        self.addCleanup(self.sandbox.close)
        self.store.sandbox = self.sandbox

    def test_cached_input_is_used_after_source_changes_and_disappears(self):
        path = self.repos["a"] / "input.json"
        path.write_bytes(b'{"value":1}')
        reference = DocumentRef(ref=str(path), sha256=sha256(path.read_bytes()).hexdigest())
        self.sandbox.read_document = lambda ref: Path(ref.ref).read_bytes()
        first = self.sandbox._documents(reference)
        path.write_bytes(b'{"value":2}')
        second = self.sandbox._documents(reference)
        path.unlink()
        third = self.sandbox._documents(reference)
        self.assertEqual(first, second)
        self.assertEqual(first, third)
        self.assertEqual(Path(third[0]["host_path"]).read_bytes(), b'{"value":1}')

    def test_two_sandbox_calls_reuse_old_nested_json_after_workspace_overwrite(self):
        class Result(BaseModel):
            document: DocumentRef
        self.store.capture(self.access, context={})
        def reader(ref):
            raw = self.store.read(ref)
            if raw is not None:
                return raw
            copied = self.sandbox.output_copies.get((ref.ref, ref.sha256))
            return Path(copied.ref if copied else ref.ref).read_bytes()
        self.sandbox.read_document = reader
        path = self.repos["a"] / "report.json"
        child = self.repos["a"] / "child.json"
        def worker(**kwargs):
            child.write_bytes(b'{"value":1}' if not path.exists() else b'{"value":2}')
            child_ref = dict(ref=str(child), sha256=sha256(child.read_bytes()).hexdigest())
            path.write_text(json.dumps({"child": child_ref}))
            return Result(document=DocumentRef(ref=str(path), sha256=sha256(path.read_bytes()).hexdigest()))
        def before(access):
            self.store.ensure_current(access)
        def after(outcome):
            self.store.bind_documents(outcome.access, self.sandbox.input_copies)
            self.store.capture(outcome.access, context={"role": outcome.role}, copies=self.sandbox.output_copies)
        outputs = []
        for number in range(2):
            directory = self.sandbox.directory.parent / ("agent-" + str(number))
            directory.mkdir()
            outputs.append(sx.call_agent(worker, sandbox=self.sandbox, access=self.access,
                before_call=before, after_call=after, write_repo_ids=["a"],
                runtime_context={}, run_dir=directory, previous=outputs[-1] if outputs else None))
        old = json.loads(read_verified(outputs[0].document, reader))
        new = json.loads(read_verified(outputs[1].document, reader))
        self.assertEqual(read_verified(DocumentRef.model_validate(old["child"]), reader), b'{"value":1}')
        self.assertEqual(read_verified(DocumentRef.model_validate(new["child"]), reader), b'{"value":2}')
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(self.sessions[0].stop_count, 0)

    def test_available_cached_input_does_not_require_hash_equality(self):
        path = self.repos["a"] / "input.json"
        path.write_bytes(b'{"value":1}')
        reference = DocumentRef(ref=str(path), sha256=sha256(path.read_bytes()).hexdigest())
        self.sandbox.read_document = lambda ref: Path(ref.ref).read_bytes()
        saved = self.sandbox._documents(reference)
        Path(saved[0]["host_path"]).write_bytes(b'{"value":2}')
        reused = self.sandbox._documents(reference)
        self.assertEqual(Path(reused[0]["host_path"]).read_bytes(), b'{"value":2}')

    def test_readonly_collector_still_rejects_stage_mutation_commands(self):
        with self.sandbox.git(self.access, timeout_s=10) as run:
            with self.assertRaises(files.WorkspaceSafetyError):
                run(self.repos["a"], ["commit", "--allow-empty", "-m", "forbidden"])


if __name__ == "__main__":
    unittest.main()
