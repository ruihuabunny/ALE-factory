"""Stage-prepared history for budgeted, multi-round baseline reproduction.

BaselineReproductionHistoryContext is input for the next agent round, assembled
by stage/runtime from saved attempts, actual workspace, and budget ledger. The
agent returns BaselineReproductionAttemptResult each round. This module does not
import the final-result contract or implement routing, scheduling, file recovery,
budget deduction, or cross-object semantic validation.

A stage may contain multiple agent calls, each a round with a new input_id/attempt_id;
reproduction_id stays stable throughout the stage. One round may attempt and repair
a milestone multiple times. MilestoneExecutionResult.attempt_index is an intra-round
step attempt number, distinct from root agent-call rounds. The first call may also
receive this context: latest/latest_result are null, history/history_results empty,
resume continues EnvBuildResult or WorkflowEnvBuildResult, attempts_started=0.

Stage/validation semantic conventions:
1. A stage call fixes context_ref, initial env_build_ref, and budget-constraint
   version. Execution scope, original IDs, and acceptance objectives follow fixed
   inputs. Pruning history does not change obligations, nor does selecting historical
   material expand permission; scope changes require a distinct explicit new input.
2. latest is the stage's most recently started and ended round, not the best round.
   Supply complete latest_result when parseable, retaining original checks and changes;
   use null for absent/malformed results while retaining raw_output_ref, logs, and
   actionable diagnostics. Syntactically valid content pending semantic revision may
   still be supplied, but its claims are not verified facts.
3. contract_status is separate from execution and scientific acceptance. valid means
   configured contract validation passed, not reproduction success. If a report needs
   revision, actual file changes, resource consumption, and run records remain valid.
4. history contains optional earlier rounds; history_index_ref stores the complete
   index. history_results inlines selected bodies keyed by attempt_id. Historical
   success does not automatically transfer to current state; later fixes do not rewrite
   original results, diagnostics, or source IDs. Non-inlined materials must actually
   be readable; summaries do not replace source, measurements, patches, or effective specs.
5. resume describes the shared workspace, overall state, and per-repo environment
   history sources actually handed to the next round after preparation. Usually it
   continues the preceding end state; an older state may be explicitly restored or
   compatible changes merged in the same workspace. Derived copies are new execution
   instances with creation lineage and preparation records. Record actual preparations
   in preparation_log_ref and charge them to budget. Changing state_ref alone does not
   prove recovery; verify the manifest and actual materials. Leftover writers from a
   previous round must not concurrently modify the same workspace with the next round.
6. Each repo's state_ref records one handoff state per round. source_state_refs can
   record multiple preparation sources; do not invent a workspace in which separate
   successful historical states coexist. Missing state can be handed off as null;
   the next round locates/recovers and records it before adopting old pass conclusions.
   WorkspaceRef.parent_state_ref always expresses creation lineage, not preceding round
   state. repository_resumes lists reported repos as needed; root state_ref is their
   shared overall workspace state. Each repo may independently reference an existing
   checkpoint, and attempt inputs may cite older nonempty records without equaling the
   single current resume reference; do not retain independent repo workspaces, anchor
   projections, or default-empty-array compatibility. row.environment only references
   history and does not bind the current checkpoint or assert executability. It may be
   null on the first round; direct document refs only target existing nonempty
   env_build/env_inspection results. Later reported rows may reference earlier nonempty
   attempt records. The stage independently probes actual environments.
7. artifact_bindings scopes original instance_id namespaces by source document and
   pointer. artifact_1 in two rounds is not necessarily one file; old and new bytes
   at one path must not be mixed. present/stored means availability, not scientific
   acceptance. A manifest hash binds only manifest bytes; verify related files individually.
8. The agent may reuse, combine, or redo supplied history, but adopted material must
   enter new BaselineReproductionAttemptResult.artifacts. Assign nonconflicting new
   instance IDs; source_record_ref points to the original instance; execution/evaluation
   reused_from retains the original record. Reuse old passes only after checking material,
   environment, specification, and dependency applicability; affected downstream steps
   and criteria enter recheck, not automatic inheritance because a file was unedited.
9. repair_targets focus the round without replacing the original milestone DAG or
   obligations. Sources precisely identify current input, result, or diagnostics;
   retain specific validation errors and measured differences. Use correct_result for
   report-format repair and repair for implementation repair. Targets may span dependent
   milestones; one repaired step per round is not required.
10. Intermediate sequence/issue states retain pass/resolved, open, unknown semantics:
    pending execution/treatment/evidence is open; a previously failed branch whose
    conditions remain unmet this round is unknown, meaning its acceptance did not pass.
    Actual underlying check failures still guide repair. History neither changes statuses
    nor treats repair recommendations as completed evidence.
11. resume.effective_spec_sources locates the currently adopted supplemental specs;
    the next round reads the corresponding complete criterion. Do not lose previously
    explicit pending settings or change fixed goals/thresholds to obtain a pass; all
    adaptations remain subject to the original result contract.
12. budget is a stage/runtime snapshot before this round, not agent-reported.
    next_attempt_index=attempts_started+1; started timeouts, cancellations, exceptions,
    and rounds with malformed reports count. Changing input_id/attempt_id does not reset
    the stage-call budget. Intra-round attempts, state preparation, and checks are
    charged/timed under fixed constraints.
13. History pruning does not affect budget or stagnation judgments; the complete ledger
    covers all started rounds and operations. Wall time follows actual elapsed-time
    constraints rather than summing concurrent durations. Per-round limits are also
    bounded by remaining budget and enforced by runtime. On exhaustion, save results
    and unresolved matters, start no new round, and do not mark incomplete scope pass.
14. A context describes its state at generation; runtime rechecks budget and workspace
    before starting. Refresh if either changed; callers must complete unconfirmed budget
    accounting before proceeding, not let the agent guess. Changing stage call ID does
    not grant a new budget; additional budget requires explicit caller allocation.
15. loop records the stage decision to continue, stop, or reconcile first. Stop and
    summarize on maximum rounds, total budget, consecutive no-progress, or repeated
    attempt thresholds; open/unknown alone does not mandate retry. Progress/repetition
    uses actual diagnostics, changes, materials, and checks, not new IDs, wording, or
    timestamps. Fixed constraints define stopping rules; this model does not execute
    them or guarantee fields alone eliminate infinite loops.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from ..quality_suitability_triage.common import ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef, MilestoneRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .reproduction_common import (
    BaselineExecutionStatus,
    ReproductionArtifact,
    ReproductionRecordRef,
)
from .reproduction_attempt import BaselineReproductionAttemptResult
from .reproduction_repository import RepositoryExecutionState, RepositoryResumeState


FiniteNonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ReproductionBudgetCounter(ContractModel):
    """A cumulative resource counter with an explicit limit; the parent separately records attempts.

    Examples: metric=wall_time_s/unit=second, agent_tokens/token,
    tool_calls/call, cost_usd/USD. Include only dimensions with configured cumulative limits;
    noncumulative constraints such as peak memory and per-command timeout remain in constraints_ref.
    """

    metric: NonEmptyStr = Field(description="Cumulative resource name in fixed execution constraints; unique within one budget and excluding attempts.")
    unit: NonEmptyStr = Field(description="Explicit unit shared by limit, consumed, and remaining.")
    limit: FiniteNonNegative = Field(description="Total stage limit allocated by the caller; the same total must not be reset each round.")
    consumed: FiniteNonNegative | None = Field(description="Consumption accumulated under fixed accounting rules; null if unconfirmed, not zero.")
    remaining: FiniteNonNegative | None = Field(description="Runtime-computed max(0, limit-consumed); null when consumed is unconfirmed. Count dimensions must be integers.")


class ReproductionBudgetSnapshot(ContractModel):
    """Complete remaining-budget view before the next round; fields do not enforce limits."""

    constraints_ref: DocumentRef = Field(description="Fixed execution constraints, budget, and stopping policy for this stage; resource dimensions, accounting scope, and per-round limits follow it.")
    ledger_ref: DocumentRef = Field(description="Complete runtime budget ledger used to generate this snapshot, including all rounds and between-round preparation consumption.")
    snapshot_at: AwareDatetime = Field(description="Timezone-aware time at which runtime collected the budget snapshot; not estimated by the agent.")
    attempt_limit: int = Field(ge=1, description="Total agent-call rounds the stage may start, including the first.")
    attempts_started: int = Field(ge=0, description="Total rounds started before this snapshot, including those without valid results but excluding the upcoming round.")
    attempts_remaining: int = Field(ge=0, description="max(0, attempt_limit-attempts_started), including the next round itself.")
    resources: list[ReproductionBudgetCounter] = Field(description="All resources with configured cumulative limits apart from rounds; do not omit configured limits because accounting is missing.")
    dispatch_status: Literal["available", "exhausted", "unconfirmed"] = Field(
        description="available means only that budget was checked and remains; exhausted means a limit is depleted; unconfirmed means accounting/allocation is unconfirmed. Neither of the latter starts a next round.",
    )
    reason: NonEmptyStr = Field(description="Basis of this budget judgment, exhausted dimensions, or accounting to complete; does not imply workspace or reproduction readiness.")


class ReproductionLoopState(ContractModel):
    """Loop-control facts computed by the stage; history does not call the agent or final result."""

    consecutive_no_progress: int = Field(ge=0, description="Consecutive rounds without substantive progress under fixed policy, using complete history rather than the prompt's pruned subset.")
    no_progress_limit: int | None = Field(ge=1, description="Fixed policy's consecutive no-progress stopping threshold; null only means the rule is not configured.")
    consecutive_repeated_attempts: int = Field(ge=0, description="Consecutive repeated-attempt count under fixed policy; new IDs or wording cannot bypass it.")
    repeated_attempt_limit: int | None = Field(ge=1, description="Fixed policy's repeated-attempt stopping threshold; null means unconfigured.")
    decision: Literal["continue", "stop", "reconcile"] = Field(
        description="continue means the stage permits the next round; stop ends and produces final results; reconcile asks the caller to check state/budget first. Cannot continue without budget.",
    )
    reason: NonEmptyStr = Field(description="Basis for continuing, stopping, or deferring dispatch, such as goal achieved, budget exhausted, no progress, or unconfirmed state.")
    decision_ref: DocumentRef = Field(description="Pinned runtime/stage record supporting this control decision, including the actual policy and count basis.")


class ReproductionAttemptDiagnostic(ContractModel):
    """Specific validator/runtime feedback from the prior round, distinct from scientific reproduction conclusions."""

    category: Literal["structure", "semantics", "execution", "workspace", "budget", "other"]
    source_ref: ReproductionRecordRef = Field(description="Precisely locate saved diagnostic/run records, retaining where original code, path, and other details appear.")
    message: NonEmptyStr = Field(description="Original actionable diagnostics; do not append another version's diagnostics or rewrite them as fixed.")


class ReproductionAttemptRecord(ContractModel):
    """Index of one ended call; retain actual execution records even without a valid result.

    input_ref pins the complete round input, including its history context. result_ref
    may point to a structurally parseable BaselineReproductionAttemptResult needing
    semantic revision; null if unparseable, with actual output retained in raw_output_ref
    and logs. Runtime observes input/output state; do not trust unvalidated agent claims.
    """

    attempt_index: int = Field(ge=1, description="Start index within the stage; pruning history does not renumber it.")
    reproduction_id: NonEmptyStr = Field(description="Stable ID of this round's stage, matching the history root reproduction_id.")
    stage_input_id: NonEmptyStr
    attempt_id: NonEmptyStr = Field(description="Unique round ID; new rounds receive new IDs and historical references retain originals.")
    input_id: NonEmptyStr
    input_ref: DocumentRef
    result_ref: DocumentRef | None
    raw_output_ref: DocumentRef | None = Field(description="Saved raw response; preserve available original bytes when malformed, or null if absent.")
    validation_ref: DocumentRef | None = Field(description="Actual contract validation report for the round's output; null if not yet produced.")
    contract_status: Literal["valid", "needs_revision", "unavailable"] = Field(
        description="valid means configured contract checks passed; needs_revision means diagnostics require revision; unavailable means no assessable result/validation. None is scientific acceptance status.",
    )
    diagnostics: list[ReproductionAttemptDiagnostic] = Field(description="Actual validation and runtime diagnostics for this round; references retain complete originals.")
    execution_status: BaselineExecutionStatus = Field(description="Actual end mode of the round; failed refers only to runtime errors.")
    input_state_ref: WorkspaceStateRef | None = Field(description="Runtime-recorded input state of the entire workflow workspace for this round.")
    output_state_ref: WorkspaceStateRef | None = Field(description="Runtime-recorded final state of the entire workflow workspace; collect best-effort even without valid agent output.")
    repository_states: list[RepositoryExecutionState] = Field(
        description="Runtime-recorded repository states, environments, and gaps; may be a fixed-catalog subset or empty. Omission does not imply deletion, missing environment, or changed state. Retain stage-collected observations independently of partial agent reports.",
    )
    execution_log_ref: DocumentRef | None
    summary: NonEmptyStr = Field(description="Summary of actual work, adopted changes, known results, and limits; does not replace original material or diagnostics.")


class ReproductionResumeContext(ContractModel):
    """Actual per-repo workspace handoff for the next round, independent of prior report acceptance.

    state_ref binds real records, not a promise of complete VM/process restoration.
    Direct continuation usually includes the previous end state or initial env_build end
    state in source_state_refs; after restoring/combining history, record actual new state
    and preparation. repository_resumes provides reported per-repo facts and may be a subset
    or empty; root workspace/state_ref binds the one shared workspace and overall state, and
    root preparation logs cover cross-repo/shared operations. effective_spec_sources remains
    the source of globally effective specifications this round.
    """

    workspace: WorkspaceRef | None = Field(description="The workflow's unique shared workspace; null if not bound, with known recovery/preparation tasks recorded accurately.")
    state_ref: WorkspaceStateRef | None = Field(description="Actual state of the entire workspace before handoff; repo refs may independently point to existing nonempty records. Null if overall state is missing; do not substitute historical state for current state.")
    source_state_refs: list[WorkspaceStateRef] = Field(description="One or more earlier checkpoints used to prepare current state; every target must exist and be nonempty, without requiring equality to the latest resume or attempt output. This list does not imply merging; the preparation log records actual operations.")
    preparation_log_ref: DocumentRef | None = Field(description="Actual between-round recovery, copying, merging, environment adjustment, and verification record; null without separate preparation.")
    effective_spec_sources: list[ReproductionRecordRef] = Field(description="Historical CriterionEvaluationResult entries for currently adopted new/revised criteria; read definitions via effective_spec_ref. Unchanged context specifications need not be listed.")
    pending_checks: list[NonEmptyStr] = Field(description="Outstanding checks on current state, materials, or environment; a state reference does not imply complete workspace verification.")
    repository_resumes: list[RepositoryResumeState] = Field(
        description="Actual reported repo handoff states, environments, and pending items; may be a fixed-catalog subset or empty. Omission does not imply deletion, missing environment, or changed state; preserve real preparation gaps as null and pending_checks.",
    )


class ReproductionArtifactBinding(ContractModel):
    """Material binding for one historical artifact version in this handoff; does not automatically authorize reusing pass."""

    binding_id: NonEmptyStr = Field(description="Material selection label for repair_targets to explain use; not part of artifact identity validation.")
    source_record_ref: ReproductionRecordRef = Field(description="Historical source description; does not bind artifact identity or establish content readability.")
    artifact: ReproductionArtifact = Field(description="Artifact record; only content_ref values declared available must exist and be nonempty.")
    availability: Literal["present", "stored", "unavailable", "unverified"] = Field(
        description="present means current workspace contents were checked; stored means pinned storage was checked without claiming workspace placement; unavailable means currently inaccessible; unverified means not yet checked.",
    )
    repository_ids: list[NonEmptyStr] = Field(description="Target repo_id values for the material in the current workspace, possibly multiple; [] for shared directories or external-only storage. This is a target binding; artifact retains its original source repo, which must not be guessed from workspace_id.")
    workspace_paths: list[NonEmptyStr] = Field(description="Actual use/placement paths relative to the overall workspace root, e.g. repos/repo_a/data/result.json; a cross-repo directory manifest can cover multiple paths; [] if placement is unconfirmed.")
    checked_state_ref: WorkspaceStateRef | None = Field(description="Optional historical state description; need not match resume and is not used for material ownership or path validation.")
    evidence: list[EvidenceRef] = Field(description="Evidence of material existence, byte/manifest entry checks, or unavailability; readability is not a scientific pass.")
    usage_note: NonEmptyStr = Field(description="Purpose and limitations of this version and prerequisites still needing rechecking; the agent may choose not to use it.")


class ReproductionRepairTarget(ContractModel):
    """Next-round work focus; the input retains the original DAG, acceptance requirements, and all open obligations."""

    work_id: NonEmptyStr = Field(description="To-do ID unique within this context; does not replace original milestone/criterion/issue IDs.")
    action: Literal["execute", "repair", "verify", "inspect", "recover_workspace", "correct_result"]
    status: Literal["open", "unknown"] = Field(description="open means pending execution/treatment/evidence; unknown means an earlier actual attempt did not meet conditions. Neither means closed.")
    sources: list[ReproductionRecordRef] = Field(min_length=1, description="Sources for specific plans, issues, checks, changes, or validator/runtime diagnostics; do not guess failure causes from summaries.")
    milestone_refs: list[MilestoneRef] = Field(description="Original milestones involved this round, possibly across dependent steps; [] for report/workspace preparation tasks.")
    artifact_binding_ids: list[NonEmptyStr] = Field(description="Specific historical material versions supplied for this work item in this context, not plan artifact IDs.")
    requested_work: NonEmptyStr = Field(description="Specific differences, operations, or report problems to address this round; suggested fixes are not already implemented.")
    recheck_criteria_refs: list[NonEmptyStr] = Field(description="Criterion IDs requiring recheck, from context, saved attempts, or assessment definitions referenced by effective_spec_sources / this item's sources; need not remain in the initial criterion set.")
    completion_requirement: NonEmptyStr = Field(description="Closure basis for this work item, referencing original acceptance/diagnostic requirements without relaxing scientific thresholds or presenting recommendations as results.")


class BaselineReproductionHistoryContext(ContractModel):
    """Round input context comprising the latest result, optional earlier versions, and actual continuation state.

    latest_result and history_results retain complete originals; non-inlined earlier results
    are read through pinned references. Stage/validation checks identity, input, state, and
    body consistency; this model defines shape and basic constraints only.

    Save and pass this context with the next full agent request; fixed stage input is bound
    separately. The next round returns BaselineReproductionAttemptResult; the stage appends
    AttemptRecord, updates budget and actual state, and generates a new context. Available
    rounds do not require budget exhaustion; stop and produce the final result when goals
    or stopping conditions are met.
    """

    schema_version: Literal["0.3"] = "0.3"
    reproduction_id: NonEmptyStr = Field(description="Stable ID for this stage invocation, shared by all rounds and final result; distinct from any attempt_id.")
    stage_input_id: NonEmptyStr
    stage_input_ref: DocumentRef = Field(description="Pinned complete stage input; this round's request may add this history without rewriting the original stage input.")
    next_attempt_index: int = Field(ge=1, description="Proposed next-round index, equal to budget.attempts_started+1; does not imply authorization to start.")
    context_ref: DocumentRef = Field(description="Pinned stage ReproductionContext; the next round still receives its complete necessary content.")
    env_build_ref: DocumentRef = Field(description="Initially adopted EnvBuildResult or WorkflowEnvBuildResult; current per-repo environments follow actual resume state.")
    history_index_ref: DocumentRef = Field(description="Complete stage ReproductionAttemptRecord JSON array to date, initially []; pruning prompts does not prune the index.")
    latest: ReproductionAttemptRecord | None = Field(description="Most recently ended round record; null only on the first call. Retain the record even without a valid result.")
    latest_result: BaselineReproductionAttemptResult | None = Field(description="Complete structurally parseable result referenced by latest.result_ref; null on first call or without a parseable result, not a fabricated empty success.")
    history: list[ReproductionAttemptRecord] = Field(description="Earlier rounds available for selective reading/reuse, oldest first, excluding latest; may include only relevant rounds.")
    history_results: dict[NonEmptyStr, BaselineReproductionAttemptResult] = Field(description="Optional inlined history bodies keyed by corresponding history attempt_id; must match the original result_ref.")
    resume: ReproductionResumeContext
    artifact_bindings: list[ReproductionArtifactBinding] = Field(description="Explicitly supplied historical material versions and current availability; omitted history may be checked via supplied references but is not automatically reusable.")
    repair_targets: list[ReproductionRepairTarget] = Field(description="Explicit work focus this round; [] does not mean all tasks are complete, and open original obligations remain.")
    budget: ReproductionBudgetSnapshot
    loop: ReproductionLoopState
    summary: NonEmptyStr = Field(description="Why this round continues, its starting state, focus, and limitations; does not replace specific materials, diagnostics, or budget.")


__all__ = [
    "ReproductionBudgetCounter", "ReproductionBudgetSnapshot", "ReproductionLoopState",
    "ReproductionAttemptDiagnostic", "ReproductionAttemptRecord",
    "ReproductionResumeContext", "ReproductionArtifactBinding",
    "ReproductionRepairTarget", "BaselineReproductionHistoryContext",
]

