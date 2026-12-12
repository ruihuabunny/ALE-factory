"""A complete milestone sequence and explicit relations between alternatives."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ContractModel, EvidenceRef, NonEmptyStr, SourceSequenceRef
from .milestone import MilestonePlan


class MilestoneSequence(ContractModel):
    """A dependency graph organized around fixed goals, a starting point, and an endpoint.

    A topological display order is recommended for milestones, but actual dependencies
    follow depends_on and artifact references; independent nodes may run concurrently.
    initial_input_refs are external inputs and final_output_refs are required final artifacts.
    completion_criteria_refs specify overall acceptance and end-to-end relationships;
    a count of locally passed items cannot replace them.

    The first version permits artifact production dependencies only within a sequence.
    If two parts share a necessary intermediate state, organize them as branches of the
    same sequence to avoid confusing cross-sequence alternatives with execution dependencies.
    Source refs only record upstream lineage and may also exist for unchanged sequences.
    analysis.plan_changes stores revisions relative to upstream and their reasons; rationale
    explains the current sequence's goals, organization, and boundaries, not a duplicate changelog.
    """

    sequence_id: NonEmptyStr = Field(description="Unique in current plan.sequences; do not derive source relationships from list position.")
    source_sequence_refs: list[SourceSequenceRef] = Field(
        default_factory=list,
        description="Source lineage of upstream candidates; [] is allowed for new sequences. analysis.plan_changes records changes and reasons.",
    )
    objective: NonEmptyStr
    rationale: NonEmptyStr = Field(description="Design rationale for the current sequence's objective organization, starting point, and endpoint.")
    target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference target_id in plan.targets, defining objectives of the complete sequence.",
    )
    protocol_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference protocol_id in plan.protocols for the sequence's protocol; [] indicates no explicit binding.",
    )
    initial_input_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference inputs supplied from outside the sequence in plan.artifacts, not artifacts produced by internal steps.",
    )
    milestones: list[MilestonePlan] = Field(
        default_factory=list,
        description="Definitions of sequence steps; dependencies determine execution order, independent nodes may run concurrently, and [] does not mean the sequence is complete.",
    )
    final_output_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference artifact_id in plan.artifacts for final artifacts required from the complete sequence.",
    )
    completion_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference criterion_id in plan.acceptance_criteria to check overall objectives and end-to-end artifact relationships; local pass counts do not replace them.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class SequenceGroup(ContractModel):
    """A required sequence group within a plan, with explicit all/any semantics.

    all: all group sequences jointly complete the group's objective. any: sequences are
    alternatives and at least one fully completes it. Every group in the plan is required.
    target_refs defines shared group objectives, preventing sequences with different goals
    being treated as alternatives. In the first version each sequence belongs to one group;
    a later stage records the actual execution choice.
    """

    group_id: NonEmptyStr = Field(description="Unique in current plan.sequence_groups.")
    target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference target_id in plan.targets; each alternative in an any group should fully cover these shared objectives.",
    )
    sequence_ids: list[NonEmptyStr] = Field(
        min_length=1,
        description="Reference sequence_id in current plan.sequences; at least one per group, and each sequence belongs to one group.",
    )
    completion_mode: Literal["all", "any"] = Field(
        description="all requires completing every sequence in the group; any requires at least one complete sequence. Every plan group must be satisfied.",
    )
    reason: NonEmptyStr


__all__ = ["MilestoneSequence", "SequenceGroup"]
