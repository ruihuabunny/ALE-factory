"""Shared execution records for attempts and the final baseline result.

This module only contains shared execution, artifact, measurement, check, and
change types. It does not import attempt results, history context, or final stage
results, avoiding mutual contract dependencies. Low-level fail/failed records state
checks or runs of explicit objects under specific conditions, not judgments of the
paper. Local IDs resolve within their own results; cross-result references use pinned
documents and JSON Pointers. If final aggregation normalizes local IDs, preserve
source mappings without rewriting upstream plan IDs. Runtime collects facts, byte
hashes, and states; this file performs no business semantic validation.

All WorkspaceStateRef values describe the entire workflow workspace; repository_ids
explicitly identify involved repos, potentially multiple, without inferring a unique
repo from workspace_id. [] is only for shared/external operations without repos, not
all repos or unknown ownership.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..quality_suitability_triage.common import CheckResult, ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef, MilestoneRef
from ..workspace import WorkspaceStateRef


BaselineExecutionStatus = Literal["completed", "failed", "timed_out", "cancelled", "blocked"]
MilestoneExecutionStatus = Literal[
    "completed", "failed", "timed_out", "cancelled", "blocked", "not_run", "reused",
]
FiniteObservation = Annotated[float, Field(allow_inf_nan=False)]


class ReproductionRecordRef(ContractModel):
    """Locate a specific record in a pinned document for reuse and issue-source binding."""

    document_ref: DocumentRef
    pointer: str = Field(description="JSON Pointer relative to the document root; an empty string denotes the whole document, not a free-text location.")


class ReproductionArtifact(ContractModel):
    """A readable artifact; business validation requires only that content_ref exists and is nonempty.

    Workspace files may change with the repo. After this round, the stage saves an
    independent copy and replaces the aggregate result's content_ref; its hash binds
    the copy, not later workspace versions. IDs, provenance, and status are descriptive;
    artifact existence does not mean scientific acceptance passed.
    """

    instance_id: NonEmptyStr = Field(description="Artifact label; historical labels may be reused without identity binding to the plan or other rounds.")
    artifact_id: NonEmptyStr | None = Field(description="Optional plan label; need not belong to context.artifacts.")
    content_kind: Literal["file", "manifest"]
    content_ref: DocumentRef = Field(description="Readable file or manifest reference; check only existence and nonempty content. Workspace paths may change; the stage saves this round's copy and records its actual hash.")
    repository_ids: list[NonEmptyStr] = Field(description="Optional source description, not used to validate repo ownership, sets, or artifact availability.")
    captured_state_ref: WorkspaceStateRef | None = Field(description="Optional description of capture-time state; need not match current repo/workspace state.")
    source_record_ref: ReproductionRecordRef | None = Field(description="Optional source description; not a prerequisite for saving, reusing, or displaying the artifact.")
    description: NonEmptyStr = Field(description="Material contents, purpose, and known issues; do not affect reference existence checks.")


class ObservedOutcome(ContractModel):
    """An actual observation; complex values, arrays, repeated runs, and resource records are stored in pinned files."""

    description: NonEmptyStr
    scalar_value: bool | int | FiniteObservation | str | None = Field(
        description="Actual scalar value; null for non-scalars. NaN/Infinity may be recorded as strings with original records retained, not replaced by zero.",
    )
    unit: NonEmptyStr | None = Field(description="Unit of the observed quantity; null means unspecified, not automatically dimensionless.")
    data_ref: DocumentRef | None = Field(description="Raw measurement/structured observation record; null without a separate file. Do not retain only the most favorable repeated result.")


class CriterionEvaluationResult(ContractModel):
    """One acceptance check against pinned artifacts and specification, supporting unexecuted and evidence-based reuse.

    One criterion may be evaluated multiple times. effective_spec_ref=null uses the
    original context criterion; otherwise it locates a complete AcceptanceCriterion
    with the same criterion_id. It may correct/replace an old criterion or introduce
    an ID absent from context. The complete adopted definition must be saved and
    readable, with rationale. Old evaluations retain their then-current specs and results.
    """

    evaluation_id: NonEmptyStr
    criterion_id: NonEmptyStr = Field(description="Criterion ID used in this evaluation, from context or a new/revised definition referenced by effective_spec_ref.")
    effective_spec_ref: DocumentRef | None = Field(description="Complete AcceptanceCriterion document actually used; for new or revised criteria provide a readable nonempty reference with matching criterion_id. null only means using that ID's context definition.")
    specification_reason: NonEmptyStr | None = Field(description="Basis for an additional effective specification and its relationship to the original; null when retaining the original.")
    artifact_instance_ids: list[NonEmptyStr] = Field(description="Artifact instances in this result actually inspected, including targets and reference materials used.")
    repository_ids: list[NonEmptyStr] = Field(description="All repo_ids involved in this check, including repos holding dependencies/reference materials; [] for shared or external checks. Do not record only the checker-executing repo.")
    checked_state_ref: WorkspaceStateRef | None = Field(description="Entire workspace state during the actual check; may be null for external decisions or unexecuted checks. Do not represent current state as a prior checked state.")
    execution_ids: list[NonEmptyStr] = Field(description="This result's milestone_executions IDs providing execution evidence; [] is allowed for independent evaluation or external reuse.")
    observation: ObservedOutcome | None = Field(description="Actual observation; null if none, not filled from expected.")
    result: CheckResult = Field(description="Actual check result for the explicit object and specification; fail retains actual differences for repair or final acceptance aggregation. Unexecuted/insufficient evidence is unknown; not_applicable requires a basis.")
    execution_log_ref: DocumentRef | None = Field(description="Record of actual comparison, command, or judgment; null if not run, or a reference to the original pinned record if reused.")
    reused_from: ReproductionRecordRef | None = Field(description="Original evaluation/check record directly reused; null for a new evaluation. Reuse requires reconfirming applicability.")


class MilestoneExecutionResult(ContractModel):
    """One attempt, evidence reuse, or explicit not-run record.

    Retries of one milestone append records. completed means this work ended normally;
    check evaluation_ids separately for scientific/artifact acceptance. reused retains
    original evidence and current bindings.
    """

    execution_id: NonEmptyStr = Field(description="Record ID unique within this result; not-run records also have IDs and their status identifies their nature.")
    milestone_ref: MilestoneRef
    attempt_index: int | None = Field(ge=1, description="Actual attempt number for this milestone within the call; null if not run or only reused.")
    execution_status: MilestoneExecutionStatus
    repository_ids: list[NonEmptyStr] = Field(description="All pinned repo_ids involved in actual or planned execution, including cross-repo collaboration; [] for shared/external-only materials, not all repos.")
    input_state_ref: WorkspaceStateRef | None = Field(description="Entire workspace state before this execution.")
    output_state_ref: WorkspaceStateRef | None = Field(description="Entire workspace state after this execution, retaining actual changes after failure.")
    input_artifact_instance_ids: list[NonEmptyStr] = Field(description="Artifact instance_ids actually consumed, not planned artifact_ids or current filenames.")
    output_artifact_instance_ids: list[NonEmptyStr] = Field(description="instance_ids actually generated or reused and delivered; partial materials after failure may also be retained.")
    evaluation_ids: list[NonEmptyStr] = Field(description="Related CriterionEvaluationResult records, including prerequisite, local acceptance, and unknown/failed records.")
    execution_log_ref: DocumentRef | None = Field(description="Pinned record or index of actual operations; do not fabricate logs for not_run/blocked.")
    reused_from: list[ReproductionRecordRef] = Field(description="Original record and evidence bindings for reused, e.g. a previous execution or EnvBuildResult check; usually [] otherwise.")
    summary: NonEmptyStr = Field(description="Actual work completed, reasons for failure/nonexecution, or applicability of reuse.")


class CheckerProbeResult(ContractModel):
    """One self-check of an actual checker version, allowing not-yet-executed checks."""

    probe_id: NonEmptyStr
    kind: Literal["reference_acceptance", "negative_control", "repeatability", "other"]
    repository_ids: list[NonEmptyStr] = Field(description="All repo_ids actually involved in this self-check; [] is allowed for shared/external checks. Do not infer complete dependencies from checker location.")
    checked_state_ref: WorkspaceStateRef | None = Field(description="Actual entire workspace state during this self-check; null if unavailable.")
    result: CheckResult = Field(description="Explain the specific case, change/error type, observations, and scope; unknown if not done, without claiming comprehensive reliability.")
    record_ref: DocumentRef | None = Field(description="Pinned record of test input, checker version, actual invocation, and output; null if not executed.")


class ReproductionCheckerResult(ContractModel):
    """Actually saved checker and its self-check records for later verifier reuse."""

    checker_artifact_instance_id: NonEmptyStr = Field(description="instance_id of the checker program/directory manifest in this result's artifacts.")
    sequence_ids: list[NonEmptyStr] = Field(min_length=1)
    criterion_ids: list[NonEmptyStr] = Field(description="Criterion IDs planned for support, referencing context or new/revised definitions saved in this result's evaluation.effective_spec_ref; claimed support does not prove coverage of all errors.")
    checks: list[CheckerProbeResult] = Field(description="Checks already done or explicitly not yet done; [] means no self-checks recorded and does not prevent retaining reference reproduction material.")


class ReproductionChange(ContractModel):
    """Repairs or configuration/specification adjustments actually made this round; the complete diff is traceable."""

    change_id: NonEmptyStr
    kind: Literal["implementation", "configuration", "dependency", "protocol", "acceptance_specification", "other"]
    execution_id: NonEmptyStr | None = Field(description="Execution record in this result implementing the change; null is allowed for invocation-level preparation/evaluation adjustments located in root-level logs.")
    workspace_id: NonEmptyStr | None = Field(
        description="Shared workflow workspace owning this change; null for purely external adjustments. workspace_id no longer distinguishes repos.",
    )
    repo_id: NonEmptyStr | None = Field(description="Pinned repo_id owning the change; explicitly null for shared workspace materials or purely external adjustments. Record cross-repo changes separately, not by guessing identity from paths.")
    description: NonEmptyStr
    affected_paths: list[NonEmptyStr] = Field(description="Paths relative to the entire workspace root, e.g. repos/repo_a/train.py; they must belong to repo_id's registered directory or an explicit shared directory. External adjustments may use [] with explanation.")
    patch_ref: DocumentRef | None = Field(description="Actual diff or adjustment list; null without a separate patch, while actual file versions must still be saved.")
    method_impact: Literal["none_identified", "possible", "confirmed", "unknown"]
    impact_reason: NonEmptyStr = Field(description="Effects on methods, parameters, acceptance, and applicability of existing checks; none_identified does not prove equivalence.")
    evidence: list[EvidenceRef] = Field(min_length=1)


__all__ = ['BaselineExecutionStatus', 'MilestoneExecutionStatus', 'ReproductionRecordRef',
           'ReproductionArtifact', 'ObservedOutcome', 'CriterionEvaluationResult', 
           'MilestoneExecutionResult', 'CheckerProbeResult', 'ReproductionCheckerResult', 'ReproductionChange']

