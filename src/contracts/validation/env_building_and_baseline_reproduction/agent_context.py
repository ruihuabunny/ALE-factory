"""Prepare the small environment and attempt views after the baseline input checks."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...models.env_building_and_baseline_reproduction.agent_context import (
    AttemptSummary, BaselineAgentContext, RepositoryEnvironmentContext, WorkflowEnvironmentContext,
)
from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import (
    EnvInspectionResult, WorkflowEnvInspectionResult,
)
from ...models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.reproducibility_analysis.common import DocumentRef
from .common import DocumentReader, strict_json_loads
from .reference_checks import read_nonempty_reference


def _optional_document(ref: DocumentRef, reader: DocumentReader | None) -> dict | None:
    """Only the supplied reader can resolve references. Old records may lack usable details."""
    if reader is not None:
        try:
            data = strict_json_loads(read_nonempty_reference(ref, reader))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError, KeyError, TypeError):
            pass
    return None


def _optional_ref(value: Any) -> DocumentRef | None:
    try:
        return DocumentRef.model_validate(value) if value is not None else None
    except ValueError:
        return None


def _attempt(
    record: ReproductionAttemptRecord, result: BaselineReproductionAttemptResult | None,
    reader: DocumentReader | None,
) -> AttemptSummary:
    view = AttemptSummary.model_validate(record, from_attributes=True)
    if record.validation_ref:
        validation = _optional_document(record.validation_ref, reader) or {}
        view.runtime_ref = _optional_ref(validation.get("runtime_ref"))
        view.artifact_report_ref = _optional_ref(validation.get("artifact_report_ref"))
    # Older records dropped the worker's command log on validation failure.
    # Recover its location without promoting the report to a valid result.
    if result is not None:
        view.summary = result.summary
        log = result.execution_log_ref
    else:
        ref = record.result_ref or record.raw_output_ref
        saved = _optional_document(ref, reader) if ref else None
        log = _optional_ref(saved.get("execution_log_ref")) if saved else None
        if saved and saved.get("attempt_id") == record.attempt_id:
            summary = saved.get("summary")
            if isinstance(summary, str) and summary.strip():
                view.summary = summary
    if view.execution_log_ref is None and log is not None and reader is not None:
        try:
            read_nonempty_reference(log, reader)
            view.execution_log_ref = log
        except (OSError, ValueError, KeyError, TypeError):
            pass  # An invalid optional declaration must not block the next call.
    return view


def prepare_agent_context(
    build: EnvBuildResult | WorkflowEnvBuildResult, history: BaselineReproductionHistoryContext,
    *, worker_repo_ids: Sequence[str] | None = None, read_document: DocumentReader | None = None,
    inspection: WorkflowEnvInspectionResult | None = None,
) -> BaselineAgentContext:
    """None selects the router view. Workers see only their selected repositories."""
    router = worker_repo_ids is None
    workflow = isinstance(build, WorkflowEnvBuildResult)
    if workflow and inspection is None:
        saved = _optional_document(build.inspection_ref, read_document)
        if saved:
            try:
                inspection = WorkflowEnvInspectionResult.model_validate(saved)
            except ValueError:
                pass  # A per-repo inspection may still be available.
    inspections = {r.result.scope.repo_id: r.result for r in inspection.inspections} if inspection else {}
    builds = ({r.result.scope.repo_id: r.result for r in build.builds} if workflow
              else {build.scope.repo_id: build})
    repositories = build.repositories if workflow else [build.scope]
    views = []
    for repo in repositories:
        if worker_repo_ids is not None and repo.repo_id not in worker_repo_ids:
            continue
        unit = builds.get(repo.repo_id)
        source = inspections.get(repo.repo_id)
        if source is None and unit is not None:
            saved = _optional_document(unit.inspection_ref, read_document)
            if saved:
                try:
                    source = EnvInspectionResult.model_validate(saved)
                except ValueError:
                    pass
        # An unavailable or unrelated inspection is never evidence of a satisfied dependency.
        if source and (source.scope.repo_id, source.scope.source_id, source.scope.commit_sha) != (
            repo.repo_id, repo.source_id, repo.commit_sha,
        ):
            source = None
        views.append(RepositoryEnvironmentContext.from_reports(repo.repo_id, source, unit, router=router))
    if not workflow and not views:
        raise ValueError("Selected worker repositories exclude the single environment.")
    return BaselineAgentContext(
        environment=WorkflowEnvironmentContext(repositories=views) if workflow else views[0],
        latest=_attempt(history.latest, history.latest_result, read_document) if history.latest else None,
        history=[_attempt(r, history.history_results.get(r.attempt_id), read_document) for r in history.history],
    )


def validate_agent_context(
    context: BaselineAgentContext, *, build: Mapping[str, Any], history: Mapping[str, Any],
    worker_repo_ids: Sequence[str] | None,
) -> None:
    """只核对本次 repo 范围与历史轮次。环境未就绪、结果缺失都可以正常交接。"""
    env = context.environment
    rows = env.repositories if isinstance(env, WorkflowEnvironmentContext) else [env]
    repositories = build["repositories"] if "repositories" in build else [build["scope"]]
    expected = {r["repo_id"] for r in repositories}
    if worker_repo_ids is not None:
        expected.intersection_update(worker_repo_ids)
    if {r.scope.repo_id for r in rows} != expected:
        raise ValueError("Environment context does not match the selected repositories.")
    if any((row.dependencies is None) != (worker_repo_ids is None) for row in rows):
        raise ValueError("Environment context does not match the agent role.")
    latest = history["latest"]
    if ((context.latest.attempt_id if context.latest else None) != (latest["attempt_id"] if latest else None)
            or [r.attempt_id for r in context.history] != [r["attempt_id"] for r in history["history"]]):
        raise ValueError("Attempt summaries do not match the current history.")
