"""Stage 4 model inputs derived from the archived TriageContext without changing it."""

from __future__ import annotations

from typing import Literal

from ..quality_suitability_triage.agent_context import WorkflowContext
from ..quality_suitability_triage.common import DeferredCheck
from ..quality_suitability_triage.report import DecisionReason
from .common import (
    CheckStatus, ComponentRef, ContractModel, EvidenceRef, NonEmptyStr,
    SourceMilestoneRef, TriageDecision,
)
from .context import (
    CheckContext, ComponentContext, ConcernCategory, DecisionRecordContext,
    DeferredRecordContext, ExecutionContext, PaperContext, PlanningRequirementsContext,
    PreparationGap, ReportRecordRef, SequenceContext, TriageContext,
)


class ConcernLinks(ContractModel):
    """保留问题归属与目录引用。生成标题和分组过程保存在完整交接记录中。"""

    concern_id: NonEmptyStr
    category: ConcernCategory
    applicability: Literal["in_scope", "out_of_scope", "undetermined"]
    component_refs: list[ComponentRef]
    sequence_ids: list[NonEmptyStr]
    milestone_refs: list[SourceMilestoneRef]
    check_refs: list[NonEmptyStr]
    decision_record_refs: list[NonEmptyStr]
    deferred_record_refs: list[NonEmptyStr]


class ReproducibilityAgentContext(ContractModel):
    """规划、修复与归并使用同一组原始检查和证据。固定报告引用由 ReproducibilityInput 提供。"""

    workflow_context: WorkflowContext | None
    papers: list[PaperContext]
    components: list[ComponentContext]
    sequences: list[SequenceContext]
    execution: ExecutionContext
    planning_requirements: PlanningRequirementsContext
    preparation_gaps: list[PreparationGap]
    checks: list[CheckContext]
    decision_records: list[DecisionRecordContext]
    deferred_records: list[DeferredRecordContext]
    concerns: list[ConcernLinks]
    evidence: dict[NonEmptyStr, EvidenceRef]

    @classmethod
    def from_context(cls, context: TriageContext) -> ReproducibilityAgentContext:
        return cls(
            workflow_context=context.workflow_context,
            papers=context.papers, components=context.components, sequences=context.sequences,
            execution=context.execution, planning_requirements=context.planning_requirements,
            preparation_gaps=context.preparation_gaps, checks=context.checks,
            decision_records=context.decision_records, deferred_records=context.deferred_records,
            concerns=[ConcernLinks.model_validate(c, from_attributes=True) for c in context.concerns],
            evidence={item.context_evidence_id: item.evidence for item in context.evidence},
        )


class RoutingMilestone(ContractModel):
    milestone_id: NonEmptyStr
    objective: NonEmptyStr
    depends_on: list[NonEmptyStr]


class RoutingSequence(ContractModel):
    sequence_id: NonEmptyStr
    objective: NonEmptyStr
    upstream_decision: TriageDecision | None
    milestones: list[RoutingMilestone]


class RoutingCheck(ContractModel):
    source: ReportRecordRef
    status: CheckStatus
    scope: NonEmptyStr
    reason: NonEmptyStr
    pending_checks: list[NonEmptyStr]


class RoutingConcern(ContractModel):
    category: ConcernCategory
    applicability: Literal["in_scope", "undetermined"]
    sequence_ids: list[NonEmptyStr]
    milestone_refs: list[SourceMilestoneRef]
    component_refs: list[ComponentRef]
    checks: list[RoutingCheck]
    decision_reasons: list[DecisionReason]
    deferred_checks: list[DeferredCheck]


class RoutingAgentContext(ContractModel):
    """路由只选择工作，保留候选关系、未决事实和 evaluator 独有原因。"""

    workflow_context: WorkflowContext | None
    sequences: list[RoutingSequence]
    planning_requirements: PlanningRequirementsContext
    preparation_gaps: list[PreparationGap]
    concerns: list[RoutingConcern]

    @classmethod
    def from_context(cls, context: TriageContext) -> RoutingAgentContext:
        checks = {item.check_id: item for item in context.checks}
        reasons = {item.record_id: item.reason for item in context.decision_records}
        deferred = {item.record_id: item.deferred for item in context.deferred_records}
        concerns = []
        for group in context.concerns:
            if group.applicability == "out_of_scope":
                continue
            concerns.append(RoutingConcern(
                category=group.category, applicability=group.applicability,
                sequence_ids=group.sequence_ids, milestone_refs=group.milestone_refs,
                component_refs=group.component_refs,
                checks=[RoutingCheck.model_validate(checks[key], from_attributes=True)
                        for key in group.check_refs],
                decision_reasons=[reasons[key] for key in group.decision_record_refs],
                deferred_checks=[deferred[key] for key in group.deferred_record_refs],
            ))
        return cls(
            workflow_context=context.workflow_context,
            sequences=[RoutingSequence.model_validate(s, from_attributes=True) for s in context.sequences],
            planning_requirements=context.planning_requirements,
            preparation_gaps=context.preparation_gaps, concerns=concerns,
        )
