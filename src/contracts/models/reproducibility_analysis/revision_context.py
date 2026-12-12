"""Stage-prepared revision history for worker/finalizer prompts.

The latest candidate is the revision draft; its validation diagnostics are the
current work list. Older versions are optional merge sources, not automatic
replacements for the latest candidate, and do not change any version's original
accepted/rejected status. Router requests, actions, and outputs remain unchanged;
the stage assembles this context for selected tasks, and the agent adapter
serializes it into the worker/finalizer prompt.

This module only declares fields, types, basic constraints, and semantic conventions.
It does not read files, hash, select candidates, merge, or perform cross-field checks.
It is caller-provided input, not agent output; structural validity does not mean
historical candidates passed semantic validation or can execute.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    ContractModel,
    DocumentRef,
    NonEmptyStr,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from .planning_result import (
    MilestonePlanningResult,
    PlanningObjectRef,
    SequencePlanningResult,
)
from .report import ReproducibilityAnalysis


RevisionResultType = Literal["milestone", "sequence", "analysis"]
RevisionResult = MilestonePlanningResult | SequencePlanningResult | ReproducibilityAnalysis


class PlanningRevisionScope(ContractModel):
    """Fixed task scope when a candidate was produced; history grants no new write permissions.

    plan/repair may belong to one revision chain, so mode is not a scope identifier.
    milestone specifies parent sequence and step selections; sequence specifies sequence
    selections; analysis has sequence_id=null and all four source/base selections [].
    Full workflow scope remains determined by fixed ReproducibilityInput. Empty selection
    never means select all.

    Stage/validation must compare this scope with the current call: same input, plan, type,
    base version, and target selection, with inheritance/merging not expanding writable
    scope. Do not rewrite old bindings after a base change; replan or explicitly handle
    version relationships before creating new context.
    """

    input_id: NonEmptyStr = Field(description="Fixed ReproducibilityInput.input_id that produced this candidate.")
    plan_id: NonEmptyStr = Field(description="Target plan ID assigned by the stage; do not substitute the candidate request_id.")
    result_type: RevisionResultType = Field(description="Candidate body type; analysis corresponds to the finalizer's ReproducibilityAnalysis.")
    base_plan_ref: DocumentRef | None = Field(description="Draft version actually used to produce the candidate; explicitly null when directly based on upstream. Rejected candidates cannot serve as base_plan.")
    sequence_id: NonEmptyStr | None = Field(default=None, description="Current parent sequence ID only for milestone scope; null for sequence/analysis.")
    source_milestone_refs: list[SourceMilestoneRef] = Field(default_factory=list, description="Pinned upstream steps explicitly selected by a milestone call; [] for other scopes.")
    base_milestone_ids: list[NonEmptyStr] = Field(default_factory=list, description="Draft steps explicitly authorized for a milestone call; [] for other scopes.")
    source_sequence_refs: list[SourceSequenceRef] = Field(default_factory=list, description="Pinned upstream sequences explicitly selected by a sequence call; [] for other scopes.")
    base_sequence_ids: list[NonEmptyStr] = Field(default_factory=list, description="Draft sequences explicitly authorized for a sequence call; [] for other scopes.")
    writable_objects: list[PlanningObjectRef] = Field(default_factory=list, description="Existing shared objects this call is authorized to modify; historical permissions do not add current authorization.")


class RevisionValidationIssue(ContractModel):
    """One original diagnostic produced by a trusted validator for a specific version.

    Reuse ValidationIssue's data shape to avoid models importing validation/runtime.
    details retains original validator, code, path, scope, and object locations; path
    retains original format and is not assumed to be a JSON Pointer. message does not
    replace those locations. blocks_planning is the original phase-blocking property;
    false does not mean the error is fixed.
    """

    message: NonEmptyStr = Field(description="Specific validator diagnostic, not rewritten by the agent as resolved.")
    blocks_planning: bool = Field(description="Original ValidationIssue.blocks_planning retained unchanged, separate from candidate acceptance.")
    details: dict[str, Any] = Field(default_factory=dict, description="Original JSON-compatible diagnostic details, including code/path/validator/scope when present; do not silently drop locations.")


class PlanningRevisionRecord(ContractModel):
    """Lightweight record of a historical candidate and its then-current validation result, without full call history.

    request/result/validation references must point to saved, resolvable documents with
    matching content digests. request_ref retains the original call's full selection,
    authorization, selected results, and other inputs. An analysis body lacks request_id/
    base_plan_ref; this record's worker_request_id and scope retain those identities.
    The agent must not fill them in or guess.

    validation_status is the then-current validation outcome, not a lifecycle status
    such as available/absorbed/stale. Later successful revisions or references do not
    change it. accepted only means validation passed at the relevant level then; it
    does not automatically qualify for the current merge. validation_issues retains all
    diagnostics returned for that version, not another version's remaining issues.

    summary may reuse the candidate summary but is not evidence of a completed fix.
    The stage records revision_of_request_id as the draft relationship, not a new router
    field. If omitted history skips intermediate versions, retain original relationships
    without inventing a continuous chain. The caller reads and validates history.
    """

    worker_request_id: NonEmptyStr = Field(description="Worker logical request ID producing this version; the stage also binds analysis here, distinct from router ID.")
    scope: PlanningRevisionScope = Field(description="Fixed task scope and draft version used to produce this candidate.")
    id_namespace: NonEmptyStr = Field(description="New-object namespace assigned to the original call, retained for inheritance checks; it does not authorize arbitrary ID reuse under that prefix.")
    request_ref: DocumentRef = Field(description="Saved original worker request and parameters, for tracing provenance and original authorization.")
    result_ref: DocumentRef = Field(description="Saved complete candidate body for this version; providing only a reference does not imply the body is in the prompt.")
    validation_ref: DocumentRef = Field(description="Complete ValidationOutcome file for this version, preserving original accepted/complete/issues and related information.")
    validation_status: Literal["accepted", "rejected"] = Field(description="Recorded by the stage from the original validator's accepted field; do not infer from coverage, error counts, or later revisions.")
    validation_issues: list[RevisionValidationIssue] = Field(description="Complete validator diagnostics for this version; rejected requires actionable diagnostics, and validation checks cross-field semantics.")
    summary: NonEmptyStr = Field(description="Version summary for on-demand historical reading; descriptive only, not proof of correctness or that this version should be merged.")
    revision_of_request_id: NonEmptyStr | None = Field(default=None, description="Direct revision-draft worker_request_id recorded by the stage; null for first candidate and not a list of all merge sources.")


class PlanningRevisionContext(ContractModel):
    """Full latest candidate and its errors, plus optional historical merge sources.

    latest is the latest version matching this task, not the workflow's most recent output;
    latest_result must be its complete referenced body. Begin revisions from this version,
    address latest.validation_issues, and retain unaffected content. Historical diagnostics
    explain only their old versions; do not combine them into the latest error list or
    automatically mark them resolved.

    history provides compatible older versions oldest-to-newest, possibly partial, excluding
    latest. By default it provides records and readable body locations; history_results may
    inline any of their full bodies keyed by worker_request_id. A worker may merge none,
    some, or all applicable content but must check objects, dependencies, and reference
    closure, not concatenate blindly or revive known errors. Historical content actually used
    must appear in the new complete output; a file reference alone is not a substitute.

    Stage/validation later checks (not implemented here):
    - Body type/input/local request/base/plan bindings match records and current call.
    - Record and inline-history keys are unique, references and bodies match, and historical
      scope is compatible with current authorization.
    - status matches original validation_ref; rejected records cannot become available/base.
    - New requests use independent request_id; only authorized objects legally inherited from
      supplied records may reuse IDs. New objects use this round's namespace; history must not
      expand scope/write permissions.
    - Revalidate the complete merged candidate; old verdicts, upstream fail/reject, and execution
      issue states do not change automatically from revision or reference.

    This context does not enter router requests or decisions, alter selected_result_request_ids
    semantics for accepted results, or change no_progress/budget/deduplication rules. The stage
    must later include actual revision inputs in deduplication; new IDs or wording cannot
    masquerade as substantive change.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    latest: PlanningRevisionRecord = Field(description="Latest candidate for the current task and its original validation record, preserving its then-current pass/fail status.")
    latest_result: RevisionResult = Field(description="Complete original candidate referenced by latest.result_ref; the body is required and is neither an already-fixed new result nor the pinned base_plan.")
    history: list[PlanningRevisionRecord] = Field(default_factory=list, description="Compatible older-version records for optional merge, oldest to newest; excludes latest and may be empty or partial.")
    history_results: dict[NonEmptyStr, RevisionResult] = Field(default_factory=dict, description="Optionally inlined historical bodies keyed by worker_request_id in history; retrieve non-inlined bodies via readable references rather than guessing from summaries.")


__all__ = [
    "RevisionResultType", "RevisionResult", "PlanningRevisionScope",
    "RevisionValidationIssue", "PlanningRevisionRecord", "PlanningRevisionContext",
]