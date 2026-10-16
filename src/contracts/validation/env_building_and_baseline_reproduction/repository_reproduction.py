"""Repo execution and history bindings inside one workflow workspace.

Whole checkpoints may change when only one repo changes. This module checks
identity, complete coverage and declared operations; byte-level equality of
unchanged repo materials is verified by validation.run with an authorised reader.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import BaselineReproductionHistoryContext
from .common import contract_data, unique_ids, environment_binding_data, repository_observation_data
from .repo_environment_semantics import validate_repository_environment
from .workspace_semantics import (
    repository_key, repository_data, source_key, validate_repository_catalog,
    validate_selection, match_catalog, validate_workspace, validate_state_owner,
    validate_repo_state, path_repository, absolute_path, path_key, require,
)

EnvironmentBuild = EnvBuildResult | WorkflowEnvBuildResult


def normalize_environment(value: EnvironmentBuild | Mapping[str, Any]) -> EnvironmentBuild:
    model = (WorkflowEnvBuildResult if isinstance(value, WorkflowEnvBuildResult)
             or isinstance(value, Mapping) and "repositories" in value else EnvBuildResult)
    return model.model_validate(contract_data(model, value))


def environment_catalog(build: EnvironmentBuild) -> tuple[dict, dict, dict]:
    if isinstance(build, WorkflowEnvBuildResult):
        return ({repo.repo_id: repo for repo in build.repositories},
                {record.result.scope.repo_id: record.result for record in build.builds},
                {item.sequence_id: {repo.repo_id for repo in item.repositories}
                 for item in build.sequence_repository_bindings})
    repo = EnvRepositoryRef.model_validate(repository_data(build.scope))
    return {repo.repo_id: repo}, {repo.repo_id: build}, {seq: {repo.repo_id} for seq in build.scope.sequence_ids}


def environment_output_state(build: EnvironmentBuild):
    if isinstance(build, WorkflowEnvBuildResult):
        return build.output_state_ref
    return None if build.output_state_ref is None else build.output_state_ref.workspace_state_ref


def context_catalog(context: ReproductionContext) -> tuple[dict, dict]:
    return validate_selection(context.workflow, context.repositories,
        [seq.sequence_id for seq in context.sequences], context.sequence_repository_bindings)


def validate_environment_selection(build: EnvironmentBuild, context: ReproductionContext,
                                   sequence_ids: Sequence[str]) -> None:
    fixed, required = context_catalog(context)
    catalog, _, bindings = environment_catalog(build)
    workflow = build.workflow if isinstance(build, WorkflowEnvBuildResult) else build.scope.workflow
    require(workflow == context.workflow, "env_build.workflow", "differs from the fixed workflow definition")
    match_catalog(list(catalog.values()), list(fixed.values()), "env_build.repositories")
    unique_ids(list(sequence_ids), "sequence_ids")
    require(set(sequence_ids) <= set(required) and bindings == required,
            "env_build.sequence_repository_bindings", "must preserve all fixed context sequence/repo requirements")
    if build.workspace is not None:
        validate_workspace(build.workspace, workflow=context.workflow, repositories=context.repositories)


def _rows(value: Any, *, catalog: Mapping[str, Any] | None = None,
          workspace: Any = None, resume: bool = False) -> dict:
    label = "repository_resumes" if resume else "repository_states"
    rows = getattr(value, label)
    workspace = getattr(value, "workspace", workspace)
    if workspace is not None:
        validate_workspace(workspace)
        if catalog is not None:
            match_catalog(workspace.repositories, list(catalog.values()), "workspace.repositories")
        else:
            catalog = {repo.repo_id: repo for repo in workspace.repositories}
    keys = unique_ids([row.repository.repo_id for row in rows], label + ".repo_id", nonempty=True)
    if catalog is None:
        catalog = validate_repository_catalog(None, [row.repository for row in rows])
    require(set(keys) == set(catalog), label, "must include all fixed repos, including failed/unavailable ones")
    environments, environment_refs = set(), set()
    for row in rows:
        repo = row.repository
        prefix = f"{label}[{repo.repo_id}]"
        require(repository_data(repo) == repository_data(catalog[repo.repo_id]), prefix,
                "repo source/path/paper binding differs from the fixed catalog")
        fields = (("state_ref", "state_ref"),) if resume else (("input_state_ref", "input_state_ref"), ("output_state_ref", "output_state_ref"))
        missing = row.environment is None
        for field, checkpoint in fields:
            state = getattr(row, field)
            whole = getattr(value, checkpoint)
            validate_state_owner(whole, workspace, checkpoint)
            validate_repo_state(state, workspace, repo.repo_id, prefix + "." + field,
                                checkpoint=whole, match_checkpoint=True)
            missing |= state is None
        gaps = row.pending_checks if resume else row.capture_gaps
        require(not missing or gaps, prefix, "missing repo state/environment requires explicit preparation/capture gaps")
        validate_repository_environment(workspace, repo, row.environment)
        if row.environment is not None:
            env = row.environment
            require(env.environment_id not in environments, prefix + ".environment", "another repo already owns this environment_id")
            environments.add(env.environment_id)
            path = absolute_path(env.environment_ref)
            root = absolute_path(getattr(workspace, "workspace_ref"))
            if path is None and root is not None and ":" not in env.environment_ref:
                path = root / env.environment_ref
            reference = path_key(path) if path is not None else env.environment_ref
            require(reference not in environment_refs, prefix + ".environment", "repos must not share one environment location")
            environment_refs.add(reference)
    return dict(zip(keys, rows))


def _record_state(state: Any, workspace: Any, label: str, *, historical: bool = False) -> None:
    if state is None:
        return
    require(workspace is not None and (state.workspace_id == workspace.workspace_id
            or historical and state == workspace.parent_state_ref), label,
            "state is outside this workflow workspace and its explicit creation source")


def _repository_ids(ids: Sequence[str], catalog: Mapping[str, Any], label: str) -> set[str]:
    unique_ids(list(ids), label)
    require(set(ids) <= set(catalog), label, "unknown repository ID")
    return set(ids)


def validate_repository_shape(result: Any, *, context: ReproductionContext | None = None) -> dict:
    catalog = None if context is None else context_catalog(context)[0]
    if result.workspace is not None and context is not None:
        validate_workspace(result.workspace, workflow=context.workflow, repositories=context.repositories)
    rows = _rows(result, catalog=catalog)
    catalog = {key: row.repository for key, row in rows.items()}
    for artifact in result.artifacts:
        _repository_ids(artifact.repository_ids, catalog, "artifacts.repository_ids")
        _record_state(artifact.captured_state_ref, result.workspace, "artifacts.captured_state_ref",
                      historical=artifact.source_record_ref is not None)
    for execution in result.milestone_executions:
        _repository_ids(execution.repository_ids, catalog, "milestone_executions.repository_ids")
        for field in ("input_state_ref", "output_state_ref"):
            _record_state(getattr(execution, field), result.workspace, "milestone_executions." + field,
                          historical=execution.execution_status == "reused")
    for evaluation in result.criterion_evaluations:
        _repository_ids(evaluation.repository_ids, catalog, "criterion_evaluations.repository_ids")
        _record_state(evaluation.checked_state_ref, result.workspace, "criterion_evaluations.checked_state_ref",
                      historical=evaluation.reused_from is not None)
    for checker in result.checkers:
        for probe in checker.checks:
            _repository_ids(probe.repository_ids, catalog, "checkers.repository_ids")
            _record_state(probe.checked_state_ref, result.workspace, "checkers.checked_state_ref", historical=True)
    for change in result.changes:
        require(change.workspace_id is None or result.workspace is not None
                and change.workspace_id == result.workspace.workspace_id,
                "changes.workspace_id", "change belongs to another workflow workspace")
        if change.workspace_id is None:
            require(change.repo_id is None and not change.affected_paths, "changes", "external changes cannot name workspace paths/repos")
        if change.repo_id is not None:
            require(change.workspace_id is not None and change.repo_id in catalog, "changes.repo_id", "unknown owning repo")
        unique_ids(change.affected_paths, "changes.affected_paths")
        for path in change.affected_paths:
            # Change reports may mark directories with a trailing slash. Strip
            # that marker only for validation, preserving the original report.
            require(path_repository(path.rstrip("/"), catalog, "changes.affected_paths") == change.repo_id,
                    "changes.repo_id", "path is not owned by the declared repo/shared scope")
    return rows


def validate_resume_shape(history: BaselineReproductionHistoryContext, context: ReproductionContext) -> dict:
    catalog, _ = context_catalog(context)
    resume = history.resume
    if resume.workspace is not None:
        validate_workspace(resume.workspace, workflow=context.workflow, repositories=context.repositories)
    rows = _rows(resume, catalog=catalog, resume=True)
    for source in resume.source_state_refs:
        _record_state(source, resume.workspace, "resume.source_state_refs", historical=True)
    source_keys = [(ref.workspace_id, ref.state_id) for ref in resume.source_state_refs]
    require(len(source_keys) == len(set(source_keys)), "resume.source_state_refs", "duplicate preparation source")
    for repo_id, row in rows.items():
        seen = set()
        for source in row.source_state_refs:
            require(source.repo_id == repo_id, "resume.repository_resumes.source_state_refs", "source selects another repo")
            _record_state(source.workspace_state_ref, resume.workspace, "resume.repository_resumes.source_state_refs", historical=True)
            require(source.workspace_state_ref in resume.source_state_refs,
                    "resume.source_state_refs", "whole preparation sources must include every per-repo source")
            key = (source.workspace_state_ref.workspace_id, source.workspace_state_ref.state_id)
            require(key not in seen, "resume.repository_resumes.source_state_refs", "duplicate preparation source")
            seen.add(key)
    for binding in history.artifact_bindings:
        targets = _repository_ids(binding.repository_ids, catalog, "history.artifact_bindings.repository_ids")
        _repository_ids(binding.artifact.repository_ids, catalog, "history.artifact_bindings.artifact.repository_ids")
        unique_ids(binding.workspace_paths, "history.artifact_bindings.workspace_paths")
        owners = {path_repository(path, catalog, "history.artifact_bindings.workspace_paths") for path in binding.workspace_paths} - {None}
        require(not binding.workspace_paths or owners == targets, "history.artifact_bindings.repository_ids",
                "destination repos must match actual placement paths, not artifact source repos")
        _record_state(binding.checked_state_ref, resume.workspace, "history.artifact_bindings.checked_state_ref")
        if binding.availability == "present":
            require(binding.checked_state_ref is not None,
                    "history.artifact_bindings.checked_state_ref", "present needs a recorded placement check")
    return rows


def validate_attempt_repository_records(records: Sequence[Any], build: EnvironmentBuild | None,
                                        context: ReproductionContext, *, workspace: Any = None) -> None:
    catalog, _ = context_catalog(context)
    owner = workspace if workspace is not None or build is None else build.workspace
    unique_ids([record.input_id for record in records], "history.records.input_id")
    states = {}
    for record in records:
        _rows(record, catalog=catalog, workspace=owner)
        for reference in (record.input_state_ref, record.output_state_ref):
            if reference is not None:
                key = (reference.workspace_id, reference.state_id)
                require(key not in states or states[key] == reference, "history.records.state_ref",
                        "one runtime state identity has conflicting manifests")
                states[key] = reference


def validate_terminal_repository_states(terminal: Any, build: EnvironmentBuild,
                                        context: ReproductionContext, *, attempt_records: Sequence[Any]) -> None:
    catalog, _ = context_catalog(context)
    _rows(terminal, catalog=catalog)
    validate_attempt_repository_records(attempt_records, build, context, workspace=terminal.workspace)
    initial = attempt_records[0].input_state_ref if attempt_records else environment_output_state(build)
    require(terminal.input_state_ref == initial, "input_state_ref", "final initial state differs from the actual stage entry state")
    if attempt_records:
        first = {row.repository.repo_id: row for row in attempt_records[0].repository_states}
        for row in terminal.repository_states:
            require(row.input_state_ref == first[row.repository.repo_id].input_state_ref,
                    "repository_states.input_state_ref", "final row changed the stage's initial repo observation")


def validate_repository_history(history: BaselineReproductionHistoryContext, build: EnvironmentBuild,
                                context: ReproductionContext, *, sequence_ids: Sequence[str]) -> None:
    validate_environment_selection(build, context, sequence_ids)
    by_key = validate_resume_shape(history, context)
    resume = history.resume
    if build.workspace is not None:
        require(resume.workspace == build.workspace, "resume.workspace", "an execution instance must keep its workflow workspace")
    records = [*history.history, *([] if history.latest is None else [history.latest])]
    validate_attempt_repository_records(records, build, context, workspace=resume.workspace)
    _, units, _ = environment_catalog(build)
    previous_state = environment_output_state(build) if history.latest is None else history.latest.output_state_ref
    previous_rows = {} if history.latest is None else {row.repository.repo_id: row for row in history.latest.repository_states}
    prepared = resume.preparation_log_ref is not None
    if resume.state_ref != previous_state or (build.workspace is None and resume.workspace is not None and history.latest is None):
        require(prepared, "resume.preparation_log_ref", "changed whole-workspace handoff needs a recorded preparation")
    for key, row in by_key.items():
        previous = previous_rows.get(key) if history.latest is not None else units.get(key)
        previous_env = None if previous is None else previous.environment
        if environment_binding_data(row.environment) != environment_binding_data(previous_env):
            require(prepared or row.preparation_log_ref is not None, "resume.repository_resumes.environment",
                    "environment differs from the actual predecessor without recorded preparation")
    inline = dict(history.history_results)
    if history.latest is not None and history.latest_result is not None:
        inline[history.latest.attempt_id] = history.latest_result
    for record in records:
        if record.contract_status == "valid" and record.attempt_id in inline:
            result = inline[record.attempt_id]
            require(result.workspace == resume.workspace and
                    repository_observation_data(result.repository_states) == repository_observation_data(record.repository_states),
                    "history.repository_states", "accepted result differs from runtime-owned workspace/repo observations")
            validate_reproduction_repositories(result, build, context,
                sequence_ids=[item.sequence_id for item in result.sequences], attempt_records=records)


def validate_reproduction_repositories(result: Any, build: EnvironmentBuild, context: ReproductionContext,
                                      *, sequence_ids: Sequence[str],
                                      history: BaselineReproductionHistoryContext | None = None,
                                      attempt_records: Sequence[Any] = ()) -> None:
    validate_environment_selection(build, context, sequence_ids)
    rows = validate_repository_shape(result, context=context)
    _, _, bindings = environment_catalog(build)
    active = set().union(*(bindings[seq] for seq in sequence_ids))
    report_repos = set().union(*bindings.values()) if isinstance(result, BaselineReproductionResult) else active
    if build.workspace is not None:
        require(result.workspace == build.workspace, "workspace", "execution must keep the fixed shared workspace")
    if history is not None:
        resumes = validate_resume_shape(history, context)
        require(result.workspace == history.resume.workspace, "workspace", "differs from current actual resume")
        for key, row in rows.items():
            previous = resumes[key]
            if previous.state_ref is not None or history.resume.workspace is None:
                require(row.input_state_ref == previous.state_ref, "repository_states.input_state_ref", "differs from actual resume")
            if key not in active:
                require(environment_binding_data(row.environment) == environment_binding_data(previous.environment),
                        "repository_states.environment", "unselected repo environment changed")
                # The output selector may refer to a NEW whole checkpoint. Its
                # repo materials must be compared through the manifest reader.
    if isinstance(result, BaselineReproductionResult):
        validate_terminal_repository_states(result, build, context, attempt_records=attempt_records)
    executions = {item.execution_id: item for item in result.milestone_executions}
    artifacts = {item.instance_id: item for item in result.artifacts}
    for execution in result.milestone_executions:
        allowed = bindings.get(execution.milestone_ref.sequence_id, set())
        require(set(execution.repository_ids) <= allowed, "milestone_executions.repository_ids", "repo is outside the selected sequence's requirements")
        involved = set().union(*(set(artifacts[key].repository_ids) for key in
            [*execution.input_artifact_instance_ids, *execution.output_artifact_instance_ids] if key in artifacts))
        require(involved <= set(execution.repository_ids), "milestone_executions.repository_ids", "must include the repos of consumed/produced materials")
    for change in result.changes:
        if change.repo_id is not None:
            execution = executions.get(change.execution_id)
            historical = execution is not None and bool(execution.reused_from)
            # Referenced earlier work is reportable without granting this call
            # permission to make new changes in that repo.
            allowed = bindings.get(execution.milestone_ref.sequence_id, set()) if historical else report_repos
            require(change.repo_id in allowed, "changes.repo_id", "change targets an unselected repo")
            if change.execution_id is not None:
                require(execution is not None and change.repo_id in execution.repository_ids,
                        "changes.repo_id", "change is outside its execution's declared repo scope")
    for artifact in result.artifacts:
        if artifact.source_record_ref is None:
            require(set(artifact.repository_ids) <= report_repos, "artifacts.repository_ids", "new material claims an unselected repo")
    for evaluation in result.criterion_evaluations:
        related = {executions[key].milestone_ref.sequence_id for key in evaluation.execution_ids if key in executions}
        related.update(item.sequence_id for item in result.sequences if evaluation.evaluation_id in item.evaluation_ids)
        fallback = (set(bindings) if evaluation.reused_from is not None
                    or isinstance(result, BaselineReproductionResult) else set(sequence_ids))
        allowed = set().union(*(bindings.get(seq, set()) for seq in (related or fallback)))
        require(set(evaluation.repository_ids) <= allowed, "criterion_evaluations.repository_ids", "check involves a repo outside its sequence scope")
        involved = set().union(*(set(artifacts[key].repository_ids) for key in evaluation.artifact_instance_ids if key in artifacts))
        require(involved <= set(evaluation.repository_ids), "criterion_evaluations.repository_ids", "must retain all checked material repo dependencies")
    for checker in result.checkers:
        allowed = set().union(*(bindings.get(seq, set()) for seq in checker.sequence_ids))
        origin = artifacts.get(checker.checker_artifact_instance_id)
        for probe in checker.checks:
            require(set(probe.repository_ids) <= allowed, "checkers.repository_ids", "probe involves a repo outside its sequences")
            require(origin is None or set(origin.repository_ids) <= set(probe.repository_ids),
                    "checkers.repository_ids", "probe omits its checker repo dependency")
