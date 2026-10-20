"""Pure repo environment identity, isolation and workflow coverage checks.

No filesystem, install, clone, model or persistence calls. Local path strings
are checked against their owning WorkspaceRef; symlinks, real interpreter
identity, gitignore and material bytes still require runtime observations.
"""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath, PureWindowsPath
import re
from typing import Any, cast

from ...models.env_building_and_baseline_reproduction.env_build import (
    EnvBuildResult, RepositoryBuildRecord, WorkflowEnvBuildResult, WorkflowEnvReadinessAssessment,
)
from ...models.env_building_and_baseline_reproduction.env_inspection import (
    EnvRepositoryRef, SequenceRepositoryBinding, WorkflowEnvInspectionResult,
)
from ...models.workspace import WorkspaceStateRef
from .common import unique_ids
from .result_semantics import (
    require, unique, validate_build_context, validate_build_result,
    validate_inspection_result,
)

from .workspace_semantics import (
    repository_key, repository_data, validate_selection, validate_workspace,
    validate_repository_catalog, validate_state_owner, validate_workspace_identity, match_catalog, canonical_path, under,
    absolute_path as _absolute_path, path_key as _path_key,
)

RepositoryKey = str


def validate_repository_environment(workspace: Any, repository: Any, environment: Any) -> None:
    """Bind identity and local environment paths to one repo in a shared root."""
    if environment is None:
        return
    require(workspace is not None, "environment", "needs its owning workflow workspace")
    require(environment.workspace_id == workspace.workspace_id and environment.repo_id == repository.repo_id,
            "environment", "environment workspace/repo identity differs from its owner")
    root = _absolute_path(workspace.workspace_ref)
    repo_path = canonical_path(repository.repo_path, "repository.repo_path")
    expected_repo = None if root is None else root / repo_path
    expected = None if expected_repo is None else expected_repo / ".venv"
    venv = "venv" in {manager.casefold() for manager in environment.managers}
    reference = environment.environment_ref
    actual = _absolute_path(reference)
    is_reference = actual is None and bool(re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", reference))
    if actual is not None:
        require(".." not in actual.parts and "." not in reference.replace(chr(92), "/").split("/"),
                "environment.environment_ref", "local environment must not contain dot components")
        require(expected_repo is not None and actual.is_relative_to(expected_repo),
                "environment.environment_ref", "local environment must belong to its repo")
        if venv:
            require(_path_key(actual) == _path_key(cast(PurePosixPath | PureWindowsPath, expected)), "environment.environment_ref",
                    "venv must be the registered repo's .venv")
    elif is_reference:
        require(not venv, "environment.environment_ref", "a venv needs its explicit local repo path")
    else:
        canonical_path(reference, "environment.environment_ref")
        require(under(reference, repo_path), "environment.environment_ref", "environment belongs to another repo")
        if venv:
            require(reference == repo_path + "/.venv", "environment.environment_ref", "venv must be <repo_path>/.venv")
    for runtime in environment.runtimes:
        cwd = canonical_path(runtime.working_directory, "environment.runtimes.working_directory")
        require(under(cwd, repo_path) and ".venv" not in cwd.split("/"),
                "environment.runtimes.working_directory", "cwd must be inside the owning repo, outside .venv")
        if not venv:
            continue  # Native/conda/container entrypoints still require runtime identity observations.
        first = runtime.argv_prefix[0]
        executable = _absolute_path(first)
        basename = PureWindowsPath(first).name if chr(92) in first else PurePosixPath(first).name
        python = bool(re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", basename, re.I)
                      or re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", runtime.name, re.I))
        if python or ".venv" in first.replace(chr(92), "/").split("/"):
            require(executable is not None and expected is not None
                    and ".." not in executable.parts and executable.is_relative_to(expected),
                    "environment.runtimes.argv_prefix", "entrypoint must use this repo's explicit absolute venv")
            executable = cast(PurePosixPath | PureWindowsPath, executable)
            expected = cast(PurePosixPath | PureWindowsPath, expected)
            if python:
                require(executable.parent in (expected / "bin", expected / "Scripts"),
                        "environment.runtimes.argv_prefix", "Python must use the venv bin/Scripts entrypoint")


def validate_repo_environment(result: EnvBuildResult) -> None:
    validate_repository_environment(result.workspace, result.scope, result.environment)


def _selection(result: Any) -> tuple[dict, dict]:
    return validate_selection(result.workflow, result.repositories, result.sequence_ids, result.sequence_repository_bindings)


def _check_scope(scope: Any, result: Any) -> None:
    key = repository_key(scope)
    require(scope.workflow == result.workflow, "scope.workflow", "repo result belongs to another workflow definition")
    catalog = {repo.repo_id: repo for repo in result.repositories}
    require(key in catalog and repository_data(scope) == repository_data(catalog[key]),
            "scope", "source/path/paper binding differs from the fixed repo catalog")
    unique_ids(scope.sequence_ids, "scope.sequence_ids")
    require(set(scope.sequence_ids) <= set(result.sequence_ids),
            "scope.sequence_ids", "unknown workflow sequence reference")


def validate_workflow_inspection_result(result: WorkflowEnvInspectionResult) -> None:
    catalog, bindings = _selection(result)
    keys = [repository_key(record.result.scope) for record in result.inspections]
    unique(keys, "inspections.repo")
    unique([record.result.input_id for record in result.inspections], "inspections.input_id")
    unique([(record.inspection_ref.ref, record.inspection_ref.sha256) for record in result.inspections], "inspections.inspection_ref")
    require(set(keys) <= set(catalog), "inspections", "contains an unselected repo/version")
    for record in result.inspections:
        _check_scope(record.result.scope, result)
        validate_inspection_result(record.result)
    complete = set(keys) == set(catalog) and all(
        record.result.inspection_status == "complete"
        and {seq for seq, repos in bindings.items() if seq is not None and record.result.scope.repo_id in repos}
            <= set(record.result.scope.sequence_ids)
        for record in result.inspections)
    substantive = any(record.result.inspection_status != "blocked" for record in result.inspections)
    status = "complete" if complete else "partial" if substantive else "blocked"
    require(result.inspection_status == status, "inspection_status", "does not match the full fixed repo coverage")


def aggregate_workflow_readiness(
    builds: Sequence[RepositoryBuildRecord], bindings: Sequence[SequenceRepositoryBinding], *,
    output_state_ref: WorkspaceStateRef | None,
) -> list[WorkflowEnvReadinessAssessment]:
    """Retain repo judgments without claiming an unavailable whole checkpoint."""
    by_repo = {record.result.scope.repo_id: record.result for record in builds}
    assessments = []
    for binding in bindings:
        available = [by_repo[repo.repo_id] for repo in binding.repositories if repo.repo_id in by_repo]
        missing = [repo for repo in binding.repositories if repo.repo_id not in by_repo]
        statuses = [next((item.status for item in unit.readiness
                          if item.sequence_id == binding.sequence_id), "unknown") for unit in available]
        status = ("not_ready" if "not_ready" in statuses else
                  "unknown" if missing or "unknown" in statuses or output_state_ref is None else "ready")
        reason = (f"Required repo coverage {len(available)}/{len(binding.repositories)}; "
                  "all current repo judgments and their saved references are retained.")
        if output_state_ref is None:
            reason += " No final whole-workspace checkpoint is available; repo references do not establish one."
        assessments.append(WorkflowEnvReadinessAssessment(sequence_id=binding.sequence_id, status=status,
            repository_build_ids=[unit.build_id for unit in available], missing_repositories=missing, reason=reason))
    return assessments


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
    if result.workspace is not None:
        validate_workspace(result.workspace, workflow=result.workflow, repositories=result.repositories)
    validate_state_owner(result.input_state_ref, result.workspace, "input_state_ref")
    validate_state_owner(result.output_state_ref, result.workspace, "output_state_ref")
    for unit in units:
        if unit.workspace is not None:
            validate_workspace_identity(unit.workspace, result.workspace, "builds.workspace")
    environments = [unit.environment for unit in units if unit.environment is not None]
    unique([environment.environment_id for environment in environments], "builds.environment_id")
    resolved_environments = []
    for unit in units:
        _check_scope(unit.scope, result)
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
    expected_readiness = {item.sequence_id: item for item in aggregate_workflow_readiness(
        result.builds, result.sequence_repository_bindings, output_state_ref=result.output_state_ref)}
    for assessment in result.readiness:
        needed = bindings[assessment.sequence_id]
        available = needed & set(by_repo)
        missing = needed - available
        missing_keys = [repository_key(repo) for repo in assessment.missing_repositories]
        unique(missing_keys, "readiness.missing_repositories")
        for repo in assessment.missing_repositories:
            require(repo.repo_id in catalog and repository_data(repo) == repository_data(catalog[repo.repo_id]),
                    "readiness.missing_repositories", "missing repo binding differs from the fixed catalog")
        require(set(missing_keys) == missing, "readiness.missing_repositories", "must preserve all and only required repos without build records")
        build_ids = assessment.repository_build_ids
        unique(build_ids, "readiness.repository_build_ids")
        require(set(build_ids) == {by_repo[key].build_id for key in available}, "readiness.repository_build_ids", "must include every available required repo, including unknown/not_ready")
        require(assessment.status == expected_readiness[assessment.sequence_id].status, "readiness.status",
                "must account for required repo judgments and final checkpoint availability")


def validate_workflow_build_context(result: WorkflowEnvBuildResult, inspection: WorkflowEnvInspectionResult) -> None:
    validate_workflow_inspection_result(inspection)
    validate_workflow_build_result(result)
    require(result.workflow.workflow_id == inspection.workflow.workflow_id,
            "workflow", "unknown workflow reference")
    require(set(result.sequence_ids) <= set(inspection.sequence_ids), "sequence_ids", "unknown inspection sequence reference")
    match_catalog(result.repositories, inspection.repositories, "repositories")
    expected = {row.sequence_id: {repo.repo_id for repo in row.repositories}
                for row in inspection.sequence_repository_bindings}
    for row in result.sequence_repository_bindings:
        require(row.sequence_id in expected and {repo.repo_id for repo in row.repositories} == expected[row.sequence_id],
                "sequence_repository_bindings", "unknown sequence or changed repository requirements")
    inspected = {repository_key(record.result.scope): record for record in inspection.inspections}
    for record in result.builds:
        unit = record.result
        key = repository_key(unit.scope)
        require(key in inspected, "builds", "has no fixed inspection for this repo version")
        fixed = inspected[key]
        validate_build_context(unit, fixed.result, sequence_ids=inspection.sequence_ids)


__all__ = ["repository_key", "validate_repo_environment", "validate_workflow_inspection_result",
           "aggregate_workflow_readiness", "validate_workflow_build_result", "validate_workflow_build_context"]
