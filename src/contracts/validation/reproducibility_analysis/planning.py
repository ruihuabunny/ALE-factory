"""Validate prepared planning calls; not DAG/acceptance/global scientific validation."""
from __future__ import annotations
from collections.abc import Mapping, Sequence
from dataclasses import fields
from typing import Any, Literal, cast
from ...models.reproducibility_analysis.agent_context import (
    ReproducibilityMaterials, MilestonePlanningRequest, SequencePlanningRequest,
    SequenceInput, LocalResult,
)
from ...models.reproducibility_analysis.context import TriageContext, SequenceContext, MilestoneContext
from ...models.reproducibility_analysis.milestone import MilestonePlan
from ...models.reproducibility_analysis.planning_result import MilestonePlanningResult, SequencePlanningResult, PlanningObjectRef
from ...models.reproducibility_analysis.sequence import MilestoneSequence
from .common import validate_identifier, validate_unique, validate_instructions, typed_items

def validate_materials(context: TriageContext, materials: ReproducibilityMaterials) -> None:
    fixed = materials.reproducibility_input
    if context.input_id != fixed.input_id or context.upstream_triage != fixed.upstream_triage:
        raise ValueError("triage_context does not match the fixed input/report binding.")
    # All triage decisions can enter planning. Stage/router use the original
    # rejection reasons to select repair work; the fixed decision stays unchanged.
    if not isinstance(materials.budget_profile, Mapping) or not materials.budget_profile:
        raise ValueError("budget_profile must contain the resolved, non-empty budget.")
    if not isinstance(materials.source_materials, Mapping):
        raise TypeError("source_materials must be a JSON-compatible mapping.")
    if (materials.base_plan is None) != (materials.base_plan_ref is None):
        raise ValueError("base_plan and its actual base_plan_ref must be provided together.")
    validate_unique([item.sequence_id for item in context.sequences], "context sequence IDs")
    if not {item.sequence_id for item in context.sequences} <= set(fixed.selected_source_sequence_ids):
        raise ValueError("Context sequences exceed the input's explicit source selection.")
    for sequence in context.sequences:
        validate_unique([item.milestone_id for item in sequence.milestones], "context milestone IDs")
    if materials.base_plan is not None:
        validate_unique([item.sequence_id for item in materials.base_plan.sequences], "draft sequence IDs")
        for sequence in materials.base_plan.sequences:
            validate_unique([item.milestone_id for item in sequence.milestones], "draft milestone IDs")


def validate_planning_request(
    request: MilestonePlanningRequest | SequencePlanningRequest,
    mode: Literal["plan", "repair"], context: TriageContext,
    materials: ReproducibilityMaterials,
) -> dict[str, Any]:
    """Check call selection/binding only; do not replace semantic validation of DAGs, changes, coverage, and so on."""
    validate_identifier(request.request_id, "request_id")
    validate_identifier(request.id_namespace, "id_namespace")
    validate_instructions(request.instructions, "request.instructions", required=mode == "repair")
    validate_writable_objects(request.writable_objects, materials)
    sources = {item.sequence_id: item for item in context.sequences}
    bases = {item.sequence_id: item for item in materials.base_plan.sequences} if materials.base_plan else {}
    report_id = context.upstream_triage.report_id
    if isinstance(request, MilestonePlanningRequest):
        validate_identifier(request.sequence_id, "sequence_id")
        validate_unique(request.source_milestone_refs, "source_milestone_refs")
        validate_unique(request.base_milestone_ids, "base_milestone_ids")
        for ref in request.source_milestone_refs:
            parent = sources.get(ref.sequence_id)
            if ref.report_id != report_id or parent is None or ref.milestone_id not in {
                item.milestone_id for item in parent.milestones
            }:
                raise ValueError("source_milestone_refs must resolve in TriageContext.")
        parent = bases.get(request.sequence_id)
        known = {item.milestone_id for item in parent.milestones} if parent else set()
        if not set(request.base_milestone_ids) <= known:
            raise ValueError("base_milestone_ids must resolve in the supplied draft parent.")
    else:
        validate_unique(request.source_sequence_refs, "source_sequence_refs")
        validate_unique(request.base_sequence_ids, "base_sequence_ids")
        if any(ref.report_id != report_id or ref.sequence_id not in sources for ref in request.source_sequence_refs):
            raise ValueError("source_sequence_refs must resolve in TriageContext.")
        if not set(request.base_sequence_ids) <= set(bases):
            raise ValueError("base_sequence_ids must resolve in the supplied draft.")
    return {
        **{item.name: getattr(request, item.name) for item in fields(request)},
        "input_id": materials.reproducibility_input.input_id,
        "mode": mode, "base_plan_ref": materials.base_plan_ref,
    }


def validate_writable_objects(objects: Sequence[PlanningObjectRef], materials: ReproducibilityMaterials) -> None:
    """Existing shared definitions only; object selection is handled separately."""
    validate_unique(objects, "writable_objects")
    catalogs = {
        "target": ("targets", "target_id"), "protocol": ("protocols", "protocol_id"),
        "artifact": ("artifacts", "artifact_id"), "oracle": ("oracles", "oracle_id"),
        "criterion": ("acceptance_criteria", "criterion_id"),
    }
    for ref in objects:
        if not isinstance(ref, PlanningObjectRef) or ref.object_kind not in catalogs or ref.sequence_id is not None:
            raise ValueError("writable_objects must identify existing shared definitions.")
        if materials.base_plan is None:
            raise ValueError("writable_objects require a fixed draft.")
        collection, key = catalogs[ref.object_kind]
        matches = [obj for obj in getattr(materials.base_plan, collection) if getattr(obj, key) == ref.object_id]
        if len(matches) != 1:
            raise ValueError("writable_objects must resolve uniquely in the supplied draft.")


def sequence_origin(
    sequence: SequenceInput, context: TriageContext, materials: ReproducibilityMaterials,
) -> str:
    if isinstance(sequence, SequenceContext):
        catalog, kind = context.sequences, "upstream"
    elif isinstance(sequence, MilestoneSequence) and materials.base_plan is not None:
        catalog, kind = materials.base_plan.sequences, "draft"
    else:
        raise ValueError("A current MilestoneSequence requires its fixed base_plan.")
    if not any(sequence == item for item in catalog):
        raise ValueError("sequence must match its actual definition in context/base_plan.")
    return kind


def validate_milestone_selection(
    sequence: SequenceInput | None, current_milestone: Any,
    request: MilestonePlanningRequest, context: TriageContext,
    materials: ReproducibilityMaterials,
) -> dict[str, Any]:
    selected = typed_items(current_milestone, (MilestoneContext, MilestonePlan), "current_milestone")
    if sequence is None:
        if selected or request.source_milestone_refs or request.base_milestone_ids:
            raise ValueError("Selected milestones require their actual parent sequence.")
        return {"sequence_origin": "new", "current_milestone_ids": []}
    kind = sequence_origin(sequence, context, materials)
    if any(not any(item == member for member in sequence.milestones) for item in selected):
        raise ValueError("current_milestone must match a member of the supplied parent.")
    ids = [item.milestone_id for item in selected]
    validate_unique(ids, "current_milestone")
    if kind == "upstream":
        expected = {(sequence.sequence_id, item) for item in ids}
        actual = {(item.sequence_id, item.milestone_id) for item in request.source_milestone_refs}
        if actual != expected or request.base_milestone_ids:
            raise ValueError("Upstream milestone objects must match the explicit source selection.")
    elif request.sequence_id != sequence.sequence_id or set(ids) != set(request.base_milestone_ids):
        raise ValueError("Draft milestone objects must match sequence_id/base_milestone_ids.")
    # The content is already in context/base_plan; avoid duplicating the entire sequence and central node.
    return {"sequence_origin": kind, "sequence_input_id": sequence.sequence_id,
            "current_milestone_ids": ids}


def validate_sequence_selection(
    sequence: Any, request: SequencePlanningRequest, context: TriageContext,
    materials: ReproducibilityMaterials,
) -> list[dict[str, str]]:
    selected = typed_items(sequence, (SequenceContext, MilestoneSequence), "sequence")
    descriptors = [{"origin": sequence_origin(item, context, materials),
                    "sequence_id": item.sequence_id} for item in selected]
    validate_unique(descriptors, "sequence")
    source_ids = {item["sequence_id"] for item in descriptors if item["origin"] == "upstream"}
    base_ids = {item["sequence_id"] for item in descriptors if item["origin"] == "draft"}
    requested_sources = {item.sequence_id for item in request.source_sequence_refs}
    if base_ids != set(request.base_sequence_ids) or not source_ids <= requested_sources:
        raise ValueError("sequence objects do not match the explicit source/base selection.")
    if not base_ids and source_ids != requested_sources:
        raise ValueError("Direct upstream planning must provide all selected sequence objects.")
    return descriptors


def validate_local_results(results: Sequence[LocalResult], materials: ReproducibilityMaterials) -> None:
    validate_unique([item.request_id for item in results], "local result request_id")
    for result in results:
        if result.input_id != materials.reproducibility_input.input_id:
            raise ValueError("A local result belongs to a different input.")
        if result.base_plan_ref != materials.base_plan_ref:
            raise ValueError("Local results must use this round's fixed base_plan_ref.")


def prepare_local_call(
    level: Literal["milestone", "sequence"], mode: Literal["plan", "repair"],
    context: TriageContext, materials: ReproducibilityMaterials,
    request: MilestonePlanningRequest | SequencePlanningRequest,
    sequence: Any, current_milestone: Any,
    milestone_results: Sequence[MilestonePlanningResult],
) -> tuple[dict[str, Any], Any, tuple[MilestonePlanningResult, ...]]:
    request_type = MilestonePlanningRequest if level == "milestone" else SequencePlanningRequest
    if not isinstance(request, request_type):
        raise TypeError(f"This entry requires {request_type.__name__}.")
    validate_materials(context, materials)
    payload = validate_planning_request(request, mode, context, materials)
    selection = (validate_milestone_selection(sequence, current_milestone, cast(MilestonePlanningRequest, request), context, materials)
                 if level == "milestone" else validate_sequence_selection(sequence, cast(SequencePlanningRequest, request), context, materials))
    results = typed_items(milestone_results, (MilestonePlanningResult,), "milestone_results")
    if level == "milestone" and results:
        raise ValueError("milestone_results are absorbed by a sequence call, not a milestone call.")
    validate_local_results(results, materials)
    return payload, selection, results


def validate_finalization(
    context: TriageContext, materials: ReproducibilityMaterials,
    plan_id: str, id_namespace: str, integration_instructions: Sequence[str],
    sequence_results: Sequence[SequencePlanningResult], milestone_results: Sequence[MilestonePlanningResult],
) -> tuple[tuple[SequencePlanningResult, ...], tuple[MilestonePlanningResult, ...]]:
    validate_materials(context, materials)
    validate_identifier(plan_id, "plan_id")
    validate_identifier(id_namespace, "id_namespace")
    validate_instructions(integration_instructions, "integration_instructions", required=True)
    sequences = typed_items(sequence_results, (SequencePlanningResult,), "sequence_results")
    milestones = typed_items(milestone_results, (MilestonePlanningResult,), "milestone_results")
    validate_local_results((*sequences, *milestones), materials)
    return sequences, milestones
