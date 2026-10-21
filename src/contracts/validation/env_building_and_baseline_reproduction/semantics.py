"""Semantic rules extracted from the baseline agent adapters.

Checks fixed identity/provenance, workspace-state bindings, selections, reference
criteria, routing handoff/allowed actions and the complete finalisation index.
Input snapshots retain extra material and never mutate the caller's models.

Result and context rules live in result_semantics.py; this module imports only
the rules used by its own request checks. Manifest consistency rules live in
workspace_state_semantics.py. Saved byte/pointer verification is composed by
validation.run through an authorised reader. Scientific evidence applicability,
live execution isolation, Git verification and restoration remain runtime duties.
No imports from src.agents or src.runtime, filesystem changes or model calls.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

from pydantic import BaseModel

from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, EnvInspectionScope
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.reproducibility_analysis.common import DocumentRef, MilestoneRef
from ...models.workspace import WorkspaceRef, WorkspaceStateRef, RepositoryStateRef
from .workspace_semantics import (
    validate_workspace, validate_state_owner, validate_repo_state, validate_repository_reference,
    validate_workspace_identity, match_catalog,
)
from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from .common import (
    WorkerAction, contract_data, match_bindings, nonempty_text,
    require_keys, snapshot_payload, unique_ids,
    attempt_record_identity,
)
from .result_semantics import (
    require, validate_context, validate_history, validate_result_semantics, validate_environment_scope_reference,
)

from .repository_reproduction import (
    normalize_environment, validate_repository_history, validate_terminal_repository_states,
)

_WORKER_ACTIONS = {"reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"}
_ACTIONS = _WORKER_ACTIONS | {"finalise", "stop"}

def validate_workspace_binding(value: Any, state: Any, fixed: Mapping[str, Any]) -> tuple[Any, Any]:
    """Bind a repo selector for build calls or a whole checkpoint for baseline."""
    ws = None if value is None else WorkspaceRef.model_validate(contract_data(WorkspaceRef, value))
    repo_scope = "repo_id" in fixed
    model = RepositoryStateRef if repo_scope else WorkspaceStateRef
    observed = None if state is None else model.model_validate(contract_data(model, state))
    if repo_scope:
        scope = EnvInspectionScope.model_validate(fixed)
        if ws is not None:
            catalog = validate_workspace(ws, workflow=scope.workflow)
            # The stage-owned catalog supplies execution paths. Inspection
            # metadata may evolve or be copied without changing the repo ref.
            validate_repository_reference(scope, catalog, "workspace.repositories")
        validate_repo_state(cast(RepositoryStateRef | None, observed), ws, scope.repo_id, "state")
    else:
        context = ReproductionContext.model_validate(fixed)
        if ws is not None:
            validate_workspace(ws, workflow=context.workflow, repositories=context.repositories)
        validate_state_owner(cast(WorkspaceStateRef | None, observed), ws, "state")
    return (None if ws is None else ws.model_dump(mode="json"),
            None if observed is None else observed.model_dump(mode="json"))


def validate_baseline_inputs(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, history_context: BaselineReproductionHistoryContext,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    fixed = snapshot_payload(stage_input, "stage_input")
    require_keys(fixed, "stage_input_id", "reproduction_id", "context_ref", "env_build_ref",
             "sequence_ids", "reference_criteria_refs")
    for key in ("stage_input_id", "reproduction_id"):
        nonempty_text(fixed[key], key)
    for key in ("context_ref", "env_build_ref"):
        fixed[key] = contract_data(DocumentRef, fixed[key])
    context = contract_data(ReproductionContext, reproduction_context)
    build_model = normalize_environment(env_build_result)
    build = build_model.model_dump(mode="json")
    history = contract_data(BaselineReproductionHistoryContext, history_context)
    validate_context(ReproductionContext.model_validate(context))
    validate_result_semantics(build_model)
    match_bindings(history, {key: fixed[key] for key in (
        "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}, "history_context")
    selected = unique_ids(fixed["sequence_ids"], "stage_input.sequence_ids")
    if not set(selected) <= {item["sequence_id"] for item in context["sequences"]}:
        raise ValueError("stage_input.sequence_ids must refer to ReproductionContext.")
    criteria = fixed["reference_criteria_refs"]
    if not isinstance(criteria, dict) or set(criteria) != set(selected):
        raise ValueError("reference_criteria_refs must explicitly map every selected sequence.")
    known = {item["criterion_id"] for item in context["acceptance_criteria"]}
    for seq, refs in criteria.items():
        if not set(unique_ids(refs, f"reference_criteria_refs[{seq}]")) <= known:
            raise ValueError("Reference criterion is absent from ReproductionContext.")
    validate_history(BaselineReproductionHistoryContext.model_validate(history),
                     ReproductionContext.model_validate(context), reference_criteria_refs=criteria)
    validate_repository_history(BaselineReproductionHistoryContext.model_validate(history),
                                build_model, ReproductionContext.model_validate(context), sequence_ids=selected)
    resume = history["resume"]
    validate_workspace_binding(resume["workspace"], resume["state_ref"], context)
    return fixed, context, build, history


def validate_worker_request(
    action: WorkerAction, request: Mapping[str, Any], fixed: dict[str, Any],
    context: dict[str, Any], history: dict[str, Any],
    routing: BaselineReproductionRoutingDecision | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    task = snapshot_payload(request, "request")
    require(action in _WORKER_ACTIONS, "request.action", "unknown worker action")
    require(history["budget"]["dispatch_status"] == "available" and history["loop"]["decision"] == "continue",
            "request.action", "worker dispatch is not allowed by current budget/loop facts")
    require_keys(task, "input_id", "attempt_id", "attempt_index", "action", "sequence_ids",
             "milestone_refs", "work_ids", "instructions", "id_namespace")
    for key in ("input_id", "attempt_id", "id_namespace"):
        nonempty_text(task[key], key)
    if type(task["attempt_index"]) is not int or task["attempt_index"] < 1:
        raise ValueError("attempt_index must be a positive integer.")
    match_bindings(task, {"action": action, "attempt_index": history["next_attempt_index"]}, "request")
    sequences = unique_ids(task["sequence_ids"], "request.sequence_ids", nonempty=True)
    if not set(sequences) <= set(fixed["sequence_ids"]):
        raise ValueError("Worker selection is outside the fixed stage selection.")
    if not isinstance(task["milestone_refs"], list):
        raise TypeError("milestone_refs must be a list.")
    task["milestone_refs"] = [contract_data(MilestoneRef, value) for value in task["milestone_refs"]]
    refs = [(ref["sequence_id"], ref["milestone_id"]) for ref in task["milestone_refs"]]
    if action.endswith("_milestone"):
        known = {(seq["sequence_id"], item["milestone_id"])
                 for seq in context["sequences"] for item in seq["milestones"]}
        if len(sequences) != 1 or not refs or len(set(refs)) != len(refs):
            raise ValueError("Milestone calls require one sequence and unique, nonempty milestone_refs.")
        if any(ref not in known or ref[0] != sequences[0] for ref in refs):
            raise ValueError("Milestone selection is absent from the selected parent sequence.")
    elif refs:
        raise ValueError("Sequence calls require milestone_refs=[].")
    work_ids = unique_ids(task["work_ids"], "request.work_ids")
    if not set(work_ids) <= {item["work_id"] for item in history["repair_targets"]}:
        raise ValueError("work_ids must refer to the current history.repair_targets.")
    for target in history["repair_targets"]:
        if target["work_id"] in work_ids:
            selected_refs = {(ref["sequence_id"], ref["milestone_id"]) for ref in target["milestone_refs"]}
            require(all(seq in sequences for seq, _ in selected_refs), "request.work_ids",
                    "work item exceeds selected sequences")
            if action.endswith("_milestone"):
                require(selected_refs <= set(refs), "request.work_ids", "work item exceeds selected milestones")
    unique_ids(task["instructions"], "request.instructions", nonempty=True)
    decision = None if routing is None else contract_data(BaselineReproductionRoutingDecision, routing)
    if decision is not None:
        require_keys(task, "routing_request_id", "history_context_ref")
        match_bindings(decision, {"stage_input_id": fixed["stage_input_id"],
                          "reproduction_id": fixed["reproduction_id"],
                          "context_ref": fixed["context_ref"],
                          "request_id": task["routing_request_id"],
                          "history_context_ref": contract_data(DocumentRef, task["history_context_ref"]),
                          **{key: task[key] for key in ("action", "milestone_refs", "work_ids")}},
               "routing")
        require(set(decision["sequence_ids"]) <= {seq["sequence_id"] for seq in context["sequences"]},
                "routing.sequence_ids", "unknown context sequence reference")
        unique_ids(decision["sequence_ids"], "routing.sequence_ids")
    return task, decision


def validate_inspection_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Snapshot an inspection request and validate its fixed identity/scope."""
    task = snapshot_payload(request, "request")
    require_keys(task, "input_id", "scope", "id_namespace")
    for key in ("input_id", "id_namespace"):
        nonempty_text(task[key], key)
    task["scope"] = contract_data(EnvInspectionScope, task["scope"])
    return task


def validate_build_request(
    inspection_result: EnvInspectionResult, request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind build identity, source and initial workspace state to inspection."""
    task = snapshot_payload(request, "request")
    require_keys(task, "input_id", "build_id", "inspection_ref", "workspace", "input_state_ref", "id_namespace")
    for key in ("input_id", "build_id", "id_namespace"):
        nonempty_text(task[key], key)
    inspection = contract_data(EnvInspectionResult, inspection_result)
    validate_result_semantics(EnvInspectionResult.model_validate(inspection))
    task["inspection_ref"] = contract_data(DocumentRef, task["inspection_ref"])
    task["workspace"], task["input_state_ref"] = validate_workspace_binding(
        task["workspace"], task["input_state_ref"], inspection["scope"])
    return task, inspection


def validate_routing_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the route request identity and allowed action catalog."""
    task = snapshot_payload(request, "request")
    require_keys(task, "request_id", "history_context_ref", "allowed_actions")
    nonempty_text(task["request_id"], "request_id")
    task["history_context_ref"] = contract_data(DocumentRef, task["history_context_ref"])
    allowed = unique_ids(task["allowed_actions"], "allowed_actions", nonempty=True)
    if "stop" not in allowed or not set(allowed) <= _ACTIONS:
        raise ValueError("allowed_actions must contain stop and only baseline routing actions.")
    return task


def validate_routing_decision(
    result: BaselineReproductionRoutingDecision, *, allowed_actions: Sequence[str],
) -> None:
    """Enforce action shape and allowance; live dispatch authority stays in stage."""
    validate_result_semantics(result)
    if result.action not in allowed_actions:
        raise ValueError("Router selected an action outside allowed_actions.")


def validate_output_bindings(result: BaseModel, expected_bindings: Mapping[str, Any]) -> None:
    """Bind call fields; repo observations are not equality-based bindings."""
    actual = result.model_dump(mode="json")
    fixed = dict(expected_bindings)
    if "stop_reason" in fixed:
        nonempty_text(actual.get("stop_reason"), "output.stop_reason")
        fixed.pop("stop_reason")
    for field in ("repository_states", "input_state_ref", "output_state_ref"):
        fixed.pop(field, None)
    if "workspace" in fixed:
        expected = fixed.pop("workspace")
        validate_workspace_identity(getattr(result, "workspace"),
            None if expected is None else WorkspaceRef.model_validate(expected), "output.workspace")
    if "scope" in fixed and isinstance(result, (EnvInspectionResult, EnvBuildResult)):
        validate_environment_scope_reference(result.scope, EnvInspectionScope.model_validate(fixed.pop("scope")))
    if "sequence_ids" in fixed:
        known = fixed.pop("sequence_ids")
        unique_ids(actual["sequence_ids"], "output.sequence_ids")
        require(set(actual["sequence_ids"]) <= set(known), "output.sequence_ids", "unknown sequence reference")
    if "repositories" in fixed:
        from ...models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef
        match_catalog(result.repositories, [EnvRepositoryRef.model_validate(row) for row in fixed.pop("repositories")],
                      "output.repositories")
    if "sequence_repository_bindings" in fixed:
        known = {row["sequence_id"]: {repo["repo_id"] for repo in row["repositories"]}
                 for row in fixed.pop("sequence_repository_bindings")}
        for row in actual["sequence_repository_bindings"]:
            require(row["sequence_id"] in known and {repo["repo_id"] for repo in row["repositories"]} == known[row["sequence_id"]],
                    "output.sequence_repository_bindings", "unknown sequence or changed repository requirements")
    # Material checks resolve the cited inspection; its saved location need not
    # equal the caller's copy of that reference.
    fixed.pop("inspection_ref", None)
    match_bindings(actual, fixed, "output")




def validate_finalised_sources(
    result: BaselineReproductionResult, attempt_records: Sequence[ReproductionAttemptRecord],
) -> None:
    """Check stage identity only; material gates resolve each declared source.

    A final source list need not equal the set inferred from nested provenance.
    Different rounds may legitimately keep, reuse or cite the same materials.
    """
    for record in attempt_records:
        require(record.stage_input_id == result.input_id and record.reproduction_id == result.reproduction_id,
                "source_attempt_refs", "complete index contains a record from another stage")


def validate_finalisation_request(
    request: Mapping[str, Any], attempt_records: Sequence[ReproductionAttemptRecord],
    record_catalog: Mapping[str, Any], fixed: dict[str, Any],
    context: dict[str, Any], history: dict[str, Any],
    *, env_build_result: EnvBuildResult | WorkflowEnvBuildResult | Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Bind terminal facts and require the complete ordered attempt index."""
    task = snapshot_payload(request, "request")
    require_keys(task, "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
             "repository_states", "execution_status", "stop_reason", "execution_log_ref", "instructions")
    task["attempt_index_ref"] = contract_data(DocumentRef, task["attempt_index_ref"])
    nonempty_text(task["stop_reason"], "stop_reason")
    unique_ids(task["instructions"], "instructions", nonempty=True)
    task["workspace"], task["output_state_ref"] = validate_workspace_binding(
        task["workspace"], task["output_state_ref"], context)
    require("environment" not in task, "environment", "0.3 has only per-repo environments")
    for key, model_type in (("input_state_ref", WorkspaceStateRef), ("execution_log_ref", DocumentRef)):
        if task[key] is not None:
            task[key] = contract_data(model_type, task[key])
    if task["execution_status"] not in {"completed", "failed", "timed_out", "cancelled", "blocked"}:
        raise ValueError("Unknown stage execution_status.")
    require(isinstance(task["repository_states"], list),
            "repository_states", "terminal observations must be a list (possibly empty)")
    task["repository_states"] = [contract_data(RepositoryExecutionState, item) for item in task["repository_states"]]
    validate_workspace_identity(
        None if task["workspace"] is None else WorkspaceRef.model_validate(task["workspace"]),
        None if history["resume"]["workspace"] is None else WorkspaceRef.model_validate(history["resume"]["workspace"]),
        "workspace")
    records = [contract_data(ReproductionAttemptRecord, item) for item in attempt_records]
    if env_build_result is not None:
        from types import SimpleNamespace
        terminal = SimpleNamespace(**task)
        terminal.repository_states = [RepositoryExecutionState.model_validate(item) for item in task["repository_states"]]
        for field, model_type in (("workspace", WorkspaceRef), ("input_state_ref", WorkspaceStateRef),
                                  ("output_state_ref", WorkspaceStateRef)):
            setattr(terminal, field, None if task[field] is None else model_type.model_validate(task[field]))
        validate_terminal_repository_states(terminal, normalize_environment(env_build_result),
            ReproductionContext.model_validate(context),
            attempt_records=[ReproductionAttemptRecord.model_validate(item) for item in records])
    if len(records) != history["budget"]["attempts_started"]:
        raise ValueError("attempt_records must include every started attempt, not trimmed history.")
    seen: set[str] = set()
    input_ids: set[str] = set()
    for index, record in enumerate(records, start=1):
        match_bindings(record, {"stage_input_id": fixed["stage_input_id"],
                        "reproduction_id": fixed["reproduction_id"],
                        "attempt_index": index}, "attempt_records")
        if record["attempt_id"] in seen or record["input_id"] in input_ids:
            raise ValueError("attempt_records contains a duplicate attempt_id.")
        seen.add(record["attempt_id"])
        input_ids.add(record["input_id"])
    indexed = {record["attempt_id"]: record for record in records}
    retained = [*history["history"], *([] if history["latest"] is None else [history["latest"]])]
    for record in retained:
        require(record["attempt_id"] in indexed and
                attempt_record_identity(indexed[record["attempt_id"]]) == attempt_record_identity(record), "attempt_records",
                "complete finalisation index disagrees with the retained history record")
    catalog = snapshot_payload(record_catalog, "record_catalog")
    return task, records, catalog
