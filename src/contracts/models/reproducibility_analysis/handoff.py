"""Stage-owned terminal handoff; candidates never become executable by export."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ContractModel, DocumentRef, NonEmptyStr


StageStatus = Literal["completed", "stopped", "failed", "cancelled"]


class PendingPlanningResult(ContractModel):
    """A locally validated candidate not yet integrated; stale preserves the original base and is not automatically rebound."""

    request_id: NonEmptyStr
    result_type: Literal["milestone", "sequence"]
    result_ref: DocumentRef = Field(description="Actually saved candidate content and SHA-256; not an executable plan.")
    base_plan_ref: DocumentRef | None = Field(description="Draft version to which the candidate was bound; null when directly based on upstream.")
    status: Literal["available", "stale"] = Field(description="available awaits integration; stale requires replanning or a justified disposition.")


class DeferredWorkItem(ContractModel):
    """Pending work excluded from the final plan; existing execution issues are referenced by report.open_issue_refs."""

    item_id: NonEmptyStr
    source_kind: Literal["planning", "feedback", "candidate"]
    source_id: NonEmptyStr = Field(description="Corresponding input_id, feedback_id, or candidate request_id.")
    source_ref: DocumentRef
    source_pointer: str = Field(description="JSON Pointer relative to source_ref; an empty string denotes the entire document.")
    owner_stage: NonEmptyStr = Field(description="Actual handling responsibility; handing off to stage 5 does not automatically turn unfinished planning into execution tasks.")
    reason: NonEmptyStr
    required_action: NonEmptyStr
    closure_condition: NonEmptyStr = Field(description="Result or evidence required for eventual closure, not a statement of completion.")
    blocks_execution: bool = Field(description="Whether this planning gap must be addressed first; false alone does not authorize execution.")


class StageError(ContractModel):
    type: NonEmptyStr
    message: str


__all__ = ["StageStatus", "PendingPlanningResult", "DeferredWorkItem", "StageError"]
