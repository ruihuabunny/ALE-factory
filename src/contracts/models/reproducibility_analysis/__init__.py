"""Reproducibility-analysis contract draft; no semantic validation or execution."""

from .acceptance import AcceptanceCriterion, ComparisonRule, ExpectedOutcome, OracleSpec
from .artifact import ArtifactSource, ArtifactSpec
from .candidate_disposition import CandidateDisposition, CandidateReplacementRef
from .changes import PlanChange, PlanChangeOperation, PlanObjectKind, PlanObjectRef, SourcePlanObjectRef
from .common import (
    DocumentRef, MilestoneRef, SourceCheckRef, SourceMilestoneRef, SourceSequenceRef,
)
from .input import ReproducibilityInput, TriageReportRef
from .issues import IssueResolutionPlan
from .handoff import DeferredWorkItem, PendingPlanningResult, StageError, StageStatus
from .milestone import MilestoneInput, MilestonePlan
from .plan import ReproductionPlan
from .protocol import ProtocolAssumption, ProtocolParameter, ReproductionProtocol
from .report import ReproducibilityAnalysis, ReproducibilityReport
from .sequence import MilestoneSequence, SequenceGroup
from .target import ClaimRef, ReproductionTarget
from .context import TriageContext
from .prompt_context import ReproducibilityAgentContext, RoutingAgentContext
from .planning_result import MilestonePlanningResult, SequencePlanningResult
from .router import ReproductionRoutingDecision
from .revision_context import (
    PlanningRevisionContext, PlanningRevisionRecord, PlanningRevisionScope,
    RevisionValidationIssue,
)

__all__ = [
    "AcceptanceCriterion", "ComparisonRule", "ExpectedOutcome", "OracleSpec",
    "ArtifactSource", "ArtifactSpec", "DocumentRef", "MilestoneRef",
    "CandidateDisposition", "CandidateReplacementRef",
    "PlanChange", "PlanChangeOperation", "PlanObjectKind", "PlanObjectRef", "SourcePlanObjectRef",
    "SourceCheckRef", "SourceMilestoneRef", "SourceSequenceRef",
    "ReproducibilityInput", "TriageReportRef", "IssueResolutionPlan",
    "MilestoneInput", "MilestonePlan", "ReproductionPlan", "ProtocolAssumption",
    "ProtocolParameter", "ReproductionProtocol", "ReproducibilityAnalysis",
    "ReproducibilityReport", "MilestoneSequence", "SequenceGroup", "ClaimRef",
    "ReproductionTarget", "TriageContext", "ReproducibilityAgentContext", "RoutingAgentContext", "MilestonePlanningResult", "SequencePlanningResult",
    "ReproductionRoutingDecision", "DeferredWorkItem", "PendingPlanningResult", "StageError", "StageStatus",
    "PlanningRevisionContext", "PlanningRevisionRecord", "PlanningRevisionScope",
    "RevisionValidationIssue",
]
