"""Validate stage-owned revision inputs without reading files or accepting candidates.

The stage provides PlanningRevisionContext and raw bytes of referenced documents; this module checks content
digests, original requests, content, original validation records, and current authorization. File reading, version selection, caching, ordering,
and prompt assembly remain stage/agent responsibilities. request_ref uses the existing stage-saved
request.json wrapper: worker_request_id, id_namespace, arguments.

The return value permits inheritance only of previously seen, validly sourced specific object IDs; it does not add historical objects to drafts,
prove semantic correctness, dispose of feedback/candidates, or update progress, deduplication, or stop state.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from hashlib import sha256
import json
from typing import Any, Literal, cast

from pydantic import TypeAdapter

from ...models.reproducibility_analysis.agent_context import (
    MilestonePlanningRequest, RoutingHandoff, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.common import DocumentRef
from ...models.reproducibility_analysis.planning_result import MilestonePlanningResult, SequencePlanningResult
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis
from ...models.reproducibility_analysis.revision_context import (
    PlanningRevisionContext, PlanningRevisionRecord, PlanningRevisionScope, RevisionResult,
)
from .common import json_value, validate_identifier, validate_unique
from .planning import validate_materials, validate_planning_request
from .router import validate_routing_decision, validate_routing_handoff
from .types import ValidationContext


RevisionObjectKey = tuple[str, str, str | None]
_ValidatedRevision = tuple[RevisionResult, frozenset[RevisionObjectKey]]
_MODELS = {"milestone": MilestonePlanningResult, "sequence": SequencePlanningResult,
           "analysis": ReproducibilityAnalysis}
_SELECTIONS = ("source_milestone_refs", "base_milestone_ids", "source_sequence_refs", "base_sequence_ids")
_CATALOGS = {
    "target": ("targets", "target_id"), "protocol": ("protocols", "protocol_id"),
    "artifact": ("artifacts", "artifact_id"), "oracle": ("oracles", "oracle_id"),
    "criterion": ("acceptance_criteria", "criterion_id"), "issue": ("issue_resolutions", "issue_id"),
    "sequence": ("sequences", "sequence_id"), "sequence_group": ("sequence_groups", "group_id"),
}


def _json(value: Any) -> str:
    return json.dumps(json_value(value), sort_keys=True, ensure_ascii=False, allow_nan=False)


def _set(values) -> set[str]:
    return {_json(value) for value in values}


def _mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{label} must be a JSON object.")
    return value


def _read_document(ref: DocumentRef, documents: Mapping[str, bytes]) -> Mapping[str, Any]:
    # The caller reads files once; do not reserialize JSON before hashing.
    raw = documents.get(ref.ref)
    if not isinstance(raw, bytes):
        raise ValueError(f"Missing original document bytes for revision reference {ref.ref!r}.")
    if sha256(raw).hexdigest() != ref.sha256:
        raise ValueError(f"Revision document sha256 mismatch: {ref.ref!r}.")
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"Revision document is not valid JSON: {ref.ref!r}.") from exc
    _json(value)  # reject non-finite JSON values rather than normalizing them
    return _mapping(value, ref.ref)


def _scope(context: ValidationContext) -> PlanningRevisionScope:
    action = context.routing.decision.action
    if action == "finalize":
        if context.worker_request is not None:
            raise ValueError("Finalizer revision must not carry a local worker request.")
        return PlanningRevisionScope(
            input_id=context.materials.reproducibility_input.input_id, plan_id=context.plan_id,
            result_type="analysis", base_plan_ref=context.materials.base_plan_ref,
            writable_objects=list(context.routing.decision.writable_objects),
        )
    if action not in {"plan_milestone", "repair_milestone", "plan_sequence", "repair_sequence"}:
        raise ValueError("Revision context requires a worker/finalizer action.")
    mode, level = action.split("_", 1)
    request = context.worker_request
    cls = MilestonePlanningRequest if level == "milestone" else SequencePlanningRequest
    if not isinstance(request, cls):
        raise ValueError("Revision target and current worker request have different levels.")
    validate_planning_request(request, cast(Literal["plan", "repair"], mode), context.triage_context, context.materials)
    if request.id_namespace != context.id_namespace:
        raise ValueError("Revision call changed the assigned worker namespace.")
    selections: dict[str, Any] = {name: list(getattr(request, name, ())) for name in _SELECTIONS}
    return PlanningRevisionScope(
        input_id=context.materials.reproducibility_input.input_id, plan_id=context.plan_id,
        result_type=cast(Literal["milestone", "sequence"], level), base_plan_ref=context.materials.base_plan_ref,
        sequence_id=cast(MilestonePlanningRequest, request).sequence_id if level == "milestone" else None,
        **selections,
        writable_objects=list(request.writable_objects),
    )


def _compatible(scope: PlanningRevisionScope, current: PlanningRevisionScope) -> None:
    for name in ("input_id", "plan_id", "result_type", "base_plan_ref", "sequence_id"):
        if getattr(scope, name) != getattr(current, name):
            raise ValueError(f"Revision scope changed {name}; stale/foreign candidates cannot be rebound.")
    for name in (*_SELECTIONS, "writable_objects"):
        validate_unique(getattr(scope, name), f"revision scope {name}")
    for name in _SELECTIONS:
        if _set(getattr(scope, name)) != _set(getattr(current, name)):
            raise ValueError(f"Revision scope changed {name}.")
    if not _set(scope.writable_objects) <= _set(current.writable_objects):
        raise ValueError("Revision history exceeds the current writable_objects authorization.")


def _keys(result: RevisionResult) -> list[RevisionObjectKey]:
    container = result.plan if isinstance(result, ReproducibilityAnalysis) else result.definitions
    keys: list[RevisionObjectKey] = [(kind, getattr(obj, attr), None) for kind, (collection, attr) in _CATALOGS.items()
            for obj in getattr(container, collection, ())]
    if isinstance(result, MilestonePlanningResult):
        keys.extend(("milestone", m.milestone_id, result.sequence_id) for m in result.milestones)
    else:
        sequences = result.plan.sequences if isinstance(result, ReproducibilityAnalysis) else result.sequences
        if isinstance(result, SequencePlanningResult):
            keys.extend(("sequence", s.sequence_id, None) for s in sequences)
        keys.extend(("milestone", m.milestone_id, s.sequence_id) for s in sequences for m in s.milestones)
    return keys


def _namespace(identity: str, namespace: str) -> bool:
    tail = identity[len(namespace):] if identity.startswith(namespace) else ""
    return len(tail) > 1 and tail[0] in ":/_-."


def _origin(
    record: PlanningRevisionRecord, raw: Mapping[str, Any], context: ValidationContext,
    cache: dict[str, _ValidatedRevision], active: set[str],
) -> tuple[str, set[RevisionObjectKey]]:
    """Bind recorded scope to the original stage request, not its candidate claims."""
    if raw.get("worker_request_id") != record.worker_request_id or raw.get("id_namespace") != record.id_namespace:
        raise ValueError("Revision record changed its original worker request/namespace.")
    args = _mapping(raw.get("arguments"), "original worker arguments")
    materials = _mapping(args.get("materials"), "original worker materials")
    for name, expected in (
        ("reproducibility_input", context.materials.reproducibility_input),
        ("base_plan_ref", context.materials.base_plan_ref), ("base_plan", context.materials.base_plan),
    ):
        if materials.get(name) != json_value(expected):
            raise ValueError(f"Original revision request changed its fixed {name} binding.")
    if args.get("triage_context") != json_value(context.triage_context):
        raise ValueError("Original revision request carries another triage_context.")
    routing = TypeAdapter(RoutingHandoff).validate_python(args.get("routing"))
    validate_routing_decision(routing.decision, request=routing.request,
        context=context.triage_context, materials=context.materials)
    action = routing.decision.action
    selected = [item for item in routing.request.available_results
                if item.request_id in routing.decision.selected_result_request_ids]
    if record.scope.result_type == "analysis":
        request = None
        if action != "finalize" or args.get("plan_id") != record.scope.plan_id or args.get("id_namespace") != record.id_namespace:
            raise ValueError("Analysis revision does not match its original finalizer request.")
        if args.get("request") is not None:
            raise ValueError("Original finalizer revision cannot carry a local request.")
        validate_routing_handoff(routing, action=action, context=context.triage_context,
            materials=context.materials, local_results=selected,
            integration_instructions=args.get("integration_instructions", ()))
    else:
        if action not in {f"plan_{record.scope.result_type}", f"repair_{record.scope.result_type}"}:
            raise ValueError("Revision record and original action have different levels.")
        cls = MilestonePlanningRequest if record.scope.result_type == "milestone" else SequencePlanningRequest
        request = TypeAdapter(cls).validate_python(args.get("request"))
        if request.request_id != record.worker_request_id or request.id_namespace != record.id_namespace:
            raise ValueError("Original local revision request has inconsistent identity.")
        if getattr(request, "sequence_id", None) != record.scope.sequence_id:
            raise ValueError("Revision record changed the original parent sequence.")
        for name in _SELECTIONS:
            if json_value(getattr(request, name, ())) != json_value(getattr(record.scope, name)):
                raise ValueError(f"Revision record changed the original {name} selection.")
        validate_routing_handoff(routing, action=action, context=context.triage_context,
            materials=context.materials, worker_request=request, local_results=selected)
    if routing.decision.writable_objects != record.scope.writable_objects:
        raise ValueError("Revision record changed the original writable_objects authorization.")
    previous = args.get("revision_context")
    previous = None if previous is None else PlanningRevisionContext.model_validate(previous)
    parent_id = None if previous is None else previous.latest.worker_request_id
    if parent_id != record.revision_of_request_id:
        raise ValueError("Revision parent does not match the original call's revision_context.")
    # Original accepted inputs may contribute existing IDs, never new authority.
    known = {key for item in selected for key in _keys(item)}
    if context.materials.base_plan is not None:
        plan = context.materials.base_plan
        known.update((kind, getattr(obj, attr), None) for kind, (collection, attr) in _CATALOGS.items()
                     for obj in getattr(plan, collection))
        known.update(("milestone", m.milestone_id, s.sequence_id) for s in plan.sequences for m in s.milestones)
    if previous is not None:
        # A latest-only prompt must still retain IDs legitimately inherited in an
        # earlier call. Trace that call's actual revision inputs privately. Do not
        # grant IDs merely because another record now appears in current history.
        original = replace(context, routing=routing, worker_request=request,
            worker_request_id=record.worker_request_id, id_namespace=record.id_namespace,
            revision_context=previous)
        known.update(_validate_revision_context(original, cache, active))
    return action, known


def _output(record: PlanningRevisionRecord, raw: Mapping[str, Any], action: str) -> RevisionResult:
    result = _MODELS[record.scope.result_type].model_validate(raw)
    if result.input_id != record.scope.input_id:
        raise ValueError("Revision result belongs to another input.")
    if isinstance(result, ReproducibilityAnalysis):
        if result.plan.plan_id != record.scope.plan_id:
            raise ValueError("Revision analysis belongs to another plan.")
    else:
        if result.request_id != record.worker_request_id or result.base_plan_ref != record.scope.base_plan_ref:
            raise ValueError("Revision result changed its request/base binding.")
        if result.mode != action.split("_", 1)[0]:
            raise ValueError("Revision result changed the original planning mode.")
        if getattr(result, "sequence_id", None) != record.scope.sequence_id:
            raise ValueError("Revision result changed its parent sequence.")
        for name in _SELECTIONS:
            if json_value(getattr(result, name, ())) != json_value(getattr(record.scope, name)):
                raise ValueError(f"Revision result changed its {name} selection.")
    return result


def _verdict(record: PlanningRevisionRecord, raw: Mapping[str, Any]) -> None:
    accepted, complete = raw.get("accepted"), raw.get("complete")
    if not isinstance(accepted, bool) or not isinstance(complete, bool):
        raise ValueError("Original revision acceptance/completion must be booleans.")
    if accepted != (record.validation_status == "accepted"):
        raise ValueError("Revision record changed the original validator acceptance.")
    if raw.get("issues") != [issue.model_dump(mode="json") for issue in record.validation_issues]:
        raise ValueError("Revision record changed or omitted original validation issues.")
    if not accepted and (not record.validation_issues or raw.get("resolved_feedback") or raw.get("superseded_results")):
        raise ValueError("Rejected revision requires diagnostics and cannot resolve feedback or supersede results.")
    if complete and (not accepted or record.scope.result_type != "analysis"):
        raise ValueError("Only accepted global revision records may claim completion.")


def validate_revision_context(context: ValidationContext) -> frozenset[RevisionObjectKey]:
    """Validate exact historical input; return allowed inherited keys, not results.

    revision_documents maps every record's request/result/validation ref string
    to the original file bytes, including prior revision inputs referenced by
    those original requests. All snapshots are checked privately and memoized;
    they need not all be inlined into the model prompt. This keeps summaries from
    becoming proof of identity or validation. Missing bytes fail before dispatch.
    A fresh finalizer needs worker_request_id because its output has no such field.
    """
    return _validate_revision_context(context, {}, set())


def _validate_revision_context(
    context: ValidationContext, cache: dict[str, _ValidatedRevision], active: set[str],
) -> frozenset[RevisionObjectKey]:
    if not isinstance(context, ValidationContext):
        raise TypeError("Provide a ValidationContext.")
    if context.revision_context is None:
        return frozenset()
    if not isinstance(context.revision_context, PlanningRevisionContext):
        raise TypeError("revision_context must be PlanningRevisionContext.")
    revision = PlanningRevisionContext.model_validate_json(context.revision_context.model_dump_json())
    if not isinstance(context.revision_documents, Mapping):
        raise TypeError("revision_documents must map reference strings to original bytes.")
    validate_materials(context.triage_context, context.materials)
    validate_routing_decision(context.routing.decision, request=context.routing.request,
        context=context.triage_context, materials=context.materials)
    validate_identifier(context.plan_id, "revision plan_id")
    validate_identifier(context.id_namespace, "current revision namespace")
    current = _scope(context)
    validate_routing_handoff(context.routing, action=context.routing.decision.action,
        context=context.triage_context, materials=context.materials, worker_request=context.worker_request,
        local_results=[item for item in context.routing.request.available_results
                       if item.request_id in context.routing.decision.selected_result_request_ids],
        integration_instructions=context.routing.decision.instructions)
    worker_id = context.worker_request.request_id if context.worker_request is not None else context.worker_request_id
    validate_identifier(worker_id, "current revision worker_request_id")
    if context.worker_request_id is not None and context.worker_request_id != worker_id:
        raise ValueError("Current revision worker identities disagree.")
    records = [*revision.history, revision.latest]
    ids = [item.worker_request_id for item in records]
    validate_unique(ids, "revision worker_request_id")
    validate_unique([item.id_namespace for item in records], "revision id_namespace")
    if worker_id in ids or worker_id == context.routing.decision.request_id:
        raise ValueError("Revision call requires a fresh worker request_id distinct from router/history.")
    if context.id_namespace in {item.id_namespace for item in records}:
        raise ValueError("Revision call requires a fresh namespace for newly introduced objects.")
    if not set(revision.history_results) <= set(ids[:-1]):
        raise ValueError("Inline history keys must identify older records, never latest or unknown versions.")
    positions = {identity: i for i, identity in enumerate(ids)}
    inherited: set[RevisionObjectKey] = set()
    for record in records:
        validate_identifier(record.id_namespace, "historical revision namespace")
        _compatible(record.scope, current)
        parent = record.revision_of_request_id
        if parent in positions and positions[parent] >= positions[record.worker_request_id]:
            raise ValueError("Revision history has a self/forward parent or cycle.")
        cache_key = _json(record)
        if record.worker_request_id in active:
            raise ValueError("Original revision requests contain a cyclic history.")
        if cache_key not in cache:
            active.add(record.worker_request_id)
            try:
                origin = _read_document(record.request_ref, context.revision_documents)
                action, known = _origin(record, origin, context, cache, active)
                result = _output(record, _read_document(record.result_ref, context.revision_documents), action)
                _verdict(record, _read_document(record.validation_ref, context.revision_documents))
                counts = Counter(_keys(result))
                # Only a legal original definition/input authorizes this exact ID.
                permitted = frozenset(key for key, count in counts.items() if count == 1 and
                                      (_namespace(key[1], record.id_namespace) or key in known))
                cache[cache_key] = result, permitted
            finally:
                active.remove(record.worker_request_id)
        result, permitted = cache[cache_key]
        supplied = (revision.latest_result if record.worker_request_id == revision.latest.worker_request_id
                    else revision.history_results.get(record.worker_request_id))
        if supplied is not None and supplied != result:
            raise ValueError("Inline revision body differs from its bound original result document.")
        inherited.update(permitted)
    return frozenset(inherited)


__all__ = ["RevisionObjectKey", "validate_revision_context"]