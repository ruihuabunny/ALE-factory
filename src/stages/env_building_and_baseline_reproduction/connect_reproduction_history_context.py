"""Read ended attempts and assemble the next baseline reproduction history.

The complete immutable index is authoritative; prompt selection never changes
its ordering, budget or latest record. Original candidates and diagnostics are
preserved, including needs_revision results and calls without a result.

Runtime supplies actual resume/budget/loop facts. This connector does not restore
files, infer artifact availability, choose repairs, meter resources, save files
or call agents. Context/history/attempt validation stays in contracts.validation.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.env_build import (
    EnvBuildResult, WorkflowEnvBuildResult,
)
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryResumeState
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import (
    BaselineReproductionAttemptResult,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import (
    ReproductionContext,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext,
    ReproductionArtifactBinding,
    ReproductionAttemptRecord,
    ReproductionBudgetSnapshot,
    ReproductionLoopState,
    ReproductionRepairTarget,
    ReproductionResumeContext,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import validate_result_semantics
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    json_value,
    strict_json_loads,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    DocumentReader,
    prepare_baseline_call,
    read_verified,
    validate_environment_catalog,
)


def initial_reproduction_resume(
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, *,
    reproduction_context: ReproductionContext | None = None,
) -> ReproductionResumeContext:
    """Describe an immediate, unchanged handoff from the initial environment build.

    This is not a live workspace check or a restore operation. Use only when
    runtime confirms the build's handoff still applies; otherwise provide a new
    observed resume explicitly. Missing states/environment remain missing and
    outstanding checks/issues/readiness reasons remain visible. A workflow build
    retains EVERY required repo, including missing builds as explicit null rows.
    The root workspace/state describe the complete workflow checkpoint. Each
    repo retains its own environment and state selector; no anchor repo supplies
    workflow-wide execution state. Without a final whole checkpoint, each repo
    keeps its own saved endpoint and the whole-workspace capture gap stays explicit.
    A standalone atomic build is supported only for a single-repo workspace.
    """
    result_type = WorkflowEnvBuildResult if isinstance(env_build_result, WorkflowEnvBuildResult) else EnvBuildResult
    build = result_type.model_validate(env_build_result.model_dump(mode="json"))
    if reproduction_context is not None:
        context = ReproductionContext.model_validate(reproduction_context.model_dump(mode="json"))
        validate_environment_catalog(build, context,
                                     sequence_ids=[item.sequence_id for item in context.sequences])
    else:
        validate_result_semantics(build)
    if isinstance(build, WorkflowEnvBuildResult):
        repositories = build.repositories
        by_repo = {record.result.scope.repo_id: record.result for record in build.builds}
        state = build.output_state_ref
    else:
        if build.workspace is not None and len(build.workspace.repositories) != 1:
            raise ValueError("A multi-repo handoff requires the complete WorkflowEnvBuildResult.")
        repositories = [EnvRepositoryRef.model_validate({
            name: getattr(build.scope, name) for name in EnvRepositoryRef.model_fields})]
        by_repo = {build.scope.repo_id: build}
        state = None if build.output_state_ref is None else build.output_state_ref.workspace_state_ref

    sources = [] if state is None else [state]
    rows = []
    for repository in repositories:
        atomic = by_repo.get(repository.repo_id)
        if atomic is None:
            rows.append(RepositoryResumeState(repository=repository,
                state_ref=None, environment=None, source_state_refs=[], preparation_log_ref=None,
                pending_checks=["The required repository has no retained environment build result."]))
            continue
        # Preserve explicit follow-ups. A check with a disposition is already
        # represented by its open/deferred issue or was resolved during build.
        diagnosed = atomic.checks_with_disposition
        pending = [message for check in atomic.checks for message in check.result.pending_checks]
        pending.extend(f"{check.check_id}: {check.result.reason}"
                       for check in atomic.checks
                       if check.check_id not in diagnosed and check.result.status in {"fail", "unknown"})
        pending.extend(item.reason for item in atomic.readiness if item.status != "ready")
        pending.extend(f"{item.issue_id}: {item.description} {item.disposition}"
                       for item in atomic.issues if item.status != "resolved")
        if atomic.execution_status != "completed":
            pending.append(f"The repository environment build ended with {atomic.execution_status}.")
        if atomic.workspace is None:
            pending.append("The repository environment build did not bind a workspace.")
        if atomic.environment is None:
            pending.append("The repository environment build did not capture an environment.")
        current = atomic.output_state_ref
        repo_sources = [] if current is None else [current]
        if current is None:
            pending.append("The repository environment build did not capture an output state.")
        else:
            if current.workspace_state_ref not in sources:
                sources.append(current.workspace_state_ref)
            if state is None:
                pending.append("No final whole-workspace checkpoint is available; "
                               "this repo retains its own saved build endpoint reference.")
            elif current.workspace_state_ref != state:
                current = None
                pending.append("The repository output state does not match the final workflow checkpoint; "
                               "runtime must verify its state and environment before reuse.")
        rows.append(RepositoryResumeState(repository=repository, state_ref=current,
            environment=atomic.environment, source_state_refs=repo_sources,
            preparation_log_ref=None, pending_checks=list(dict.fromkeys(pending))))

    pending = [f"{row.repository.repo_id}: {message}" for row in rows for message in row.pending_checks]
    pending.extend(item.reason for item in build.readiness if item.status != "ready")
    if build.execution_status != "completed":
        pending.append(f"The environment build ended with {build.execution_status}.")
    if build.workspace is None:
        pending.append("The environment build did not bind a workspace.")
    if state is None:
        pending.append("The environment build did not capture an output workspace state.")
    resume = ReproductionResumeContext(
        workspace=build.workspace,
        state_ref=state,
        source_state_refs=sources,
        preparation_log_ref=None,
        effective_spec_sources=[],
        pending_checks=list(dict.fromkeys(pending)),
        repository_resumes=rows,
    )
    return ReproductionResumeContext.model_validate(resume.model_dump(mode="json"))


def _selection(values: Sequence[str], allowed: set[str], label: str) -> set[str]:
    if isinstance(values, (str, bytes)):
        raise TypeError(f"{label} must be a sequence of attempt IDs, not a string.")
    chosen = tuple(values)
    if any(not isinstance(key, str) or not key.strip() for key in chosen):
        raise ValueError(f"{label} requires nonempty attempt IDs.")
    if len(set(chosen)) != len(chosen) or not set(chosen) <= allowed:
        raise ValueError(f"{label} must contain unique eligible attempt IDs.")
    return set(chosen)


def connect_reproduction_history_context(
    *,
    stage_input: Mapping[str, Any],
    stage_input_ref: DocumentRef,
    reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult,
    history_index_ref: DocumentRef,
    read_document: DocumentReader,
    resume: ReproductionResumeContext,
    budget: ReproductionBudgetSnapshot,
    loop: ReproductionLoopState,
    history_attempt_ids: Sequence[str] | None = None,
    inline_history_attempt_ids: Sequence[str] = (),
    artifact_bindings: Sequence[ReproductionArtifactBinding] = (),
    repair_targets: Sequence[ReproductionRepairTarget] = (),
    attempt_request_pointers: Mapping[str, str] | None = None,
    summary: str | None = None,
) -> BaselineReproductionHistoryContext:
    """Connect the complete ended-attempt index to one new history context.

    The first call uses an already saved [] index and a caller-confirmed resume
    from initial_reproduction_resume(build, reproduction_context=context).
    A workflow resume carries independent repo states and environments, including
    missing required repos; env_build_ref continues to bind the FULL workflow
    result, not an arbitrarily selected atomic build. Subsequent calls must likewise
    supply the actual prepared resume, including any restore/merge evidence.
    No result's environment or state is silently treated as the current one.

    None selects all older records; () selects none. Latest is always retained,
    even after a timeout or rejection. Its parseable result is always inlined;
    older bodies are inlined only when explicitly selected. A corrupt/missing
    referenced document raises; it is not confused with result_ref=None.

    read_document is a caller-authorized byte reader, supplied by stage-local
    persistence. Each document read here is SHA-256 checked and cached for this
    preparation. The existing joint validator checks fixed input/context/build,
    complete index identity/order, retained results and original artifact sources.
    The reader must also resolve reproduction_context.source.report_ref;
    the Stage 4 report is read before validating retained reference availability.
    Optional request pointers locate original worker requests in saved inputs;
    their envelope shape is not guessed, nor replaced with today's request.

    This checks documents, not live workspace contents or budget measurements.
    Runtime must verify those before dispatch and persist the returned context
    as a new immutable document; an old history index/context is never rewritten.
    """
    fixed = json_value(stage_input)
    cache: dict[tuple[str, str], bytes] = {}

    def verified(reference: DocumentRef) -> bytes:
        key = (reference.ref, reference.sha256)
        if key not in cache:
            cache[key] = read_verified(reference, read_document)
        return cache[key]

    index_body = strict_json_loads(verified(history_index_ref))
    if not isinstance(index_body, list):
        raise ValueError("history_index_ref must identify the complete attempt JSON array.")
    records = [ReproductionAttemptRecord.model_validate(item) for item in index_body]
    latest = records[-1] if records else None
    older = records[:-1]
    available = {record.attempt_id for record in older}
    chosen = (available if history_attempt_ids is None else
              _selection(history_attempt_ids, available, "history_attempt_ids"))
    retained = [record for record in older if record.attempt_id in chosen]
    inline_ids = _selection(inline_history_attempt_ids, chosen, "inline_history_attempt_ids")

    def result(record: ReproductionAttemptRecord) -> BaselineReproductionAttemptResult | None:
        if record.result_ref is None:
            return None
        return BaselineReproductionAttemptResult.model_validate(
            strict_json_loads(verified(record.result_ref)))

    inline = {}
    for record in retained:
        if record.attempt_id in inline_ids:
            body = result(record)
            if body is None:
                raise ValueError(f"Cannot inline attempt {record.attempt_id!r} without a result_ref.")
            inline[record.attempt_id] = body
    latest_result = None if latest is None else result(latest)
    history = BaselineReproductionHistoryContext(
        reproduction_id=fixed["reproduction_id"],
        stage_input_id=fixed["stage_input_id"],
        stage_input_ref=stage_input_ref,
        next_attempt_index=budget.attempts_started + 1,
        context_ref=DocumentRef.model_validate(fixed["context_ref"]),
        env_build_ref=DocumentRef.model_validate(fixed["env_build_ref"]),
        history_index_ref=history_index_ref,
        latest=latest,
        latest_result=latest_result,
        history=retained,
        history_results=inline,
        resume=resume,
        artifact_bindings=list(artifact_bindings),
        repair_targets=list(repair_targets),
        budget=budget,
        loop=loop,
        summary=(summary if summary is not None else
                 f"History before attempt {budget.attempts_started + 1}: "
                 f"{len(records)} ended calls; {len(retained)} older records retained. "
                 f"Budget: {budget.dispatch_status}; loop: {loop.decision}."),
    )
    # Revalidate into detached models; callers must not mutate an existing
    # history by changing their resume/budget/binding objects after this call.
    history = BaselineReproductionHistoryContext.model_validate(history.model_dump(mode="json"))
    prepare_baseline_call(
        fixed, reproduction_context, env_build_result, history,
        read_document=verified, attempt_request_pointers=attempt_request_pointers,
    )
    return history


__all__ = ["connect_reproduction_history_context", "initial_reproduction_resume"]
