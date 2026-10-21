"""Pure workflow, repository catalog and shared-workspace identity checks.

No filesystem reads. Runtime path/link checks live in common.validate_call_files;
state/material byte verification is composed by validation.run.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any
import re

from ...models.workspace import WorkflowRef, WorkspaceRef, RepositoryStateRef, WorkspaceStateRef
from .common import nonempty_text, unique_ids


def require(condition: Any, path: str, message: str) -> None:
    if not condition:
        raise ValueError(f"{path}: {message}")


def repository_key(value: Any) -> str:
    return value.repo_id


def source_key(value: Any) -> tuple[str, str, str]:
    return value.source_id, value.commit_sha, value.snapshot_ref


def repository_data(value: Any) -> dict[str, Any]:
    return {field: getattr(value, field) for field in
            ("repo_id", "repo_path", "paper_ids", "source_id", "commit_sha", "snapshot_ref")}


def validate_workflow_reference(actual: WorkflowRef, expected: WorkflowRef, label: str) -> None:
    """Resolve a workflow ID without comparing copied paper metadata."""
    nonempty_text(actual.workflow_id, label + ".workflow_id")
    require(actual.workflow_id == expected.workflow_id, label, "unknown workflow reference")


def validate_repository_reference(value: Any, catalog: Mapping[str, Any], label: str) -> None:
    """Resolve a nonempty repo ID; the registered catalog owns execution paths."""
    nonempty_text(value.repo_id, label + ".repo_id")
    require(value.repo_id in catalog and catalog[value.repo_id] is not None, label, "unknown repository reference")


def canonical_path(value: str, label: str, *, root: bool = False) -> str:
    if root and value == ".":
        return value
    require(isinstance(value, str) and bool(value) and "\x00" not in value and "\\" not in value
            and not PureWindowsPath(value).drive and not value.startswith("/")
            and all(part not in {"", ".", ".."} for part in value.split("/")),
            label, "expected a canonical relative POSIX path")
    require(not any(part.casefold() == ".git" for part in value.split("/")), label,
            "must not target Git metadata")
    return value


def under(path: str, root: str) -> bool:
    return path == root or path.startswith(root + "/")


def absolute_path(value: str) -> PurePosixPath | PureWindowsPath | None:
    windows = PureWindowsPath(value)
    if windows.is_absolute():
        return windows
    posix = PurePosixPath(value)
    return posix if posix.is_absolute() else None


def path_key(path: PurePosixPath | PureWindowsPath) -> str:
    return str(path).casefold() if isinstance(path, PureWindowsPath) else str(path)


def validate_workflow(workflow: WorkflowRef) -> None:
    nonempty_text(workflow.workflow_id, "workflow.workflow_id")
    unique_ids(workflow.paper_ids, "workflow.paper_ids")


def validate_repository_catalog(workflow: WorkflowRef | None, repositories: Sequence[Any]) -> dict[str, Any]:
    """Check layout/identity even before a workspace exists; bind papers when known."""
    if workflow is not None:
        validate_workflow(workflow)
    require(bool(repositories), "repositories", "must retain the complete nonempty catalog")
    unique_ids([repo.repo_id for repo in repositories], "repositories.repo_id")
    sources: set[tuple[str, str, str]] = set()
    paths: list[str] = []
    for repo in repositories:
        label = f"repositories[{repo.repo_id}]"
        canonical_path(repo.repo_path, label + ".repo_path")
        require(".venv" not in [part.casefold() for part in repo.repo_path.split("/")],
                label + ".repo_path", "a repo cannot be mounted inside a venv")
        path = repo.repo_path.casefold()
        require(not any(under(path, other) or under(other, path) for other in paths),
                label + ".repo_path", "repo paths must be unique and non-overlapping")
        paths.append(path)
        unique_ids(repo.paper_ids, label + ".paper_ids")
        if workflow is not None:
            require(set(repo.paper_ids) <= set(workflow.paper_ids), label + ".paper_ids", "paper is outside this workflow")
        key = source_key(repo)
        require(key not in sources, label, "the same source version must share one registered repo entry")
        sources.add(key)
    return {repo.repo_id: repo for repo in repositories}


def match_catalog(actual: Sequence[Any], expected: Sequence[Any], label: str) -> None:
    actual_ids = unique_ids([repo.repo_id for repo in actual], label + ".repo_id")
    expected_catalog = {repo.repo_id: repo for repo in expected}
    for repo in actual:
        validate_repository_reference(repo, expected_catalog, label)
    require(set(actual_ids) == set(expected_catalog), label, "must retain every registered repo reference")


def validate_selection(workflow: WorkflowRef, repositories: Sequence[Any],
                       sequence_ids: Sequence[str], bindings: Sequence[Any]) -> tuple[dict, dict]:
    catalog = validate_repository_catalog(workflow, repositories)
    unique_ids(list(sequence_ids), "sequence_ids")
    targets = set(sequence_ids) or {None}
    ids = [binding.sequence_id for binding in bindings]
    require(len(ids) == len(set(ids)) and set(ids) == targets, "sequence_repository_bindings",
            "must cover exactly the fixed target scopes")
    selected = {}
    for binding in bindings:
        keys = unique_ids([repo.repo_id for repo in binding.repositories], "sequence_repository_bindings.repositories", nonempty=True)
        for repo in binding.repositories:
            validate_repository_reference(repo, catalog, "sequence_repository_bindings.repositories")
        selected[binding.sequence_id] = set(keys)
    require(set().union(*selected.values()) == set(catalog), "repositories",
            "catalog must match all required repos of the fixed target scopes")
    return catalog, selected


def validate_workspace(workspace: WorkspaceRef, *, workflow: WorkflowRef | None = None,
                       repositories: Sequence[Any] | None = None) -> dict:
    catalog = validate_repository_catalog(workspace.workflow, workspace.repositories)
    if workflow is not None:
        validate_workflow_reference(workspace.workflow, workflow, "workspace.workflow")
    if repositories is not None:
        match_catalog(workspace.repositories, repositories, "workspace.repositories")
    nonempty_text(workspace.workspace_id, "workspace.workspace_id")
    reference = nonempty_text(workspace.workspace_ref, "workspace.workspace_ref")
    path = absolute_path(reference)
    if path is not None:
        require(".." not in path.parts and "." not in reference.replace("\\", "/").split("/"),
                "workspace.workspace_ref", "local root must not contain dot components")
        for repo in catalog.values():
            source = absolute_path(repo.snapshot_ref)
            if source is not None and type(path) is type(source):
                require(not path.is_relative_to(source) and not source.is_relative_to(path),
                        "workspace.workspace_ref", "workspace and every source snapshot must be disjoint")
    elif not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", reference):
        canonical_path(reference, "workspace.workspace_ref")
    parent = workspace.parent_state_ref
    require(parent is None or parent.workspace_id != workspace.workspace_id,
            "workspace.parent_state_ref", "creation parent cannot refer to this workspace")
    return catalog


def validate_workspace_registry(workspaces: Mapping[str, WorkspaceRef]) -> None:
    for key, workspace in workspaces.items():
        require(key == workspace.workspace_id, "workspaces", "registry key differs from workspace_id")
        validate_workspace(workspace)
        visited = {key}
        current = workspace
        while current.parent_state_ref is not None:
            parent_id = current.parent_state_ref.workspace_id
            require(parent_id not in visited, "workspace.parent_state_ref", "cyclic creation lineage")
            require(parent_id in workspaces, "workspace.parent_state_ref", "creation parent must be registered")
            parent = workspaces[parent_id]
            validate_workflow_reference(parent.workflow, current.workflow, "workspace.parent_state_ref")
            match_catalog(parent.repositories, current.repositories, "workspace.parent_state_ref.repositories")
            visited.add(parent_id)
            current = parent


def validate_state_owner(state: WorkspaceStateRef | None, workspace: WorkspaceRef | None, label: str) -> None:
    require(state is None or workspace is not None and state.workspace_id == workspace.workspace_id,
            label, "state must belong to the one bound workflow workspace")


def validate_workspace_identity(actual: WorkspaceRef | None, expected: WorkspaceRef | None,
                                label: str) -> None:
    """Resolve a nonempty workspace ID against the supplied registered object."""
    if actual is not None:
        nonempty_text(actual.workspace_id, label + ".workspace_id")
    if expected is not None:
        nonempty_text(expected.workspace_id, label + ".registered_workspace_id")
    require((actual is None and expected is None) or
            (actual is not None and expected is not None and actual.workspace_id == expected.workspace_id),
            label, "belongs to another execution workspace")


def validate_repo_state(state: RepositoryStateRef | None, workspace: WorkspaceRef | None,
                        repo_id: str, label: str) -> None:
    """Check ownership; the material reader resolves the referenced record.

    A repo selector may retain an earlier checkpoint independently of the
    enclosing whole-workspace observation.
    """
    if state is None:
        return
    require(state.repo_id == repo_id, label + ".repo_id", "state selects another repo")
    validate_state_owner(state.workspace_state_ref, workspace, label)


def path_repository(path: str, catalog: Mapping[str, Any], label: str) -> str | None:
    canonical_path(path, label)
    for repo_id, repo in catalog.items():
        if under(path, repo.repo_path):
            return repo_id
        require(not under(repo.repo_path, path), label, "a shared path cannot contain registered repo roots")
    return None