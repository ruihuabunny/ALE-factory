"""Create one workflow workspace: verify each local or GitHub source and pin the checkout.

Each repo keeps its own Git history, .venv and local paper materials. Failed
repos stay in the frozen workspace catalog. No agent, environment installation,
push, reset, source-copy fallback or destructive cleanup runs here.
"""
from __future__ import annotations

from contextlib import ExitStack, nullcontext
from copy import deepcopy
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest
import math
from pathlib import Path
import re
import subprocess
import time
from typing import Any
from urllib.parse import urlsplit

from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope, EnvRepositoryRef
from src.contracts.models.repo_discovery.common import PaperIdentity
from src.contracts.models.repo_discovery.repo_discovery_analysis import CandidatePaper
from src.contracts.validation.repo_discovery import is_local_git_source
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_semantics import validate_workspace
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    validate_environment_scope, validate_github_source, validate_workspace_fork,
    validate_reproduction_context_projection,
)
from src.integrations import git
from src.integrations.local_git import clone_local_repository
from src.integrations.github import GitHubClient
from src.integrations.papers import PaperClient
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl
from .baseline_collection import (PROJECT_ROOT, PreparedBaselineReproductionInput,
    environment_fixed_parameters, repository_snapshot_roots)
from .stage_records import (
    WorkspaceAccess, WorkspaceSession, absolute_path, reject_escaping_links,
    require_separate, workspace_exclusive, workspace_session, write_json,
)

PAPER_DIRECTORY = ".ale-papers"


@dataclass(frozen=True)
class CreatedWorkspace:
    """One prepared repo in the shared, complete workflow workspace."""
    workspace: WorkspaceRef
    repository: EnvRepositoryRef
    repository_path: Path
    branch: str
    fork_url: str | None
    upstream_url: str | None
    workspace_ref: DocumentRef
    creation_record_ref: DocumentRef
    paper_materials_ref: DocumentRef
    paper_materials: tuple[dict[str, Any], ...]
    local_git_path: Path | None = None

    @property
    def environment_path(self) -> Path:
        return self.repository_path / ".venv"

    @property
    def paper_directory(self) -> Path:
        return self.repository_path / PAPER_DIRECTORY


@dataclass(frozen=True, kw_only=True)
class WorkspaceCreationRequest:
    """One repo request; all requests must use the same workflow/workspace ID."""
    prepared: PreparedBaselineReproductionInput
    owner: str | None = None
    repo: str | None = None
    local_git_path: Path | None = None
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
    workspace: WorkspaceRef
    workspace_ref: DocumentRef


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
    return {key: metadata.get(key) for key in ("id", "full_name", "clone_url", "fork")} | {
        "parent_id": (metadata.get("parent") or {}).get("id"),
        "network_root_id": (metadata.get("source") or metadata).get("id"),
    }


def _validate_request(item: WorkspaceCreationRequest) -> None:
    local = is_local_git_source(item.prepared.inspection_scope.source_id)
    if local != (item.local_git_path is not None):
        raise ValueError("Only local Git sources require local_git_path")
    if local and (item.fork_organization is not None or item.fork_name is not None):
        raise ValueError("A local Git source cannot have a GitHub fork target")
    for label in ("owner", "repo", "fork_organization", "fork_name"):
        value = getattr(item, label)
        if value is None and (local or label.startswith("fork_")):
            continue
        if (not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", value)
                or value in {".", ".."} or value.startswith("-")):
            raise ValueError(f"Invalid GitHub {label}.")
    prepared = item.prepared
    validate_environment_scope(prepared.inspection_scope, prepared.reproduction_context,
                               environment_fixed_parameters(prepared))
    validate_reproduction_context_projection(prepared.reproduction_context, report=prepared.source_report,
        report_ref=prepared.reproduction_context.source.report_ref,
        sequence_ids=[seq.sequence_id for seq in prepared.reproduction_context.sequences])
    git.run_git(["check-ref-format", "--branch", item.branch], timeout_s=30)


def _prepare_papers(prepared: PreparedBaselineReproductionInput, repository: Path,
                    client: PaperClient, *, check_allocation: Callable[[], None] | None = None) -> tuple[dict[str, Any], ...]:
    """Reuse verified PDFs. Only remote workflows may fall back to indexed URLs.

    Only existing paper IDs/URL/version hints are used; no paper search or
    inferred repo-paper association. Byte changes never replace pinned evidence.
    """
    directory = repository / PAPER_DIRECTORY
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(f"Reserved stage paper directory already exists: {directory}")
    directory.mkdir()
    records = prepared.source_materials.get("upstream_source_materials", {}).get("paper_materials", [])
    indexed = {}
    for record in records:
        if record["paper_id"] in indexed:
            raise ValueError("Duplicate paper material identity in the fixed input.")
        indexed[record["paper_id"]] = record
    local_access = {row["paper_id"]: row for row in prepared.source_materials.get("paper_access", [])}
    materials = []
    for paper_id in prepared.inspection_scope.paper_ids:
        if check_allocation is not None:
            check_allocation()
        record = indexed.get(paper_id)
        if record is None:
            materials.append(dict(paper_id=paper_id, status="missing_record", local_path=None,
                sha256=None, error="No fixed upstream paper material record.", pending_checks=["Provide this paper's fixed source record."]))
            continue
        urls = list(dict.fromkeys(url for url in (record.get("requested_url"), record.get("resolved_url"))
                                  if isinstance(url, str) and urlsplit(url).scheme in {"http", "https"}))
        candidate = CandidatePaper(paper_id=paper_id,
            paper_identity=PaperIdentity.model_validate(dict(url=urls[0] if urls else None, version=record.get("requested_version"))),
            pending_checks=list(record.get("pending_checks", [])))
        access = local_access.get(paper_id, {})
        local = None
        expected_hash = record.get("sha256")
        if expected_hash and access.get("local_path"):
            path = Path(access["local_path"])
            if path.is_absolute():
                try:
                    with path.open("rb") as stream:
                        actual = file_digest(stream, "sha256").hexdigest()
                    if actual == expected_hash:
                        local = path
                except OSError:
                    pass  # Treat an unreadable copy as missing.
        material = client.prepare_paper(candidate, manifest_sha256=record["manifest_sha256"],
            cache_root=directory, local_pdf=local, candidate_urls=urls,
            allow_download=not is_local_git_source(prepared.inspection_scope.source_id))
        saved = material.to_dict()
        saved["expected_sha256"] = expected_hash
        if material.status == "ready" and expected_hash and material.sha256 != expected_hash:
            saved.update(status="hash_mismatch", error="Downloaded/copied bytes differ from the fixed upstream paper hash.")
        saved["upstream_materials_ref"] = prepared.source_materials.get("upstream_materials_ref")
        materials.append(saved)
    return tuple(materials)


def _create_repository(item: WorkspaceCreationRequest, *, workspace: WorkspaceRef,
                       access: WorkspaceAccess,
                       workspace_ref: DocumentRef, github: GitHubClient | None, paper_client: PaperClient,
                       logs: Path, fork_wait_timeout_s: float, clone_timeout_s: float,
                       allocation: Callable[[float], float] | None = None) -> CreatedWorkspace:
    access.require(workspace, exclusive_workspace=True)
    prepared, scope = item.prepared, item.prepared.inspection_scope
    root = Path(workspace.workspace_ref)
    repository = EnvRepositoryRef.model_validate({name: getattr(scope, name) for name in EnvRepositoryRef.model_fields})
    destination = root / repository.repo_path
    logs.mkdir(parents=True)
    request_ref = write_json(logs / "request.json", dict(workspace_ref=workspace_ref, scope=scope,
        source_report_ref=prepared.reproduction_context.source.report_ref, owner=item.owner, repo=item.repo,
        local_git_path=str(item.local_git_path) if item.local_git_path else None,
        branch=item.branch, fork_organization=item.fork_organization, fork_name=item.fork_name,
        fork_wait_timeout_s=fork_wait_timeout_s, clone_timeout_s=clone_timeout_s), record_root=logs)
    step = "verify_source"
    source_record = fork_record = None
    local_path = None
    def allocate(timeout: float) -> float:
        return timeout if allocation is None else allocation(timeout)
    def checkpoint() -> None:
        allocate(30.0)
    try:
        checkpoint()
        if item.local_git_path is not None:
            local_path = absolute_path(item.local_git_path, "local_git_path")
            snapshot = repository_snapshot_roots(prepared)[scope.repo_id]
            source_record = dict(kind="local_git", path=str(local_path), source_id=scope.source_id,
                                 commit_sha=scope.commit_sha, snapshot_ref=scope.snapshot_ref)
            write_json(logs / "source.json", source_record, record_root=logs)
            step = "clone_local"
            cloned = clone_local_repository(
                source=local_path, snapshot=snapshot, source_commit_sha=scope.commit_sha,
                destination=destination, branch=item.branch, timeout_s=allocate(clone_timeout_s))
        else:
            if github is None or item.owner is None or item.repo is None:
                raise ValueError("GitHub source requires a client, owner and repo")
            source = github.get_repository(item.owner, item.repo)
            validate_github_source(scope, source)
            source_record = _repository_record(source)
            write_json(logs / "source.json", source_record, record_root=logs)
            checkpoint()
            if github.resolve_commit(item.owner, item.repo, ref=scope.commit_sha) != scope.commit_sha:
                raise ValueError("GitHub did not resolve the exact discovery commit.")
            step = "ensure_fork"
            fork = github.ensure_fork(item.owner, item.repo, organization=item.fork_organization,
                name=item.fork_name, wait_timeout_s=allocate(fork_wait_timeout_s))
            validate_workspace_fork(source, fork)
            fork_record = _repository_record(fork)
            write_json(logs / "fork.json", fork_record, record_root=logs)
            step = "clone_fork"
            cloned = git.clone_pinned_repository(fork_url=fork["clone_url"], upstream_url=source["clone_url"],
                source_commit_sha=scope.commit_sha, destination=destination, branch=item.branch, timeout_s=allocate(clone_timeout_s))
        step = "verify_checkout"
        reject_escaping_links(destination)
        if (cloned.repository_path != destination or cloned.head_commit_sha != scope.commit_sha
                or git.run_git(["rev-parse", "HEAD"], cwd=destination, timeout_s=allocate(30.0)).stdout.strip() != scope.commit_sha):
            raise ValueError("New repo HEAD differs from the discovery snapshot commit.")
        step = "prepare_papers"
        checkpoint()
        papers = _prepare_papers(prepared, destination, paper_client, check_allocation=checkpoint)
        papers_ref = write_json(logs / "paper_materials.json", list(papers), record_root=logs)
        record_ref = write_json(logs / "creation.json", dict(status="completed", request_ref=request_ref,
            workspace_ref=workspace_ref, repository=repository, scope=scope,
            source_repository=source_record, fork_repository=fork_record,
            repository_path=str(destination), environment_path=str(destination / ".venv"),
            paper_directory=str(destination / PAPER_DIRECTORY), paper_materials_ref=papers_ref,
            branch=cloned.branch, checked_out_commit=cloned.head_commit_sha,
            finished_at=datetime.now(timezone.utc).isoformat(),
            capture_gaps=["No WorkspaceStateManifest captured by workspace creation.",
                          "Submodules, LFS payloads and external data are not automatically prepared."]
                + [f"Paper {row['paper_id']}: {row['status']}" for row in papers if row["status"] != "ready"]), record_root=logs)
        return CreatedWorkspace(workspace=workspace, repository=repository, repository_path=destination,
            branch=cloned.branch, fork_url=cloned.fork_url, upstream_url=cloned.upstream_url,
            workspace_ref=workspace_ref, creation_record_ref=record_ref,
            paper_materials_ref=papers_ref, paper_materials=papers,
            local_git_path=local_path)
    except BaseException as exc:
        write_json(logs / "failure.json", dict(
            status="cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit)) else
                   "timed_out" if isinstance(exc, TimeoutError) else "failed",
            step=step, error_type=type(exc).__name__, error=str(exc), request_ref=request_ref,
            command_failure=(dict(argv=exc.cmd, returncode=getattr(exc, "returncode", None),
                stdout=getattr(exc, "stdout", None), stderr=getattr(exc, "stderr", None))
                if isinstance(exc, subprocess.CalledProcessError) else None),
            workspace_ref=workspace_ref, repository=repository,
            source_repository=source_record, fork_repository=fork_record,
            finished_at=datetime.now(timezone.utc).isoformat()), record_root=logs)
        raise


def create_workspaces(
    requests: Sequence[WorkspaceCreationRequest], *, github: GitHubClient | None = None,
    run_dir: str | Path, workspaces_dir: str | Path | None = None,
    workspace_root: str | Path | None = None, paper_client: PaperClient | None = None,
    fork_wait_timeout_s: float = 180.0, clone_timeout_s: float = 600.0,
    project_root: str | Path = PROJECT_ROOT,
    session: WorkspaceSession | None = None, access: WorkspaceAccess | None = None,
    lock_timeout_s: float = 0.0,
    deadline: float | None = None, run_control: CodexRunControl | None = None,
) -> WorkspaceCreationRun:
    """Prepare the complete repo catalog in ONE new workflow workspace.

    The plural entry point batches repos, not workspace roots. All requests
    share workspace_id/workflow/catalog. Local Git requests use an absolute
    local_git_path and do not need a GitHub client.
    Original commit SHA is preserved even if the fork default branch moved.
    Caller-owned GitHub/PaperClient instances stay open. Partial failures and
    paper preparation gaps are saved; failed repo registrations are retained.
    Creation requires whole-workspace exclusive access, acquired before mkdir,
    forks or clones. Supply either the owning run's session or an existing
    exclusive access handle; borrowed handles are checked, never reacquired or
    closed here. Without either, this call owns a temporary session.
    deadline is an optional monotonic shared deadline. Check cancellation/time
    between native operations and clip fork/clone timeouts to its remainder.
    An in-flight GitHub/PaperClient request uses that caller-owned client's HTTP
    timeout; the stage does not mutate shared client configuration to preempt it.
    """
    requests = deepcopy(tuple(requests))
    if not requests:
        raise ValueError("At least one fixed repo creation request is required.")
    if session is not None and access is not None:
        raise ValueError("Supply session or access, not both.")
    if access is not None and not isinstance(access, WorkspaceAccess):
        raise TypeError("access must be a live WorkspaceAccess.")
    if (isinstance(lock_timeout_s, bool) or not isinstance(lock_timeout_s, (int, float))
            or not math.isfinite(lock_timeout_s) or lock_timeout_s < 0):
        raise ValueError("lock_timeout_s must be finite and nonnegative.")
    if deadline is not None and (isinstance(deadline, bool) or not isinstance(deadline, (int, float)) or not math.isfinite(deadline)):
        raise ValueError("deadline must be a finite monotonic timestamp.")
    def allocation(timeout: float) -> float:
        if run_control is not None:
            run_control.raise_if_cancelled()
        if deadline is None:
            return timeout
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Workspace creation exceeded the shared allocation.")
        return min(timeout, remaining)
    for label, value in (("fork_wait_timeout_s", fork_wait_timeout_s), ("clone_timeout_s", clone_timeout_s)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{label} must be finite and positive.")
    project = absolute_path(project_root, "project_root")
    first = requests[0]
    root = _workspace_path(first.workspace_id, workspace_root, workspaces_dir, project)
    logs = absolute_path(run_dir, "run_dir", base=project)
    for path in (root, logs):
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Refusing to reuse or overwrite {path}")
    workspace = WorkspaceRef.model_validate(dict(workspace_id=first.workspace_id, workspace_ref=str(root),
        workflow=first.prepared.reproduction_context.workflow,
        repositories=[repo.model_dump(mode="json") for repo in first.prepared.reproduction_context.repositories],
        parent_state_ref=None))
    validate_workspace(workspace)
    require_separate(root, project, "Workspace/factory")
    require_separate(logs, root, "Records/workspace")
    seen = set()
    for item in requests:
        allocation(30.0)
        _validate_request(item)
        if item.local_git_path is not None:
            source = absolute_path(item.local_git_path, "local_git_path")
            require_separate(root, source, "Workspace/local Git source")
            require_separate(logs, source, "Records/local Git source")
        elif github is None:
            raise ValueError("GitHub sources require a GitHub client")
        if item.workspace_id != workspace.workspace_id or item.prepared.inspection_scope.repo_id in seen:
            raise ValueError("Repo requests must use one workspace ID and distinct repo IDs.")
        validate_workspace(workspace, workflow=item.prepared.reproduction_context.workflow,
                           repositories=item.prepared.reproduction_context.repositories)
        seen.add(item.prepared.inspection_scope.repo_id)
        for snapshot in repository_snapshot_roots(item.prepared).values():
            require_separate(root, snapshot, "Workspace/any original snapshot")
            require_separate(logs, snapshot, "Records/any original snapshot")
    if seen != {repo.repo_id for repo in workspace.repositories}:
        raise ValueError("Creation requests must cover the complete fixed repo catalog.")
    # Ownership can be reserved before root exists. Only its container is made
    # outside the lock; a competing run must not leave a workspace behind.
    root.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        if access is None:
            owner_session = session if session is not None else stack.enter_context(
                workspace_session(workspace, run_id=str(logs), timeout_s=lock_timeout_s))
            access = stack.enter_context(workspace_exclusive(owner_session, timeout_s=lock_timeout_s))
        access.require(workspace, exclusive_workspace=True)
        if root.exists() or root.is_symlink():
            raise FileExistsError(f"Refusing to reuse or overwrite {root}")
        logs.mkdir(parents=True)
        root.mkdir()  # Reserve once while holding ownership AND exclusive access.
        workspace_ref = write_json(logs / "workspace.json", workspace, record_root=logs)
        started = time.monotonic()
        created, failures = [], []
        try:
            with (PaperClient() if paper_client is None else nullcontext(paper_client)) as client:
                for i, item in enumerate(requests, 1):
                    call_dir = logs / f"repo-{i:04d}"
                    try:
                        created.append(_create_repository(item, workspace=workspace, access=access,
                            workspace_ref=workspace_ref, github=github, paper_client=client, logs=call_dir,
                            fork_wait_timeout_s=fork_wait_timeout_s, clone_timeout_s=clone_timeout_s,
                            allocation=allocation))
                    except Exception as exc:
                        failures.append(WorkspaceCreationFailure(item.prepared.inspection_scope.model_copy(deep=True),
                            item.workspace_id, type(exc).__name__, str(exc), call_dir))
        finally:
            record = write_json(logs / "run.json", dict(workspace=workspace, workspace_ref=workspace_ref,
                requested=[dict(scope=item.prepared.inspection_scope) for item in requests],
                created=[dict(repository=item.repository, creation_record_ref=item.creation_record_ref) for item in created],
                failures=[dict(scope=item.scope, workspace_id=item.workspace_id, error_type=item.error_type,
                    error=item.error, run_dir=str(item.run_dir)) for item in failures],
                elapsed_s=time.monotonic() - started, finished_at=datetime.now(timezone.utc).isoformat()), record_root=logs)
    return WorkspaceCreationRun(tuple(created), tuple(failures), record, workspace, workspace_ref)


def create_workspace(
    prepared: PreparedBaselineReproductionInput, *, github: GitHubClient | None = None,
    owner: str | None = None, repo: str | None = None, local_git_path: Path | None = None,
    workspace_id: str, branch: str, run_dir: str | Path,
    workspace_root: str | Path | None = None, workspaces_dir: str | Path | None = None,
    fork_organization: str | None = None, fork_name: str | None = None,
    paper_client: PaperClient | None = None, fork_wait_timeout_s: float = 180.0,
    clone_timeout_s: float = 600.0, project_root: str | Path = PROJECT_ROOT,
    session: WorkspaceSession | None = None, access: WorkspaceAccess | None = None,
    lock_timeout_s: float = 0.0,
) -> CreatedWorkspace:
    """Convenience entry for a one-repo catalog; use create_workspaces for multi-repo."""
    request = WorkspaceCreationRequest(prepared=prepared, owner=owner, repo=repo, workspace_id=workspace_id,
        local_git_path=local_git_path,
        branch=branch, fork_organization=fork_organization, fork_name=fork_name)
    result = create_workspaces([request], github=github, run_dir=run_dir, workspace_root=workspace_root,
        workspaces_dir=workspaces_dir, paper_client=paper_client, fork_wait_timeout_s=fork_wait_timeout_s,
        clone_timeout_s=clone_timeout_s, project_root=project_root,
        session=session, access=access, lock_timeout_s=lock_timeout_s)
    if result.failures:
        failure = result.failures[0]
        raise RuntimeError(f"Workspace repo creation failed ({failure.error_type}): {failure.error}; records: {failure.run_dir}")
    return result.created[0]


__all__ = ["CreatedWorkspace", "WorkspaceCreationRequest", "WorkspaceCreationFailure",
           "WorkspaceCreationRun", "create_workspace", "create_workspaces"]
