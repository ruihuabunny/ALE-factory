"""Explicit continuation of a completed attempt boundary in its live workspace.

A new allocation owns the continuation, optionally inside the original run.
Existing environments, clones, fixed input, attempt identities and records are retained. No
GitHub clients, environment builds, reset or automatic request replay occur.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4

from src.config.baseline_options import BaselineRunOptions
from src.config.config_loader import baseline_runtime_snapshot, resolve_baseline_runtime
from src.contracts.models.env_building_and_baseline_reproduction.env_build import BuiltEnvironment, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope
from src.contracts.models.env_building_and_baseline_reproduction.git_capture import GitCaptureRequest
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionResumeContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryResumeState
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import DocumentReader
from src.contracts.validation.env_building_and_baseline_reproduction.run import read_verified
from src.runtime.codex_runner import CodexRunControl
from . import baseline_reproduction as stage, registry
from .baseline_collection import PreparedBaselineReproductionInput, repository_snapshot_roots
from .git_checkpoints import GitCheckpointStore
from .git_capture import collect_git_state
from .connect_reproduction_history_context import initial_reproduction_resume
from .stage_records import local_reader, record_lock, require_separate, workspace_exclusive, write_bytes, write_json


def publish_json_index(path: Path, value: object, *, record_root: Path) -> DocumentRef:
    """Atomically update a current index after its old bytes have been retained."""
    temporary = path.with_name(f".index-{uuid4().hex}.json")
    reference = write_json(temporary, value, record_root=record_root)
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.replace(temporary.name, path.name, src_dir_fd=fd, dst_dir_fd=fd)
        os.fsync(fd)
    finally:
        os.close(fd)
        temporary.unlink(missing_ok=True)
    return DocumentRef(ref=str(path), sha256=reference.sha256)


@dataclass(frozen=True)
class BaselineResumeSource:
    directory: Path
    prepared: PreparedBaselineReproductionInput
    workspace: WorkspaceRef
    registry_ref: DocumentRef
    metadata: dict[str, Any]
    read_document: DocumentReader
    resume: ReproductionResumeContext


def load_resume_source(run_dir: Path, *, read_document: DocumentReader) -> BaselineResumeSource:
    """Read-only preflight; never infer an ended attempt from orphan output files."""
    directory = Path(run_dir)
    if directory.name == "run.json":
        directory = directory.parent
    if not directory.is_absolute() or not directory.is_relative_to(stage.RUNS_ROOT):
        raise ValueError(f"Resume source must be below {stage.RUNS_ROOT}")
    own = local_reader(directory)
    metadata = json.loads(read_verified(stage._reference(directory / "run.json"), own))
    if list(directory.glob("sandbox*/quarantine-*.json")):
        raise ValueError("Previous sandbox cleanup is unconfirmed; reconcile it before resuming.")
    if (directory / "continuation_target.json").exists():
        target = json.loads((directory / "continuation_target.json").read_bytes())
        raise ValueError(f"This run was already continued; resume its successor: {target['run_dir']}")
    reader = stage.baseline_document_reader(directory,
        materials_ref=DocumentRef.model_validate(metadata["materials_ref"]), read_document=read_document)
    registry_dir = (Path(metadata["registry_ref"]["ref"]).parent.parent
                    if metadata.get("registry_ref") else directory / "registry")
    head = registry.load_registry(registry_dir, read_document=reader)
    snapshot = registry.read_registry(head, read_document=reader)
    _, records = registry.read_attempt_history(head, read_document=reader)
    registration = json.loads(read_verified(DocumentRef.model_validate(snapshot["registration_ref"]), reader))
    fixed = json.loads(read_verified(DocumentRef.model_validate(registration["stage_input_ref"]), reader))
    context = ReproductionContext.model_validate_json(read_verified(DocumentRef.model_validate(fixed["context_ref"]), reader))
    build = WorkflowEnvBuildResult.model_validate_json(read_verified(DocumentRef.model_validate(fixed["env_build_ref"]), reader))
    workspace = WorkspaceRef.model_validate(registration["workspace"])
    root = Path(workspace.workspace_ref)
    require_separate(root, stage.PROJECT_ROOT, "Workspace/factory")
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"Original workspace is unavailable: {root}")
    for repo in workspace.repositories:
        if not (root / repo.repo_path / ".git").exists():
            raise ValueError(f"Original repository is unavailable: {root / repo.repo_path}")
    preparation = json.loads(read_verified(stage._reference(directory / "preparation.json"), reader))
    prepared = PreparedBaselineReproductionInput(
        ReproducibilityReport.model_validate_json(read_verified(context.source.report_ref, reader)), context,
        {key: value for key, value in fixed.items() if key not in {"context_ref", "env_build_ref"}},
        EnvInspectionScope(**context.repositories[0].model_dump(mode="json"), workflow=context.workflow,
            sequence_ids=[binding.sequence_id for binding in context.sequence_repository_bindings
                if any(repo.repo_id == context.repositories[0].repo_id for repo in binding.repositories)],
            inspection_scope="Resume the existing workflow environment."),
        Path(context.repositories[0].snapshot_ref), preparation["source_materials"],
        tuple(preparation.get("preparation_gaps", [])))
    if metadata.get("resume") is not None:
        resume = ReproductionResumeContext.model_validate(metadata["resume"])
    else:
        # Older runs save the post-operation resume in their terminal history.
        # Only a history covering the entire committed attempt array is usable.
        history = None
        for file in sorted((directory / "events").glob("*-history.json"), reverse=True):
            candidate = json.loads(read_verified(stage._reference(file), reader))
            if candidate.get("budget", {}).get("attempts_started") == len(records):
                history = candidate
                break
        if history is not None:
            resume = ReproductionResumeContext.model_validate(history["resume"])
        else:
            if not records:
                resume = initial_reproduction_resume(build, reproduction_context=context)
                return BaselineResumeSource(directory, prepared, workspace, head, metadata, reader, resume)
            rows = records[-1].repository_states
            state = records[-1].output_state_ref if records else build.output_state_ref
            resume = ReproductionResumeContext(workspace=workspace, state_ref=state,
                source_state_refs=[] if state is None else [state], preparation_log_ref=None,
                effective_spec_sources=[], pending_checks=["Reobserve the live workspace before continuing."],
                repository_resumes=[RepositoryResumeState(repository=row.repository,
                    state_ref=row.output_state_ref, environment=row.environment,
                    source_state_refs=[] if row.output_state_ref is None else [row.output_state_ref],
                    preparation_log_ref=None, pending_checks=row.capture_gaps) for row in rows])
    if resume.workspace != workspace:
        raise ValueError("Saved resume belongs to a different workspace.")
    return BaselineResumeSource(directory, prepared, workspace, head, metadata, reader, resume)


def _prepare_continuation(run: stage._BaselineRun, source: BaselineResumeSource) -> None:
    assert run.workspace is not None and run.session is not None
    # Recheck after acquiring the shared workspace lock, before claiming a new
    # branch of history or touching Git.
    source_registry_dir = Path(source.registry_ref.ref).parent.parent
    if registry.load_registry(source_registry_dir, read_document=source.read_document) != source.registry_ref:
        raise ValueError("Source registry advanced; reload the continuation source.")
    if (source.directory / "continuation_target.json").exists():
        raise ValueError("Source run was already continued; use its successor.")
    snapshot = registry.read_registry(source.registry_ref, read_document=source.read_document)
    registration = json.loads(read_verified(DocumentRef.model_validate(snapshot["registration_ref"]), source.read_document))
    run.fixed_ref = DocumentRef.model_validate(registration["stage_input_ref"])
    run.fixed = json.loads(read_verified(run.fixed_ref, source.read_document))
    run.context_ref = DocumentRef.model_validate(run.fixed["context_ref"])
    run.build = WorkflowEnvBuildResult.model_validate_json(read_verified(DocumentRef.model_validate(run.fixed["env_build_ref"]), source.read_document))
    _, run.records = registry.read_attempt_history(source.registry_ref, read_document=source.read_document)
    run.attempt_offset = len(run.records)
    run.constraints_ref = run.save("constraints.json", dict(allocation=baseline_runtime_snapshot(run.options),
        inherited_attempt_count=run.attempt_offset, total_attempt_limit=run.attempt_offset + run.options.attempt_limit,
        source_registry_ref=source.registry_ref, prior_constraints_ref=registration["constraints_ref"],
        budget_policy="Explicit continuation grants this allocation in addition to retained history; loop counters restart."))
    run.save("preparation.json", dict(fixed_parameters=run.prepared.fixed_parameters,
        context_ref=run.context_ref, source_materials=run.prepared.source_materials,
        preparation_gaps=run.prepared.preparation_gaps, constraints_ref=run.constraints_ref))
    continuation_ref = run.save("continuation.json", dict(source_run_dir=str(source.directory), source_registry_ref=source.registry_ref,
        previous_result_ref=source.metadata.get("result_ref"), next_attempt_index=run.attempt_offset + 1))
    # Inline the caller's new allocation: the read-only router cannot discover
    # this lifecycle transition by opening continuation/constraints references.
    run.extra["explicit_resume"] = dict(
        requested_by="caller", mode="explicit_continuation",
        continuation_ref=continuation_ref.model_dump(mode="json"),
        constraints_ref=run.constraints_ref.model_dump(mode="json"),
        inherited_attempt_count=run.attempt_offset,
        additional_attempt_limit=run.options.attempt_limit,
        first_new_attempt_index=run.attempt_offset + 1,
        routing_policy=(
            "The caller explicitly resumed this workflow with a new execution allocation. "
            "This is an authorized continuation, not an automatic internal repair loop after a final report. "
            "Use the CURRENT history.budget, history.loop and resume state to decide whether to dispatch. "
            "Earlier stop/finalise decisions, final reports, budget exhaustion and no-progress/repetition "
            "conclusions describe the previous allocation; they do not by themselves stop this one. "
            "Do not recompute current loop counters from inherited summaries or treat historical attempts "
            "as consuming this allocation's additional attempt allowance. "
            "When current dispatch_status is available and loop.decision is continue, reassess unfinished "
            "fixed goals and dispatch a bounded worker if actionable work remains. Reuse applicable "
            "completed evidence; do not replay completed work or old Git requests just because of resume. "
            "Resume does not prove that network, licensing, data or other external blockers were repaired. "
            "Use any explicitly supplied current changes to reassess those blockers; if they still block "
            "all authorized work, or current stage control requires stopping/reconciliation, stop with "
            "that CURRENT concrete reason. Do not invent changed conditions, relax acceptance criteria "
            "or force a worker when no useful authorized action is available."))
    # Carry archived versions forward, including Git-version markers. Live files
    # may have evolved since those historical observations.
    catalog = json.loads(read_verified(DocumentRef.model_validate(source.metadata["materials_ref"]), source.read_document))
    for row in catalog["copies"]:
        old = DocumentRef.model_validate(row["source"])
        stored = DocumentRef.model_validate(row["stored"])
        destination = run.directory / "materials" / stored.sha256
        if not destination.exists():
            write_bytes(destination, read_verified(stored, source.read_document), record_root=run.directory)
        run.copies[(old.ref, old.sha256)] = stage._reference(destination)
        if row.get("git_version"):
            run.inherited_git_bindings[(old.ref, old.sha256)] = row["git_version"]
    run.save_materials()
    run.head = registry.continue_registry(run.registry_directory, source_ref=source.registry_ref,
        constraints_ref=run.constraints_ref, read_document=run.read)
    for value in snapshot["workspace_states"]:
        state = WorkspaceStateRef.model_validate(value)
        run.states[(state.workspace_id, state.state_id)] = state
        suffix = state.state_id.rsplit(":state:", 1)
        if len(suffix) == 2 and suffix[-1].isdigit():
            run.capture_count = max(run.capture_count, int(suffix[-1]))
    for value in snapshot["starts"]:
        start = json.loads(read_verified(DocumentRef.model_validate(value), source.read_document))
        run.request_pointers[start["attempt_id"]] = start["request_pointer"]
    run.git_operation_batch_refs = [DocumentRef.model_validate(row) for row in source.metadata.get("git_operation_batch_refs", [])]
    run.git_operation_followup_refs = [DocumentRef.model_validate(row) for row in source.metadata.get("git_operation_followup_refs", [])]
    run.git_operation_results_ref = run.git_operation_batch_refs[-1] if run.git_operation_batch_refs else None
    run.progress = set(source.metadata.get("progress_keys", []))
    # Do not claim the old capture is current if observation now fails.
    prior = source.resume
    run.resume = prior.model_copy(update=dict(state_ref=None, repository_resumes=[
        row.model_copy(update=dict(state_ref=None)) for row in prior.repository_resumes]))
    stored_envs = source.metadata.get("boundary_environments", {})
    initial_envs = {row.result.scope.repo_id: row.result.environment for row in run.build.builds}
    prior_rows = {row.repository.repo_id: row for row in prior.repository_resumes}
    pending = list(prior.pending_checks)
    environments = {}
    for repo in run.context.repositories:
        row = prior_rows.get(repo.repo_id)
        environment = (BuiltEnvironment.model_validate(stored_envs[repo.repo_id])
            if stored_envs.get(repo.repo_id) else row.environment if row and isinstance(row.environment, BuiltEnvironment)
            else initial_envs.get(repo.repo_id))
        environments[repo.repo_id] = None if environment is None else environment.model_copy(deep=True)
        if environment is None:
            pending.append(f"{repo.repo_id}: no retained environment declaration is available.")
    run.boundary_environments = environments
    if run.directory != source.directory:
        write_json(source.directory / "continuation_target.json", dict(run_dir=str(run.directory)), record_root=source.directory)
    with workspace_exclusive(run.session, timeout_s=run.lock_timeout()) as access:
        run.checkpoints = GitCheckpointStore(run.workspace, run.allocation_directory / "git_checkpoints",
            sandbox=run.sandbox, timeout_s=run.options.capture_timeout_s)
        capture = collect_git_state(GitCaptureRequest(capture_id="resume", phase="resume",
            workspace_id=run.workspace.workspace_id, input_state_ref=prior.state_ref),
            output_dir=run.allocation_directory / "resume-capture", record_root=run.directory,
            checkpoint=lambda: run.checkpoints.capture(access,
                context=dict(role="resume", source_registry_ref=source.registry_ref.model_dump(mode="json"))),
            capture_state=lambda: run.capture(access, environments, prior.state_ref, register=False),
            register=run.register_capture, read_document=run.read)
    run.events.append(capture.result_ref)
    state = capture.result.state_ref
    recoverable = run.update_capture_feedback(capture, role="resume")
    if state is None:
        pending.extend(f"Resume {item.step} failed ({item.error_type}): {item.error}"
                       for item in capture.result.diagnostics)
        pending.append("Current workspace capture is unavailable; retain prior refs as history and recover at the next writable boundary.")
    receipt = run.event("resume-workspace", dict(source_run_dir=str(source.directory), state_ref=state,
        capture_ref=capture.result_ref, git_checkpoint_ref=capture.result.git_checkpoint_ref,
        note="Live files and repo environments retained; no prior Git requests replayed.", pending_checks=pending))
    run.resume = prior.model_copy(update=dict(state_ref=state, preparation_log_ref=receipt, pending_checks=pending,
        repository_resumes=[RepositoryResumeState(repository=repo,
            state_ref=None if state is None else RepositoryStateRef(workspace_state_ref=state, repo_id=repo.repo_id),
            environment=environments[repo.repo_id] or (prior_rows[repo.repo_id].environment if repo.repo_id in prior_rows else None),
            source_state_refs=[] if repo.repo_id not in prior_rows or prior_rows[repo.repo_id].state_ref is None else [prior_rows[repo.repo_id].state_ref],
            preparation_log_ref=receipt, pending_checks=pending + ([] if repo.repo_id not in prior_rows else prior_rows[repo.repo_id].pending_checks))
            for repo in run.context.repositories]))
    if state is None and not recoverable:
        if capture.error is not None:
            raise capture.error
        raise ValueError(f"Continuation capture could not be recovered; see {capture.result_ref.ref}")
    run.status, run.stop_reason = "completed", "Explicit continuation from the previous attempt boundary."


def resume_baseline_reproduction(
    source_run_dir: Path, *, run_dir: Path, options: BaselineRunOptions,
    runtime_context: Mapping[str, Any], read_document: DocumentReader,
    run_control: CodexRunControl | None = None,
) -> stage.BaselineReproductionRun:
    """Use the original run when run_dir equals source_run_dir; append logs/history."""
    directory = Path(run_dir)
    if (not directory.is_absolute() or ".." in directory.parts
            or directory == stage.RUNS_ROOT or not directory.is_relative_to(stage.RUNS_ROOT)):
        raise ValueError(f"run_dir must be below {stage.RUNS_ROOT}")
    original = Path(source_run_dir)
    if original.name == "run.json":
        original = original.parent
    in_place = directory == original
    # Hold the original run lock through publication; a waiting resume reloads
    # the latest registry/materials instead of using a stale terminal boundary.
    with record_lock(directory, timeout_s=options.lock_timeout_s) if in_place else nullcontext():
        source = load_resume_source(source_run_dir, read_document=read_document)
        return _resume(source, directory=directory, options=options, runtime_context=runtime_context,
            run_control=run_control, in_place=in_place)


def _resume(source: BaselineResumeSource, *, directory: Path, options: BaselineRunOptions,
            runtime_context: Mapping[str, Any], run_control: CodexRunControl | None,
            in_place: bool) -> stage.BaselineReproductionRun:
    if not in_place:
        require_separate(directory, source.directory, "Continuation/source records")
    require_separate(directory, Path(source.workspace.workspace_ref), "Continuation/workspace")
    for snapshot in repository_snapshot_roots(source.prepared).values():
        require_separate(directory, snapshot, "Continuation/source snapshot")
    if not in_place:
        directory.parent.mkdir(parents=True, exist_ok=True)
        with record_lock(directory.parent) as fd:
            os.mkdir(directory.name, 0o700, dir_fd=fd)
            os.fsync(fd)
        with record_lock(directory) as fd:
            for name in ("events", "states", "materials", "calls", "attempts"):
                os.mkdir(name, 0o700, dir_fd=fd)
            os.fsync(fd)
    run = stage._BaselineRun(source.prepared, run_dir=directory, options=resolve_baseline_runtime(options),
        runtime_context=runtime_context, read_document=source.read_document, run_control=run_control)
    run.workspace = source.workspace
    if in_place:
        run.allocation_directory = directory / "resumes" / uuid4().hex
        run.allocation_directory.mkdir(parents=True)
        run.registry_directory = run.allocation_directory / "registry"
        write_json(run.allocation_directory / "previous-run.json", source.metadata, record_root=directory)
        run.counter = max((int(file.name.split("-", 1)[0]) for file in
            (directory / "events").glob("[0-9]*-*.json")), default=0)
        run.router_offset = max((int(file.name.removeprefix("route-")) for file in
            (directory / "calls").glob("route-[0-9]*") if file.name.removeprefix("route-").isdigit()), default=0)
        run.capture_count = max((int(file.name) for file in
            (directory / "states").iterdir() if file.name.isdigit()), default=0)
        run.events = [DocumentRef.model_validate(value) for value in source.metadata.get("events", [])]
        run.prior_runtime_paths = set(directory.rglob("codex-*/run.json"))
    result = stage._execute_baseline_run(run, prepare_run=lambda: _prepare_continuation(run, source))
    if in_place and run.head is not None and result.record_ref is not None:
        publish_json_index(directory / "run.json", json.loads(Path(result.record_ref.ref).read_bytes()), record_root=directory)
    return result
