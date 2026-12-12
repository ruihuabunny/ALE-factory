"""Bounded scientific or workflow targets for reproduction planning."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ComponentRef, ContractModel, EvidenceRef, NonEmptyStr


class ClaimRef(ContractModel):
    """Locate a specific source claim, which may originate in a paper or repository materials."""

    statement: NonEmptyStr = Field(description="Specific source claim to examine; recording it does not establish its truth.")
    location: NonEmptyStr = Field(description="Locatable position of the claim in the paper or repository materials, such as a section, page, or source path.")
    source_version: NonEmptyStr | None = Field(default=None, description="Known version of the claim's source; null means not separately specified.")
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ReproductionTarget(ContractModel):
    """Describe the result to reconstruct or method/local workflow behavior to verify.

    paper_result reconstructs a specified paper result; method_property verifies a method property;
    workflow_behavior specifies workflow behavior. Completing these does not establish reproduction
    of the entire paper. claims records source claims for examination without assuming they are true.
    Reconstructing a paper result distinguishes experimental validity from whether the result supports
    the source claim; do not force a positive conclusion for the sake of reproduction.

    scope corresponds to the input's fixed workflow scope. Explicitly record proposed expansions;
    scope_change_reason alone does not authorize expansion or establish upstream verification.
    acceptance_criteria_refs references only goal conditions shared by all applicable alternatives;
    put comparisons specific to an alternative artifact in its sequence so unselected options are not forced.
    """

    target_id: NonEmptyStr = Field(description="Unique within current plan.targets, referenced by sequences, milestones, and issues.")
    objective: NonEmptyStr
    target_kind: Literal["paper_result", "method_property", "workflow_behavior"] = Field(
        description="paper_result reconstructs a specified paper result; method_property verifies a method property; workflow_behavior verifies local workflow behavior.",
    )
    scope: NonEmptyStr = Field(description="Objects, conditions, and boundaries of this target, corresponding to the input's fixed workflow scope.")
    scope_change_reason: NonEmptyStr | None = Field(
        default=None,
        description="Reason for a proposed change to upstream scope; null means no change proposed, and a non-null value does not imply expansion was authorized.",
    )
    component_refs: list[ComponentRef] = Field(
        default_factory=list,
        description="Associate specific experiment or evaluation components from upstream quality analysis without copying their definitions.",
    )
    claims: list[ClaimRef] = Field(
        default_factory=list,
        description="Source claims actually examined by this target; [] means none listed and does not prove no claims require verification.",
    )
    protocol_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference protocol_id in plan.protocols; [] means no explicit protocol binding and does not lift input constraints.",
    )
    acceptance_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference criterion_id in plan.acceptance_criteria, listing only conditions shared by applicable alternatives; put alternative-specific conditions in the sequence.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["ClaimRef", "ReproductionTarget"]
