"""Inspection 和 Build 使用的计划摘要。完整计划由 stage 留存并校验。"""

from __future__ import annotations

from typing import Literal

from ..quality_suitability_triage.ALE_suitability import ExecutionPhase, MaterialKind
from ..reproducibility_analysis.common import ContractModel, NonEmptyStr
from .reproduction_context import ReproductionContext


class EnvironmentMilestone(ContractModel):
    milestone_id: NonEmptyStr
    objective: NonEmptyStr
    kind: NonEmptyStr
    purpose: NonEmptyStr


class EnvironmentSequence(ContractModel):
    sequence_id: NonEmptyStr
    objective: NonEmptyStr
    protocol_refs: list[NonEmptyStr]
    milestones: list[EnvironmentMilestone]


class EnvironmentRepositoryBinding(ContractModel):
    sequence_id: NonEmptyStr | None
    repo_ids: list[NonEmptyStr]


class EnvironmentExecutionRequirement(ContractModel):
    kind: NonEmptyStr
    phase: ExecutionPhase
    description: NonEmptyStr
    necessity: Literal["required", "optional", "unknown"]


class EnvironmentMaterialRequirement(ContractModel):
    name: NonEmptyStr
    kind: MaterialKind
    version_requirement: NonEmptyStr | None
    required_phases: list[ExecutionPhase]
    acquisition_method: NonEmptyStr | None
    availability: Literal["available", "unavailable", "unknown"]
    missing_information: list[NonEmptyStr]


class EnvironmentProtocol(ContractModel):
    protocol_id: NonEmptyStr
    description: NonEmptyStr
    execution_requirements: list[EnvironmentExecutionRequirement]
    material_requirements: list[EnvironmentMaterialRequirement]


class PreparationIssue(ContractModel):
    issue_id: NonEmptyStr
    finding: NonEmptyStr


class EnvironmentReproductionContext(ContractModel):
    """保留入口线索和静态需求。当前 repo 的实际范围与运行权限由外层请求提供。"""

    workflow_id: NonEmptyStr
    objective: NonEmptyStr
    sequence_repository_bindings: list[EnvironmentRepositoryBinding]
    sequences: list[EnvironmentSequence]
    protocols: list[EnvironmentProtocol]
    preparation_issues: list[PreparationIssue]

    @classmethod
    def from_context(cls, context: ReproductionContext) -> EnvironmentReproductionContext:
        # 同名 milestone 可出现在不同 sequence。仅按明确的准备步骤关联保留未决问题。
        preparation = {
            (sequence.sequence_id, milestone.milestone_id)
            for sequence in context.sequences for milestone in sequence.milestones
            if milestone.kind == "prepare"
        }
        return cls(
            workflow_id=context.workflow.workflow_id,
            objective=context.objective,
            sequence_repository_bindings=[
                EnvironmentRepositoryBinding(
                    sequence_id=binding.sequence_id,
                    repo_ids=[repo.repo_id for repo in binding.repositories],
                )
                for binding in context.sequence_repository_bindings
            ],
            sequences=[EnvironmentSequence.model_validate(s, from_attributes=True) for s in context.sequences],
            protocols=[EnvironmentProtocol.model_validate(p, from_attributes=True) for p in context.protocols],
            preparation_issues=[
                PreparationIssue.model_validate(issue, from_attributes=True)
                for issue in context.issues
                if issue.disposition == "open" and any(
                    (ref.sequence_id, ref.milestone_id) in preparation
                    for ref in (*issue.resolving_milestone_refs, *issue.blocked_milestone_refs)
                )
            ],
        )
