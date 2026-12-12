"""The semantic representation of a workflow reproduction plan."""

from __future__ import annotations

from pydantic import Field

from .acceptance import AcceptanceCriterion, OracleSpec
from .artifact import ArtifactSpec
from .common import SCHEMA_VERSION, ContractModel, NonEmptyStr
from .issues import IssueResolutionPlan
from .protocol import ReproductionProtocol
from .sequence import MilestoneSequence, SequenceGroup
from .target import ReproductionTarget


class ReproductionPlan(ContractModel):
    """Complete revised plan for a fixed workflow scope, bound to specific inputs by the analysis artifact.

    Store this round's complete final plan, including retained and newly added/modified
    objects; do not output only changes. ReproducibilityAnalysis.plan_changes separately
    records net transformations from upstream. Executors consume this object directly
    and need not apply the change log to reconstruct the plan.

    targets/protocols/artifacts/oracles/acceptance_criteria/issue_resolutions are each
    centrally defined once and referenced by ID elsewhere. sequences contain milestones;
    sequence_groups express all/any relationships between candidates. All groups and
    plan-level completion criteria jointly define completion requirements, not a claim
    that they are already complete. completion_criteria_refs covers only overall conditions
    common to selected alternatives; put alternative-specific artifact acceptance in its
    sequence so every alternative in an any group is not forced to run.

    Empty collections allow analysis to be saved when materials or a plan are insufficient;
    they do not mean no dependencies or issues, or that execution is possible.
    ReproducibilityAnalysis.coverage/summary explains gaps. All input targets must be covered
    by the actual plan; do not remove difficult objectives to claim completion. New artifact
    IDs are unique across the plan, and different alternative sequence outputs use distinct IDs.
    This object does not store measured resources, repair-success flags, rollout, reward, or checkpoint.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    plan_id: NonEmptyStr = Field(description="Identifier of this complete plan, distinct from workflow_id and upstream report_id.")
    objective: NonEmptyStr
    targets: list[ReproductionTarget] = Field(
        default_factory=list,
        description="Central definitions of this round's reproduction targets; [] means none formed, not that no targets need completion.",
    )
    protocols: list[ReproductionProtocol] = Field(
        default_factory=list,
        description="Central protocol definitions referenced by other objects through protocol_id.",
    )
    artifacts: list[ArtifactSpec] = Field(
        default_factory=list,
        description="Central definitions of existing materials and planned artifacts; artifact_id is unique within this plan.",
    )
    oracles: list[OracleSpec] = Field(default_factory=list, description="Central definitions of acceptance bases; [] does not prove no acceptance requires a basis.")
    acceptance_criteria: list[AcceptanceCriterion] = Field(
        default_factory=list,
        description="Acceptance specifications shared by target, step, sequence, and issue closure conditions; excludes execution results.",
    )
    sequences: list[MilestoneSequence] = Field(
        default_factory=list,
        description="Complete final sequence definitions, including retained and added/modified objects; do not output only changes.",
    )
    sequence_groups: list[SequenceGroup] = Field(
        default_factory=list,
        description="All required sequence groups, each declaring all/any; [] does not mean the overall plan is complete.",
    )
    completion_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference criterion_id in this plan's acceptance_criteria, listing only overall acceptance conditions shared across applicable alternatives.",
    )
    issue_resolutions: list[IssueResolutionPlan] = Field(
        default_factory=list,
        description="Central definitions of issue facts and handling/closure plans; [] does not automatically prove upstream issues are resolved.",
    )


__all__ = ["ReproductionPlan"]
