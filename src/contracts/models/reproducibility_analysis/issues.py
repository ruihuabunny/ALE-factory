"""Traceable plans for defects, evidence gaps, conflicts, and handoffs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    CheckResult, ContractModel, EvidenceRef, MilestoneRef, NonEmptyStr, SourceCheckRef,
)


class IssueResolutionPlan(ContractModel):
    """Retain issue facts, handling, and future closure conditions; a plan is not a resolved result.

    source_checks may reference multiple upstream checks sharing a root cause. A newly
    discovered issue may have no upstream references but needs evidence. This object does
    not rewrite upstream status; analysis_check expresses only static checks actually
    completed in this stage, with clearly bounded scope.

    repair addresses confirmed defects; verify addresses missing evidence; clarify addresses
    conflicts; handoff names another responsible stage; out_of_scope explains inapplicability
    to current objectives. When a root cause requires verification then repair, multiple
    milestones may implement this resolution plan.

    This object stores the issue and handling/closure conditions; PlanChange expresses plan
    changes. PlanChange.issue_refs references this issue_id one-way, with no reverse list.
    resolving_milestone_refs names actual repair/verification steps in the final plan;
    do not substitute change_id for milestone_id. Changing a plan does not close execution issues.

    disposition=resolved_by_analysis is only for claims resolved by static evidence, such as
    locating missing documentation; it cannot represent unexecuted repair, resource measurements,
    or grader stability. Planning alone does not change open. blocked_milestone_refs identifies
    steps unable to start, while resolving_milestone_refs identifies resolution steps; avoid
    blocking the repair step itself.
    """

    issue_id: NonEmptyStr = Field(
        description="Unique within current plan.issue_resolutions, referenced by PlanChange and pending_issue_refs.",
    )
    source_checks: list[SourceCheckRef] = Field(
        default_factory=list,
        description="Locate upstream original checks or reasons; [] is allowed for newly discovered issues, whose basis must still be recorded.",
    )
    category: Literal["defect", "evidence_gap", "conflict", "access_gap", "other"] = Field(
        description="Issue nature: defect, evidence gap, conflict, access gap, or other; separate from the admission decision.",
    )
    finding: NonEmptyStr = Field(description="Specific issue, impact, and known scope, preserving unknown or failure facts.")
    affected_target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference target_id in current plan.targets; [] means no specific target binding, not automatically out of scope.",
    )
    action: Literal["repair", "verify", "clarify", "handoff", "out_of_scope"] = Field(
        description="repair fixes defects, verify supplies evidence, clarify resolves conflicts, handoff transfers responsibility, and out_of_scope explains inapplicability; this is not completion status.",
    )
    handling_reason: NonEmptyStr = Field(description="Why this issue handling was selected; specific plan-change reasons belong in PlanChange.")
    owner_stage: NonEmptyStr = Field(description="Use the project's actual responsible stage name without presuming later names.")
    disposition: Literal["open", "resolved_by_analysis", "out_of_scope"] = Field(
        default="open",
        description="open is unresolved; resolved_by_analysis is only for claims resolved by static evidence; out_of_scope is justified inapplicability. A written plan does not close execution issues.",
    )
    analysis_check: CheckResult | None = Field(
        default=None,
        description="Static check actually performed in this stage and its evidence; null means no result supplied, not that the issue is resolved.",
    )
    resolving_milestone_refs: list[MilestoneRef] = Field(
        default_factory=list,
        description="Milestones in the final plan responsible for handling the issue; not PlanChange references.",
    )
    blocked_milestone_refs: list[MilestoneRef] = Field(
        default_factory=list,
        description="Milestones in the final plan that must wait for issue closure before starting.",
    )
    closure_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference final plan.acceptance_criteria defining conditions required to close this issue.",
    )
    required_evidence: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Specific evidence needed to close the issue in future, also explicit on handoff; not a list of already obtained materials.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["IssueResolutionPlan"]
