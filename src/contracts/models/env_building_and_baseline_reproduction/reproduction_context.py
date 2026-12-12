"""A compact execution view of a fixed ReproducibilityReport.

Purpose: reference reproduction inside the factory. Factory agents may use
caller-provided papers, original source/tests, reference answers, and oracles,
repeatedly running and repairing within the execution budget. Selected source
claims are the reproduction reference; preserve differences between sources and
measurements. No separate independent truth must be invented, and
oracle.independence=shared_source/unknown is not alone grounds for rejection.
Artifact.intended_exposure describes visibility intended for the final task; it
does not limit factory reading of authorized reference materials or claim final
isolation is already implemented.

This file defines only context, deterministically projected by the stage from a
fixed report, not filled by an agent. Projection, file reading, scheduling, and
cross-object semantic validation belong to their own modules. Do not rewrite the
original report or plan; this context does not replan, merge issues, or produce
acceptance results.

Projection conventions:
1. Project only from report.analysis.plan. Input preparation reports gaps if
   analysis=null or no sequence is selected; do not fabricate an empty executable
   context. stopped/failed reports may still contain a valid last version;
   preserve status and pending work, and do not treat completed as execution
   success. Candidates/trajectories in pending_result_refs/materials/feedback
   do not enter the executable plan.
2. sequences are the complete caller-selected sequences; preserve every milestone,
   original ID, depends_on, input producer, precondition, and acceptance reference.
   Do not remove steps automatically by kind, purpose, or issue.owner_stage.
   Selection uses final plan IDs, not triage source_sequence_refs IDs. Array
   ordering does not replace dependencies.
3. Collect target/protocol/artifact/criterion/oracle definitions referenced by
   selected sequences, plus plan_completion_criteria_refs and issue closure
   conditions, recursively expanding references within those execution definitions.
   Preserve original fields, null, pending, conditions, and optionality; do not
   keyword-summarize operation, procedure, expected, or comparison. Selecting a
   definition does not automatically schedule unselected sequences.
4. issues includes all open issues from the full plan plus out_of_scope records
   referenced by selected definitions. Do not retain resolved_by_analysis bodies;
   place resolved IDs referenced by retained definitions in resolved_issue_refs
   and locate them in the fixed report without reassigning them. Preserve
   deferred_items and planning_pending_checks. Do not filter unresolved issues
   solely by sequence-reference traversal or owner stage. Similar issues keep
   separate IDs; one execution may provide evidence for multiple issues, but
   closure is judged per issue.
5. Fields removed from persistent context include plan_changes, analysis.summary,
   and coverage explanations/evidence. Preserve sequence/milestone rationale and
   unresolved issue.analysis_check unchanged; the latter does not mean this stage
   has executed and passed. Preserve component_refs, source_sequence_refs,
   source_milestone_refs, and issue.source_checks: paper_id binds per-object
   papers and cannot be replaced with the entire source.scope.paper_ids list or
   an assumption of one paper per workflow. Shared objects may bind multiple
   papers without splitting their shared execution DAG. Preserve
   issue.handling_reason, which may specify real conditions such as “only when
   version traceability is required.” Removed source material remains retrievable
   through source.report_ref and original IDs; history is not deleted.
6. reference_evidence collects top-level evidence removed from projected objects,
   deduplicated by original ID. Each object's evidence_refs preserves its
   attribution to this evidence, not just an unowned collection. Retain paper
   pages, source locations, basis, and summary. Different content for one ID is
   an input consistency error and must not be overwritten. Retained submodels
   such as ClaimRef and OracleSpec keep their own evidence; evidence already
   fully present there need not also enter the collection.
7. protocols retains static resource_estimates, execution/material requirements,
   and their original component bindings; estimates are not measured consumption.
   Outer BaselineReproductionInput resolves and supplies actual budgets and
   execution constraints; do not infer them from static estimates.
8. sequence_groups retains all original groups and complete members; do not
   remove unselected members from all/any groups. Group references and issue
   affected_target_refs and both milestone-ref types resolve against the full
   source.plan_id and may point to unexpanded objects. Other execution definition
   references should resolve inside this context. If a required producer of a
   selected step is outside this execution scope, outer input must bind actual
   prior artifacts and acceptance evidence; otherwise it remains pending.
   Locating a plan specification does not mean obtaining its artifact.
9. Context sequence/plan completion conditions retain upstream meaning and are
   not automatically downgraded. Local baseline reproduction success, checker
   self-checks, and final task isolation are separately recorded in subsequent
   result contracts; corresponding overall completion requires all applicable
   obligations to be fulfilled.
10. The caller freezes workflow, repositories, and
    sequence_repository_bindings from the fixed workflow definition, identifying
    all repo sources, workspace paths, and multi-paper relations. These are not
    agent-inferred dependencies; source's single provenance triple is not the
    complete catalog. Outer input supplies EnvBuildResult, WorkspaceRef/StateRef,
    and execution budget. Reusing environment steps needs bindings to actual
    states, artifacts, and check evidence; do not rewrite reuse as pass here.
    source.snapshot_ref is a read-only source, not the execution write target.

schema_version=0.3 requires explicit workflow, complete repository catalog, and
sequence bindings and retains 0.2 multi-paper provenance and evidence links.
Migrate older versions using the fixed report and caller's complete workflow
definition; do not fill empty arrays or infer other repos from one source.

These definitions require only fields and basic types; the projector enforces
the retention conventions. Projection validation checks only that retained
references resolve to existing nonempty objects, without requiring itemwise
equality of pre/post projection text, ID ordering, evidence sets, or coverage.
Respective validation/stages check internal context reference closure,
dependencies, and later execution completion conditions.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import (
    ExecutionRequirement,
    MaterialRequirement,
    ResourceEstimate,
)
from ..quality_suitability_triage.triage import TriageScope
from ..reproducibility_analysis.acceptance import AcceptanceCriterion, OracleSpec
from ..reproducibility_analysis.artifact import ArtifactSource
from ..reproducibility_analysis.common import (
    CheckResult,
    CheckStatus,
    ComponentRef,
    ContractModel,
    DocumentRef,
    EvidenceRef,
    GitCommitSha,
    MilestoneRef,
    NonEmptyStr,
    SourceCheckRef,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from ..reproducibility_analysis.handoff import DeferredWorkItem, StageStatus
from ..reproducibility_analysis.input import TriageReportRef
from ..reproducibility_analysis.milestone import MilestoneInput
from ..reproducibility_analysis.protocol import ProtocolAssumption, ProtocolParameter
from ..reproducibility_analysis.sequence import SequenceGroup
from ..reproducibility_analysis.target import ClaimRef
from ..workspace import WorkflowRef
from .env_inspection import EnvRepositoryRef, SequenceRepositoryBinding


class ReproductionContextSource(ContractModel):
    """Source of fixed upstream report and plan, not a claim that the workflow has one execution repo.

    source_id/commit_sha/snapshot_ref preserve report provenance; actual execution
    repos are bound by ReproductionContext.repositories and need not all match
    this triple. This contract does not implicitly merge plans from separate reports.
    """

    report_ref: DocumentRef = Field(description="Resolvable location and actual-byte SHA-256 of the complete ReproducibilityReport.")
    report_id: NonEmptyStr
    upstream_triage: TriageReportRef = Field(description="Original report.input.upstream_triage; defines the report namespace for source checks, candidate sequence/milestone, and deferred_checks.")
    triage_context_ref: DocumentRef = Field(description="Original report.context_ref; retrieve upstream paper/component/dataset definitions as needed without treating local IDs as global identities.")
    input_id: NonEmptyStr = Field(description="Upstream report.input.input_id, not the new baseline invocation's input_id.")
    plan_id: NonEmptyStr = Field(description="Upstream report.analysis.plan.plan_id; binds the plan version together with report_ref.")
    source_id: NonEmptyStr = Field(description="Stable source_id of the upstream report's original source, retaining provenance; not workspace identity or a substitute for the complete repositories catalog.")
    commit_sha: GitCommitSha
    snapshot_ref: NonEmptyStr = Field(description="Read-only source of the fixed original snapshot; baseline executes in the outer-specified workspace.")
    scope: TriageScope = Field(description="Original report.input.scope, retaining workflow, all papers/datasets, and scope description.")
    report_status: StageStatus = Field(description="Original report termination status; completed does not mean reproduced.")
    stop_reason: NonEmptyStr = Field(description="Original stop reason; projection must not hide early termination.")


class ReproductionTargetContext(ContractModel):
    """Preserve target boundaries, source claims, and per-paper component mappings; retrieve revision history from the original report."""

    target_id: NonEmptyStr
    objective: NonEmptyStr
    target_kind: Literal["paper_result", "method_property", "workflow_behavior"]
    scope: NonEmptyStr = Field(description="Target coverage conditions and boundaries; method-property reproduction cannot expand into whole-paper reproduction.")
    scope_change_reason: NonEmptyStr | None = Field(description="Retain the original value; nonempty does not automatically authorize expanding scope.")
    claims: list[ClaimRef] = Field(description="Original source claims and locations for the factory to read reference evidence.")
    component_refs: list[ComponentRef] = Field(description="All original target paper/component/step bindings; multiple papers are allowed and must not be deduplicated by component_id alone.")
    protocol_refs: list[NonEmptyStr]
    acceptance_criteria_refs: list[NonEmptyStr]
    evidence_refs: list[NonEmptyStr] = Field(description="Original object's top-level evidence IDs, with contents in reference_evidence; [] only means the original object provided none.")


class ReproductionProtocolContext(ContractModel):
    """Preserve source associations in method parameters, assumptions, procedures, evaluation, requirements, and resource estimates.

    Reuse parameter and assumption subtypes, retaining basis/justification,
    open issues, and condition text. Material availability is an upstream
    static observation; do not overwrite historical values with env build results.
    Outer inputs and actual checks provide current material/environment availability.
    """

    protocol_id: NonEmptyStr
    description: NonEmptyStr
    input_artifact_refs: list[NonEmptyStr]
    parameters: list[ProtocolParameter]
    assumptions: list[ProtocolAssumption]
    procedure: list[NonEmptyStr] = Field(description="Preserve scientific procedures and method conventions fully; do not reduce them to command names.")
    evaluation_method: NonEmptyStr
    randomness_controls: list[NonEmptyStr] = Field(description="Retain seed, repetition, and alignment conventions; [] does not prove determinism.")
    execution_requirements: list[ExecutionRequirement]
    material_requirements: list[MaterialRequirement]
    resource_estimates: list[ResourceEstimate] = Field(description="Original static estimates and component/evidence bindings; not this stage's actual budget or measured consumption.")
    schedule_assumptions: NonEmptyStr | None
    pending_issue_refs: list[NonEmptyStr]
    evidence_refs: list[NonEmptyStr] = Field(description="Original protocol top-level evidence IDs; parameter, assumption, and requirement submodels retain full evidence.")


class ReproductionArtifactContext(ContractModel):
    """Input material/planned artifact specification; execution results bind actual output locations, versions, and hashes."""

    artifact_id: NonEmptyStr
    kind: Literal[
        "code", "dataset", "model", "configuration", "environment",
        "numerical_result", "diagnostic", "report", "figure", "other",
    ]
    origin: Literal["provided", "milestone_output"] = Field(description="Existing material or planned output; neither alone proves actual availability.")
    description: NonEmptyStr
    content_spec: NonEmptyStr = Field(description="Fully preserve format, dimensions, units, variable identity, and other content requirements.")
    format: NonEmptyStr | None
    source: ArtifactSource | None = Field(description="Original material location and known version; do not invent paths/hashes for future outputs.")
    intended_exposure: Literal["agent_visible", "protected", "undecided"] = Field(
        description="Visibility intended for final task packaging; agent_visible refers to the future solver, not a requirement for the factory to hide reference answers.",
    )
    component_refs: list[ComponentRef] = Field(description="Papers/components/steps associated with the original material; preserve all sources of shared material.")
    evidence_refs: list[NonEmptyStr] = Field(description="Top-level evidence IDs of the original material specification, referencing reference_evidence.")


class ReproductionMilestoneContext(ContractModel):
    """A complete execution step within the current sequence, preserving input and acceptance relationships.

    The factory may repeatedly execute and repair using reference solutions.
    kind/purpose do not determine step removal or mean a future solver agent
    completed the step under answer isolation.
    """

    milestone_id: NonEmptyStr = Field(description="Original milestone ID, unique within its sequence.")
    source_milestone_refs: list[SourceMilestoneRef] = Field(description="Complete namespace of original upstream steps; do not rewrite to current plan step IDs.")
    objective: NonEmptyStr
    kind: Literal["prepare", "repair", "clarify", "reproduce", "verify", "aggregate"]
    purpose: Literal["reference_preparation", "task_candidate", "both"]
    rationale: NonEmptyStr = Field(description="Original step's design purpose and applicability boundary; retain unchanged alongside operation.")
    target_refs: list[NonEmptyStr]
    protocol_refs: list[NonEmptyStr]
    component_refs: list[ComponentRef] = Field(description="All paper/experiment/evaluation components for the original step; distinguish identical names such as exp_1 by paper_id.")
    depends_on: list[NonEmptyStr] = Field(description="Actual predecessor milestone IDs in the same sequence; retain original dependencies.")
    inputs: list[MilestoneInput] = Field(description="Retain artifact, producer, and required_criteria_refs; do not recreate same-named outputs in place of consuming them.")
    precondition_refs: list[NonEmptyStr]
    operation: NonEmptyStr = Field(description="Original operation and necessary method constraints; repair and verification are work yet to execute.")
    expected_output_refs: list[NonEmptyStr]
    acceptance_criteria_refs: list[NonEmptyStr]
    editable_targets: list[NonEmptyStr] = Field(description="Retain original modification scope; [] does not mean arbitrary changes are allowed.")
    evidence_refs: list[NonEmptyStr] = Field(description="Original step's top-level evidence IDs, referencing reference_evidence.")


class ReproductionSequenceContext(ContractModel):
    """A complete selected sequence; array order does not replace the DAG or actual artifact continuity."""

    sequence_id: NonEmptyStr = Field(description="Original sequence ID of the final plan, distinct from the upstream triage candidate ID.")
    source_sequence_refs: list[SourceSequenceRef] = Field(description="Original candidate report_id/sequence_id bindings; do not re-guess provenance by name or a single paper.")
    objective: NonEmptyStr
    rationale: NonEmptyStr = Field(description="Original sequence objective organization and scope description, not re-summarized by a single paper.")
    target_refs: list[NonEmptyStr]
    protocol_refs: list[NonEmptyStr]
    initial_input_refs: list[NonEmptyStr]
    milestones: list[ReproductionMilestoneContext] = Field(
        description="Retain all steps in this sequence; if the original plan is empty retain [] for input validation, not completion.",
    )
    final_output_refs: list[NonEmptyStr]
    completion_criteria_refs: list[NonEmptyStr] = Field(description="Original overall acceptance conditions, not replaced by the count of local passes.")
    evidence_refs: list[NonEmptyStr] = Field(description="Original sequence's top-level evidence IDs, referencing reference_evidence.")


class ReproductionIssueContext(ContractModel):
    """Preserve each issue's actual handling obligations and per-paper source-check mappings.

    Do not heuristically merge records of one root cause by name or common
    criterion; preserve original issue_id for per-issue execution updates.
    owner_stage is original responsibility and does not assign all cross-stage
    work to this agent; handoff/out_of_scope does not mean repair succeeded.
    affected_target_refs and both milestone-ref types resolve against the full
    source.plan_id, without automatically adding unselected sequences. Supply
    closure_criteria_refs definitions with context to preserve actual closure
    requirements and conditions.
    """

    issue_id: NonEmptyStr
    source_checks: list[SourceCheckRef] = Field(description="All source checks for the original issue, including paper_id, object_ids, report_id, and pointer; empty paper_id does not imply the first paper.")
    category: Literal["defect", "evidence_gap", "conflict", "access_gap", "other"]
    finding: NonEmptyStr = Field(description="Original specific issue, impact, and known scope, retaining fail/unknown facts.")
    action: Literal["repair", "verify", "clarify", "handoff", "out_of_scope"]
    handling_reason: NonEmptyStr = Field(description="Retain disposition rationale and applicability conditions; do not turn conditional/optional work into mandatory work.")
    owner_stage: NonEmptyStr
    disposition: Literal["open", "out_of_scope"] = Field(
        description="Original unresolved/out-of-scope status; resolved issues are retained only as needed in resolved_issue_refs without bodies.",
    )
    analysis_check: CheckResult | None = Field(description="Original static analysis check and evidence association; does not mean this stage executed or passed reproduction.")
    affected_target_refs: list[NonEmptyStr]
    resolving_milestone_refs: list[MilestoneRef]
    blocked_milestone_refs: list[MilestoneRef] = Field(description="Steps that must await issue closure; do not replace them with steps addressing the issue.")
    closure_criteria_refs: list[NonEmptyStr]
    required_evidence: list[NonEmptyStr] = Field(description="Evidence required for future issue closure; do not output it as already obtained.")
    evidence_refs: list[NonEmptyStr] = Field(description="Original issue's top-level evidence IDs referencing reference_evidence; preserve per-issue attribution.")


class ReproductionContext(ContractModel):
    """Fixed upstream execution view for factory reference reproduction, excluding this invocation's results.

    source.report_ref + source.plan_id defines the namespace of all original IDs;
    sequences itself is the selection, with no separate selected_sequence_ids
    that could drift. Root definitions are centralized and referenced by ID,
    rather than embedded repeatedly in each milestone.

    AcceptanceCriterion, ExpectedOutcome, ComparisonRule, and OracleSpec retain
    upstream semantics: expected values, tolerances, normalization, repeat counts,
    and pending stay unchanged. Observations, reference artifacts, and checker
    states from reproduction go to execution results and do not overwrite
    expectations. Determine and document unknown specifications with evidence;
    do not silently fill zeros or pass.

    This context may cover reference preparation across stages; the stage and
    execution results explicitly record which steps reuse prior evidence, execute,
    or continue handoff. Final task isolation, verifier self-checks, and reference
    reproduction conclusions are distinct and do not automatically change the
    original completion conditions.
    """

    schema_version: Literal["0.3"] = "0.3"
    workflow: WorkflowRef = Field(description="The single fixed workflow definition and full paper scope bound to this execution; workspace, inspection, and build use the same binding.")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="Complete fixed repo catalog for the workflow, including each source version, repo_path, and multi-paper bindings; auxiliary repos may have no paper association.")
    sequence_repository_bindings: list[SequenceRepositoryBinding] = Field(min_length=1, description="Repo bindings covering all selected sequences; a sequence may use multiple repos and sequences may share a repo. Do not infer them from source's single triple.")
    source: ReproductionContextSource
    objective: NonEmptyStr = Field(description="Original plan.objective; sequences specify the current execution scope.")
    planning_coverage: CheckStatus = Field(description="Original analysis.coverage.status; static planning coverage, not execution readiness or reproduction conclusion.")
    planning_pending_checks: list[NonEmptyStr] = Field(description="Original analysis.coverage.pending_checks, retaining pending notes not explicitly represented as issues.")
    sequences: list[ReproductionSequenceContext] = Field(min_length=1, description="Complete final sequences selected by the caller; at least one, not all by default.")
    targets: list[ReproductionTargetContext]
    protocols: list[ReproductionProtocolContext]
    artifacts: list[ReproductionArtifactContext]
    oracles: list[OracleSpec] = Field(description="Reference bases, applicability, source sharing, and locations; author implementations and paper results are allowed.")
    acceptance_criteria: list[AcceptanceCriterion] = Field(description="Original specifications of all selected acceptance and closure conditions, fully preserving expectations and comparisons.")
    issues: list[ReproductionIssueContext] = Field(description="All upstream open issues and out_of_scope records still referenced by selected definitions; exclude resolved_by_analysis bodies and do not merge similar unresolved issues.")
    resolved_issue_refs: list[NonEmptyStr] = Field(description="Resolved issue IDs still referenced by retained definitions; provide only locations within source.report_ref/source.plan_id, without bodies or renewed repair.")
    sequence_groups: list[SequenceGroup] = Field(description="All original plan groups and complete members, resolved via source.plan_id; do not truncate all/any members.")
    plan_completion_criteria_refs: list[NonEmptyStr] = Field(description="Original plan.completion_criteria_refs, with definitions supplied by context; does not mean this invocation covers the whole plan.")
    deferred_items: list[DeferredWorkItem] = Field(description="Original report.deferred_items; retain actual blocks_execution. Unfinished planning does not automatically become an executable step.")
    reference_evidence: list[EvidenceRef] = Field(description="Required source locations removed from object fields, deduplicated by original evidence_id; the complete audit trail remains in the fixed report.")


__all__ = [
    "ReproductionContextSource", "ReproductionTargetContext",
    "ReproductionProtocolContext", "ReproductionArtifactContext",
    "ReproductionMilestoneContext", "ReproductionSequenceContext",
    "ReproductionIssueContext", "ReproductionContext",
]
