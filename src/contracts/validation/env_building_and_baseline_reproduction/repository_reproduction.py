"""Repo-scoped execution bindings for baseline calls, without I/O or mutation.

The workflow environment document is the fixed repository catalog. Singular
workspace/environment fields remain its context-source projection, never a
shared environment for all repositories.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import SimpleNamespace
import re
from typing import Any

from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import BaselineReproductionHistoryContext
from .common import contract_data
from .repo_environment_semantics import repository_key, validate_repo_environment, _absolute_path, _path_key
from .result_semantics import require, unique

EnvironmentBuild = EnvBuildResult | WorkflowEnvBuildResult


def normalize_environment(value: EnvironmentBuild | Mapping[str, Any]) -> EnvironmentBuild:
    model = (WorkflowEnvBuildResult if isinstance(value, WorkflowEnvBuildResult)
             or isinstance(value, Mapping) and "repositories" in value else EnvBuildResult)
    return model.model_validate(contract_data(model, value))


def environment_catalog(build: EnvironmentBuild) -> tuple[dict, dict, dict]:
    """Return exact repository identities, per-repo builds and sequence bindings."""
    if isinstance(build, WorkflowEnvBuildResult):
        return ({repository_key(repo): repo for repo in build.repositories},
                {repository_key(record.result.scope): record.result for record in build.builds},
                {item.sequence_id: {repository_key(repo) for repo in item.repositories}
                 for item in build.sequence_repository_bindings})
    repo = EnvRepositoryRef(source_id=build.scope.source_id, commit_sha=build.scope.commit_sha,
                            snapshot_ref=build.scope.snapshot_ref)
    key = repository_key(repo)
    return {key: repo}, {key: build}, {seq: {key} for seq in build.scope.sequence_ids}


def validate_environment_selection(build: EnvironmentBuild, context: ReproductionContext,
                                   sequence_ids: Sequence[str]) -> None:
    catalog, _, bindings = environment_catalog(build)
    require(repository_key(context.source) in catalog, "env_build.repositories", "missing the fixed context source repository/version")
    workflow = build.workflow_id if isinstance(build, WorkflowEnvBuildResult) else build.scope.workflow_id
    require(workflow == context.source.scope.workflow_id, "env_build.workflow_id", "differs from the context workflow")
    require(set(sequence_ids) <= set(bindings), "env_build.sequence_ids", "missing selected sequence repository requirements")


def _rows(rows: Sequence[Any], *, label: str, state_fields: Sequence[str]) -> tuple[dict, dict]:
    keys = [repository_key(row.repository) for row in rows]
    unique(keys, label + ".repository")
    by_key = dict(zip(keys, rows))
    workspaces = [row.workspace for row in rows if row.workspace is not None]
    unique([ws.workspace_id for ws in workspaces], label + ".workspace_id")
    unique([ws.workspace_ref for ws in workspaces], label + ".workspace_ref")
    paths = [_absolute_path(ws.workspace_ref) for ws in workspaces]
    for i, left in enumerate(paths):
        if left is not None:
            require(".." not in left.parts, label + ".workspace_ref", "local workspace path must be normalized")
            for right in paths[i + 1:]:
                if right is not None and type(left) is type(right):
                    require(not left.is_relative_to(right) and not right.is_relative_to(left), label + ".workspace_ref",
                            "repo workspaces must be distinct and non-overlapping")
    environments = [row.environment for row in rows if row.environment is not None]
    unique([env.environment_id for env in environments], label + ".environment_id")
    environment_refs = []
    for row in rows:
        ws, repo = row.workspace, row.repository
        if ws is not None:
            require((ws.source_id, ws.source_commit_sha, ws.source_snapshot_ref) == repository_key(repo),
                    label + ".workspace", "workspace source differs from its repository/version")
        for field in state_fields:
            state = getattr(row, field)
            require(state is None or ws is not None and state.workspace_id == ws.workspace_id,
                    label + "." + field, "state belongs to another repo workspace")
        validate_repo_environment(SimpleNamespace(workspace=ws, environment=row.environment))
        if row.environment is not None:
            path = _absolute_path(row.environment.environment_ref)
            root = _absolute_path(ws.workspace_ref)
            if path is None and root is not None and ":" not in row.environment.environment_ref:
                path = root / row.environment.environment_ref
            ref = row.environment.environment_ref
            environment_refs.append(_path_key(path) if path is not None
                                    else ref if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", ref)
                                    else (ws.workspace_ref, ref))
    unique(environment_refs, label + ".environment_ref")
    return by_key, {row.workspace.workspace_id: repository_key(row.repository)
                    for row in rows if row.workspace is not None}


def validate_repository_shape(result: Any) -> None:
    """Check internal repo rows even when no fixed input catalog was supplied."""
    rows = result.repository_states
    if not rows:
        return
    final = isinstance(result, BaselineReproductionResult)
    _, workspaces = _rows(rows, label="repository_states",
                          state_fields=("output_state_ref",) if final else ("input_state_ref", "output_state_ref"))
    for change in getattr(result, "changes", ()):
        require(change.workspace_id is not None or len(rows) == 1, "changes.workspace_id",
                "multi-repo changes must identify their owning workspace")
        require(final or change.workspace_id is None or change.workspace_id in workspaces,
                "changes.workspace_id", "change targets an unregistered repo workspace")


def _anchor(value: Any, rows: dict, context: ReproductionContext, *, resume: bool = False) -> None:
    row = rows.get(repository_key(context.source))
    require(row is not None, "repository_states", "missing context-source anchor projection")
    fields = ("workspace", "environment", "state_ref") if resume else ("workspace", "environment", "input_state_ref", "output_state_ref")
    for field in fields:
        if hasattr(value, field):
            require(getattr(value, field) == getattr(row, field), field,
                    "singular field differs from its context-source repository projection")
    if resume:
        for field in ("source_state_refs", "preparation_log_ref"):
            require(getattr(value, field) == getattr(row, field), "resume." + field,
                    "singular field differs from its context-source repository projection")


def _fixed_rows(rows: Sequence[Any], build: EnvironmentBuild, context: ReproductionContext,
                *, resume: bool = False, final: bool = False) -> tuple[dict, dict]:
    catalog, _, _ = environment_catalog(build)
    if isinstance(build, WorkflowEnvBuildResult) or len(catalog) > 1:
        require(rows, "repository_resumes" if resume else "repository_states", "workflow environment requires explicit per-repo bindings")
    fields = ("state_ref",) if resume else ("output_state_ref",) if final else ("input_state_ref", "output_state_ref")
    by_key, workspaces = _rows(rows, label="repository_resumes" if resume else "repository_states", state_fields=fields)
    if rows:
        require(set(by_key) == set(catalog), "repository_resumes" if resume else "repository_states",
                "must cover the complete fixed repository catalog without foreign or missing versions")
    return by_key, workspaces


def validate_attempt_repository_records(records: Sequence[Any], build: EnvironmentBuild,
                                        context: ReproductionContext) -> None:
    """Runtime indexes retain real repo captures even for invalid worker output."""
    for record in records:
        rows, _ = _fixed_rows(record.repository_states, build, context)
        if rows:
            _anchor(record, rows, context)


def _registered_workspaces(rows: dict, build: EnvironmentBuild, context: ReproductionContext,
                           records: Sequence[Any]) -> dict:
    known = {row.workspace.workspace_id: key for key, row in rows.items() if row.workspace is not None}
    _, units, _ = environment_catalog(build)
    for key, unit in units.items():
        if unit.workspace is not None:
            previous = known.setdefault(unit.workspace.workspace_id, key)
            require(previous == key, "repository_states.workspace", "workspace identity belongs to another repository")
    validate_attempt_repository_records(records, build, context)
    for record in records:
        for row in record.repository_states:
            if row.workspace is not None:
                key = repository_key(row.repository)
                require(key in rows, "history.repository_states", "foreign repository version")
                previous = known.setdefault(row.workspace.workspace_id, key)
                require(previous == key, "history.repository_states", "workspace identity reused for another repository")
    return known


def _validate_initial_repository_states(rows: dict, known: dict) -> None:
    for key, row in rows.items():
        if row.input_state_ref is not None:
            require(known.get(row.input_state_ref.workspace_id) == key, "repository_states.input_state_ref",
                    "initial state must belong to this repository or its recorded earlier workspace")


def validate_terminal_repository_states(repository_states: Sequence[Any], build: EnvironmentBuild,
                                        context: ReproductionContext, *, attempt_records: Sequence[Any]) -> None:
    """Reject unfixable terminal input bindings before invoking the finaliser."""
    rows, _ = _fixed_rows(repository_states, build, context, final=True)
    known = _registered_workspaces(rows, build, context, attempt_records)
    _validate_initial_repository_states(rows, known)


def validate_repository_history(history: BaselineReproductionHistoryContext, build: EnvironmentBuild,
                                context: ReproductionContext, *, sequence_ids: Sequence[str]) -> None:
    validate_environment_selection(build, context, sequence_ids)
    rows = history.resume.repository_resumes
    by_key, _ = _fixed_rows(rows, build, context, resume=True)
    if not rows:
        return
    _anchor(history.resume, by_key, context, resume=True)
    _, units, _ = environment_catalog(build)
    if history.budget.attempts_started == 0:
        for key, row in by_key.items():
            unit = units.get(key)
            if row.preparation_log_ref is None:
                require(row.workspace == (None if unit is None else unit.workspace)
                        and row.state_ref == (None if unit is None else unit.output_state_ref)
                        and row.environment == (None if unit is None else unit.environment),
                        "resume.repository_resumes", "initial resume differs from its repo build without recorded preparation")
    records = [*history.history, *([] if history.latest is None else [history.latest])]
    validate_attempt_repository_records(records, build, context)
    known = {unit.workspace.workspace_id: key for key, unit in units.items() if unit.workspace is not None}
    for row in rows:
        if row.workspace is not None:
            key = repository_key(row.repository)
            previous = known.setdefault(row.workspace.workspace_id, key)
            require(previous == key, "resume.repository_resumes.workspace", "workspace identity belongs to another repository")
    for record in records:
        for row in record.repository_states:
            if row.workspace is not None:
                key = repository_key(row.repository)
                previous = known.setdefault(row.workspace.workspace_id, key)
                require(previous == key, "history.repository_states.workspace", "workspace identity belongs to another repository")
    for row in rows:
        for source in row.source_state_refs:
            if source.workspace_id in known:
                require(known[source.workspace_id] == repository_key(row.repository), "resume.source_state_refs",
                        "resume preparation source belongs to another repository")
    inline = dict(history.history_results)
    if history.latest is not None and history.latest_result is not None:
        inline[history.latest.attempt_id] = history.latest_result
    for record in records:
        if record.contract_status == "valid" and record.attempt_id in inline:
            result = inline[record.attempt_id]
            require(result.repository_states == record.repository_states, "history.repository_states",
                    "accepted candidate differs from runtime-owned repo states")
            validate_reproduction_repositories(result, build, context,
                sequence_ids=[item.sequence_id for item in result.sequences], attempt_records=records)


def validate_reproduction_repositories(result: Any, build: EnvironmentBuild, context: ReproductionContext,
                                      *, sequence_ids: Sequence[str],
                                      history: BaselineReproductionHistoryContext | None = None,
                                      attempt_records: Sequence[Any] = ()) -> None:
    validate_environment_selection(build, context, sequence_ids)
    final = isinstance(result, BaselineReproductionResult)
    by_key, workspaces = _fixed_rows(result.repository_states, build, context, final=final)
    if not result.repository_states:
        return
    _anchor(result, by_key, context)
    _, units, bindings = environment_catalog(build)
    # Past captures remain attached to their original workspace after a recorded
    # migration; only the actual next attempt must use the current resume.
    records = list(attempt_records)
    if history is not None:
        records.extend([*history.history, *([] if history.latest is None else [history.latest])])
        resumes, _ = _fixed_rows(history.resume.repository_resumes, build, context, resume=True)
        active = set().union(*(bindings[seq] for seq in sequence_ids))
        for key, row in by_key.items():
            resume = resumes.get(key)
            require(resume is not None and row.workspace == resume.workspace,
                    "repository_states.workspace", "differs from this round's actual per-repo resume")
            if resume.state_ref is not None or resume.workspace is None:
                require(row.input_state_ref == resume.state_ref, "repository_states.input_state_ref",
                        "differs from this round's actual per-repo resume")
            if key not in active:
                require(row.input_state_ref == resume.state_ref and row.output_state_ref == resume.state_ref
                        and row.environment == resume.environment,
                        "repository_states", "unselected repositories must retain their actual resume state/environment")
    known = _registered_workspaces(by_key, build, context, records)
    if final:
        _validate_initial_repository_states(by_key, known)
    for execution in result.milestone_executions:
        required = bindings.get(execution.milestone_ref.sequence_id, set())
        for field in ("input_state_ref", "output_state_ref"):
            state = getattr(execution, field)
            if state is not None:
                require(state.workspace_id in known and known[state.workspace_id] in required,
                        "milestone_executions." + field, "execution state is outside its sequence's required repositories")
                if history is not None and execution.execution_status != "reused":
                    require(state.workspace_id in workspaces, "milestone_executions." + field,
                            "new execution must use this round's actual repository workspace")
    for change in result.changes:
        require(change.workspace_id is not None or len(by_key) == 1, "changes.workspace_id",
                "multi-repo changes must identify their owning workspace")
        if change.workspace_id is not None:
            change_workspaces = known if final else workspaces
            require(change.workspace_id in change_workspaces, "changes.workspace_id", "unbound change workspace")
            if history is not None:
                require(change_workspaces[change.workspace_id] in active, "changes.workspace_id",
                        "change targets an unselected repository")
            if change.execution_id is not None:
                execution = next((item for item in result.milestone_executions if item.execution_id == change.execution_id), None)
                require(execution is not None and change_workspaces[change.workspace_id] in bindings[execution.milestone_ref.sequence_id],
                        "changes.workspace_id", "change workspace is outside the execution sequence requirements")
    for artifact in result.artifacts:
        if artifact.captured_state_ref is not None:
            require(artifact.captured_state_ref.workspace_id in known, "artifacts.captured_state_ref",
                    "captured state belongs to an unbound repository workspace")
    executions = {item.execution_id: item for item in result.milestone_executions}
    for evaluation in result.criterion_evaluations:
        if evaluation.checked_state_ref is not None:
            related = {executions[key].milestone_ref.sequence_id for key in evaluation.execution_ids if key in executions}
            related.update(item.sequence_id for item in result.sequences if evaluation.evaluation_id in item.evaluation_ids)
            allowed = set().union(*(bindings[seq] for seq in (related or set(sequence_ids))))
            require(known.get(evaluation.checked_state_ref.workspace_id) in allowed, "criterion_evaluations.checked_state_ref",
                    "checked state is outside its associated sequence repositories")
    for checker in result.checkers:
        for probe in checker.checks:
            if probe.checked_state_ref is not None:
                allowed = set().union(*(bindings[seq] for seq in checker.sequence_ids))
                require(known.get(probe.checked_state_ref.workspace_id) in allowed, "checkers.checked_state_ref",
                        "checker state is outside its associated sequence repositories")
