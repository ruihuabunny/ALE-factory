"""Explicit treatment of a prior candidate; never a claim of validator acceptance."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ContractModel, EvidenceRef, NonEmptyStr


class CandidateReplacementRef(ContractModel):
    """A replacement actually defined in this output, including issue definitions."""

    object_kind: Literal[
        "target", "protocol", "artifact", "oracle", "criterion", "issue",
        "sequence", "milestone", "sequence_group",
    ]
    object_id: NonEmptyStr
    sequence_id: NonEmptyStr | None = Field(
        default=None, description="Required only for a milestone's actual parent sequence.",
    )


class CandidateDisposition(ContractModel):
    """Explain a revision or withdrawal of a supplied, identifiable candidate.

    The validator binds request_id to the current selected inputs, an eligible
    local revision, or an explicitly supplied stale-result feedback record.
    Historical source documents and validation outcomes remain unchanged.
    Unresolved followups must still be preserved or separately accounted for.
    """

    request_id: NonEmptyStr = Field(description="Original local candidate request_id, never an evidence ID.")
    action: Literal["revise", "discard"] = Field(
        description="revise replaces the candidate with checked current definitions; discard withdraws its proposal.",
    )
    replacement_refs: list[CandidateReplacementRef] = Field(
        default_factory=list,
        description="revise requires actual replacement objects returned in this output; discard requires [].",
    )
    reason: NonEmptyStr = Field(description="What was corrected or withdrawn, why, and the effect on the current plan.")
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="Evidence supporting this disposition; may correct or replace the prior candidate's evidence.",
    )


__all__ = ["CandidateDisposition", "CandidateReplacementRef"]
