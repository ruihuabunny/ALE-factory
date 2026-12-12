"""Shared Python call parameters; no schema export, runtime or validation imports.

These dataclasses preserve the original agent API without making validators import
agents. They are call envelopes, not new persisted Pydantic contracts. Stage owns
their immutable lifecycle; any routing-state change requires a new request_id.
"""
from __future__ import annotations
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from .common import DocumentRef, SourceMilestoneRef, SourceSequenceRef
from .context import MilestoneContext, SequenceContext
from .input import ReproducibilityInput
from .milestone import MilestonePlan
from .plan import ReproductionPlan
from .planning_result import MilestonePlanningResult, SequencePlanningResult, PlanningObjectRef
from .report import ReproducibilityAnalysis
from .router import ReproductionRoutingDecision, RoutingAction
from .sequence import MilestoneSequence

SequenceInput = SequenceContext | MilestoneSequence
MilestoneInput = MilestoneContext | MilestonePlan
LocalResult = MilestonePlanningResult | SequencePlanningResult

@dataclass(frozen=True, kw_only=True)
class ReproducibilityMaterials:
    """Materials prepared by collection/stage; no reference reads or hash calculation.

    source_dir is the target snapshot, separate from the Codex workspace. source_materials
    uses JSON-compatible material contents, absolute paths, and access mappings; PaperMaterial
    may first use to_dict(). Supply base_plan_ref/base_plan together or leave both None.
    Do not mutate internal models/dictionaries during the call; the runner serializes this input before startup.
    """
    reproducibility_input: ReproducibilityInput
    budget_profile: Mapping[str, Any]
    source_dir: str | Path
    source_materials: Mapping[str, Any] = field(default_factory=dict)
    base_plan_ref: DocumentRef | None = None
    base_plan: ReproductionPlan | None = None


@dataclass(frozen=True, kw_only=True)
class _LocalRequest:
    request_id: str
    id_namespace: str
    # Existing shared definitions are read-only by default; new objects use id_namespace.
    writable_objects: tuple[PlanningObjectRef, ...] = ()
    # Repair must identify its modification target/feedback; text may locate a concern/check/issue.
    instructions: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class MilestonePlanningRequest(_LocalRequest):
    """Explicit selection within the same current parent sequence; source and base identities must not be mixed."""
    sequence_id: str
    source_milestone_refs: tuple[SourceMilestoneRef, ...] = ()
    base_milestone_ids: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class SequencePlanningRequest(_LocalRequest):
    """Multiple sequences may be selected for splitting/merging; empty selection does not mean all."""
    source_sequence_refs: tuple[SourceSequenceRef, ...] = ()
    base_sequence_ids: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class RoutingFeedback:
    """Stage-assigned feedback identity and its actual content/source.

    blocks_planning prevents declaring this analysis complete while unresolved;
    it does not itself prohibit a bounded planning/repair/finalization call.
    The router must assess which work the actual gap prevents. Preserve object/
    source pointers in details; message alone must not replace evidence.
    """
    feedback_id: str
    source: str
    message: str
    blocks_planning: bool
    resolved: bool = False
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class ReproductionRoutingRequest:
    """One frozen router request, prepared by stage; no additional JSON Schema.

    sequence_bindings maps an existing/preallocated current parent ID to its
    explicitly authorized upstream sequences; () is allowed for a new sequence.
    available_results contains only locally validated, current, unabsorbed results.
    Stage filters superseded results and checks scientific semantics before entry.

    Remaining budgets apply to subsequent worker calls after reserving this router
    call. Stage rechecks elapsed time/budgets at dispatch and owns deduplication.
    validated_analysis is supplied only after global validation against the current
    material set; its plan must equal materials.base_plan. It is not an LLM claim.
    """
    request_id: str
    allowed_actions: tuple[RoutingAction, ...]
    remaining_calls: int
    remaining_rounds: int
    remaining_seconds: float
    sequence_bindings: Mapping[str, tuple[SourceSequenceRef, ...]] = field(default_factory=dict)
    writable_objects: tuple[PlanningObjectRef, ...] = ()
    available_results: tuple[LocalResult, ...] = ()
    feedback: tuple[RoutingFeedback, ...] = ()
    history: tuple[Mapping[str, Any], ...] = ()
    no_progress_limit_reached: bool = False
    validated_analysis: ReproducibilityAnalysis | None = None


@dataclass(frozen=True, kw_only=True)
class RoutingHandoff:
    """Accepted decision plus the frozen request that supplied its authority.

    Revalidation uses request; the worker prompt receives only decision and the
    selected feedback bodies, never the whole routing history. Stage must pass the
    same frozen state used by route_reproduction_analysis and mint a new worker ID.
    """
    decision: ReproductionRoutingDecision
    request: ReproductionRoutingRequest


__all__ = [
    "ReproducibilityMaterials", "MilestonePlanningRequest", "SequencePlanningRequest",
    "ReproductionRoutingRequest", "RoutingFeedback", "RoutingHandoff",
    "SequenceInput", "MilestoneInput", "LocalResult",
]