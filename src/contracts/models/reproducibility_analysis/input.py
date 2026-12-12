"""Stage-assembled input bindings; no upstream loading or admission logic."""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.suitability_policy import ExecutionConstraints
from ..quality_suitability_triage.triage import TriageScope
from .common import (
    SCHEMA_VERSION, ContractModel, DocumentRef, GitCommitSha, NonEmptyStr, TriageDecision,
)


class TriageReportRef(DocumentRef):
    """Reference to a fixed upstream report; stage extracts report_id and decision from it."""

    report_id: NonEmptyStr = Field(description="Original report_id extracted from the referenced TriageReport, corresponding to ref and sha256.")
    decision: TriageDecision = Field(
        description="Original upstream decision; allow/review/reject may all proceed to analysis. Reject enters repair planning routed by router/stage; the agent does not rewrite it.",
    )


class ReproducibilityInput(ContractModel):
    """Analysis input with a fixed source/commit/workflow scope.

    allow / review / reject may all proceed; router/stage routes reject to repair
    planning based on the original issues. Preserve the original decision; a plan
    does not prove a repair. unknown is an individual check status, not a fourth
    TriageReport decision. Do not filter candidates solely by viable_sequence_ids,
    which would discard candidates needing repair.

    selected_source_sequence_ids explicitly lists upstream candidates to refine;
    [] means none has been specified, but an evidence-based new plan may still
    be formed within the fixed scope. It does not select all sequences automatically.
    Extract relevant fail/unknown, deferred checks and unresolved license issues
    from the complete report, including required=False checks, not only decision_reasons.

    The caller resolves and supplies actual upstream report and budget contents;
    reference strings do not prove the agent read them. Stage extracts the binding
    fields below instead of having the agent guess. budget_profile is the budget
    file actually selected and frozen; a missing resolvable budget is an input
    preparation gap, not a null or unlimited budget. This module does not perform preparation.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(description="Caller-supplied identifier for this fixed analysis input, retained as output analysis.input_id.")
    upstream_triage: TriageReportRef = Field(description="Source binding for the fixed upstream report; the caller still resolves and supplies actual materials to the agent.")
    source_id: NonEmptyStr = Field(description="Preserve the upstream manifest's repository source ID; do not guess again from names.")
    commit_sha: GitCommitSha = Field(description="Repository commit bound to this analysis, consistent with source_id and snapshot_ref.")
    snapshot_ref: NonEmptyStr = Field(description="Resolvable location of the source snapshot for this commit; a reference does not mean its code was executed.")
    scope: TriageScope = Field(description="Retain the upstream-selected workflow, papers, datasets, and scope without silently expanding or narrowing it.")
    selected_source_sequence_ids: list[NonEmptyStr] = Field(
        description="sequence_ids selected from upstream candidates, including review candidates; [] means not yet specified, not automatically all.",
    )
    execution_constraints: ExecutionConstraints = Field(description="Execution constraints actually applicable here; upstream overall allow does not lift them.")
    budget_profile: DocumentRef = Field(description="Fixed budget file actually used and its digest; it must be resolvable and a missing budget is not unlimited.")
    analysis_instructions: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Caller-supplied additional analysis requirements; [] means none, and does not lift existing scope and constraints.",
    )


__all__ = ["TriageReportRef", "ReproducibilityInput"]
