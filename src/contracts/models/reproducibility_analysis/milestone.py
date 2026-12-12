"""Planned transitions between declared inputs and expected outputs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    ComponentRef, ContractModel, EvidenceRef, NonEmptyStr, SourceMilestoneRef,
)


class MilestoneInput(ContractModel):
    """Reference existing material or an artifact from a previous step in the current sequence.

    producer_milestone_id=null means externally supplied; a non-null ID references the
    actual producer in the same sequence. depends_on records ordering, while artifact_ref
    and description explain the artifact consumed and its necessity. Execution must consume
    the actual artifact, not regenerate a same-named file as a substitute for a prior result.
    required_criteria_refs specifies conditions that must pass before consumption.
    """

    artifact_ref: NonEmptyStr = Field(description="Reference artifact_id in current plan.artifacts, identifying the specific material state consumed by this step.")
    producer_milestone_id: NonEmptyStr | None = Field(
        default=None,
        description="milestone_id producing the artifact in the same sequence; null means externally supplied input, not an unknown producer.",
    )
    description: NonEmptyStr = Field(description="Describe how the input is used and why this step needs it.")
    required_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference criterion_id in plan.acceptance_criteria that must be satisfied before consumption; [] means no additional input-specific conditions listed.",
    )


class MilestonePlan(ContractModel):
    """Plan for one milestone, excluding runtime status, actual command traces, and checkpoints.

    operation describes work to complete and necessary method constraints, allowing equivalent
    implementations. kind describes work type and purpose describes use; reference_preparation
    is not automatically required by the final benchmark, and task_candidate needs later packaging.

    source_milestone_refs preserves source identities only; unchanged steps can also have sources.
    rationale describes this step's design purpose. analysis.plan_changes centrally records upstream
    additions/revisions/splits/merges and reasons; rationale does not repeat the change log. A new
    step may have no source. depends_on references milestone_id in the same sequence; array position
    does not imply dependencies.

    For kind='repair', inputs identify material state to repair, operation describes repair work,
    and expected_output_refs reference a new repaired ArtifactSpec; retain old and new artifact IDs
    even for the same path. Acceptance conditions or a later verify milestone define how to confirm
    repair. This declares work only; later execution evidence determines whether repair succeeded.
    """

    milestone_id: NonEmptyStr = Field(description="Unique within parent sequence.milestones; cross-sequence references must also include sequence_id.")
    source_milestone_refs: list[SourceMilestoneRef] = Field(
        default_factory=list,
        description="Upstream source lineage; [] is allowed for new steps, with specific changes recorded by analysis.plan_changes.",
    )
    objective: NonEmptyStr
    kind: Literal["prepare", "repair", "clarify", "reproduce", "verify", "aggregate"] = Field(
        description="Nature of this step's work; repair schedules actual repair and verify schedules verification, neither implying completion.",
    )
    purpose: Literal["reference_preparation", "task_candidate", "both"] = Field(
        description="reference_preparation prepares references, task_candidate is a candidate task, and both serves both; later packaging determines final task membership.",
    )
    rationale: NonEmptyStr = Field(description="Design purpose of this step in the current complete plan, without repeating change reasons.")
    target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference target_id in plan.targets to identify reproduction objectives advanced by this step.",
    )
    protocol_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference protocol_id in plan.protocols; [] means no explicit protocol binding and does not lift input constraints.",
    )
    component_refs: list[ComponentRef] = Field(
        default_factory=list,
        description="Reference upstream quality-analysis experiment/evaluation components and optional steps, preserving research correspondence.",
    )
    depends_on: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference prerequisite milestone_id values in the same sequence; [] means no explicit prerequisite and list position does not determine execution order.",
    )
    inputs: list[MilestoneInput] = Field(default_factory=list, description="Materials consumed and producer bindings for this step, expressing concrete data/state dependencies.")
    precondition_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference criterion_id in plan.acceptance_criteria required before starting; [] does not waive acceptance requirements in inputs.",
    )
    operation: NonEmptyStr = Field(description="Planned work and necessary method constraints; repair states what to modify and how without claiming it was implemented.")
    expected_output_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference artifacts this step will produce in plan.artifacts; use distinct artifact_ids for different states before and after repair.",
    )
    acceptance_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference criterion_id in plan.acceptance_criteria defining local acceptance of this step and its artifacts.",
    )
    editable_targets: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Files, configurations, or objects this step plans to modify; [] means none stated, not unrestricted modification.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["MilestoneInput", "MilestonePlan"]
