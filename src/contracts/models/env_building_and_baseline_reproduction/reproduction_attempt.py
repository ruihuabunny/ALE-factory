"""One bounded baseline attempt, independent of the stage's final result.

BaselineReproductionAttemptResult is an intermediate artifact from one agent
call. The call may execute/repair milestones multiple times; the stage may start
subsequent attempts if remaining budget and stopping conditions permit.
reproduction_id stays fixed throughout the stage call; attempt_id and input_id
change each round, and attempt_index is the round within the stage.

This module depends only on shared execution types and workspace/env contracts;
it does not import the final BaselineReproductionResult or history/input. History
reads this type and final stage aggregation reads historical facts; do not feed
the final report back as repair input.

Intermediate open means work/evidence remains to be handled; unknown means this
attempt did not meet acceptance requirements for that scope, equivalent to fail
for scope acceptance, not merely a general lack of information. Underlying checks
retain their original CheckResult statuses. The stage decides whether to retry;
open/unknown alone must not cause unlimited retries. This file contains no
next_stage/defer disposition.

The stage/validation subsequently checks identity, scope, reference closure,
state, and material continuity:
- Retain actual execution, reuse, or not-run records for each selected milestone;
  append failures and retries without overwriting history. Local IDs are unique
  within this attempt and original plan IDs remain unchanged.
- Artifacts retain actual immutable file/manifest versions, and downstream work
  consumes actual versions. Reuse old checks only after confirming applicability of
  environment, specification, dependencies, and artifacts.
- Retain context, initial env source, and fixed acceptance goals from stage input.
  Completing pending specifications requires a fixed complete version and basis;
  do not change fixed thresholds to pass the original condition.
- Output state is the true terminal state, potentially including unfinished repairs;
  a previous report-format error does not undo actual file changes. Keep complete
  commands, failures, repairs, and resource records in logs.
- Root workspace is the one shared workspace for the workflow; input/output_state_ref
  are its whole states. repository_states may list fixed repos' state entries and
  environments as needed, including repos whose preparation failed. There is no
  shared root environment or anchor projection.
- Judge contract validation, runtime completed, and scientific acceptance separately.
  Sequence/issue summaries do not use fail/failed, but actual differences remain.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .git_operations import GitOperationFollowup, GitOperationRequest
from .reproduction_repository import RepositoryExecutionState
from .reproduction_common import (
    BaselineExecutionStatus,
    CriterionEvaluationResult,
    MilestoneExecutionResult,
    ReproductionArtifact,
    ReproductionChange,
    ReproductionCheckerResult,
    ReproductionRecordRef,
)


class ReproductionAttemptAssessment(ContractModel):
    """Progress in this attempt's scope: open may continue; unknown means acceptance did not pass this attempt."""

    status: Literal["pass", "open", "unknown", "not_applicable"] = Field(
        description="pass has sufficient evidence; open has pending work/checks/evidence; unknown means this attempt did not meet acceptance requirements, equivalent to fail; not_applicable must meet fixed input rules.",
    )
    scope: NonEmptyStr
    reason: NonEmptyStr = Field(description="Actual completion, differences, and basis this attempt; unknown must not conceal specific observed inconsistencies.")
    evidence: list[EvidenceRef]
    pending_checks: list[NonEmptyStr] = Field(description="Work and checks needed if the stage continues to another round; this is not an instruction to start one.")


class SequenceAttemptResult(ContractModel):
    """Progress for one original sequence; may summarize this attempt and referenced historical records."""

    sequence_id: NonEmptyStr
    selected_execution_ids: list[NonEmptyStr] = Field(description="Per-milestone records adopted this attempt, including explicitly unrun items; incompatible states must not be arbitrarily combined.")
    reference_artifact_instance_ids: list[NonEmptyStr] = Field(description="Reference versions selected from this attempt's artifacts; reproduction separately decides whether they pass.")
    reference_criteria_refs: list[NonEmptyStr] = Field(description="Criterion IDs actually used for this conclusion; may be reordered, added, removed, or replaced and need not equal initial input or historical sets. Reference criteria defined in context or saved in this result's evaluation.effective_spec_ref; an empty set cannot support pass.")
    evaluation_ids: list[NonEmptyStr] = Field(description="Evaluation versions used for this conclusion; must match the materials, environment, and specification used.")
    reproduction: ReproductionAttemptAssessment
    completion: ReproductionAttemptAssessment = Field(description="Completion progress of the entire original sequence; passing a specified reference scope does not automatically mean completion passed.")


class ReproductionAttemptIssue(ContractModel):
    """Actual issues and repairs this attempt; the stage decides whether to continue unresolved items."""

    issue_id: NonEmptyStr
    sources: list[ReproductionRecordRef] = Field(description="Fixed sources from original context/prior/current diagnostics; [] for new discoveries this attempt with no earlier record.")
    status: Literal["open", "unknown", "resolved", "out_of_scope"] = Field(
        description="open awaits handling/evidence; unknown means this attempt's repair or verification did not meet closure requirements; resolved has closure evidence; out_of_scope requires a fixed scope basis.",
    )
    description: NonEmptyStr
    evaluation_ids: list[NonEmptyStr]
    disposition: NonEmptyStr = Field(description="Actual disposition and results this attempt; do not present suggested next steps as completed.")
    next_action: NonEmptyStr | None = Field(description="Suggested next work if this stage continues; normally null for resolved/out_of_scope, without assigning a downstream stage.")
    evidence: list[EvidenceRef]


class BaselineReproductionAttemptResult(ContractModel):
    """Intermediate result of one agent invocation, not the stage's final deliverable.

    input_id binds this attempt's request; stage_input_id binds fixed input for
    the entire stage. Create a new object each round; append same-round milestone
    retries to milestone_executions. On timeouts/exceptions preserve actual
    artifacts, state, and parseable partial results where possible.
    """

    schema_version: Literal["0.3"] = "0.3"
    stage_input_id: NonEmptyStr
    reproduction_id: NonEmptyStr = Field(description="Stable ID for the entire stage invocation, shared by all attempts and the final result.")
    input_id: NonEmptyStr = Field(description="Fixed agent request ID producing this attempt; not stage_input_id.")
    attempt_id: NonEmptyStr = Field(description="Unique ID assigned by the stage for this attempt, independent of milestone execution_id.")
    attempt_index: int = Field(ge=1, description="Actual stage launch round starting from 1; abnormal rounds also count.")
    context_ref: DocumentRef
    env_build_ref: DocumentRef = Field(description="Stage initial environment result; the actual state supplies this attempt's current environment.")
    workspace: WorkspaceRef | None = Field(description="The workflow's single shared workspace; null if not created, with known preparation gaps recorded honestly.")
    input_state_ref: WorkspaceStateRef | None = Field(description="Saved input checkpoint used this attempt; the target must exist and be nonempty. Earlier history may be referenced and need not equal resume.state_ref. Multiple preparation sources are recorded in resume.source_state_refs and per-repo source_state_refs; repo input refs may be selected independently.")
    output_state_ref: WorkspaceStateRef | None = Field(description="Actual state of the entire workspace at this attempt's end, including all repos and shared materials; null if unavailable.")
    repository_states: list[RepositoryExecutionState] = Field(
        description="Reported per-repo state and environment; may be a subset of the fixed directory or empty, with unique repo_id. Omission does not imply deletion, missing environment, or changed state; retain actual gaps in reported rows as null and capture_gaps.",
    )
    execution_status: BaselineExecutionStatus = Field(description="Actual termination mode of this invocation, separate from acceptance status for each scope.")
    stop_reason: NonEmptyStr
    execution_log_ref: DocumentRef | None = Field(description="Actual execution log reference; when provided its target must exist and be nonempty, without comparing the declared SHA with log bytes. A log may record failure or incomplete work; readability does not imply the experiment passed.")
    artifacts: list[ReproductionArtifact]
    milestone_executions: list[MilestoneExecutionResult]
    criterion_evaluations: list[CriterionEvaluationResult]
    sequences: list[SequenceAttemptResult] = Field(description="Actually reported sequence progress; may be partial or include referenced historical summaries and need not equal this attempt's selection set.")
    checkers: list[ReproductionCheckerResult]
    changes: list[ReproductionChange]
    git_operation_requests: list[GitOperationRequest] = Field(
        default_factory=list,
        description="Local commit/reset/merge requests for the stage to execute in order; [] when absent. On deciding to request, immediately stop this attempt's execution and provide complete return JSON; do not execute Git operations or claim requests completed. Each request selects one repo; use separate requests for multiple repos. The stage saves execution results separately for subsequent calls.",
    )
    git_operation_followups: list[GitOperationFollowup] = Field(
        default_factory=list,
        description="Disposition feedback on historical Git requests, identified by original attempt_id/request_index. Omission or [] does not close existing work; compress only after resolution/withdrawal, preserving original failure/not-run receipts. Adopt only if the stage accepts this attempt's result and the call completed.",
    )
    issues: list[ReproductionAttemptIssue]
    plan_progress: ReproductionAttemptAssessment | None = Field(description="If this attempt assesses the entire original plan, follow original all/any conditions; null if not assessed.")
    summary: NonEmptyStr


__all__ = [
    "ReproductionAttemptAssessment", "SequenceAttemptResult",
    "ReproductionAttemptIssue", "BaselineReproductionAttemptResult",
]

