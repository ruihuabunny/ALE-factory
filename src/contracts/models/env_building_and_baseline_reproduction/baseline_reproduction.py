"""Final stage result for baseline reproduction.

BaselineReproductionResult is formed only at stage completion, summarizing
actual facts across attempts and the final adopted reference versions. Intermediate
agents output BaselineReproductionAttemptResult; retries read attempt/history,
not this final result, in internal repair loops.

reproduction_id identifies the entire stage invocation and input_id binds fixed
stage input. attempt_index_ref records every round, including calls without a
valid result. The final result references these sources without embedding another
final result or the entire history context.

Final acceptance is pass / unknown / not_applicable only. unknown is equivalent
to fail for stage acceptance: the scope did not meet acceptance requirements at
the end. Unrun work, exhausted budget, insufficient evidence, or actual
differences cannot pass; distinguish their actual causes in reason and
unmet_requirements. open is intermediate progress only; final results contain no
deferral status or downstream assignment. Conclusions apply only to this input,
budget, implementation, and environment, not the paper as a whole.

Conventions for stage / independent validation:
- At stage end, attempt to save this result whether ending normally, through
  budget/stop conditions, or exceptionally. execution_status describes how the
  run ended; completed does not automatically mean acceptance passed.
- sequence.reproduction evaluates the actually adopted criteria scope; completion
  evaluates the original full sequence. An incomplete sequence can be unknown
  while a satisfied reference scope is pass. reference_criteria_refs may change
  with criterion revisions; evaluate original plan all/any completion separately.
- When using results from multiple rounds, check compatibility of materials,
  state, environment, effective specifications, and dependencies. Separate
  successes in different workspace states do not prove a coherently run sequence.
- artifacts preserves actual immutable versions, including retained partial
  outputs; sequence explicitly identifies selected reference versions. The final
  output_state_ref is not automatically the reference version.
- Root workspace and input/output_state_ref represent the full workflow workspace
  and overall initial/final stage states. repository_states retains reported repo
  entries, independent environments, and collection gaps as needed; it no longer
  uses an anchor repo or root shared environment.
- On conflicts across attempts, the stage deterministically normalizes local
  execution/evaluation/artifact/issue/change IDs into the final result namespace
  and updates internal references. Original plan object IDs remain unchanged;
  provenance precisely locates original round records and normalization is not
  represented as rerunning.
- provenance covers actual records aggregated into this result; derived unrun
  records may reference fixed plans and termination records. Full logs/index
  retain all failures, repairs, and preparation.
- Actual reuse records source_record_ref/reused_from. Old passes do not
  automatically carry over to changed environments or materials; retain
  effective-criterion revisions, measurements, and original evidence.
- An issue marked resolved needs closure evidence; unresolved within this stage
  is unknown. out_of_scope requires established scope justification; do not
  mark unresolved matters inapplicable to pass. Process upstream unfinished items
  individually against final closure conditions, without deferring them again.
- checker records actual versions and checks performed only; its existence does
  not prove sufficiency. Fixed logs preserve full commands, outputs, exit codes,
  skip markers, timings, and resource measurements. Do not replace missing
  observations with zero or silently change thresholds or objectives to pass.
- This file declares types and basic field constraints only; it does not
  aggregate, retry, control budgets, or perform semantic validation.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .reproduction_repository import RepositoryExecutionState
from .reproduction_common import (
    BaselineExecutionStatus,
    CheckerProbeResult,
    CriterionEvaluationResult,
    MilestoneExecutionResult,
    MilestoneExecutionStatus,
    ObservedOutcome,
    ReproductionArtifact,
    ReproductionChange,
    ReproductionCheckerResult,
    ReproductionRecordRef,
)


ReproductionAssessmentStatus = Literal["pass", "unknown", "not_applicable"]


class ReproductionAssessment(ContractModel):
    """Final acceptance for a specified scope; unknown is not passed, not an intermediate waiting state."""

    status: ReproductionAssessmentStatus = Field(
        description="pass satisfies fixed acceptance; unknown means acceptance was unmet at stage end and is equivalent to fail; not_applicable is used only under fixed input rules.",
    )
    scope: NonEmptyStr
    reason: NonEmptyStr = Field(description="Specific basis for the final judgment; distinguish actual differences, unrun work, evidence gaps, and budget/runtime limitations without claiming the source paper is wrong.")
    evidence: list[EvidenceRef] = Field(description="Genuine evidence for the final conclusion; termination records may support runtime limitations, but measurements must not be fabricated.")
    unmet_requirements: list[NonEmptyStr] = Field(description="Requirements and evidence gaps unmet in this scope at stage end; explain unknown without treating it as deferral handoff or a retry instruction.")


class SequenceReproductionResult(ContractModel):
    """Final acceptance of one selected sequence at stage end, preserving original obligations."""

    sequence_id: NonEmptyStr
    selected_execution_ids: list[NonEmptyStr] = Field(description="Finally adopted per-milestone records, including explicitly unrun items; reference IDs normalized in this result.")
    reference_artifact_instance_ids: list[NonEmptyStr] = Field(description="Actual reference versions adopted in this result; they must be compatible with final evaluations and states.")
    reference_criteria_refs: list[NonEmptyStr] = Field(description="Actually adopted final criterion IDs, possibly from multiple revised attempts; their set/order need not match initial input or any one round. Refer to context definitions or criteria saved in this result's evaluation.effective_spec_ref; an empty set cannot support pass.")
    evaluation_ids: list[NonEmptyStr] = Field(description="Evaluation versions used for the final conclusion, referencing IDs normalized in this result.")
    reproduction: ReproductionAssessment
    completion: ReproductionAssessment = Field(description="Final completion of the original entire sequence; unknown if not all necessary requirements were met.")


class ReproductionIssueResult(ContractModel):
    """Final disposition of an issue at stage end, without deferral or next-stage instructions."""

    issue_id: NonEmptyStr = Field(description="Disposition record ID in this final result; sources retains the original issue identity.")
    sources: list[ReproductionRecordRef] = Field(description="Sources of fixed upstream issues or attempt/runtime diagnostics; preserve actual sources for new stage issues too.")
    status: Literal["resolved", "unknown", "out_of_scope"] = Field(
        description="resolved meets closure conditions; unknown means closure conditions were unmet within the stage and is equivalent to fail; out_of_scope needs established scope justification.",
    )
    description: NonEmptyStr
    evaluation_ids: list[NonEmptyStr] = Field(description="IDs of evaluations in this result supporting the final disposition.")
    disposition: NonEmptyStr = Field(description="Actual disposition, final closure basis, or unmet closure requirements; no deferral assignment.")
    evidence: list[EvidenceRef]


class ReproductionResultProvenance(ContractModel):
    """Mapping from final records to original facts; local ID normalization does not change source documents."""

    result_pointer: NonEmptyStr = Field(description="JSON Pointer relative to this BaselineReproductionResult root locating an actually aggregated record.")
    sources: list[ReproductionRecordRef] = Field(min_length=1, description="Point to specific objects in original attempts, runtime records, or fixed inputs.")
    transformation: NonEmptyStr = Field(description="Explain direct adoption, ID normalization, or justified aggregation; do not fabricate execution or overwrite source states.")


class BaselineReproductionResult(ContractModel):
    """Final artifact of the entire stage, aggregated and validated by the stage after internal attempts."""

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="Stage input ID of fixed BaselineReproductionInput, not an individual round request ID.")
    reproduction_id: NonEmptyStr = Field(description="Stable ID for this stage invocation, matching each attempt's reproduction_id.")
    context_ref: DocumentRef
    env_build_ref: DocumentRef
    attempt_index_ref: DocumentRef = Field(description="Complete attempt index snapshot covering all started rounds, rounds without valid results, and log/validation references; empty if terminated before startup.")
    source_attempt_refs: list[DocumentRef] = Field(description="Fixed AttemptResult documents actually used in this final result; references alone do not prove original reports passed validation.")
    workspace: WorkspaceRef | None = Field(description="The single shared workspace for this workflow; null if creation failed, with gaps retained in repo records.")
    input_state_ref: WorkspaceStateRef | None = Field(description="Overall workspace state initially bound to this stage.")
    output_state_ref: WorkspaceStateRef | None = Field(description="Actual overall workspace state at stage end, including repos, shared materials, and unfinished repairs.")
    repository_states: list[RepositoryExecutionState] = Field(
        description="Initial and final stage states, environments, and collection gaps for reported repos; may be a subset of the fixed catalog or empty. Unreported does not mean deleted, missing environment, or changed state; do not report old reference states as actual final states.",
    )
    execution_status: BaselineExecutionStatus = Field(description="Actual stage termination; failed denotes runtime error only; acceptance is recorded separately.")
    stop_reason: NonEmptyStr = Field(description="Actual termination reason such as goal achieved, exhausted budget, stop condition, runtime error, or cancellation.")
    execution_log_ref: DocumentRef | None = Field(description="Actual run record or index for the whole stage, covering rounds, repairs, and inter-round preparation.")
    artifacts: list[ReproductionArtifact]
    milestone_executions: list[MilestoneExecutionResult]
    criterion_evaluations: list[CriterionEvaluationResult]
    sequences: list[SequenceReproductionResult] = Field(description="Actually aggregated sequence results, possibly from multiple attempts or reporting only some sequences; unmet requirements end as unknown, not intermediate states such as open.")
    checkers: list[ReproductionCheckerResult]
    changes: list[ReproductionChange]
    issues: list[ReproductionIssueResult]
    provenance: list[ReproductionResultProvenance]
    plan_completion: ReproductionAssessment | None = Field(description="If evaluating the whole original plan, give a final conclusion under original all/any and plan conditions; null if this scope did not evaluate the whole plan.")
    summary: NonEmptyStr


__all__ = [
    "BaselineExecutionStatus", "MilestoneExecutionStatus",
    "ReproductionAssessmentStatus", "ReproductionAssessment",
    "ReproductionRecordRef", "ReproductionArtifact", "ObservedOutcome",
    "CriterionEvaluationResult", "MilestoneExecutionResult",
    "SequenceReproductionResult", "CheckerProbeResult", "ReproductionCheckerResult",
    "ReproductionChange", "ReproductionIssueResult", "ReproductionResultProvenance",
    "BaselineReproductionResult",
]

