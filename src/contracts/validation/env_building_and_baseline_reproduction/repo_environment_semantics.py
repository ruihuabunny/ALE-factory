"""Workflow environment reference resolution and report aggregation.

No installation, venv, package, ignored-file or runtime revalidation.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ...models.env_building_and_baseline_reproduction.env_build import RepositoryBuildRecord, WorkflowEnvBuildResult, WorkflowEnvReadinessAssessment
from ...models.env_building_and_baseline_reproduction.env_inspection import (
    EnvRepositoryRef, SequenceRepositoryBinding, WorkflowEnvInspectionResult,
)
from ...models.workspace import WorkspaceStateRef
from .common import unique_ids
from .result_semantics import (
    require, unique, validate_build_context, validate_build_result,
    validate_inspection_result,
)

from .workspace_semantics import repository_key, validate_workflow_reference, validate_repository_reference, validate_selection, validate_repository_catalog, match_catalog

RepositoryKey = str


def _selection(result: Any) -> tuple[dict, dict]:
    return validate_selection(result.workflow, result.repositories, result.sequence_ids, result.sequence_repository_bindings)


def _check_scope(scope: Any, result: Any) -> None:
    validate_workflow_reference(scope.workflow, result.workflow, "scope.workflow")
    catalog = {repo.repo_id: repo for repo in result.repositories}
    validate_repository_reference(scope, catalog, "scope")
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
                  "unknown" if missing or "unknown" in statuses else "ready")
        reason = (f"Required repo coverage {len(available)}/{len(binding.repositories)}; "
                  "all current repo judgments and their saved references are retained.")
        assessments.append(WorkflowEnvReadinessAssessment(sequence_id=binding.sequence_id, status=status,
            repository_build_ids=[unit.build_id for unit in available], missing_repositories=missing, reason=reason))
    return assessments


def validate_workflow_build_result(result: WorkflowEnvBuildResult) -> None:
    """Resolve cited repository/build/sequence IDs without rechecking envs."""
    catalog = {repo.repo_id: repo for repo in result.repositories}
    builds = {row.result.build_id: row.result for row in result.builds}
    for row in result.builds:
        _check_scope(row.result.scope, result)
        validate_build_result(row.result)
    for assessment in result.readiness:
        require(assessment.sequence_id is None or assessment.sequence_id in result.sequence_ids,
                "readiness.sequence_id", "unknown sequence reference")
        for build_id in assessment.repository_build_ids:
            require(build_id in builds, "readiness.repository_build_ids", "unknown build reference")
        for repo in assessment.missing_repositories:
            validate_repository_reference(repo, catalog, "readiness.missing_repositories")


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
        require(row.sequence_id in expected and {repo.repo_id for repo in row.repositories} <= set(repo.repo_id for repo in inspection.repositories),
                "sequence_repository_bindings", "unknown sequence or repository reference")
    inspected = {repository_key(record.result.scope): record for record in inspection.inspections}
    for record in result.builds:
        unit = record.result
        key = repository_key(unit.scope)
        require(key in inspected, "builds", "has no fixed inspection for this repo version")
        fixed = inspected[key]
        validate_build_context(unit, fixed.result, sequence_ids=inspection.sequence_ids)


__all__ = ["repository_key", "validate_workflow_inspection_result",
           "aggregate_workflow_readiness", "validate_workflow_build_result", "validate_workflow_build_context"]
