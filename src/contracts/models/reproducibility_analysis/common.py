"""Shared types and references for the reproducibility-analysis contract draft.

Reuse existing contract configuration, evidence, component references, and check statuses. This package only declares
fields, types, basic constraints, and semantic conventions; it does not perform cross-field validation, admission, or experiments.

Plan target/protocol/artifact/oracle/criterion/issue/sequence/group IDs are unique
within their respective collections; milestone IDs are unique within their parent sequence. Upstream IDs
remain unchanged, with namespaces specified by report_id / sequence_id; do not guess relationships from names.
EvidenceRef retains existing project semantics, with ID normalization managed by the stage.
"""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import ComponentRef
from ..quality_suitability_triage.common import (
    SCHEMA_VERSION,
    CheckResult,
    CheckStatus,
    ContractModel,
    EvidenceRef,
    GitCommitSha,
    NonEmptyStr,
    Sha256,
    TriageDecision,
)


class DocumentRef(ContractModel):
    """Caller-bound file reference and content digest; this model does not read files."""

    ref: NonEmptyStr = Field(description="Fixed file location or document reference resolved by the caller; this field does not trigger a read.")
    sha256: Sha256 = Field(description="SHA-256 of the referenced file's actual contents, binding the input version.")


class SourceSequenceRef(ContractModel):
    """Source identity of an upstream candidate; PlanChange records revisions and their reasons."""

    report_id: NonEmptyStr = Field(description="Owning upstream TriageReport.report_id, preserving the original report identity.")
    sequence_id: NonEmptyStr = Field(description="Candidate sequence_id in the upstream report, not a newly generated sequence ID.")


class SourceMilestoneRef(ContractModel):
    """Preserve upstream step source identity, allowing multiple sources; do not encode split/merge operations."""

    report_id: NonEmptyStr = Field(description="Owning upstream TriageReport.report_id.")
    sequence_id: NonEmptyStr = Field(description="sequence_id of the candidate containing the upstream milestone.")
    milestone_id: NonEmptyStr = Field(description="milestone_id resolved within that upstream sequence, retaining its original value.")


class MilestoneRef(ContractModel):
    """Milestone reference in the current plan, with a namespace distinct from SourceMilestoneRef."""

    sequence_id: NonEmptyStr = Field(description="sequence_id in the current final plan.sequences.")
    milestone_id: NonEmptyStr = Field(description="milestone_id resolved among milestones in the specified final sequence.")


class SourceCheckRef(ContractModel):
    """Precisely locate an upstream check/reason, preserving the distinction between factual status and admission action.

    result_pointer is a JSON Pointer relative to the report root locating the actual result or reason;
    check_path is the corresponding rule path. They are not interchangeable or executable code.
    A decision_reason need not correspond to a single CheckResult; original_status is then null,
    and fail cannot be inferred automatically from review/reject. paper_id disambiguates across papers.
    """

    report_id: NonEmptyStr = Field(description="Upstream TriageReport.report_id containing the check or reason.")
    result_pointer: NonEmptyStr = Field(
        description="JSON Pointer relative to the complete upstream report root, such as /deferred_checks/0, not a location in a projected view.",
    )
    check_path: NonEmptyStr | None = Field(
        default=None,
        description="Corresponding upstream rule path; null means no specific rule is bound and does not replace result_pointer.",
    )
    paper_id: NonEmptyStr | None = Field(default=None, description="Upstream paper ID for a quality check; may be null for records not specific to a paper.")
    object_ids: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Upstream object IDs located by the check, resolved within the original record's scope; [] does not mean the check passed.",
    )
    original_status: CheckStatus | None = Field(
        default=None,
        description="Retain the original CheckResult status; null when a reason has no single check status. Do not infer fail from review.",
    )


__all__ = [
    "SCHEMA_VERSION", "CheckResult", "CheckStatus", "ComponentRef",
    "ContractModel", "EvidenceRef", "GitCommitSha", "NonEmptyStr", "Sha256",
    "TriageDecision", "DocumentRef", "SourceSequenceRef", "SourceMilestoneRef",
    "MilestoneRef", "SourceCheckRef",
]
