"""Agent analysis and the stage's report envelope; no evaluator decision yet."""

from __future__ import annotations

from pydantic import AwareDatetime, Field

from .changes import PlanChange
from .candidate_disposition import CandidateDisposition
from .common import SCHEMA_VERSION, CheckResult, ContractModel, DocumentRef, NonEmptyStr
from .handoff import DeferredWorkItem, PendingPlanningResult, StageError, StageStatus
from .input import ReproducibilityInput
from .plan import ReproductionPlan


class ReproducibilityAnalysis(ContractModel):
    """Agent analysis output; coverage is a scoped static analysis completeness check.

    input_id must identify the actual input. coverage=pass does not mean the plan
    executed, repair completed, or paper results were reproduced. When no complete
    plan can be formed, preserve issues and partial structure, explain gaps in
    coverage/summary, and do not invent milestones, oracles, or thresholds.

    plan is this round's complete revised plan; plan_changes records net changes
    from fixed upstream candidates to that plan. It is not a sequential patch and
    cannot replace the final plan. Explicitly output [] without substantive changes;
    [] does not prove all objects are projected correctly or issues resolved.
    Modeling and ID normalization alone do not require per-object changes. Semantic
    checks of references and change coverage belong to later validation, not this model.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(description="Must correspond to this round's ReproducibilityInput.input_id.")
    plan: ReproductionPlan = Field(description="This round's complete final plan, including retained and added/modified objects; downstream need not apply plan_changes first.")
    plan_changes: list[PlanChange] = Field(
        description="Net plan changes relative to the fixed upstream report; explicitly use [] when unchanged.",
    )
    candidate_dispositions: list[CandidateDisposition] = Field(
        default_factory=list,
        description="Revisions/withdrawals of this round's candidates and their basis, referencing selected local results or explicitly supplied stale-result feedback. Separate from upstream-relative plan_changes; do not rewrite history.",
    )
    coverage: CheckResult = Field(description="Scoped static-analysis completeness check; pass does not mean the plan executed, issues were repaired, or results reproduced.")
    summary: NonEmptyStr


class ReproducibilityReport(ContractModel):
    """Report assembled by the stage for one workflow analysis.

    input holds lightweight fixed input bindings; the original TriageReport is traceable
    by reference and digest rather than deeply embedded again. Stage supplies report_id
    and created_at. All started runs that can be persisted generate reports, including
    early stops and exceptions. analysis retains only the last globally semantically
    validated version and may be null; old analysis does not override subsequent pending
    work. status=completed means planning over current materials is complete, not that
    repair or reproduction succeeded. Runtime errors go in error, not disguised as agent
    analysis. Stage 5 consumes the report and schedules open issues; unfinished planning
    remains with owner_stage. pending_result_refs cannot be executed directly or automatically
    patch analysis.plan. Input preparation errors before startup have no report; forced
    process termination or write failure may prevent persistence.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    report_id: NonEmptyStr = Field(description="Unique identifier assigned by stage to this report, distinct from input, plan, and workflow IDs.")
    created_at: AwareDatetime = Field(description="Timezone-aware report creation time supplied by stage; UTC is recommended.")
    input: ReproducibilityInput = Field(description="Fixed input bindings actually used here, without embedding the full upstream report.")
    status: StageStatus = Field(description="This stage's termination status, distinct from admission decision and execution success.")
    stop_reason: NonEmptyStr = Field(description="Actual stop reason, including completed/no_progress/budget_exhausted/blocked/runtime_error/cancelled.")
    analysis: ReproducibilityAnalysis | None = Field(description="Last globally validated analysis, which may remain incomplete; null if none exists.")
    context_ref: DocumentRef = Field(description="Fixed TriageContext preserving unhandled upstream objectives, issues, and preparation gaps.")
    materials_ref: DocumentRef = Field(description="Actual materials and draft bindings at termination; does not claim automatic resume support.")
    feedback_ref: DocumentRef = Field(description="Complete feedback snapshot preserving unresolved content, sources, and object locations.")
    pending_result_refs: list[PendingPlanningResult] = Field(description="All accepted candidates still awaiting disposition; excludes rejected, duplicate, or absorbed results.")
    deferred_items: list[DeferredWorkItem] = Field(description="Explicit handoff list for unfinished planning and unresolved feedback; do not mark pending work resolved.")
    open_issue_refs: list[NonEmptyStr] = Field(description="Reference every disposition=open issue_id in analysis.plan.issue_resolutions, retaining owner_stage, actions, blocking scope, and closure conditions.")
    error: StageError | None = Field(description="Original exception summary for failed/cancelled; null on normal completion or stop.")


__all__ = ["ReproducibilityAnalysis", "ReproducibilityReport"]
