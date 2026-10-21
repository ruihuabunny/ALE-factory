"""Requested Git operations over temporary real repos, with and without sandbox dispatch."""
from contextlib import contextmanager
import json
from pathlib import Path
import shlex
import subprocess
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workflow_workspace_fixtures import WorkflowFixture
from test_stage5_sandbox_wiring import FixtureSession
from src.config.sandbox_options import BaselineSandboxOptions
from src.contracts.models.env_building_and_baseline_reproduction.git_operations import (
    GitCommitRequest, GitMergeRequest, GitResetRequest,
)
from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef
from src.sandbox.runner import SbxOptions
from src.sandbox import workspace as files
from src.stages.env_building_and_baseline_reproduction import sandbox_execution as sx
from src.stages.env_building_and_baseline_reproduction import git_checkpoints as checkpoints_module
from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
from src.stages.env_building_and_baseline_reproduction.stage_records import (
    workspace_exclusive, workspace_session,
)


class GitOperationExecutionTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.ws = WorkspaceRef.model_validate(self.f.ws)
        self.owner = self.enterContext(workspace_session(self.ws, run_id="git-operation-test"))
        self.access = self.enterContext(workspace_exclusive(self.owner))
        self.repos = {row.repo_id: self.f.workspace / row.repo_path for row in self.ws.repositories}
        for repo_id, root in self.repos.items():
            self.git(root, "init", "-q")
            self.git(root, "config", "user.name", "Fixture")
            self.git(root, "config", "user.email", "fixture@example.invalid")
            (root / ".gitignore").write_text(".venv/\nignored.json\n")
            (root / "solver.py").write_text("version = 0\n")
            (root / "repository.txt").write_text(repo_id + "\n")
            self.git(root, "add", ".")
            self.git(root, "commit", "-qm", "initial source")
        self.store = GitCheckpointStore(self.ws, self.f.root / "checkpoints")

    @staticmethod
    def git(root, *args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True).stdout

    def capture(self, name):
        return self.store.capture(self.access, context={"role": name})

    def selector(self, record, repo_id="a"):
        state = self.f.state("checkpoint-" + str(record["number"]), git_changes={
            selected: dict(head_commit_sha=record["output_commits"][selected], tree_sha=record["trees"][selected])
            for selected in self.repos
        })
        return RepositoryStateRef(repo_id=repo_id, workspace_state_ref=state)

    def execute(self, request, *, write_repo_ids=None, request_index=0):
        return self.store.execute_request(self.access, request, request_index=request_index,
            read_document=self.f.reader, write_repo_ids=["a"] if write_repo_ids is None else write_repo_ids)

    def assert_record(self, result, before, *, status="completed"):
        self.assertEqual(result.status, status, result.error)
        self.assertIsNotNone(result.record_ref)
        record = json.loads(Path(result.record_ref.ref).read_bytes())
        self.assertEqual(record["input_commits"], before)
        self.assertEqual(record["output_commits"], self.store.heads)
        for repo_id, row in record["patches"].items():
            self.assertTrue(row["forward_checked"], repo_id)
            self.assertTrue(row["reverse_checked"], repo_id)
        self.store.ensure_current(self.access)
        return record

    def assert_reopen(self):
        reopened = GitCheckpointStore.open(self.ws, self.store.directory,
            access=self.access, sandbox=self.store.sandbox)
        self.assertEqual(reopened.heads, self.store.heads)
        self.assertEqual(reopened.records[-1]["output_commits"], self.store.heads)
        return reopened

    def diverge(self, *, conflict=False, attributes=False):
        repo = self.repos["a"]
        if attributes:
            (repo / ".gitattributes").write_text("solver.py merge=untrusted\n")
        base = self.capture("base")
        (repo / ("solver.py" if conflict else "source.txt")).write_text("source branch\n")
        source = self.capture("source")
        self.store.restore(self.access, base["number"])
        (repo / ("solver.py" if conflict else "current.txt")).write_text("current branch\n")
        (self.repos["b"] / "sibling.txt").write_text("keep sibling\n")
        current = self.capture("current")
        return base, source, current

    def test_commit_accepts_older_reference_and_records_actual_input(self):
        old = self.capture("old")
        (self.repos["a"] / "solver.py").write_text("current completed attempt\n")
        current = self.capture("attempt-end")
        request = GitCommitRequest(operation="commit", before_state_ref=self.selector(old), message="Agent decision")
        result = self.execute(request)
        record = self.assert_record(result, current["output_commits"])
        self.assertEqual(result.input_commit_sha, current["output_commits"]["a"])
        self.assertEqual(result.parent_commit_shas, [current["output_commits"]["a"]])
        self.assertNotEqual(result.output_commit_sha, result.input_commit_sha)
        self.assertEqual(result.input_tree_sha, result.output_tree_sha)
        self.assertEqual(self.store.heads["b"], current["output_commits"]["b"])
        self.assertTrue(record["patches"]["a"]["empty"])
        self.assertIn(b"Agent decision", self.git(self.repos["a"], "show", "-s", "--format=%B", "HEAD"))
        self.assert_reopen()

    def test_reset_to_older_commit_preserves_unrelated_repo_and_ignored_environment(self):
        old = self.capture("old")
        for repo_id, repo in self.repos.items():
            (repo / "solver.py").write_text(repo_id + " future\n")
        environment = self.repos["a"] / ".venv"
        environment.mkdir()
        (environment / "runtime").write_text("preserve runtime\n")
        current = self.capture("attempt-end")
        request = GitResetRequest(operation="reset", before_state_ref=self.selector(old), target_state_ref=self.selector(old))
        result = self.execute(request)
        record = self.assert_record(result, current["output_commits"])
        self.assertEqual(self.store.heads["a"], old["output_commits"]["a"])
        self.assertEqual(self.store.heads["b"], current["output_commits"]["b"])
        self.assertEqual((self.repos["a"] / "solver.py").read_text(), "version = 0\n")
        self.assertEqual((self.repos["b"] / "solver.py").read_text(), "b future\n")
        self.assertEqual((environment / "runtime").read_text(), "preserve runtime\n")
        self.assertFalse(record["patches"]["a"]["empty"])
        reopened = self.assert_reopen()
        continued = reopened.capture(self.access, context={"role": "after-reset"})
        self.assertEqual(continued["input_checkpoint"], record["number"])

    def test_same_tree_reset_and_repeated_noop_are_valid(self):
        old = self.capture("old")
        current = self.capture("same-tree")
        request = GitResetRequest(operation="reset", before_state_ref=self.selector(old), target_state_ref=self.selector(old))
        first = self.execute(request)
        record = self.assert_record(first, current["output_commits"])
        self.assertTrue(record["patches"]["a"]["empty"])
        before = dict(self.store.heads)
        repeated = self.execute(request, request_index=1)
        self.assert_record(repeated, before)
        self.assertEqual(repeated.input_commit_sha, repeated.output_commit_sha)
        self.assertEqual(repeated.request_index, 1)
        self.assert_reopen()

    def test_merge_preserves_two_parents_and_records_patch_from_actual_head(self):
        base, source, current = self.diverge()
        repo = self.repos["a"]
        branch = self.git(repo, "branch", "--show-current").decode().strip()
        self.git(repo, "config", f"branch.{branch}.mergeOptions", "--strategy=ours")
        result = self.execute(GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(source)], message="Join historical work"))
        record = self.assert_record(result, current["output_commits"])
        self.assertEqual(result.parent_commit_shas, [current["output_commits"]["a"], source["output_commits"]["a"]])
        self.assertEqual((repo / "source.txt").read_text(), "source branch\n")
        self.assertEqual((repo / "current.txt").read_text(), "current branch\n")
        self.assertEqual(self.store.heads["b"], current["output_commits"]["b"])
        self.assertFalse(record["patches"]["a"]["empty"])
        self.assertEqual(self.git(repo, "branch", "--show-current").decode().strip(), branch)
        self.assertEqual(self.git(repo, "remote"), b"")
        self.assert_reopen()

    def test_merge_accepts_multiple_historical_sources(self):
        base = self.capture("base")
        sources = []
        for name in ("left", "right"):
            self.store.restore(self.access, base["number"])
            (self.repos["a"] / (name + ".txt")).write_text(name + "\n")
            sources.append(self.capture(name))
        self.store.restore(self.access, base["number"])
        (self.repos["a"] / "current.txt").write_text("current\n")
        current = self.capture("current")
        result = self.execute(GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(item) for item in sources]))
        self.assert_record(result, current["output_commits"])
        self.assertEqual(result.parent_commit_shas,
            [current["output_commits"]["a"], *[item["output_commits"]["a"] for item in sources]])
        for name in ("left", "right", "current"):
            self.assertEqual((self.repos["a"] / (name + ".txt")).read_text(), name + "\n")
        self.assert_reopen()

    def test_merge_request_precedes_current_checkpoint_and_includes_current_edits(self):
        base = self.capture("base")
        repo = self.repos["a"]
        (repo / "source.txt").write_text("historical work\n")
        source = self.capture("historical-source")
        self.store.restore(self.access, base["number"])
        (repo / "current.txt").write_text("uncommitted attempt work\n")
        request = GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(source)])
        self.assertNotIn("before_state_ref", request.model_dump())
        # The request is already complete while the attempt's final commit and
        # state reference do not exist. The boundary creates that commit later.
        current = self.capture("attempt-end")
        result = self.execute(request)
        self.assert_record(result, current["output_commits"])
        self.assertEqual(result.input_commit_sha, current["output_commits"]["a"])
        self.assertEqual(result.parent_commit_shas,
            [current["output_commits"]["a"], source["output_commits"]["a"]])
        self.assertEqual((repo / "current.txt").read_text(), "uncommitted attempt work\n")
        self.assertEqual((repo / "source.txt").read_text(), "historical work\n")
        operations = [record for record in self.store.records
                      if record["context"].get("kind") == "agent_git_operation"]
        self.assertEqual([record["context"]["request"]["operation"] for record in operations], ["merge"])
        self.assert_reopen()

    def test_merge_after_reset_uses_the_preceding_request_head(self):
        base, source, current = self.diverge()
        merge = GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(source)])
        reset = self.execute(GitResetRequest(operation="reset", before_state_ref=self.selector(current),
            target_state_ref=self.selector(base)))
        self.assert_record(reset, current["output_commits"])
        after_reset = dict(self.store.heads)
        result = self.execute(merge, request_index=1)
        self.assert_record(result, after_reset)
        self.assertEqual(result.input_commit_sha, base["output_commits"]["a"])
        self.assertEqual(result.parent_commit_shas,
            [base["output_commits"]["a"], source["output_commits"]["a"]])
        self.assertNotIn(current["output_commits"]["a"], result.parent_commit_shas)
        self.assertFalse((self.repos["a"] / "current.txt").exists())
        self.assertEqual((self.repos["a"] / "source.txt").read_text(), "source branch\n")
        self.assert_reopen()

    def test_requested_reset_then_new_attempt_can_merge_retained_future(self):
        base = self.capture("base")
        (self.repos["a"] / "source.txt").write_text("retained future\n")
        source = self.capture("first-attempt-end")
        reset = self.execute(GitResetRequest(operation="reset", before_state_ref=self.selector(source),
            target_state_ref=self.selector(base)))
        reset_record = self.assert_record(reset, source["output_commits"])
        self.assertEqual(self.store.heads["a"], base["output_commits"]["a"])
        self.assertEqual(self.store.heads["b"], source["output_commits"]["b"])
        self.assertFalse((self.repos["a"] / "source.txt").exists())
        self.store = self.assert_reopen()

        (self.repos["a"] / "current.txt").write_text("next attempt\n")
        current = self.capture("second-attempt-end")
        self.assertEqual(current["input_checkpoint"], reset_record["number"])
        self.assertEqual(current["input_commits"], reset_record["output_commits"])
        merge = self.execute(GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(source)]))
        self.assert_record(merge, current["output_commits"])
        self.assertEqual(merge.parent_commit_shas,
            [current["output_commits"]["a"], source["output_commits"]["a"]])
        self.assertEqual((self.repos["a"] / "source.txt").read_text(), "retained future\n")
        self.assertEqual((self.repos["a"] / "current.txt").read_text(), "next attempt\n")
        self.assertEqual(self.store.heads["b"], current["output_commits"]["b"])
        self.assert_reopen()

    def test_same_tree_merge_with_repeated_source_is_valid(self):
        base = self.capture("base")
        source = self.capture("left-empty")
        self.store.restore(self.access, base["number"])
        current = self.capture("right-empty")
        source_ref = self.selector(source)
        result = self.execute(GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[source_ref, source_ref]))
        record = self.assert_record(result, current["output_commits"])
        self.assertEqual(result.input_tree_sha, result.output_tree_sha)
        self.assertTrue(record["patches"]["a"]["empty"])
        self.assertEqual(set(result.parent_commit_shas), {current["output_commits"]["a"], source["output_commits"]["a"]})

    def test_conflicting_merge_saves_failure_and_restores_recorded_input(self):
        base, source, current = self.diverge(conflict=True)
        result = self.execute(GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(source)]))
        record = self.assert_record(result, current["output_commits"], status="failed")
        self.assertTrue(result.error)
        self.assertEqual(self.store.heads, current["output_commits"])
        self.assertEqual((self.repos["a"] / "solver.py").read_text(), "current branch\n")
        self.assertEqual(self.git(self.repos["a"], "ls-files", "--unmerged"), b"")
        self.assertFalse((self.repos["a"] / ".git/MERGE_HEAD").exists())
        evidence = record["context"]["failure_evidence"]
        self.assertIn(b"solver.py", Path(evidence["unmerged_ref"]["ref"]).read_bytes())
        self.assertIn(b"<<<<<<<", Path(evidence["diff_ref"]["ref"]).read_bytes())
        self.assertEqual(record["context"]["rollback"]["status"], "completed")
        reopened = self.assert_reopen()
        reopened.capture(self.access, context={"role": "after-failed-merge"})

    def test_external_merge_driver_is_not_executed(self):
        base, source, current = self.diverge(conflict=True, attributes=True)
        sentinel = self.f.root / "external-driver-ran"
        self.git(self.repos["a"], "config", "merge.untrusted.driver", "touch " + shlex.quote(str(sentinel)))
        result = self.execute(GitMergeRequest(operation="merge", repo_id="a",
            source_state_refs=[self.selector(source)]))
        self.assert_record(result, current["output_commits"], status="failed")
        self.assertFalse(sentinel.exists())
        self.assertEqual(self.store.heads, current["output_commits"])

    def test_write_scope_denial_records_failure_without_mutating_any_repo(self):
        current = self.capture("current")
        request = GitCommitRequest(operation="commit", before_state_ref=self.selector(current, "b"))
        result = self.execute(request, write_repo_ids=["a"])
        self.assert_record(result, current["output_commits"], status="failed")
        self.assertEqual(self.store.heads, current["output_commits"])
        self.assert_reopen()

    def test_missing_git_object_is_execution_failure_without_head_change(self):
        current = self.capture("current")
        missing = self.f.state("missing-object", git_changes={"a": {"head_commit_sha": "f" * 40}})
        target = RepositoryStateRef(repo_id="a", workspace_state_ref=missing)
        result = self.execute(GitResetRequest(operation="reset", before_state_ref=self.selector(current), target_state_ref=target))
        self.assert_record(result, current["output_commits"], status="failed")
        self.assertEqual(self.store.heads, current["output_commits"])

    def test_mutable_git_identity_does_not_become_a_command_argument(self):
        current = self.capture("current")
        mutable = self.f.state("mutable-identity", git_changes={"a": {"head_commit_sha": "HEAD"}})
        reference = RepositoryStateRef(repo_id="a", workspace_state_ref=mutable)
        result = self.execute(GitCommitRequest(operation="commit", before_state_ref=reference))
        self.assert_record(result, current["output_commits"], status="failed")
        self.assertEqual(self.store.heads, current["output_commits"])

    def test_unrecorded_worktree_is_not_discarded_by_reset(self):
        current = self.capture("current")
        (self.repos["a"] / "solver.py").write_text("unrecorded work\n")
        request = GitResetRequest(operation="reset", before_state_ref=self.selector(current), target_state_ref=self.selector(current))
        with self.assertRaisesRegex(ValueError, "workspace differs"):
            self.execute(request)
        self.assertEqual((self.repos["a"] / "solver.py").read_text(), "unrecorded work\n")
        self.assertEqual(self.store.heads, current["output_commits"])

    def test_one_request_does_not_restart_its_deadline_after_input_check(self):
        current = self.capture("current")
        request = GitCommitRequest(operation="commit", before_state_ref=self.selector(current))
        clock = [time.monotonic()]
        verify = self.store.ensure_current
        checks = 0

        def observe(access):
            nonlocal checks
            verify(access)
            checks += 1
            if checks == 1:
                clock[0] += self.store.timeout_s + 1

        with patch.object(checkpoints_module, "time", SimpleNamespace(monotonic=lambda: clock[0])), \
                patch.object(self.store, "ensure_current", side_effect=observe):
            result = self.execute(request)
        self.assert_record(result, current["output_commits"], status="failed")
        self.assertEqual(self.store.heads, current["output_commits"])
        self.assertIn("allocation", result.error)
        # The recovery budget and operation deadline must not leak into the
        # next independently requested transition.
        self.assertIsNone(self.store._operation_deadline)
        self.assertEqual(self.store.timeout_s, 120.0)
        self.assertEqual(self.execute(request).status, "completed")


class SandboxGitOperationExecutionTests(GitOperationExecutionTests):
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


if __name__ == "__main__":
    unittest.main()
