"""Pure repo environment identity, isolation and workflow coverage checks.

No filesystem, install, clone, model or persistence calls. Local path strings
are checked against their owning WorkspaceRef; symlinks, real interpreter
identity, gitignore and material bytes still require runtime observations.
"""
from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath
import re
from typing import Any

from ...models.env_building_and_baseline_reproduction.env_build import (
    EnvBuildResult, WorkflowEnvBuildResult,
)
from ...models.env_building_and_baseline_reproduction.env_inspection import (
    EnvRepositoryRef, WorkflowEnvInspectionResult,
)
from .result_semantics import (
    require, unique, validate_build_context, validate_build_result,
    validate_inspection_result,
)

RepositoryKey = tuple[str, str, str]


def repository_key(value: EnvRepositoryRef) -> RepositoryKey:
    return value.source_id, value.commit_sha, value.snapshot_ref


def _absolute_path(value: str) -> PurePosixPath | PureWindowsPath | None:
    windows = PureWindowsPath(value)
    if windows.is_absolute():
        return windows
    posix = PurePosixPath(value)
    return posix if posix.is_absolute() else None


def _path_key(value: PurePosixPath | PureWindowsPath) -> str:
    text = str(value)
    return text.casefold() if isinstance(value, PureWindowsPath) else text


def validate_repo_environment(result: EnvBuildResult) -> None:
    """Bind a recorded venv to this repo's workspace, not another repo/factory."""
    environment = result.environment
    if environment is None:
        return
    require(result.workspace is not None, "environment", "needs its owning repo workspace")
    if "venv" not in {manager.casefold() for manager in environment.managers}:
        return  # Explicit conda/container/other environments use runtime checks.
    root = _absolute_path(result.workspace.workspace_ref)
    if root is not None:
        require(".." not in root.parts, "workspace.workspace_ref", "local workspace path must be normalized")
    expected = None if root is None else root / "repo" / ".venv"
    actual = _absolute_path(environment.environment_ref)
    if actual is None:
        require(PurePosixPath(environment.environment_ref).parts == ("repo", ".venv"),
                "environment.environment_ref", "venv must be repo/.venv relative to its own workspace")
    else:
        require(expected is not None and _path_key(actual) == _path_key(expected),
                "environment.environment_ref", "venv belongs to another workspace or is outside repo/.venv")
    for runtime in environment.runtimes:
        first = runtime.argv_prefix[0]
        executable = _absolute_path(first)
        basename = PureWindowsPath(first).name if "\\" in first else PurePosixPath(first).name
        python = bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", basename, re.I)
                      or re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", runtime.name, re.I))
        if python:
            require(executable is not None, "environment.runtimes.argv_prefix",
                    "venv Python entrypoint must be explicit and absolute, not inherited from PATH")
        if expected is not None and executable is not None:
            # Other globally installed tools may legitimately support the repo,
            # but an entrypoint claiming to be Python or inside any .venv must
            # belong to this repo's actual recorded environment.
            if python or ".venv" in executable.parts:
                require(".." not in executable.parts and executable.is_relative_to(expected), "environment.runtimes.argv_prefix",
                        "entrypoint uses another repo's venv or the factory interpreter")
                if python:
                    require(executable.parent == expected / "bin" or executable.parent == expected / "Scripts",
                            "environment.runtimes.argv_prefix", "Python must use the venv bin/Scripts entrypoint")
        if python:
            cwd = PurePosixPath(runtime.working_directory)
            require(cwd.parts and cwd.parts[0] == "repo" and ".venv" not in cwd.parts,
                    "environment.runtimes.working_directory", "Python cwd must identify this repo or a repo subdirectory")


def _selection(result: Any) -> tuple[dict[RepositoryKey, EnvRepositoryRef], dict[str | None, set[RepositoryKey]]]:
    unique(result.sequence_ids, "sequence_ids")
    keys = [repository_key(repo) for repo in result.repositories]
    unique(keys, "repositories")
    catalog = dict(zip(keys, result.repositories))
    targets = set(result.sequence_ids) or {None}
    binding_ids = [binding.sequence_id for binding in result.sequence_repository_bindings]
    unique(binding_ids, "sequence_repository_bindings.sequence_id")
    require(set(binding_ids) == targets, "sequence_repository_bindings", "must cover exactly the fixed target scopes")
    bindings = {}
    for binding in result.sequence_repository_bindings:
        members = [repository_key(repo) for repo in binding.repositories]
        unique(members, "sequence_repository_bindings.repositories")
        require(set(members) <= set(catalog), "sequence_repository_bindings.repositories", "references an unselected repo version")
        bindings[binding.sequence_id] = set(members)
    require(set().union(*bindings.values()) == set(catalog), "repositories", "must match the complete repo requirements of selected targets")
    return catalog, bindings


def _check_scope(scope: Any, result: Any, bindings: dict[str | None, set[RepositoryKey]]) -> None:
    key = repository_key(scope)
    require(scope.workflow_id == result.workflow_id, "scope.workflow_id", "repo result belongs to another workflow")
    expected = {sequence for sequence, repos in bindings.items() if sequence is not None and key in repos}
    unique(scope.sequence_ids, "scope.sequence_ids")
    require(set(scope.sequence_ids) == expected, "scope.sequence_ids", "repo result does not cover exactly its assigned target scopes")


def validate_workflow_inspection_result(result: WorkflowEnvInspectionResult) -> None:
    catalog, bindings = _selection(result)
    keys = [repository_key(record.result.scope) for record in result.inspections]
    unique(keys, "inspections.repo")
    unique([record.result.input_id for record in result.inspections], "inspections.input_id")
    unique([(record.inspection_ref.ref, record.inspection_ref.sha256) for record in result.inspections], "inspections.inspection_ref")
    require(set(keys) <= set(catalog), "inspections", "contains an unselected repo/version")
    for record in result.inspections:
        _check_scope(record.result.scope, result, bindings)
        validate_inspection_result(record.result)
    complete = set(keys) == set(catalog) and all(record.result.inspection_status == "complete" for record in result.inspections)
    substantive = any(record.result.inspection_status != "blocked" for record in result.inspections)
    status = "complete" if complete else "partial" if substantive else "blocked"
    require(result.inspection_status == status, "inspection_status", "does not match the full fixed repo coverage")


def validate_workflow_build_result(result: WorkflowEnvBuildResult) -> None:
    catalog, bindings = _selection(result)
    units = [record.result for record in result.builds]
    keys = [repository_key(unit.scope) for unit in units]
    unique(keys, "builds.repo")
    unique([unit.build_id for unit in units], "builds.build_id")
    unique([unit.input_id for unit in units], "builds.input_id")
    unique([(record.build_ref.ref, record.build_ref.sha256) for record in result.builds], "builds.build_ref")
    require(set(keys) <= set(catalog), "builds", "contains an unselected repo/version")
    by_repo = dict(zip(keys, units))
    workspaces = [unit.workspace for unit in units if unit.workspace is not None]
    unique([workspace.workspace_id for workspace in workspaces], "builds.workspace_id")
    unique([workspace.workspace_ref for workspace in workspaces], "builds.workspace_ref")
    paths = [_absolute_path(workspace.workspace_ref) for workspace in workspaces]
    for position, left in enumerate(paths):
        if left is None:
            continue
        require(".." not in left.parts, "builds.workspace_ref", "local workspace path must be normalized")
        for right in paths[position + 1:]:
            if right is not None and type(left) is type(right):
                require(not left.is_relative_to(right) and not right.is_relative_to(left),
                        "builds.workspace_ref", "repo workspaces must be distinct and non-overlapping")
    environments = [unit.environment for unit in units if unit.environment is not None]
    unique([environment.environment_id for environment in environments], "builds.environment_id")
    resolved_environments = []
    for unit in units:
        _check_scope(unit.scope, result, bindings)
        validate_build_result(unit)
        if unit.environment is not None and unit.workspace is not None:
            env_path = _absolute_path(unit.environment.environment_ref)
            root = _absolute_path(unit.workspace.workspace_ref)
            ref = unit.environment.environment_ref
            reference_scheme = bool(re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", ref))
            if env_path is None and not reference_scheme:
                if root is not None:
                    env_path = root / ref
                else:
                    resolved_environments.append((unit.workspace.workspace_ref, ref))
                    continue
            resolved_environments.append(_path_key(env_path) if env_path is not None else ref)
    unique(resolved_environments, "builds.environment_ref")
    target_ids = [item.sequence_id for item in result.readiness]
    unique(target_ids, "readiness.sequence_id")
    require(set(target_ids) == set(bindings), "readiness", "must cover all fixed target scopes")
    for assessment in result.readiness:
        needed = bindings[assessment.sequence_id]
        available = needed & set(by_repo)
        missing = needed - available
        missing_keys = [repository_key(repo) for repo in assessment.missing_repositories]
        unique(missing_keys, "readiness.missing_repositories")
        require(set(missing_keys) == missing, "readiness.missing_repositories", "must preserve all and only required repos without build records")
        build_ids = assessment.repository_build_ids
        unique(build_ids, "readiness.repository_build_ids")
        require(set(build_ids) == {by_repo[key].build_id for key in available}, "readiness.repository_build_ids", "must include every available required repo, including unknown/not_ready")
        statuses = [next(item.status for item in by_repo[key].readiness if item.sequence_id == assessment.sequence_id)
                    for key in available]
        status = "not_ready" if "not_ready" in statuses else "unknown" if missing or "unknown" in statuses else "ready"
        require(assessment.status == status, "readiness.status", "must account for every required repo's current environment")


def validate_workflow_build_context(result: WorkflowEnvBuildResult, inspection: WorkflowEnvInspectionResult) -> None:
    validate_workflow_inspection_result(inspection)
    validate_workflow_build_result(result)
    for field in ("workflow_id", "sequence_ids", "repositories", "sequence_repository_bindings"):
        require(getattr(result, field) == getattr(inspection, field), field, "differs from the fixed workflow inspection")
    inspected = {repository_key(record.result.scope): record for record in inspection.inspections}
    for record in result.builds:
        unit = record.result
        key = repository_key(unit.scope)
        require(key in inspected, "builds", "has no fixed inspection for this repo version")
        fixed = inspected[key]
        require(unit.inspection_ref == fixed.inspection_ref, "builds.inspection_ref", "uses another repo's inspection document")
        validate_build_context(unit, fixed.result)


__all__ = ["repository_key", "validate_repo_environment", "validate_workflow_inspection_result",
           "validate_workflow_build_result", "validate_workflow_build_context"]