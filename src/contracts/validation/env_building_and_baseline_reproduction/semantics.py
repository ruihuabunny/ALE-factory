"""Semantic rules extracted from the baseline agent adapters.

Checks fixed identity/provenance, workspace-state bindings, selections, reference
criteria, routing handoff/allowed actions and the complete finalisation index.
Input snapshots retain extra material and never mutate the caller's models.

This refactor preserves the existing validation coverage. It does not add full
artifact/DAG/acceptance-evidence validation, budget dispatch policy or execution
verification. Those checks can be composed through validation.run/output_check.
No imports from src.agents or src.runtime, no filesystem changes or model calls.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from ...models.env_building_and_baseline_reproduction.env_build import BuiltEnvironment, EnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, EnvInspectionScope
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.reproducibility_analysis.common import DocumentRef, MilestoneRef
from ...models.workspace import WorkspaceRef, WorkspaceStateRef
from .common import (
    WorkerAction, contract_data, match_bindings, nonempty_text,
    require_keys, snapshot_payload, unique_ids,
)

_WORKER_ACTIONS = {"reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"}
_ACTIONS = _WORKER_ACTIONS | {"finalise", "stop"}

def validate_workspace_binding(value: Any, state: Any, source: Mapping[str, Any]) -> tuple[Any, Any]:
    ws = None if value is None else contract_data(WorkspaceRef, value)
    state = None if state is None else contract_data(WorkspaceStateRef, state)
    if ws is None:
        if state is not None:
            raise ValueError("A state binding requires a workspace binding.")
    else:
        match_bindings(ws, {"source_id": source["source_id"],
                    "source_commit_sha": source["commit_sha"],
                    "source_snapshot_ref": source["snapshot_ref"]}, "workspace")
        if state is not None:
            match_bindings(state, {"workspace_id": ws["workspace_id"]}, "state")
    return ws, state


def validate_baseline_inputs(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    fixed = snapshot_payload(stage_input, "stage_input")
    require_keys(fixed, "stage_input_id", "reproduction_id", "context_ref", "env_build_ref",
             "sequence_ids", "reference_criteria_refs")
    for key in ("stage_input_id", "reproduction_id"):
        nonempty_text(fixed[key], key)
    for key in ("context_ref", "env_build_ref"):
        fixed[key] = contract_data(DocumentRef, fixed[key])
    context = contract_data(ReproductionContext, reproduction_context)
    build = contract_data(EnvBuildResult, env_build_result)
    history = contract_data(BaselineReproductionHistoryContext, history_context)
    match_bindings(history, {key: fixed[key] for key in (
        "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}, "history_context")
    match_bindings(build["scope"], {key: context["source"][key] for key in (
        "source_id", "commit_sha", "snapshot_ref")}, "env_build.scope")
    match_bindings(build["scope"], {"workflow_id": context["source"]["scope"]["workflow_id"]}, "env_build.scope")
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
    resume = history["resume"]
    validate_workspace_binding(resume["workspace"], resume["state_ref"], context["source"])
    return fixed, context, build, history


def validate_worker_request(
    action: WorkerAction, request: Mapping[str, Any], fixed: dict[str, Any],
    context: dict[str, Any], history: dict[str, Any],
    routing: BaselineReproductionRoutingDecision | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    task = snapshot_payload(request, "request")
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
    unique_ids(task["instructions"], "request.instructions", nonempty=True)
    decision = None if routing is None else contract_data(BaselineReproductionRoutingDecision, routing)
    if decision is not None:
        require_keys(task, "routing_request_id", "history_context_ref")
        match_bindings(decision, {"stage_input_id": fixed["stage_input_id"],
                          "reproduction_id": fixed["reproduction_id"],
                          "context_ref": fixed["context_ref"],
                          "request_id": task["routing_request_id"],
                          "history_context_ref": contract_data(DocumentRef, task["history_context_ref"]),
                          **{key: task[key] for key in (
                              "action", "sequence_ids", "milestone_refs", "work_ids", "instructions")}},
               "routing")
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
    """Enforce the existing allowed-action rule; full dispatch policy is separate."""
    if result.action not in allowed_actions:
        raise ValueError("Router selected an action outside allowed_actions.")


def validate_output_bindings(result: BaseModel, expected_bindings: Mapping[str, Any]) -> None:
    """Reject changed identity/terminal facts without repairing model output."""
    match_bindings(result.model_dump(mode="json"), expected_bindings, "output")


def validate_finalisation_request(
    request: Mapping[str, Any], attempt_records: Sequence[ReproductionAttemptRecord],
    record_catalog: Mapping[str, Any], fixed: dict[str, Any],
    context: dict[str, Any], history: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Bind terminal facts and require the complete ordered attempt index."""
    task = snapshot_payload(request, "request")
    require_keys(task, "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
             "environment", "execution_status", "stop_reason", "execution_log_ref", "instructions")
    task["attempt_index_ref"] = contract_data(DocumentRef, task["attempt_index_ref"])
    nonempty_text(task["stop_reason"], "stop_reason")
    unique_ids(task["instructions"], "instructions", nonempty=True)
    task["workspace"], task["output_state_ref"] = validate_workspace_binding(
        task["workspace"], task["output_state_ref"], context["source"])
    # The stage's initial state can belong to another workspace after a genuine
    # runtime-recorded migration. Do not force it to equal the terminal workspace.
    for key, model_type in (("input_state_ref", WorkspaceStateRef),
                            ("environment", BuiltEnvironment), ("execution_log_ref", DocumentRef)):
        if task[key] is not None:
            task[key] = contract_data(model_type, task[key])
    if task["execution_status"] not in {"completed", "failed", "timed_out", "cancelled", "blocked"}:
        raise ValueError("Unknown stage execution_status.")
    records = [contract_data(ReproductionAttemptRecord, item) for item in attempt_records]
    if len(records) != history["budget"]["attempts_started"]:
        raise ValueError("attempt_records must include every started attempt, not trimmed history.")
    seen: set[str] = set()
    for index, record in enumerate(records, start=1):
        match_bindings(record, {"stage_input_id": fixed["stage_input_id"],
                        "reproduction_id": fixed["reproduction_id"],
                        "attempt_index": index}, "attempt_records")
        if record["attempt_id"] in seen:
            raise ValueError("attempt_records contains a duplicate attempt_id.")
        seen.add(record["attempt_id"])
    catalog = snapshot_payload(record_catalog, "record_catalog")
    return task, records, catalog
