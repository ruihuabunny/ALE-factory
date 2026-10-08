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
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    json_value,
    strict_json_loads,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    DocumentReader,
    prepare_baseline_call,
    read_verified,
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
    reproduction_context identifies the anchor whose legacy singular fields are
    projected; it never selects one repo to stand in for the whole workflow.
    """
    if isinstance(env_build_result, WorkflowEnvBuildResult):
        if reproduction_context is None:
            raise ValueError("A workflow handoff requires its reproduction_context to identify the anchor repo.")
        build = WorkflowEnvBuildResult.model_validate(env_build_result.model_dump(mode="json"))
        def key(repository):
            return repository.source_id, repository.commit_sha, repository.snapshot_ref
        by_repo = {key(record.result.scope): record.result for record in build.builds}
        rows = []
        for repository in build.repositories:
            atomic = by_repo.get(key(repository))
            if atomic is None:
                rows.append(RepositoryResumeState(repository=repository, workspace=None,
                    state_ref=None, environment=None, source_state_refs=[], preparation_log_ref=None,
                    pending_checks=["The required repository has no retained environment build result."]))
            else:
                resume = initial_reproduction_resume(atomic)
                rows.append(RepositoryResumeState(repository=repository,
                    **{name: getattr(resume, name) for name in ("workspace", "state_ref", "environment",
                        "source_state_refs", "preparation_log_ref", "pending_checks")}))
        source = reproduction_context.source
        anchors = [row for row in rows if key(row.repository) == key(source)]
        if len(anchors) != 1:
            raise ValueError("Workflow environment must contain exactly one fixed anchor repository.")
        anchor = anchors[0]
        pending = [f"{row.repository.source_id}: {message}" for row in rows for message in row.pending_checks]
        pending.extend(item.reason for item in build.readiness if item.status != "ready")
        return ReproductionResumeContext(
            workspace=anchor.workspace, state_ref=anchor.state_ref, environment=anchor.environment,
            source_state_refs=list(anchor.source_state_refs), preparation_log_ref=anchor.preparation_log_ref,
            effective_spec_sources=[], pending_checks=list(dict.fromkeys(pending)), repository_resumes=rows,
        )
    build = EnvBuildResult.model_validate(env_build_result.model_dump(mode="json"))
    pending = [message for check in build.checks for message in check.result.pending_checks]
    pending.extend(item.reason for item in build.readiness if item.status != "ready")
    pending.extend(f"{item.issue_id}: {item.description} {item.disposition}"
                   for item in build.issues if item.status != "resolved")
    if build.workspace is None:
        pending.append("The environment build did not bind a workspace.")
    if build.output_state_ref is None:
        pending.append("The environment build did not capture an output workspace state.")
    if build.environment is None:
        pending.append("The environment build did not capture an environment.")
    return ReproductionResumeContext(
        workspace=build.workspace,
        state_ref=build.output_state_ref,
        environment=build.environment,
        source_state_refs=[] if build.output_state_ref is None else [build.output_state_ref],
        preparation_log_ref=None,
        effective_spec_sources=[],
        pending_checks=list(dict.fromkeys(pending)),
    )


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
    The reader must also resolve reproduction_context.source.report_ref: the
    original Stage 4 bytes are checked before validating projection fidelity.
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
