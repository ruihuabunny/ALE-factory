"""Router input, decision and worker-handoff validation; no agent/runtime imports.

Stage remains responsible for live budgets, semantic request deduplication,
scientific validation, result eligibility and immutable request persistence.
"""
from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast, get_args

from ...models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest, ReproducibilityMaterials,
    ReproductionRoutingRequest, RoutingFeedback, RoutingHandoff, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.common import SourceSequenceRef
from ...models.reproducibility_analysis.context import TriageContext
from ...models.reproducibility_analysis.planning_result import MilestonePlanningResult, SequencePlanningResult
from ...models.reproducibility_analysis.router import ReproductionRoutingDecision, RoutingAction
from .common import json_value, typed_items, validate_identifier, validate_unique
from .planning import (
    validate_local_results, validate_materials, validate_planning_request, validate_writable_objects,
)


def _keys(values: Sequence[object]) -> set[str]:
    return {json.dumps(json_value(value), sort_keys=True, allow_nan=False) for value in values}


def validate_routing_request(
    request: ReproductionRoutingRequest, context: TriageContext, materials: ReproducibilityMaterials,
) -> None:
    if not isinstance(request, ReproductionRoutingRequest):
        raise TypeError("request must be ReproductionRoutingRequest.")
    validate_materials(context, materials)
    validate_identifier(request.request_id, "router request_id")
    validate_unique(request.allowed_actions, "allowed_actions")
    if "stop" not in request.allowed_actions or not set(request.allowed_actions) <= set(get_args(RoutingAction)):
        raise ValueError("allowed_actions must contain stop and only known routing actions.")
    for name in ("remaining_calls", "remaining_rounds"):
        value = getattr(request, name)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a nonnegative integer.")
    seconds = request.remaining_seconds
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
        raise ValueError("remaining_seconds must be finite and nonnegative.")
    if not isinstance(request.no_progress_limit_reached, bool):
        raise TypeError("no_progress_limit_reached must be a stage-supplied boolean.")
    if not isinstance(request.sequence_bindings, Mapping):
        raise TypeError("sequence_bindings must be a mapping.")
    sources = {item.sequence_id for item in context.sequences}
    for sequence_id, refs in request.sequence_bindings.items():
        validate_identifier(sequence_id, "current sequence_id")
        validate_unique(refs, "sequence binding source refs")
        for ref in refs:
            if (not isinstance(ref, SourceSequenceRef) or ref.report_id != context.upstream_triage.report_id
                    or ref.sequence_id not in sources):
                raise ValueError("sequence_bindings must resolve in the fixed source context.")
    validate_writable_objects(request.writable_objects, materials)
    results = typed_items(request.available_results, (MilestonePlanningResult, SequencePlanningResult), "available_results")
    validate_local_results(results, materials)
    if any(item.request_id == request.request_id for item in results):
        raise ValueError("Router request_id cannot reuse a local result request_id.")
    feedback = typed_items(request.feedback, (RoutingFeedback,), "feedback")
    validate_unique([item.feedback_id for item in feedback], "feedback_id")
    for item in feedback:
        for name in ("feedback_id", "source", "message"):
            validate_identifier(getattr(item, name), name)
        if not isinstance(item.blocks_planning, bool) or not isinstance(item.resolved, bool):
            raise TypeError("Feedback states must be stage-supplied booleans.")
        if not isinstance(item.details, Mapping):
            raise TypeError("Feedback details must be a JSON-compatible mapping.")
    if isinstance(request.history, (str, bytes)) or not isinstance(request.history, Sequence):
        raise TypeError("history must be a sequence of JSON-compatible mappings.")
    if any(not isinstance(item, Mapping) for item in request.history):
        raise TypeError("history entries must be mappings.")
    # Fail before runner rather than silently stringify unserializable state.
    json.dumps(json_value(request), allow_nan=False)
    analysis = request.validated_analysis
    if analysis is not None:
        if (analysis.input_id != materials.reproducibility_input.input_id
                or materials.base_plan is None or analysis.plan != materials.base_plan):
            raise ValueError("validated_analysis must match the current input and fixed draft.")


def validate_routing_decision(
    decision: ReproductionRoutingDecision, *, request: ReproductionRoutingRequest,
    context: TriageContext, materials: ReproducibilityMaterials,
) -> None:
    """Validate structure, identities, action/selection consistency and authority."""
    validate_routing_request(request, context, materials)
    if not isinstance(decision, ReproductionRoutingDecision):
        raise TypeError("decision must be ReproductionRoutingDecision.")
    # Also catch invalid model_copy/model_construct values from Python callers.
    decision = ReproductionRoutingDecision.model_validate_json(decision.model_dump_json())
    for key, expected in (("input_id", context.input_id), ("request_id", request.request_id),
                          ("base_plan_ref", materials.base_plan_ref)):
        if getattr(decision, key) != expected:
            raise ValueError(f"Routing decision changed the caller's {key} binding.")
    if decision.action not in request.allowed_actions:
        raise ValueError("Routing action is not in allowed_actions.")
    for key in ("source_milestone_refs", "base_milestone_ids", "source_sequence_refs", "base_sequence_ids",
                "writable_objects", "selected_result_request_ids", "feedback_ids"):
        validate_unique(getattr(decision, key), key)
    feedback = {item.feedback_id: item for item in request.feedback}
    if not set(decision.feedback_ids) <= set(feedback):
        raise ValueError("feedback_ids must resolve in the supplied feedback catalog.")
    if not _keys(decision.writable_objects) <= _keys(request.writable_objects):
        raise ValueError("Routing decision exceeds the writable_objects authorization.")
    results = {item.request_id: item for item in request.available_results}
    if not set(decision.selected_result_request_ids) <= set(results):
        raise ValueError("selected_result_request_ids must resolve in the eligible result catalog.")
    selected = [results[key] for key in decision.selected_result_request_ids]
    exhausted = (request.remaining_calls == 0 or request.remaining_rounds == 0 or request.remaining_seconds == 0)

    if decision.action in ("stop", "finalize"):
        if (decision.sequence_id is not None or decision.source_milestone_refs or decision.base_milestone_ids
                or decision.source_sequence_refs or decision.base_sequence_ids):
            raise ValueError("finalize/stop must have empty source/base selections and null sequence_id.")
    if decision.action == "stop":
        if (decision.stop_reason is None or decision.expected_progress is not None or decision.instructions
                or decision.writable_objects or selected):
            raise ValueError("stop must have a reason and no worker instructions, progress, writes or results.")
        if decision.stop_reason == "completed":
            if (request.validated_analysis is None or request.validated_analysis.coverage.status != "pass"
                    or any(item.blocks_planning and not item.resolved for item in request.feedback)):
                raise ValueError("completed requires a current validated analysis and no unresolved planning blockers.")
        if decision.stop_reason == "budget_exhausted" and not exhausted:
            raise ValueError("budget_exhausted contradicts the supplied remaining budget.")
        return

    if not decision.instructions or decision.expected_progress is None or decision.stop_reason is not None:
        raise ValueError("A worker action requires instructions, expected_progress and null stop_reason.")
    if exhausted or request.no_progress_limit_reached:
        raise ValueError("Stage budget/no-progress limits prohibit another worker call.")
    if decision.action == "finalize":
        return

    mode, level = decision.action.split("_", 1)
    common: dict[str, Any] = dict(request_id="router-selection-check", id_namespace="router-selection-check",
                  writable_objects=tuple(decision.writable_objects), instructions=tuple(decision.instructions))
    if level == "milestone":
        if decision.sequence_id is None or decision.source_sequence_refs or decision.base_sequence_ids or selected:
            raise ValueError("milestone actions need sequence_id, milestone selections and no local results.")
        base_ids = {item.sequence_id for item in materials.base_plan.sequences} if materials.base_plan else set()
        if decision.sequence_id not in base_ids | set(request.sequence_bindings):
            raise ValueError("sequence_id must already exist or be allocated by stage.")
        parents = {item.sequence_id for item in decision.source_milestone_refs}
        allowed = {item.sequence_id for item in request.sequence_bindings.get(decision.sequence_id, ())}
        if len(parents) > 1 or not parents <= allowed:
            raise ValueError("Source milestones must share one explicitly mapped parent sequence.")
        worker = MilestonePlanningRequest(**common, sequence_id=decision.sequence_id,
            source_milestone_refs=tuple(decision.source_milestone_refs),
            base_milestone_ids=tuple(decision.base_milestone_ids))
        has_target = bool(decision.source_milestone_refs or decision.base_milestone_ids)
    else:
        if decision.sequence_id is not None or decision.source_milestone_refs or decision.base_milestone_ids:
            raise ValueError("sequence actions must not contain milestone-only selections.")
        if any(not isinstance(item, MilestonePlanningResult) for item in selected):
            raise ValueError("sequence actions can only absorb milestone results.")
        worker = SequencePlanningRequest(**common, source_sequence_refs=tuple(decision.source_sequence_refs),
                                         base_sequence_ids=tuple(decision.base_sequence_ids))
        source_ids = {item.sequence_id for item in decision.source_sequence_refs}
        for result in cast(Sequence[MilestonePlanningResult], selected):
            mapped = {item.sequence_id for item in request.sequence_bindings.get(result.sequence_id, ())}
            new_parent = (not decision.source_sequence_refs and not decision.base_sequence_ids
                          and result.sequence_id in request.sequence_bindings and not mapped
                          and not result.source_milestone_refs and not result.base_milestone_ids)
            if (result.sequence_id not in decision.base_sequence_ids
                    and not (source_ids and mapped and mapped <= source_ids) and not new_parent):
                raise ValueError("Selected milestone result lies outside the selected sequence scope.")
        has_target = bool(decision.source_sequence_refs or decision.base_sequence_ids or selected)
    validate_planning_request(worker, cast(Literal["plan", "repair"], mode), context, materials)
    if mode == "repair" and not has_target:
        raise ValueError("repair requires an identifiable existing source/draft target or selected result.")


def validate_routing_handoff(
    routing: RoutingHandoff | None, *, action: str, context: TriageContext,
    materials: ReproducibilityMaterials,
    worker_request: MilestonePlanningRequest | SequencePlanningRequest | None = None,
    local_results: Sequence[LocalResult] = (), integration_instructions: Sequence[str] = (),
) -> None:
    """Keep legacy explicit calls valid; routed calls must preserve the accepted task."""
    if routing is None:
        return
    if not isinstance(routing, RoutingHandoff):
        raise TypeError("routing must be RoutingHandoff.")
    decision = routing.decision
    validate_routing_decision(decision, request=routing.request, context=context, materials=materials)
    if decision.action != action:
        raise ValueError("Routing action does not match the worker entry point.")
    if set(decision.selected_result_request_ids) != {item.request_id for item in local_results}:
        raise ValueError("Worker local results differ from the routing selection.")
    eligible = {item.request_id: item for item in routing.request.available_results}
    if any(item != eligible[item.request_id] for item in local_results):
        raise ValueError("Worker result body differs from the frozen routing input.")
    if action == "finalize":
        instructions = integration_instructions
    else:
        if worker_request is None or worker_request.request_id == decision.request_id:
            raise ValueError("Worker needs its own request_id distinct from the router request_id.")
        keys = (["sequence_id", "source_milestone_refs", "base_milestone_ids"]
                if isinstance(worker_request, MilestonePlanningRequest)
                else ["source_sequence_refs", "base_sequence_ids"])
        for key in (*keys, "writable_objects"):
            if json_value(getattr(worker_request, key)) != json_value(getattr(decision, key)):
                raise ValueError(f"Worker {key} differs from the routing decision.")
        instructions = worker_request.instructions
    if tuple(instructions) != tuple(decision.instructions):
        raise ValueError("Worker instructions differ from the accepted routing decision.")


__all__ = ["validate_routing_request", "validate_routing_decision", "validate_routing_handoff"]