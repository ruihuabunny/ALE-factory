"""One workflow-scope triage report for one evaluation run.


A report binds one TriageInput: a fixed source, commit, workflow, selected scope,
and policy. A workflow may involve multiple papers; bind each quality analysis
by paper_id and perform one suitability analysis for the workflow scope. A rerun
of the same workflow under a different scope, commit, or policy gets a new report_id.

Agents provide QualityAnalysis / SuitabilityAnalysis; the evaluator produces
decisions, admission reasons, sequence-level allow candidate IDs, and
DeferredCheck; the stage assembles and saves the report. allow/review/reject
are all normal analysis report decisions. Runtime errors and stops resulting
from decisions are recorded separately. This file declares fields and basic
constraints only; it does not call agents, read/write files, or execute admission
rules. Stage run records and summaries hold runtime errors, license-gate skips,
logs, and batch counts.

Cross-object semantic conventions are checked by
src/contracts/validation/quality_suitability_triage/, the evaluator, and the
caller according to their responsibilities:
- triage_input upstream references, hashes, license scope, snapshot, and budget
  bindings remain valid;
- paper_id values belong to input scope, are unique, and match paper identities
  in analyses; missing paper analysis is incomplete coverage handled by
  on_incomplete, not silently omitted;
- suitability_analysis.scope_id matches input and component references resolve
  within corresponding paper analyses;
- each candidate sequence_id has exactly one SequenceDecision, with no undeclared
  candidate;
- structural/reference errors in original analyses remain validation errors, not
  ordinary review/reject;
- DecisionReason policy_path, paper_id, and object_ids identify valid rules and
  objects and action matches current policy; sequence reasons locate only objects
  in that sequence;
- viable_sequence_ids are unique and list all sequence-level allow IDs in declared
  candidate order;
- root decision aggregates common checks, scope completeness, and viable candidate
  counts under policy, not a direct AND across all sequence decisions;
- DeferredCheck derives from an unknown the rule permits deferring, with matching
  scope, objects, and responsible stage. Do not infer deferral directly from
  arbitrary pending_checks text or rewrite unknown as pass.

Independent semantic validation and evaluator enforce these conditions; this
module adds no model_validator.
"""

from __future__ import annotations

from pydantic import AwareDatetime, Field

from .ALE_suitability import SuitabilityAnalysis
from .common import (
    SCHEMA_VERSION,
    BlockingAction,
    ContractModel,
    DeferredCheck,
    NonEmptyStr,
    TriageDecision,
)
from .research_quality import QualityAnalysis
from .triage import TriageInput


class PaperQualityAnalysis(ContractModel):
    """Quality analysis of one selected paper in the current workflow scope.

    Retain the manifest paper_id rather than regenerating it from title or list
    position. analysis preserves existing paper, repository, and dataset identity;
    the outer ID explicitly binds TriageScope and SuitabilityAnalysis.ComponentRef.
    When a paper participates in multiple workflows, each analysis scope must
    correspond to its respective input.
    """

    paper_id: NonEmptyStr
    analysis: QualityAnalysis


class DecisionReason(ContractModel):
    """An evaluator-produced admission reason scoped by its parent object.

    In TriageReport.decision_reasons it applies to the whole workflow scope; in
    SequenceDecision.decision_reasons it applies only to that candidate sequence.
    Check facts, evidence, and original status remain in analyses; this records
    the impact of applying rules.

    policy_path is relative to TriagePolicy and points to a CheckRule or policy
    parameter used in the decision, such as quality.experiments.method_rigor,
    suitability.min_viable_sequences, suitability.task_construction.min_milestones,
    or on_incomplete. Resolve the parameter's action under policy, not eval.

    paper_id provides the quality-analysis paper namespace. object_ids retain
    existing experiment, evaluation, step, sequence, milestone, or variant IDs;
    resolve namespaces from the rule path and parent. [] explicitly means the
    parent scope as a whole, such as an insufficient global viable count. It
    cannot replace a reason that should locate a specific component or justify
    inventing IDs for missing analysis objects.

    Record only review/reject reasons preventing allow at this level. review does
    not mean later analysis stops or that fact checks necessarily failed.
    Deferred unknowns use DeferredCheck; ordinary observations of optional
    checks remain in the original analysis.
    """

    policy_path: NonEmptyStr
    paper_id: NonEmptyStr | None = None
    object_ids: list[NonEmptyStr] = Field(
        description="Existing objects identified by this reason; explicitly use an empty list for a whole-scope reason.",
    )
    action: BlockingAction
    reason: NonEmptyStr = Field(
        description="Explain how an observation or gap triggers this rule and its blocking action.",
    )


class SequenceDecision(ContractModel):
    """Local admission result for one alternative milestone sequence, produced by the evaluator.

    sequence_id links the task_construction candidate and task_verification.
    decision uses that candidate's construction, verification, and applicable
    count/coverage requirements. Blocking reasons from common quality, execution,
    and material checks remain at report root.

    Local allow means this candidate meets current sequence admission rules,
    including permitted deferrals, and is counted in viable_sequence_ids.
    Local review/reject are not listed and do not directly veto other alternatives.
    For allow decision_reasons should be empty; review/reject need nonempty
    reasons, with reject taking priority over review when actions are aggregated.

    Preserve the overall report decision in reproducibility_analysis handoff:
    allow/review/reject may all continue, with reject entering repair planning.
    The caller may explicitly select review/reject candidates for repair while
    retaining original decisions, checks, and reasons; viable_sequence_ids alone
    cannot be the candidate source. Local allow does not mean the plan has run
    or the task can be published.
    """

    sequence_id: NonEmptyStr
    decision: TriageDecision
    reason_summary: NonEmptyStr
    decision_reasons: list[DecisionReason] = Field(
        description="Blocking reasons for this candidate only; explicitly use [] if none.",
    )


class TriageReport(ContractModel):
    """Final report for one workflow's selected scope in one evaluation.

    triage_input is the complete input snapshot actually used, including source,
    commit, license reference, scope, and policy. This level does not duplicate
    workflow_id, paper_ids, policy, or hashes, avoiding contradictory copies.

    quality_analyses targets triage_input.scope.paper_ids. Save each produced
    quality analysis once by paper_id; when required analyses are missing, the
    evaluator creates blocking reasons under on_incomplete. An empty list does
    not mean every paper passed. suitability_analysis preserves original
    candidates and checks, including failed or unknown alternatives.

    sequence_decisions covers every original candidate; viable_sequence_ids
    lists only sequence-level allow. The list may be nonempty under overall
    review/reject, preserving valuable local findings. Overall allow/review/reject
    all hand off to reproduction analysis, with reject entering repair planning;
    the receiving stage preserves original decisions and issues. viable means
    only sequence-level allow, not all analyzable candidates, reproduction,
    measured agent difficulty, or publication readiness. The caller explicitly
    selects candidates, including review/reject if needed; explicit empty
    selection does not automatically mean all candidates.

    Root decision_reasons contains common blocking items and aggregated candidate
    reasons, such as too few viable candidates, without collecting every local
    reason again. It is empty for root allow; review/reject require reasons
    consistent with the final decision. reason_summary may summarize local
    results but cannot replace structured reasons or change evaluator results.

    deferred_checks lists rule-permitted deferrals and preserves original object
    identities. It may include deferred checks from candidates not ultimately
    admitted, representing local check outcomes. Overall allow/review/reject
    all hand off relevant common deferrals and those for explicitly selected
    candidates; reject enters repair planning. Receivers resolve ownership by
    scope/paper/object ID and preserve relevant fail/unknown, passes with pending,
    required=False observations, and unresolved license issues, not just
    decision_reasons or deferred_checks.

    reproducibility_analysis collection aggregates needed material into a
    separate TriageContext. The complete original report remains the source,
    and source JSON Pointers still point into it; projected views do not renumber
    sources or represent missing verification/evidence as resolved. Reports may
    be saved for any decision; execution exceptions and illegal structures remain
    runtime/validation errors.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    report_id: NonEmptyStr = Field(
        description="Unique ID generated by the stage for this evaluation report, not directly equivalent to workflow_id.",
    )
    created_at: AwareDatetime = Field(
        description="Timezone-aware report creation time supplied by the stage; UTC is recommended.",
    )
    triage_input: TriageInput
    quality_analyses: list[PaperQualityAnalysis] = Field(
        description="Per-paper quality analyses bound in the current scope; coverage gaps must participate in admission.",
    )
    suitability_analysis: SuitabilityAnalysis
    sequence_decisions: list[SequenceDecision] = Field(
        description="Local decisions for all candidates in declared order, including review/reject.",
    )
    viable_sequence_ids: list[NonEmptyStr] = Field(
        description="List only all sequence-level allow IDs for viable count; downstream checks overall decision first, then explicitly selects candidates, which may include review.",
    )
    decision: TriageDecision
    reason_summary: NonEmptyStr
    decision_reasons: list[DecisionReason] = Field(
        description="Blocking and aggregation reasons applying to the whole workflow scope.",
    )
    deferred_checks: list[DeferredCheck] = Field(
        description="Generated by the evaluator for valid deferred unknowns; overall allow/review hand off relevant items by scope. Use [] when none; does not replace original checks.",
    )


__all__ = [
    "PaperQualityAnalysis",
    "DecisionReason",
    "SequenceDecision",
    "TriageReport",
]
