"""Validation integration entry for all eight baseline agent functions.

Prepare detached input payloads and fixed output bindings, compose semantic
checks, and expose output_validator callbacks for the existing Codex runner.
Rules live in semantics.py; structural/file utilities live in common.py.
This module does not assemble prompts, call a model, dispatch workers, count
budgets or save stage results. Stage may reuse these entry points independently.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult
from .common import ResultT, WorkerAction, json_value, validate_call_files
from . import semantics


def prepare_inspection_call(request: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    task = semantics.validate_inspection_request(request)
    return task, {key: task[key] for key in ("input_id", "scope")}


def prepare_build_call(
    inspection_result: EnvInspectionResult, request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    task, inspection = semantics.validate_build_request(inspection_result, request)
    expected = {key: task[key] for key in (
        "input_id", "build_id", "inspection_ref", "workspace")}
    if task["input_state_ref"] is not None or task["workspace"] is None:
        expected["input_state_ref"] = task["input_state_ref"]
    expected["scope"] = inspection["scope"]
    return task, inspection, expected


def prepare_worker_call(
    action: WorkerAction, stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any], routing: BaselineReproductionRoutingDecision | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    fixed, context, build, history = semantics.validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    task, decision = semantics.validate_worker_request(action, request, fixed, context, history, routing)
    resume = history["resume"]
    expected = {key: fixed[key] for key in (
        "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}
    expected.update({key: task[key] for key in ("input_id", "attempt_id", "attempt_index")})
    expected["workspace"] = resume["workspace"]
    if resume["state_ref"] is not None or resume["workspace"] is None:
        expected["input_state_ref"] = resume["state_ref"]
    return fixed, context, build, history, task, decision, expected


def prepare_routing_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], dict[str, Any]]:
    fixed, context, build, history = semantics.validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    task = semantics.validate_routing_request(request)
    expected = {key: fixed[key] for key in ("stage_input_id", "reproduction_id", "context_ref")}
    expected.update({key: task[key] for key in ("request_id", "history_context_ref")})
    return fixed, context, build, history, task, expected


def make_routing_output_check(
    allowed_actions: Sequence[str],
    output_check: Callable[[BaselineReproductionRoutingDecision], None] | None = None,
) -> Callable[[BaselineReproductionRoutingDecision], None]:
    allowed = tuple(allowed_actions)

    def check(result: BaselineReproductionRoutingDecision) -> None:
        semantics.validate_routing_decision(result, allowed_actions=allowed)
        if output_check is not None:
            output_check(result)

    return check


def prepare_finalisation_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any], attempt_records: Sequence[ReproductionAttemptRecord],
    record_catalog: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    fixed, context, build, history = semantics.validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    task, records, catalog = semantics.validate_finalisation_request(
        request, attempt_records, record_catalog, fixed, context, history)
    expected = {"input_id": fixed["stage_input_id"],
                **{key: fixed[key] for key in ("reproduction_id", "context_ref", "env_build_ref")},
                **{key: task[key] for key in (
                    "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
                    "environment", "execution_status", "stop_reason", "execution_log_ref")}}
    return fixed, context, build, history, task, records, catalog, expected


def make_output_validator(
    output_model: type[ResultT], expected_bindings: Mapping[str, Any], *,
    output_check: Callable[[ResultT], None] | None = None,
) -> Callable[[str], ResultT]:
    """Parse structure, validate fixed bindings, then run the external check once.

    Does not modify the candidate or manufacture an alternate result on failure.
    Exceptions deliberately propagate to run_codex's invalid_output handling.
    """
    bindings = json_value(expected_bindings)

    def validate(raw: str) -> ResultT:
        candidate = output_model.model_validate_json(raw)
        semantics.validate_output_bindings(candidate, bindings)
        if output_check is not None:
            output_check(candidate)
        return candidate

    return validate


__all__ = [
    "WorkerAction", "json_value", "validate_call_files", "prepare_inspection_call",
    "prepare_build_call", "prepare_worker_call", "prepare_routing_call",
    "prepare_finalisation_call", "make_routing_output_check", "make_output_validator",
]
