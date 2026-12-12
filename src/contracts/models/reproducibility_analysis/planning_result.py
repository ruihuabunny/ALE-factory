"""Local planning-result contracts for reproducibility analysis (draft).


Responsibilities:
- MilestonePlanningResult returns a local candidate for a group of steps within a selected sequence.
- SequencePlanningResult returns complete sequence candidates, allowing one-to-many splits and many-to-one merges.
- definitions contain complete definitions for added/revised objects; unreturned shared definitions are not deleted.
- base_plan_ref fixes an existing draft this round; use explicit null when planning directly from upstream.
  source_* always reference the fixed TriageReport and base_* always reference that draft; do not mix them.
- change_proposals describe net changes from fixed upstream to this candidate, not executable patches.
  Final PlanChange entries are organized after aggregation of the complete plan, not concatenated from round proposals.
- Global planning/merging handles workflow-wide objective coverage, shared-definition conflicts,
  SequenceGroup all/any relations, and plan-level acceptance; local agents submit needs through followups.
- repair only plans how to repair; execution issues are not automatically closed by returning a plan.

Caller conventions:
1. The stage assigns a request_id per logical request and saves immutable invocation materials: fixed
   ReproducibilityInput, TriageContext, budget, source materials, local selection, writable objects,
   supplied local results, and optional draft. The agent echoes identity fields unchanged.
   Execution retries with identical materials may reuse request_id; changed materials require a new request.
2. The stage must calculate and provide a non-null base_plan_ref from the actually saved draft;
   the agent does not generate hashes. Required shared definitions must actually be supplied, not merely file refs.
3. Output retains the caller-provided current plan ID; new IDs use the caller-assigned namespace.
   Equal IDs with different content in concurrent results are conflicts; later results must not silently overwrite earlier ones.
4. Before semantic merging, these results are candidate material only and cannot be handed directly to execution stages.
   coverage assesses only this local analysis, not global admission or executability.

Subsequent semantic validation must check (not implemented in this file):
- input_id/request_id/mode/base_plan_ref and source/base selections match the actual request.
- Source refs and all before_refs bind to the fixed input.upstream_triage report; before pointers are relative
  to the complete report, not TriageContext or the current draft.
- IDs of returned steps/sequences and definitions are unique, refs resolve, and edits stay within authorization.
  Resolve references against this candidate plus the supplied fixed draft catalog, never unresolved sibling-call results.
- base_* are the draft objects explicitly assigned to the agent in this request; objects cannot disappear by omission.
  Every replaced old ID must be explicitly listed in the corresponding retired_base_*.
- Empty output can mean insufficient materials and does not delete input objects. Upstream deletion needs justified
  remove/split/merge proposals; preserve reasons for withdrawing draft-only objects without inventing upstream sources.
- Validate change_proposals cardinality, same-kind transformations, rationale, and before/after refs; during aggregation
  reconstruct net changes against the same upstream, cancel intermediate edits, and rewrite all refs affected by ID mappings.
- Check issue disposition, objective coverage, artifact producers, dependency DAG, budget, and end-to-end acceptance;
  unresolved followups do not automatically disappear because local coverage=pass.

After confirming the draft, register in existing run.py CONTRACT_MODELS:
    "milestone_planning_result": MilestonePlanningResult
    "sequence_planning_result": SequencePlanningResult
and explicitly export both classes in package __init__.py. Existing final plan/report models need no rewriting here.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .acceptance import AcceptanceCriterion, OracleSpec
from .artifact import ArtifactSpec
from .changes import PlanChangeOperation, SourcePlanObjectRef
from .candidate_disposition import CandidateDisposition
from .common import (
    SCHEMA_VERSION,
    CheckResult,
    ContractModel,
    DocumentRef,
    EvidenceRef,
    NonEmptyStr,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from .issues import IssueResolutionPlan
from .milestone import MilestonePlan
from .protocol import ReproductionProtocol
from .sequence import MilestoneSequence
from .target import ReproductionTarget


PlanningMode = Literal["plan", "repair"]

PlanningObjectKind = Literal[
    "target", "protocol", "artifact", "oracle", "criterion", "sequence", "milestone",
]


class PlanningObjectRef(ContractModel):
    """Reference an object in this candidate or supplied draft, not a final PlanObjectRef.

    Resolve non-milestone IDs in their corresponding catalogs; disambiguate
    milestones using sequence_id. change_proposals.after_refs further requires
    objects to be returned completely by this result. Followups may reference
    this result or draft objects actually supplied by the caller.
    """

    object_kind: PlanningObjectKind = Field(
        description="Candidate object type; criterion corresponds to acceptance_criteria. plan and sequence_group are unsupported.",
    )
    object_id: NonEmptyStr = Field(
        description="ID defined in this candidate or actually supplied fixed draft; do not reference unresolved sibling-call outputs.",
    )
    sequence_id: NonEmptyStr | None = Field(
        default=None,
        description="Only milestone requires its parent candidate/draft sequence_id; other types use null.",
    )


class PlanningDefinitions(ContractModel):
    """Catalog objects proposed by a local result; each must have a complete definition.

    Reuse existing output models; plan IDs in fields are candidate IDs intended
    for the final plan. References may target this result or the actually supplied
    draft catalog. Preserve missing definitions as gaps, not invented IDs. Once
    accepted, the merger handles IDs and all nested refs consistently.

    Unreturned old definitions remain unchanged; this is not a complete
    ReproductionPlan and has no implicit deletion or last-write-wins rule.
    Existing shared objects are read-only by default; modify only within this
    request's explicit authorization, otherwise submit followups for global handling.

    targets must not independently change fixed workflow scope. issue_resolutions
    preserve facts, disposition, and closure conditions. Scheduling repair/verify
    steps still leaves execution issues open.
    """

    targets: list[ReproductionTarget] = Field(
        description="Target candidates added/revised this round, excluding unchanged shared targets; explicitly [] when none.",
    )
    protocols: list[ReproductionProtocol] = Field(
        description="Complete definitions of protocols added/revised this round, not changed fields alone.",
    )
    artifacts: list[ArtifactSpec] = Field(
        description="Artifact definitions added/revised this round; use different artifact_id values for pre/post-repair states at the same path.",
    )
    oracles: list[OracleSpec] = Field(
        description="Acceptance-basis definitions proposed this round, preserving provenance, independence, limitations, and pending issues.",
    )
    acceptance_criteria: list[AcceptanceCriterion] = Field(
        description="Acceptance specifications added/revised this round, excluding executed pass/fail results.",
    )
    issue_resolutions: list[IssueResolutionPlan] = Field(
        description="Issue disposition plans added/revised this round; writing a plan does not resolve the issue.",
    )


class PlanChangeProposal(ContractModel):
    """Net change proposal from fixed upstream to a local candidate, for final merging.

    operation follows PlanChange semantics: add is 0 -> N, revise/relink 1 -> 1,
    split 1 -> N, merge N -> 1, remove N -> 0; N is at least 2 for split/merge.
    Except add/remove, before and after objects have the same role; split/merge
    apply only to steps or sequences.

    before_refs reference only the fixed upstream report, not this round's draft.
    after_refs reference only milestones/sequences or definitions objects fully
    returned by this result. A parent sequence whose full definition is not returned
    here cannot be claimed relinked solely by ID; use a followup for sequence planning.

    proposal_id is unique only within this result, not the final change_id.
    Multi-round proposals cannot be concatenated as a patch in execution order;
    final merging recomputes PlanChange relative to fixed upstream. An object
    created and withdrawn in the draft may have no net change; do not invent its
    upstream before.
    """

    proposal_id: NonEmptyStr = Field(
        description="Unique within this result's change_proposals; cross-result identification also requires request_id.",
    )
    issue_refs: list[NonEmptyStr] = Field(
        description="Reference issue_id in definitions or the actually supplied draft catalog; explicitly [] when no related issue exists.",
    )
    operation: PlanChangeOperation = Field(
        description="Use add/revise/split/merge/remove/relink net-change semantics; not execution instructions.",
    )
    before_refs: list[SourcePlanObjectRef] = Field(
        description="Old objects in the fixed upstream report; this local model handles only PlanningObjectKind roles. Use [] for add.",
    )
    after_refs: list[PlanningObjectRef] = Field(
        description="Candidate objects completely returned by this result, not intermediate versions or unreturned placeholders; use [] for remove.",
    )
    reason: NonEmptyStr = Field(
        description="Explain substantive edits, affected scope, and rationale; ordinary model projection or ID normalization alone is not a change.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class PlanningFollowup(ContractModel):
    """A planning item outside this local edit boundary requiring broader handling.

    Examples include reconnecting an unauthorized m2 after changing m1 output,
    or conflicting shared protocols across sequences. This is not a second
    IssueResolutionPlan and does not change issue disposition. Later merging
    records handling; do not fabricate resolved here.
    """

    target_scope: Literal["sequence", "workflow"] = Field(
        description="Scope requiring coordination; MilestonePlanningResult may hand off to sequence or workflow, sequence results to workflow.",
    )
    reason: NonEmptyStr = Field(description="Why the local result cannot independently complete this adjustment.")
    required_action: NonEmptyStr = Field(
        description="What to check or change next and conditions to satisfy; not work already completed.",
    )
    related_issue_refs: list[NonEmptyStr] = Field(
        description="Related issue IDs resolved in this result's definitions or the supplied fixed draft catalog.",
    )
    affected_object_refs: list[PlanningObjectRef] = Field(
        description="Affected candidate/draft objects; [] means none are bound yet. Do not invent IDs.",
    )
    source_object_refs: list[SourcePlanObjectRef] = Field(
        description="Fixed upstream objects needing location; newly discovered integration matters may explicitly use [].",
    )
    blocks_integration: bool = Field(
        description="true means handling is required before integrating this candidate into the final plan; false still requires retention or explicit handoff.",
    )


class _PlanningResultBase(ContractModel):
    """Shared invocation bindings and candidate material; inherited fields remain at the result root.

    The agent returns caller-supplied identity fields without creating new input,
    request, or draft versions. The stage records runtime errors, cancellations,
    and timeouts; do not wrap them as normal coverage=unknown results. Use local
    coverage and gaps for insufficient information only when analysis completed.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(
        description="Retain this round's ReproducibilityInput.input_id; do not substitute workflow_id or request_id.",
    )
    request_id: NonEmptyStr = Field(
        description="Caller-provided local logical request ID binding fixed materials, local selection, and writable scope; not runtime attempt_id.",
    )
    mode: PlanningMode = Field(
        description="Return this plan/repair invocation mode unchanged; repair still outputs plans only and does not execute code repairs.",
    )
    base_plan_ref: DocumentRef | None = Field(
        description="Actual draft file and sha256 supplied by the caller; explicitly null for direct upstream planning. The agent does not compute or guess them.",
    )
    definitions: PlanningDefinitions = Field(
        description="Catalog definitions proposed by this local candidate; together with the supplied fixed draft catalog they form the reference environment to validate.",
    )
    change_proposals: list[PlanChangeProposal] = Field(
        description="Net change proposals from fixed upstream to this candidate; explicitly [] without substantive changes. They are not final PlanChange before merging.",
    )
    followups: list[PlanningFollowup] = Field(
        description="Coordination needs beyond the current boundary; do not silently modify unauthorized objects. Explicitly [] when none.",
    )
    candidate_dispositions: list[CandidateDisposition] = Field(
        default_factory=list,
        description="Explicitly revise/withdraw old candidates still eligible within selected or revision context; [] if incorporated unchanged. Do not copy historical dispositions, rewrite historical text, or close unresolved followups.",
    )
    coverage: CheckResult = Field(
        description="Assess only analysis coverage for this local planning, not global coverage, executability, successful repair, or completed reproduction.",
    )
    summary: NonEmptyStr = Field(
        description="Summarize the candidate, retained gaps, and draft adjustments; explain withdrawal of draft-only objects as well.",
    )


class MilestonePlanningResult(_PlanningResultBase):
    """A local candidate for a set of steps within one sequence, used for plan or repair.

    A request generally centers on one milestone; splitting may return multiple
    steps, and merging may involve only steps explicitly included by the caller.
    milestones returns complete step definitions; old steps not returned and not
    explicitly retired stay in the fixed draft and need not be repeated. Do not
    return out-of-scope nodes.

    sequence_id is the candidate/draft parent sequence ID this round. If the
    sequence has no draft, the caller assigns its ID beforehand and the merger
    must actually define it; an unmaterialized parent ID is not a valid final
    reference. Submit followups to change parent sequences, modify out-of-scope
    steps, or reconnect them.

    base_milestone_ids is the fixed-draft step set assigned this round, not all
    necessarily returned. Unreturned and unretired steps keep old definitions;
    returned steps require complete definitions. Explicitly list old IDs no
    longer retained after ID changes, splits, or merges in
    retired_base_milestone_ids. This is not an upstream deletion log. Empty output
    does not delete old steps or indicate completed revision; honestly record
    unfinished work in coverage/followups for revision or merging.

    source_milestone_refs records selected upstream scope; each output step's
    own source_milestone_refs records actual lineage. Do not pair them by array
    position. New draft steps may have no upstream source; request_id and base
    selection still identify the object.
    """

    sequence_id: NonEmptyStr = Field(
        description="Caller-specified candidate/draft parent sequence ID this round; not automatically equal to upstream sequence_id.",
    )
    base_milestone_ids: list[NonEmptyStr] = Field(
        description="Echo authorized draft step IDs unchanged, all within sequence_id; explicitly [] when there are no draft steps.",
    )
    source_milestone_refs: list[SourceMilestoneRef] = Field(
        description="Fixed upstream step scope explicitly selected by the caller; [] if no upstream steps, not implicit select-all.",
    )
    milestones: list[MilestonePlan] = Field(
        description="Complete local candidate step definitions, one or more; [] means no steps returned and does not delete old steps.",
    )
    retired_base_milestone_ids: list[NonEmptyStr] = Field(
        description="Old step IDs explicitly proposed for removal/replacement from the draft, a subset of base_milestone_ids; [] if none retired.",
    )


class SequencePlanningResult(_PlanningResultBase):
    """Complete sequence candidates for sequence planning or repair.

    Each sequences entry contains all candidate milestones, including retained
    steps; do not return changed steps alone. One sequence may be split,
    multiple merged, or new sequences proposed. All old sequences involved in a
    merge must lie in the source/base scope explicitly supplied by the caller.

    base_sequence_ids need not all be returned; sequences neither returned nor
    retired keep fixed-draft definitions without repetition. Returned sequences
    still need complete definitions. Honestly record unfinished revisions in
    coverage/followups rather than claiming completion because old definitions
    remain. retired_base_sequence_ids explicitly lists old draft sequences no
    longer retained; omission alone cannot express deletion. Both lists must be
    [] when no draft exists. source_sequence_refs are upstream selection; output
    source_sequence_refs represent actual lineage, not positional pairing.

    This result may incorporate multiple milestone results but must first resolve
    their conflicts, local followups, input/output bindings, and dependencies.
    Escalate unresolved matters to workflow followups; copying every step does
    not prove end-to-end planning complete.

    Do not generate SequenceGroup or decide final workflow-wide coverage. Submit
    followups when all/any relations, cross-sequence shared definitions, or
    overall objective coverage require changes. The current execution model
    permits only intra-sequence artifact dependencies; when sequences share a
    necessary intermediate state, propose merging them into a branched structure
    within one sequence rather than creating cross-sequence producer references.
    """

    base_sequence_ids: list[NonEmptyStr] = Field(
        description="Echo fixed-draft sequence IDs authorized for this request unchanged; explicitly [] if none.",
    )
    source_sequence_refs: list[SourceSequenceRef] = Field(
        description="Fixed upstream sequence scope explicitly selected by the caller; [] does not mean select-all and may be used for justified new plans.",
    )
    sequences: list[MilestoneSequence] = Field(
        description="Complete proposed sequence definitions, including retained and new steps; multiple allowed. [] does not imply deletion or completion.",
    )
    retired_base_sequence_ids: list[NonEmptyStr] = Field(
        description="Old sequence IDs explicitly proposed for removal/replacement from the draft, a subset of base_sequence_ids; [] if none retired.",
    )


__all__ = [
    "PlanningMode",
    "PlanningObjectKind",
    "PlanningObjectRef",
    "PlanningDefinitions",
    "PlanChangeProposal",
    "PlanningFollowup",
    "MilestonePlanningResult",
    "SequencePlanningResult",
]
