"""Single-step routing output for budgeted baseline reproduction.

The router selects the next worker/finaliser call or stops this routing; it does
not run experiments, change the workspace, generate AttemptResult, or assemble
BaselineReproductionResult. This module reuses existing basic types without
importing attempt, history, or final-result models; it declares only fields,
types, basic constraints, and semantic conventions, not scheduling or semantic
validators.

The caller supplies the complete ReproductionContext, BaselineReproductionHistoryContext,
allowed_actions, allocatable object catalog, authorization boundaries, and latest
stage control facts. context_ref/history_context_ref bind actually saved documents;
references do not replace required content. request_id binds the entire frozen
routing request, including these materials and finalisation conditions; any change
requires a new request. The stage allocates the next input_id/attempt_id/attempt_index
when checking and actually dispatching a worker, not the router in advance.

Independent semantic validation and the stage subsequently handle:
1. Echoed identity and fixed references match the request; history belongs to
   the same stage/context; action belongs to allowed_actions. Input preparation
   always retains the stop action.
2. sequence_ids, milestone_refs, and work_ids are each unique and resolvable.
   Identify milestones by (sequence_id, milestone_id), not by guessing from the
   same name or upstream candidate ID.
3. For milestone actions, sequence_ids has exactly one authorized parent sequence,
   and nonempty milestone_refs all belong to it. For sequence actions,
   sequence_ids is nonempty and milestone_refs=[]. Empty selection does not mean
   all or automatically schedule dependencies outside the scope.
4. work_ids select only work_id values in current history.repair_targets, not
   original issue/criterion IDs. Targets must match call scope; [] does not mean
   obligations are complete.
5. Non-stop actions require nonempty instructions, non-null expected_progress,
   and stop_reason=null. Repair must identify specific differences/diagnostics
   and retain closure and revalidation requirements; open/unknown, an upstream
   reject, or a repair label alone do not prove code repair is necessary.
6. finalise/stop require sequence_ids, milestone_refs, and work_ids all []. Stop
   also requires instructions=[], expected_progress=null, and non-null stop_reason;
   reason retains the basis and unresolved items. reconcile only defers this
   dispatch; the stage checks and refreshes the request without automatically
   making it a final scientific conclusion.
7. Dispatch workers only when budget is available, loop.decision=continue,
   continuation state is confirmed, and no newer stop fact exists. State checks
   or recovery explicitly authorized for a worker may remain tasks, but the stage
   must first check global state conflicts, unexited old writers, or unclear ledger.
8. finalise requires entry into finalization, complete readable facts, explicit
   finalization authorization, and available budget. loop.decision=stop prohibits
   only new workers; separately check whether finalise remains possible. finalise
   creates no new Attempt and is not a free call or a route to continue repair.
9. Stop reasons such as target_reached, no_progress, repeated_attempts,
   budget_exhausted, and cancelled require current stage/runtime facts; do not
   infer the scientific target was reached from a local pass, contract valid,
   or run completed.
10. The latest attempt diagnostics and actual resume are the basis for this
    revision; supplied history may be consulted selectively. The router does not
    restore state, merge patches, or concatenate incompatible old passes.
    work_ids and local selections do not reduce the fixed DAG, criteria, group
    relationships, or unresolved obligations.
11. The stage enforces execution budgets, semantic deduplication, and no-progress
    limits; new IDs or wording do not reset counts. Regardless of stop reason or
    whether finalise is callable, save final results as far as existing facts allow.

Corresponding prompt:
    src/agents/prompts/env_building_and_baseline_reproduction/
    baseline_reproduction_router.md
Registration name: baseline_reproduction_routing_decision.
Semantic validation belongs in src/contracts/validation/env_building_and_baseline_reproduction/;
model_validate()/run.validate_json() must not be presented as completing these checks.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import (
    ContractModel,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef, MilestoneRef


BaselineReproductionRoutingAction = Literal[
    "reproduce_milestone",
    "reproduce_sequence",
    "repair_milestone",
    "repair_sequence",
    "finalise",
    "stop",
]

BaselineReproductionStopReason = Literal[
    "target_reached",
    "budget_exhausted",
    "no_progress",
    "repeated_attempts",
    "blocked",
    "reconcile",
    "cancelled",
]


class BaselineReproductionRoutingDecision(ContractModel):
    """One bounded routing recommendation; not an execution fact, pass, or new permission.

    reproduce advances the fixed plan; repair targets specific issues without
    changing the original milestone.kind. Sequence repos resolve from the fixed
    context binding and run in one workflow workspace; the router does not create
    separate repo workspaces. An explicit first-round issue may trigger repair
    without requiring an initial failed run. A correct_result task may repair
    only the report without rerunning scientific experiments.

    The four workers each output one BaselineReproductionAttemptResult. finalise
    requests a final summary of the complete fixed stage scope; stop returns
    control to the stage. Scope, work items, and instructions are next-step
    recommendations and do not rewrite history or context.
    """

    schema_version: Literal["0.3"] = "0.3"
    stage_input_id: NonEmptyStr = Field(
        description="Echo the entire stage's fixed input ID unchanged; not this router request_id or the next worker input_id.",
    )
    reproduction_id: NonEmptyStr = Field(
        description="Echo the stable ID of this baseline stage call unchanged, matching history, all attempts, and the final result.",
    )
    request_id: NonEmptyStr = Field(
        description="Echo this router request ID unchanged, binding all frozen materials, authorization, budget, and control facts; it is not the next attempt_id.",
    )
    context_ref: DocumentRef = Field(
        description="Echo the fixed ReproductionContext document reference and actual hash unchanged; the router does not regenerate it.",
    )
    history_context_ref: DocumentRef = Field(
        description="Echo the fixed reference to this complete BaselineReproductionHistoryContext unchanged; the first call also binds the real initial history with latest=null.",
    )
    action: BaselineReproductionRoutingAction = Field(
        description="Choose only one allowed_actions entry: one of four workers, finalise, or stop; retain the finalise spelling.",
    )
    sequence_ids: list[NonEmptyStr] = Field(
        description="Unique authorized original sequence IDs in the current context. Milestone actions have exactly one parent; sequence actions are nonempty; finalise/stop use []. Empty does not mean all.",
    )
    milestone_refs: list[MilestoneRef] = Field(
        description="Nonempty only for milestone actions, unique by (sequence_id, milestone_id) and all belonging to the sole parent in sequence_ids; [] for other actions.",
    )
    work_ids: list[NonEmptyStr] = Field(
        description="Unique selected work_ids from current history.repair_targets, compatible with call scope; may be [], and must be [] for finalise/stop. Old work_ids or issue/criterion IDs are not substitutes.",
    )
    instructions: list[NonEmptyStr] = Field(
        description="Nonempty for non-stop: specific tasks, fact/diagnostic locations, authorized scope, retained conditions, and necessary revalidation for the worker/finaliser; [] for stop. Do not output new budgets or relax acceptance requirements.",
    )
    expected_progress: NonEmptyStr | None = Field(
        description="Required verifiable expected change for non-stop; null for stop. Not a completion claim; new IDs, wording changes, or a report alone do not constitute substantive progress.",
    )
    reason: NonEmptyStr = Field(
        description="Brief factual basis for the current action and scope; for stopping, explain control facts, gaps, and unresolved items without lengthy reasoning.",
    )
    stop_reason: BaselineReproductionStopReason | None = Field(
        description="Required only for stop, supported by current facts; null for other actions. reconcile asks the stage to check state/ledger first; none of the reasons directly establishes scientific reproduction failure.",
    )


__all__ = [
    "BaselineReproductionRoutingAction",
    "BaselineReproductionStopReason",
    "BaselineReproductionRoutingDecision",
]
