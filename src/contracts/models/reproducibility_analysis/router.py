"""Single-step routing output for reproducibility analysis.

The router selects the next planning call; it does not generate or modify ReproductionPlan or execute repairs.
Return one action at a time; stage handles validation, material selection, invocation, persistence, and stop control.
This file uses the project's declarative contract style without cross-field semantic validators.

Invocation conventions:
- Stage supplies input_id, this router request_id, and base_plan_ref; echo them unchanged.
  request_id binds the complete immutable routing input: context, draft, result catalog, feedback,
  history, remaining budget, and authorization boundaries. Retries with identical materials may reuse it; any change needs a new request.
  The next worker uses a separate stage-assigned request_id, not the router ID.
- Context, draft, and selected local results need actual content; DocumentRef does not replace it.
  Stage assigns feedback_id and preallocates IDs for uncreated parent sequences; router does not invent IDs.
- source_* binds fixed upstream; base_* binds the supplied fixed draft. Unintegrated local
  results are selected via selected_result_request_ids and cannot masquerade as base objects.
- writable_objects is the router-proposed shared-object write scope, which must be within the
  stage-authorized set and grants no execution access. Corresponding source/base fields express local selections.
- Router does not output runtime parameters, hashes, concurrency, or budget limits, and does not change workflow scope.

Subsequent src/contracts/validation/reproducibility_analysis/router.py should check:
1. Request bindings and feedback/result/object references exist and are unique, input versions are unchanged, and actions are allowed.
2. Milestone actions: sequence_id non-null; source_sequence_refs/base_sequence_ids
   are []. Selected source steps share an upstream sequence and base steps belong to current sequence_id.
   Parent sequence ID must exist or be preallocated by stage; do not infer source/base mappings from matching names.
3. Sequence actions: sequence_id null; source_milestone_refs/base_milestone_ids
   are []. Multiple sequences may be selected for bounded splits/merges; empty does not mean all.
4. finalize/stop: all source/base selections empty, sequence_id null.
   finalize may select local results; stop has empty result selections, write scope, and instructions.
5. Milestone actions cannot select local results; sequence actions absorb only MilestonePlanningResult;
   finalize may select either local result type. Results must pass local validation, share input/base,
   and not be stale or absorbed; selection does not imply global validation.
6. Non-stop actions have nonempty instructions, non-null expected_progress, and null stop_reason;
   repair needs a locatable issue and targeted modification request, not merely overall review/open labels.
   stop needs stop_reason and null expected_progress; completed also requires a
   globally validated ReproducibilityAnalysis for current materials and no unaddressed planning blockers.
7. writable_objects contains only target/protocol/artifact/oracle/criterion in the supplied draft,
   within stage authorization; stage separately grants workflow integration permission for finalize.
8. Stage independently enforces call/round/time budgets, semantic request deduplication, and no-progress limits; do not use
   a new request_id/hash or changed reason to bypass them. Stopping does not automatically mean admission reject.

Export ReproductionRoutingDecision in package __init__.py; register it in run.py:
    "reproduction_routing_decision": ReproductionRoutingDecision
Corresponding schema:schemas/reproducibility_analysis/reproduction_routing_decision.schema.json。
No modification to existing ReproductionPlan or insertion of routing decisions into the final plan contract is required.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    ContractModel,
    DocumentRef,
    NonEmptyStr,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from .planning_result import PlanningObjectRef


RoutingAction = Literal[
    "plan_milestone",
    "repair_milestone",
    "plan_sequence",
    "repair_sequence",
    "finalize",
    "stop",
]

RoutingStopReason = Literal[
    "completed",
    "budget_exhausted",
    "no_progress",
    "blocked",
]


class ReproductionRoutingDecision(ContractModel):
    """One constrained recommendation for the next step, not a plan, run result, or stage admission decision.

    plan constructs/refines planning; repair is targeted planning around a specific issue, applicable to
    upstream candidates or existing drafts. Neither is mechanically determined by upstream decision or milestone.kind.
    finalize initiates global integration by the existing fifth agent; it does not imply completion.

    feedback_ids locates feedback relevant to this action, not a replacement for all pending work; unselected
    feedback remains with stage. Future repair/verify execution issues may remain open;
    do not repeatedly call repair on that basis. expected_progress is an expectation to be verified later.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(
        description="Return fixed ReproducibilityInput.input_id unchanged.",
    )
    request_id: NonEmptyStr = Field(
        description="Return this router logical request ID unchanged; it binds the entire frozen routing input, not the next worker's ID.",
    )
    base_plan_ref: DocumentRef | None = Field(
        description="Return the supplied draft's fixed reference unchanged; null if absent. Router does not generate hashes.",
    )
    action: RoutingAction = Field(
        description="Select only the next step: one of four local planning calls, one global finalize, or stop current orchestration.",
    )
    sequence_id: NonEmptyStr | None = Field(
        description="Only milestone actions use the stage-supplied current parent sequence ID; other actions use null. Do not invent or copy upstream IDs.",
    )
    source_milestone_refs: list[SourceMilestoneRef] = Field(
        description="Fixed upstream steps selected by a milestone action, all in one upstream sequence; [] for other actions.",
    )
    base_milestone_ids: list[NonEmptyStr] = Field(
        description="Step IDs selected by a milestone action in the fixed draft's sequence_id; [] without a draft or for other actions.",
    )
    source_sequence_refs: list[SourceSequenceRef] = Field(
        description="Fixed upstream sequences selected by a sequence action; multiple allowed, [] for other actions. Does not change input admission scope.",
    )
    base_sequence_ids: list[NonEmptyStr] = Field(
        description="Fixed-draft sequence IDs selected by a sequence action; [] without a draft or for other actions.",
    )
    writable_objects: list[PlanningObjectRef] = Field(
        description="Existing shared catalog objects proposed for modification, within stage authorization; later-call ID namespaces constrain new objects; [] for stop.",
    )
    selected_result_request_ids: list[NonEmptyStr] = Field(
        description="Local result request_ids selected from the current eligible catalog; sequence selects milestone results only, finalize may select either, milestone/stop use [].",
    )
    feedback_ids: list[NonEmptyStr] = Field(
        description="Stage feedback catalog keys used for this decision, locating original checks, followup, validator feedback, or gaps; [] if none. Do not invent IDs.",
    )
    instructions: list[NonEmptyStr] = Field(
        description="Specific tasks, preservation conditions, and result dispositions for the selected worker/finalizer; nonempty for non-stop, [] for stop; no experiment execution or code changes.",
    )
    reason: NonEmptyStr = Field(
        description="Briefly explain why this action and scope are selected now; on stopping, state completion basis or remaining blockers without lengthy reasoning.",
    )
    expected_progress: NonEmptyStr | None = Field(
        description="Non-stop: verifiable planning change expected from the next output, such as completing acceptance or shared integration; null for stop. Not a claim of completion.",
    )
    stop_reason: RoutingStopReason | None = Field(
        description="Required only for stop: completed means globally validated current analysis; budget_exhausted means budget exhausted; no_progress means repetition without progress; blocked means missing material or external action. Null for other actions.",
    )


__all__ = [
    "RoutingAction",
    "RoutingStopReason",
    "ReproductionRoutingDecision",
]
