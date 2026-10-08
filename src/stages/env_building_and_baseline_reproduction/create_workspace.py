"""Create a workspace deterministically: verify source -> ensure fork -> clone.

No model call, source-copy fallback, environment installation, push, reset or
cleanup. The source triple remains discovery's original identity; the writable
fork and work branch are execution locations, never a replacement provenance.
"""
from __future__ import annotations

from copy import deepcopy
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import subprocess
import time
from typing import Any

from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    validate_environment_scope, validate_github_source, validate_workspace_fork,
    validate_reproduction_context_projection,
)
from src.integrations import git
from src.integrations.github import GitHubClient
from .baseline_collection import PROJECT_ROOT, PreparedBaselineReproductionInput
from .stage_records import absolute_path, reject_escaping_links, require_separate, write_json


@dataclass(frozen=True)
class CreatedWorkspace:
    """Internal stage handoff; WorkspaceRef is still the public identity contract."""
    workspace: WorkspaceRef
    repository_path: Path
    branch: str
    fork_url: str
    upstream_url: str
    workspace_ref: DocumentRef
    creation_record_ref: DocumentRef

    @property
    def environment_path(self) -> Path:
        return self.repository_path / ".venv"


@dataclass(frozen=True, kw_only=True)
class WorkspaceCreationRequest:
    """One already collected repo version; never combine dependency scopes."""
    prepared: PreparedBaselineReproductionInput
    owner: str
    repo: str
    workspace_id: str
    branch: str
    fork_organization: str | None = None
    fork_name: str | None = None


@dataclass(frozen=True)
class WorkspaceCreationFailure:
    scope: EnvInspectionScope
    workspace_id: str
    error_type: str
    error: str
    run_dir: Path


@dataclass(frozen=True)
class WorkspaceCreationRun:
    created: tuple[CreatedWorkspace, ...]
    failures: tuple[WorkspaceCreationFailure, ...]
    record_ref: DocumentRef


def _workspace_path(workspace_id: str, workspace_root: str | Path | None,
                    workspaces_dir: str | Path | None, project: Path) -> Path:
    if (not isinstance(workspace_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", workspace_id)
            or workspace_id in {".", ".."}):
        raise ValueError("workspace_id must be a single safe directory name.")
    if workspace_root is not None and workspaces_dir is not None:
        raise ValueError("Supply workspace_root or workspaces_dir, not both.")
    if workspace_root is not None:
        root = absolute_path(workspace_root, "workspace_root", base=project)
    else:
        container = (project.parent / "ALE-factory-workspaces" / "workspaces"
                     if workspaces_dir is None else absolute_path(workspaces_dir, "workspaces_dir", base=project))
        root = container / workspace_id
    if root.name != workspace_id:
        raise ValueError("The workspace root must be workspaces/<workspace_id>.")
    return root


def _repository_record(metadata: dict[str, Any]) -> dict[str, Any]:
    # Persist only provenance fields, not credentials or an entire client/session.
    return {key: metadata.get(key) for key in ("id", "full_name", "clone_url", "fork")} | {
        "parent_id": (metadata.get("parent") or {}).get("id"),
        "network_root_id": (metadata.get("source") or metadata).get("id"),
    }


def create_workspace(
    prepared: PreparedBaselineReproductionInput, *, github: GitHubClient,
    owner: str, repo: str, workspace_id: str, workspace_root: str | Path | None = None,
    branch: str, run_dir: str | Path,
    workspaces_dir: str | Path | None = None,
    fork_organization: str | None = None, fork_name: str | None = None,
    fork_wait_timeout_s: float = 180.0, clone_timeout_s: float = 600.0,
    project_root: str | Path = PROJECT_ROOT,
) -> CreatedWorkspace:
    """Prepare one NEW independent root with a repo/ clone of a matching fork.

    github is caller-owned and remains open. HTTPS Git authentication uses the
    caller's Git credential setup; never insert the API token into clone URLs.
    A pre-existing matching fork may be reused, but root/run_dir must be new.
    A source already owned by the fork destination is an error, not permission
    to skip the fork. Fork/clone failures retain diagnostics and partial files.

    The exact commit from prepared.inspection_scope is resolved explicitly and
    passed to clone_pinned_repository. No default-branch lookup supplies a new
    source revision. Submodule/LFS/data preparation remains an explicit build
    obligation; clone success is neither environment ready nor reproduction.
    """
    prepared = deepcopy(prepared)
    for label, value in (("owner", owner), ("repo", repo),
                         ("fork_organization", fork_organization), ("fork_name", fork_name)):
        if value is not None and (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value)
                                  or value in {".", ".."} or value.startswith("-")):
            raise ValueError(f"Invalid GitHub {label}.")
    if owner is None or repo is None:
        raise ValueError("GitHub owner/repo are required.")
    for label, value in (("fork_wait_timeout_s", fork_wait_timeout_s), ("clone_timeout_s", clone_timeout_s)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{label} must be finite and positive.")
    scope = prepared.inspection_scope.model_copy(deep=True)
    validate_environment_scope(scope, prepared.reproduction_context, prepared.fixed_parameters)
    validate_reproduction_context_projection(
        prepared.reproduction_context, report=prepared.source_report,
        report_ref=prepared.reproduction_context.source.report_ref, sequence_ids=scope.sequence_ids,
    )
    project = absolute_path(project_root, "project_root")
    root = _workspace_path(workspace_id, workspace_root, workspaces_dir, project)
    logs = absolute_path(run_dir, "run_dir", base=project)
    snapshot = absolute_path(prepared.source_materials["source_access"]["local_path"], "snapshot location")
    require_separate(root, project, "Workspace and development repository")
    require_separate(root, snapshot, "Workspace and original snapshot")
    require_separate(logs, root, "Records and workspace")
    require_separate(logs, snapshot, "Records and original snapshot")
    for path in (root, logs):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to reuse or overwrite {path}")
    workspace = WorkspaceRef(
        workspace_id=workspace_id, workspace_ref=str(root), source_id=scope.source_id,
        source_commit_sha=scope.commit_sha, source_snapshot_ref=scope.snapshot_ref,
        parent_state_ref=None,
    )
    git.run_git(["check-ref-format", "--branch", branch], timeout_s=min(clone_timeout_s, 30))
    logs.mkdir(parents=True)
    request_ref = write_json(logs / "request.json", dict(
        workspace=workspace, scope=scope, source_report_ref=prepared.reproduction_context.source.report_ref,
        owner=owner, repo=repo, branch=branch, fork_organization=fork_organization,
        fork_name=fork_name, fork_wait_timeout_s=fork_wait_timeout_s, clone_timeout_s=clone_timeout_s,
    ))
    step = "reserve_workspace"
    source_record = fork_record = None
    try:
        root.mkdir(parents=True)  # Exclusive before creating a remote fork.
        step = "verify_source"
        source = github.get_repository(owner, repo)
        validate_github_source(scope, source)
        source_record = _repository_record(source)
        write_json(logs / "source.json", source_record)
        actual_commit = github.resolve_commit(owner, repo, ref=scope.commit_sha)
        if actual_commit != scope.commit_sha:
            raise ValueError("GitHub did not resolve the exact discovery commit.")
        step = "ensure_fork"
        fork = github.ensure_fork(owner, repo, organization=fork_organization,
                                  name=fork_name, wait_timeout_s=fork_wait_timeout_s)
        validate_workspace_fork(source, fork)
        fork_record = _repository_record(fork)
        write_json(logs / "fork.json", fork_record)
        step = "clone_fork"
        cloned = git.clone_pinned_repository(
            fork_url=fork["clone_url"], upstream_url=source["clone_url"],
            source_commit_sha=scope.commit_sha, destination=root / "repo", branch=branch,
            timeout_s=clone_timeout_s,
        )
        step = "verify_checkout"
        reject_escaping_links(cloned.repository_path)
        # Bind observed checkout facts as well as the integration's return value.
        if (cloned.repository_path != root / "repo" or cloned.head_commit_sha != scope.commit_sha
                or git.run_git(["rev-parse", "HEAD"], cwd=root / "repo").stdout.strip() != scope.commit_sha):
            raise ValueError("New workspace HEAD differs from the discovery snapshot commit.")
        workspace_ref = write_json(logs / "workspace.json", workspace)
        record_ref = write_json(logs / "creation.json", dict(
            status="completed", request_ref=request_ref, workspace_ref=workspace_ref,
            source_repository=source_record, fork_repository=fork_record,
            repository_path=str(cloned.repository_path), environment_path=str(root / "repo" / ".venv"),
            scope=scope, branch=cloned.branch,
            checked_out_commit=cloned.head_commit_sha,
            finished_at=datetime.now(timezone.utc).isoformat(),
            capture_gaps=["No WorkspaceStateManifest captured by workspace creation.",
                          "Submodules, LFS payloads and external data are not automatically prepared."],
        ))
        return CreatedWorkspace(workspace=workspace, repository_path=cloned.repository_path,
                                branch=cloned.branch, fork_url=cloned.fork_url,
                                upstream_url=cloned.upstream_url, workspace_ref=workspace_ref,
                                creation_record_ref=record_ref)
    except BaseException as exc:
        write_json(logs / "failure.json", dict(
            status="cancelled" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed",
            step=step, error_type=type(exc).__name__, error=str(exc), request_ref=request_ref,
            command_failure=(dict(argv=exc.cmd, returncode=getattr(exc, "returncode", None),
                                  stdout=getattr(exc, "stdout", None), stderr=getattr(exc, "stderr", None))
                             if isinstance(exc, subprocess.CalledProcessError) else None),
            workspace_root=str(root), source_repository=source_record, fork_repository=fork_record,
            finished_at=datetime.now(timezone.utc).isoformat(),
        ))
        raise


def create_workspaces(
    requests: Sequence[WorkspaceCreationRequest], *, github: GitHubClient,
    run_dir: str | Path, workspaces_dir: str | Path | None = None,
    fork_wait_timeout_s: float = 180.0, clone_timeout_s: float = 600.0,
    project_root: str | Path = PROJECT_ROOT,
) -> WorkspaceCreationRun:
    """Fork/clone each fixed repo version into its own root, retaining failures.

    All locations and scope bindings are checked before the first remote action.
    The caller supplies one prepared envelope per required repo version; this
    function does not discover or authorize additional repositories.
    """
    requests = tuple(deepcopy(tuple(requests)))
    if not requests:
        raise ValueError("At least one fixed repo creation request is required.")
    project = absolute_path(project_root, "project_root")
    logs = absolute_path(run_dir, "run_dir", base=project)
    if logs.exists() or logs.is_symlink():
        raise FileExistsError(logs)
    keys = set()
    ids = set()
    roots = []
    snapshots = []
    workflow = requests[0].prepared.inspection_scope.workflow_id
    for item in requests:
        scope = item.prepared.inspection_scope
        validate_environment_scope(scope, item.prepared.reproduction_context, item.prepared.fixed_parameters)
        validate_reproduction_context_projection(item.prepared.reproduction_context, report=item.prepared.source_report,
            report_ref=item.prepared.reproduction_context.source.report_ref, sequence_ids=scope.sequence_ids)
        key = (scope.source_id, scope.commit_sha, scope.snapshot_ref)
        if key in keys or item.workspace_id in ids or scope.workflow_id != workflow:
            raise ValueError("Creation requests need one workflow and distinct repo versions/workspace IDs.")
        keys.add(key)
        ids.add(item.workspace_id)
        root = _workspace_path(item.workspace_id, None, workspaces_dir, project)
        if root.exists() or root.is_symlink():
            raise FileExistsError(root)
        require_separate(root, project, "Workspace/factory")
        require_separate(logs, root, "Records/workspace")
        roots.append(root)
        snapshot = absolute_path(item.prepared.source_materials["source_access"]["local_path"], "snapshot location")
        require_separate(logs, snapshot, "Records/snapshot")
        snapshots.append(snapshot)
        git.run_git(["check-ref-format", "--branch", item.branch], timeout_s=30)
    for root in roots:
        for snapshot in snapshots:
            require_separate(root, snapshot, "Workspace/any original snapshot")
    logs.mkdir(parents=True)
    started = time.monotonic()
    created = []
    failures = []
    try:
        for item, root in zip(requests, roots):
            call_dir = logs / item.workspace_id
            try:
                created.append(create_workspace(item.prepared, github=github, owner=item.owner, repo=item.repo,
                    workspace_id=item.workspace_id, workspace_root=root, branch=item.branch, run_dir=call_dir,
                    fork_organization=item.fork_organization, fork_name=item.fork_name,
                    fork_wait_timeout_s=fork_wait_timeout_s, clone_timeout_s=clone_timeout_s, project_root=project))
            except Exception as exc:
                failures.append(WorkspaceCreationFailure(item.prepared.inspection_scope.model_copy(deep=True),
                    item.workspace_id, type(exc).__name__, str(exc), call_dir))
    finally:
        record = write_json(logs / "run.json", dict(
            workflow_id=workflow, requested=[dict(workspace_id=item.workspace_id, scope=item.prepared.inspection_scope)
                                            for item in requests],
            created=[dict(workspace=item.workspace, creation_record_ref=item.creation_record_ref) for item in created],
            failures=[dict(scope=item.scope, workspace_id=item.workspace_id, error_type=item.error_type,
                           error=item.error, run_dir=str(item.run_dir)) for item in failures],
            elapsed_s=time.monotonic() - started, finished_at=datetime.now(timezone.utc).isoformat()))
    return WorkspaceCreationRun(tuple(created), tuple(failures), record)


__all__ = ["CreatedWorkspace", "WorkspaceCreationRequest", "WorkspaceCreationFailure",
           "WorkspaceCreationRun", "create_workspace", "create_workspaces"]