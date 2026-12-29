"""Offline tests for local inputs and real, independent Stage 5 Git checkouts."""

from copy import deepcopy
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import Mock, patch

from src.contracts.models.repo_discovery.common import DiscoverySpec
from src.contracts.models.repo_discovery.repo_discovery_analysis import RepoIdentity
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.validation.repo_discovery import RepoDiscoverySemanticError, validate_repo_identity_semantics
from src.integrations.git import run_git
from src.integrations.papers import PaperClient
from src.stages.env_building_and_baseline_reproduction import build_repo_env as stage
from src.stages.env_building_and_baseline_reproduction.baseline_collection import PreparedBaselineReproductionInput
from src.stages.env_building_and_baseline_reproduction.create_workspace import _prepare_papers, create_workspace
from src.stages.env_building_and_baseline_reproduction.git_checkpoints import GitCheckpointStore
from src.stages.env_building_and_baseline_reproduction.stage_records import workspace_session, workspace_exclusive
from workflow_workspace_fixtures import WorkflowFixture


def git(path, *args):
    return run_git(["-c", "user.name=Fixture", "-c", "user.email=test@example.org", *args], cwd=path).stdout.strip()


class RepositoryIdentityTests(unittest.TestCase):
    def test_venue_filter_optional(self):
        self.assertEqual(DiscoverySpec().venues, [])
        self.assertEqual(DiscoverySpec(venues=["example"]).venues, ["example"])

    def test_url_optional_only_for_local_sources(self):
        for source_id in ("local_git:example", "wiscientist:run"):
            identity = RepoIdentity(source_id=source_id, owner="a", name="b")
            self.assertIsNone(identity.repo_url)
            validate_repo_identity_semantics(identity)
        for source_id in ("github:123", "local_git:", "unknown"):
            identity = RepoIdentity(source_id=source_id, owner="a", name="b")
            with self.assertRaisesRegex(RepoDiscoverySemanticError, "repo_url"):
                validate_repo_identity_semantics(identity)
        validate_repo_identity_semantics(
            RepoIdentity(source_id="github:123", owner="a", name="b", repo_url="https://github.com/a/b")
        )


class LocalWorkspaceTests(unittest.TestCase):
    def setUp(self):
        f = WorkflowFixture(self, count=1)
        self.root = f.root
        self.source = f.root / "source repo"
        self.source.mkdir()
        git(self.source, "init", "--template=", "-b", "main")
        private = self.source / "unrelated"
        private.write_text("old")
        git(self.source, "add", ".")
        git(self.source, "commit", "-m", "earlier history")
        private.unlink()
        script = self.source / "sim/main.py"
        script.parent.mkdir()
        script.write_text("print(1)\n")
        script.chmod(0o755)
        git(self.source, "add", "-A")
        git(self.source, "commit", "-m", "pinned")
        self.pin = git(self.source, "rev-parse", "HEAD")
        snapshot = Path(f.repos[0]["snapshot_ref"])
        shutil.copytree(script.parent, snapshot / "sim")
        self.frozen = snapshot / "sim/main.py"
        script.write_text("print(2)\n")
        git(self.source, "commit", "-am", "newer")

        fields = dict(source_id="local_git:example", commit_sha=self.pin)
        for row in [f.repos[0], f.context["source"], f.context["repositories"][0],
                    *(b["repositories"][0] for b in f.context["sequence_repository_bindings"])]:
            row.update(fields)
        report = f.report.model_copy(update={"input": f.report.input.model_copy(update=fields)})
        f.context["source"]["report_ref"] = f.save(report.model_dump(mode="json"))
        scope = EnvInspectionScope.model_validate({**f.build["builds"][0]["result"]["scope"], **fields})
        fixed = {k: deepcopy(v) for k, v in f.fixed.items() if k not in {"context_ref", "env_build_ref"}}
        materials = dict(source_access=dict(local_path=str(snapshot)),
                         repository_access=[dict(repository=f.repos[0], local_path=str(snapshot))])
        self.prepared = PreparedBaselineReproductionInput(report, ReproductionContext.model_validate(f.context),
                                                          fixed, scope, snapshot, materials, ())

    def create(self, **options):
        options.setdefault("local_git_path", self.source)
        return create_workspace(self.prepared, workspace_id="local-ws", branch="reproduce",
                                run_dir=self.root / "creation", workspaces_dir=self.root,
                                paper_client=Mock(), **options)

    def inspect(self, created):
        opts = stage.EnvironmentAgentOptions(timeout_s=10)
        return stage.build_repo_env(self.prepared, created, run_dir=self.root / "build",
            inspection_input_id="inspect", build_input_id="build-input", build_id="build",
            id_namespace="local", inspection_options=opts, build_options=opts,
            verification_requirements=[], runtime_context={})

    def test_changed_local_paper_does_not_trigger_http_recovery(self):
        paper_id = self.prepared.inspection_scope.paper_ids[0]
        pdf = self.root / "changed.pdf"
        pdf.write_bytes(b"%PDF-1.4\\n%%EOF\\n")
        self.prepared.source_materials.update(
            upstream_source_materials=dict(paper_materials=[
                dict(paper_id=paper_id, manifest_sha256="b" * 64, sha256="a" * 64,
                     requested_url="https://example.org/paper.pdf")]),
            paper_access=[dict(paper_id=paper_id, local_path=str(pdf))],
        )
        with patch("httpx.Client.send", side_effect=AssertionError("unexpected HTTP")) as send, PaperClient() as client:
            materials = _prepare_papers(self.prepared, self.root, client)
            send.assert_not_called()
        self.assertEqual(materials[0]["status"], "needs_resolution")
        self.assertIsNone(materials[0]["local_path"])

    def test_pinned_checkout_and_environment_preflight_without_github(self):
        created = self.create()
        repo = created.repository_path
        self.assertEqual(created.local_git_path, self.source)
        self.assertIsNone(created.fork_url)
        self.assertIsNone(created.upstream_url)
        self.assertEqual(git(repo, "rev-parse", "HEAD"), self.pin)
        self.assertEqual(git(repo, "rev-list", "--count", "HEAD"), "1")
        self.assertEqual(git(repo, "remote"), "")
        self.assertFalse((repo / ".git/objects/info/alternates").exists())
        script = repo / "sim/main.py"
        self.assertEqual(script.read_bytes(), self.frozen.read_bytes())
        self.assertTrue(script.stat().st_mode & 0o100)
        record = json.loads(Path(created.creation_record_ref.ref).read_bytes())
        self.assertEqual(record["source_repository"]["kind"], "local_git")
        self.assertIsNone(record["fork_repository"])
        directory = self.root / "checkpoints"
        with workspace_session(created.workspace, run_id=str(directory)) as session, workspace_exclusive(session) as access:
            store = GitCheckpointStore(created.workspace, directory)
            store.capture(access, context={"role": "initial"})
            self.assertEqual(git(repo, "rev-parse", "HEAD^"), self.pin)
            GitCheckpointStore.open(created.workspace, directory, access=access)
        with patch.object(stage, "call_agent", side_effect=RuntimeError("stop before model")) as agent:
            result = self.inspect(created)
            agent.assert_called_once()
            self.assertEqual(json.loads(Path(result.record_ref.ref).read_bytes())["error"]["message"], "stop before model")
        script.write_text("workspace only")
        self.assertEqual((self.source / "sim/main.py").read_text(), "print(2)\n")
        self.assertEqual(self.frozen.read_text(), "print(1)\n")

    def test_added_remote_rejected_before_inspection(self):
        created = self.create()
        git(created.repository_path, "remote", "add", "origin", str(self.source))
        with self.assertRaisesRegex(ValueError, "unexpectedly has a remote"):
            self.inspect(created)

    def test_unrelated_history_rejected_before_inspection(self):
        created = self.create()
        repo = created.repository_path
        unrelated = git(repo, "commit-tree", "HEAD^{tree}", "-m", "unrelated")
        git(repo, "update-ref", "HEAD", unrelated)
        with self.assertRaisesRegex(ValueError, "branch containing the pinned commit"):
            self.inspect(created)

    def test_tampered_snapshot_rejected(self):
        self.frozen.write_text("changed")
        with self.assertRaisesRegex(RuntimeError, "differs from the pinned commit"):
            self.create()

    def test_extra_link_rejected(self):
        (self.frozen.parent / "link").symlink_to(self.source)
        with self.assertRaisesRegex((RuntimeError, ValueError), "symlink|link"):
            self.create()

    def test_local_source_requires_explicit_path_and_no_fork(self):
        with self.assertRaisesRegex(ValueError, "local_git_path"):
            self.create(local_git_path=None)
        with self.assertRaisesRegex(ValueError, "fork target"):
            self.create(fork_name="fork")
