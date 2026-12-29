"""Bounded workflow scheduling for environment building and baseline reproduction.

Collection prepares each fixed input; this module pairs it with explicit repo
creation requests and dispatches the existing single-workflow entry. Runtime
configuration still belongs to src.config.config_loader. A BaselineRunOptions
allocation applies independently to every workflow, starting when its stage
begins, not while it waits in the batch queue.

Fresh jobs own a new workspace containing their complete repo catalog. Batch
does not route attempts or reinterpret scientific verdicts. Explicit resume_from
jobs continue an existing workspace through the dedicated continuation entry.
Execution completion and sequence assessments remain separate.

All records are below the supplied fresh run_dir inside PROJECT_ROOT/runs.
snapshots/*.json are immutable progress indexes; batch.json is published once
after all started workers have finished cleanup. Formal results, material-copy
catalogs and attempt registries remain owned by the single-workflow stage.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
from time import monotonic
import traceback
from typing import Any, Literal

from src.config.baseline_options import BaselineRunOptions
from src.config.config_loader import baseline_runtime_snapshot, resolve_baseline_runtime
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, snapshot_payload,
)
from src.integrations.github import GitHubClient
from src.integrations.papers import PaperClient
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl
from . import baseline_reproduction as single
from .baseline_collection import PreparedBaselineReproductionInput, repository_snapshot_roots
from .create_workspace import WorkspaceCreationRequest
from .stage_records import record_lock, require_separate, write_json


BatchStatus = Literal["completed", "partial", "failed", "cancelled"]


@dataclass(frozen=True, kw_only=True)
class BaselineBatchJob:
    """One explicit workflow declaration, not a persisted contract.

    IDs come from prepared.fixed_parameters and workspace_requests; batch never
    substitutes workflow_id, a list position or a generated ID for them.
    read_document must authorize this job's upstream documents. Shared readers
    must be thread-safe. Mutable input data is copied before workers start.
    """
    prepared: PreparedBaselineReproductionInput
    workspace_requests: Sequence[WorkspaceCreationRequest]
    verification_requirements: Mapping[str, Sequence[Mapping[str, Any]]]
    read_document: DocumentReader
    runtime_context: Mapping[str, Any] = field(default_factory=dict)
    resume_from: Path | None = None
    resume_in_place: bool = False


@dataclass(frozen=True)
class BaselineBatchResult:
    """Execution summary; completed is not a scientific pass verdict."""
    status: BatchStatus
    run_dir: Path
    batch_ref: DocumentRef
    items: tuple[dict[str, Any], ...]
    elapsed_seconds: float

    @property
    def batch_path(self) -> Path:
        return Path(self.batch_ref.ref)

    @property
    def exit_code(self) -> int:
        return 130 if self.status == "cancelled" else 0 if self.status == "completed" else 1


@dataclass(frozen=True)
class _JobOutcome:
    item: dict[str, Any]
    interruption: BaseException | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _failure(exc: BaseException) -> dict[str, Any]:
    return dict(type=type(exc).__name__, message=str(exc),
                notes=list(getattr(exc, "__notes__", ())),
                traceback="".join(traceback.format_exception(exc)))


def _identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a nonempty, trimmed string.")
    return value


def _directory_name(input_id: str) -> str:
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", input_id).strip("-")[:48] or "input"
    return f"{label}--{sha256(input_id.encode('utf-8')).hexdigest()}"


def _absolute_path(value: Path, label: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts or "\0" in str(path):
        raise ValueError(f"{label} must be an absolute POSIX path without '..'.")
    return path


def _prepare_jobs(
    jobs: Sequence[BaselineBatchJob], *, run_dir: Path, workspaces_dir: Path,
) -> tuple[tuple[BaselineBatchJob, ...], list[dict[str, Any]]]:
    """Check batch identities and cross-job path isolation before any writes.

    Single-stage validators remain authoritative for scientific and environment
    semantics. Repeated local workflow_id values are allowed across sources.
    """
    if isinstance(jobs, (str, bytes)) or not isinstance(jobs, Sequence):
        raise TypeError("jobs must be a sequence of BaselineBatchJob values.")
    if not jobs:
        raise ValueError("Provide at least one baseline workflow job.")
    prepared_jobs: list[BaselineBatchJob] = []
    items: list[dict[str, Any]] = []
    input_ids: set[str] = set()
    reproduction_ids: set[str] = set()
    workspace_ids: set[str] = set()
    source_roots: set[Path] = set()
    workspace_roots: list[Path] = []
    for job in jobs:
        if not isinstance(job, BaselineBatchJob) or not isinstance(job.prepared, PreparedBaselineReproductionInput):
            raise TypeError("Every job must contain a PreparedBaselineReproductionInput.")
        if not callable(job.read_document):
            raise TypeError("Each job requires a callable read_document.")
        if isinstance(job.workspace_requests, (str, bytes)) or not isinstance(job.workspace_requests, Sequence):
            raise TypeError("workspace_requests must be a sequence.")
        prepared, requests = deepcopy((job.prepared, tuple(job.workspace_requests)))
        source = None
        if job.resume_in_place and job.resume_from is None:
            raise ValueError("resume_in_place requires resume_from.")
        if job.resume_from is not None:
            from .resume import load_resume_source
            source = load_resume_source(job.resume_from, read_document=job.read_document)
            if source.prepared != prepared or requests:
                raise ValueError("Resume job must retain saved inputs and must not request new workspaces.")
        if source is None and (not requests or any(not isinstance(row, WorkspaceCreationRequest) for row in requests)):
            raise TypeError("workspace_requests must contain WorkspaceCreationRequest values.")
        fixed = prepared.fixed_parameters
        input_id = _identifier(fixed.get("stage_input_id"), "stage_input_id")
        reproduction_id = _identifier(fixed.get("reproduction_id"), "reproduction_id")
        workspace_id = _identifier(requests[0].workspace_id if source is None else source.workspace.workspace_id, "workspace_id")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", workspace_id):
            raise ValueError("workspace_id must be a safe directory name.")
        for value, seen, label in ((input_id, input_ids, "stage_input_id"),
                                   (reproduction_id, reproduction_ids, "reproduction_id"),
                                   (workspace_id, workspace_ids, "workspace_id")):
            if value in seen:
                raise ValueError(f"Duplicate {label}: {value!r}.")
            seen.add(value)
        context = prepared.reproduction_context
        catalog = {repo.repo_id for repo in context.repositories}
        if not catalog or len(catalog) != len(context.repositories):
            raise ValueError("Each workflow requires a nonempty, distinct repo catalog.")
        if source is None and (len(requests) != len(catalog) or {row.prepared.inspection_scope.repo_id for row in requests} != catalog):
            raise ValueError("workspace_requests must cover each fixed repo exactly once.")
        for row in requests:
            if (row.workspace_id != workspace_id or row.prepared.reproduction_context != context
                    or row.prepared.fixed_parameters != fixed):
                raise ValueError("Workspace request changes the job's fixed workflow/input binding.")
            source_roots.update(repository_snapshot_roots(row.prepared).values())
            if row.local_git_path is not None:
                source_roots.add(_absolute_path(row.local_git_path, "local_git_path"))
        source_roots.update(repository_snapshot_roots(prepared).values())
        requirements = snapshot_payload(job.verification_requirements, "verification_requirements")
        if source is None and (set(requirements) != catalog or any(not isinstance(rows, list) or
                any(not isinstance(row, dict) for row in rows) for rows in requirements.values())):
            raise ValueError("verification_requirements must map every fixed repo_id to a sequence of mappings.")
        extra = snapshot_payload(job.runtime_context, "runtime_context")
        workspace_root = workspaces_dir / workspace_id if source is None else Path(source.workspace.workspace_ref)
        if source is None and (workspace_root.exists() or workspace_root.is_symlink()):
            raise FileExistsError(f"Workflow workspace must be new: {workspace_root}")
        require_separate(workspace_root, single.PROJECT_ROOT, "Workspace/factory")
        workspace_roots.append(workspace_root)
        prepared_jobs.append(replace(job, prepared=prepared, workspace_requests=requests,
            verification_requirements=requirements, runtime_context=extra))
        items.append(dict(stage_input_id=input_id, reproduction_id=reproduction_id,
            workflow_id=context.workflow.workflow_id, workspace_id=workspace_id,
            workspace_ref=str(workspace_root), repo_ids=[repo.repo_id for repo in context.repositories],
            sequence_ids=list(fixed["sequence_ids"]), source_report_ref=context.source.report_ref.model_dump(mode="json"),
            job_dir=str(run_dir / "workflows" / _directory_name(input_id)),
            run_dir=str(source.directory if source is not None and job.resume_in_place else
                        run_dir / "workflows" / _directory_name(input_id) / "run"),
            resume_from=None if source is None else str(source.directory),
            status="pending", execution_status=None, stop_reason=None,
            result_ref=None, stage_input_ref=None, registry_ref=None, materials_ref=None, record_ref=None,
            sequence_assessments=None, plan_completion=None, error=None,
            submitted_at=None, started_at=None, finished_at=None, elapsed_seconds=None))
    # A workspace for job A must never overlap a source used by job B.
    for source_root in source_roots:
        require_separate(run_dir, source_root, "Batch records/source snapshot or local Git repository")
        for root in workspace_roots:
            require_separate(root, source_root, "Workspace/source snapshot or local Git repository")
    for i, root in enumerate(workspace_roots):
        require_separate(root, run_dir, "Workspace/batch records")
        for other in workspace_roots[:i]:
            require_separate(root, other, "Workflow workspaces")
    return tuple(prepared_jobs), items


def _run_one(
    job: BaselineBatchJob, *, item: dict[str, Any], options: BaselineRunOptions,
    workspaces_dir: Path, control: CodexRunControl,
    github_factory: Callable[[], GitHubClient] | None, paper_client_factory: Callable[[], PaperClient],
) -> _JobOutcome:
    started = monotonic()
    row = deepcopy(item)
    row.update(status="running", started_at=_now())
    interruption: BaseException | None = None
    try:
        control.raise_if_cancelled()
        with ExitStack() as clients:
            if job.resume_from is not None:
                from .resume import resume_baseline_reproduction
                result = resume_baseline_reproduction(job.resume_from, run_dir=Path(row["run_dir"]),
                    options=deepcopy(options), runtime_context=job.runtime_context,
                    read_document=job.read_document, run_control=control)
            else:
                github = None
                if any(req.local_git_path is None for req in job.workspace_requests):
                    if github_factory is None:
                        raise ValueError("GitHub sources require github_factory")
                    github = github_factory()
                    clients.callback(github.close)
                control.raise_if_cancelled()
                papers = paper_client_factory()
                clients.callback(papers.close)
                control.raise_if_cancelled()
                result = single.run_baseline_reproduction(job.prepared,
                    workspace_requests=job.workspace_requests, github=github,
                    run_dir=Path(row["run_dir"]), options=deepcopy(options),
                    verification_requirements=job.verification_requirements,
                    runtime_context=job.runtime_context, read_document=job.read_document,
                    workspaces_dir=workspaces_dir, paper_client=papers, run_control=control)
            row.update(status=result.status, execution_status=result.status, stop_reason=result.stop_reason)
            for key in ("result_ref", "stage_input_ref", "registry_ref", "materials_ref", "record_ref"):
                reference = getattr(result, key)
                row[key] = None if reference is None else reference.model_dump(mode="json")
            if result.result is not None:
                row["sequence_assessments"] = [dict(sequence_id=seq.sequence_id,
                    reproduction=seq.reproduction.status, completion=seq.completion.status)
                    for seq in result.result.sequences]
                assessment = result.result.plan_completion
                row["plan_completion"] = None if assessment is None else assessment.status
    except BaseException as exc:
        cancelled = isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit))
        row.update(status="cancelled" if cancelled else "failed", error=_failure(exc))
        if row["stop_reason"] is None:
            row["stop_reason"] = f"{type(exc).__name__}: {exc}"
        if not isinstance(exc, Exception):
            interruption = exc
    row.update(finished_at=_now(), elapsed_seconds=monotonic() - started)
    return _JobOutcome(row, interruption)


def run_baseline_reproduction_batch(
    jobs: Sequence[BaselineBatchJob], *, run_dir: Path,
    options: BaselineRunOptions, github_factory: Callable[[], GitHubClient] | None = None,
    workspaces_dir: Path | None = None, max_job_workers: int = 2,
    max_codex_processes: int = 2, run_control: CodexRunControl | None = None,
    paper_client_factory: Callable[[], PaperClient] = PaperClient,
) -> BaselineBatchResult:
    """Run independent workflows, preserving input order and actual outcomes.

    Local-only jobs do not call github_factory. Client factories may run concurrently and must
    return a NEW owned client for each started job. Batch closes those clients,
    including on failure; credentials stay in the caller's factory, never in the
    batch runtime snapshot. Readers are caller-owned and are not closed.

    max_job_workers bounds whole workflows; max_codex_processes bounds model
    processes across them. An external control supplies its existing process
    limit instead. Each job gets a child cancellation scope; batch cancellation
    does not cancel the caller's control or unrelated batches.

    A job exception does not stop siblings. Caller cancellation stops admission,
    cancels children and waits for stage cleanup before indexing their results.
    Native in-flight operations retain their own timeouts. KeyboardInterrupt and
    SystemExit are re-raised after cleanup and terminal indexing.

    completed means every job's execution completed; partial means some did;
    failed means none did, or batch infrastructure failed. Scientific assessments
    remain separate in each item. No model call, fork or clone happens on import.
    """
    options = resolve_baseline_runtime(options)
    for label, value in (("max_job_workers", max_job_workers), ("max_codex_processes", max_codex_processes)):
        if type(value) is not int or value < 1:
            raise ValueError(f"{label} must be a positive integer.")
    if run_control is not None and not isinstance(run_control, CodexRunControl):
        raise TypeError("run_control must be a CodexRunControl.")
    if (github_factory is not None and not callable(github_factory)) or not callable(paper_client_factory):
        raise TypeError("Client factories must be callable.")
    directory = _absolute_path(run_dir, "run_dir")
    runs_root = single.RUNS_ROOT
    if (directory == runs_root or not directory.is_relative_to(runs_root)
            or directory.resolve() == runs_root.resolve()
            or not directory.resolve().is_relative_to(runs_root.resolve())):
        raise ValueError(f"run_dir must be a fresh child of {runs_root}.")
    if directory.exists() or directory.is_symlink():
        raise FileExistsError(f"Batch run_dir must be new: {directory}")
    container = _absolute_path(single.PROJECT_ROOT.parent / "ALE-factory-workspaces" / "workspaces"
                               if workspaces_dir is None else workspaces_dir, "workspaces_dir")
    prepared, items = _prepare_jobs(jobs, run_dir=directory, workspaces_dir=container)
    control = (run_control if run_control is not None else CodexRunControl(max_codex_processes)).child()
    # Reserve a new directory without following links or overwriting prior runs.
    directory.parent.mkdir(parents=True, exist_ok=True)
    with record_lock(directory.parent, timeout_s=options.lock_timeout_s) as fd:
        os.mkdir(directory.name, mode=0o700, dir_fd=fd)
        os.fsync(fd)
    with record_lock(directory, timeout_s=options.lock_timeout_s) as fd:
        for name in ("workflows", "snapshots", "items"):
            os.mkdir(name, mode=0o700, dir_fd=fd)
        os.fsync(fd)
    # The single-stage entry briefly locks run_dir.parent with no wait. Give
    # each job its own parent so concurrent stage reservations never contend.
    with record_lock(directory / "workflows", timeout_s=options.lock_timeout_s) as fd:
        for row in items:
            os.mkdir(Path(row["job_dir"]).name, mode=0o700, dir_fd=fd)
        os.fsync(fd)
    started = monotonic()
    record: dict[str, Any] = dict(stage="env_building_and_baseline_reproduction",
        run_dir=str(directory), started_at=_now(), total=len(items),
        runtime=baseline_runtime_snapshot(options), workspaces_dir=str(container),
        max_job_workers=max_job_workers,
        max_codex_processes=max_codex_processes if run_control is None else None,
        process_limit_source="batch" if run_control is None else "external_run_control")
    snapshot_index = 0

    def save(status: str, *, terminal: bool = False) -> DocumentRef:
        nonlocal snapshot_index
        record.update(status=status, elapsed_seconds=monotonic() - started,
            counts=dict(Counter(row["status"] for row in items)), items=items,
            published_results=sum(row["result_ref"] is not None for row in items), updated_at=_now())
        path = directory / "batch.json" if terminal else directory / "snapshots" / f"batch-{snapshot_index:06d}.json"
        reference = write_json(path, record, record_root=directory)
        snapshot_index += 1
        return reference

    executor: ThreadPoolExecutor | None = None
    futures: dict[Future[_JobOutcome], int] = {}
    next_job = 0
    cancelled = False
    interruption: BaseException | None = None
    batch_ref: DocumentRef | None = None

    def collect(future: Future[_JobOutcome], index: int) -> None:
        job_interruption: BaseException | None = None
        if future.cancelled():
            items[index].update(status="cancelled", stop_reason="Batch cancelled before job start.", finished_at=_now())
        else:
            outcome = future.result()
            items[index] = outcome.item
            job_interruption = outcome.interruption
        write_json(directory / "items" / f"{_directory_name(items[index]['stage_input_id'])}.json",
                   items[index], record_root=directory)
        if job_interruption is not None:
            raise job_interruption

    try:
        save("running")
        control.raise_if_cancelled()
        executor = ThreadPoolExecutor(max_workers=min(max_job_workers, len(items)), thread_name_prefix="baseline")
        while futures or next_job < len(items):
            control.raise_if_cancelled()
            submitted = False
            while next_job < len(items) and len(futures) < max_job_workers:
                control.raise_if_cancelled()
                index = next_job
                items[index].update(status="running", submitted_at=_now())
                future = executor.submit(_run_one, prepared[index], item=deepcopy(items[index]), options=options,
                    workspaces_dir=container, control=control.child(), github_factory=github_factory,
                    paper_client_factory=paper_client_factory)
                futures[future] = index
                next_job += 1
                submitted = True
            if submitted:
                save("running")
            done, _ = wait(futures, timeout=0.2, return_when=FIRST_COMPLETED)
            for future in done:
                collect(future, futures.pop(future))
            if done:
                save("running")
    except BaseException as exc:
        cancelled = isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit))
        interruption = None if isinstance(exc, CodexRunCancelled) else exc
        record["error"] = _failure(exc)
        control.cancel()
        for future in futures:
            future.cancel()
    finally:
        if executor is not None:
            while True:
                try:
                    executor.shutdown(wait=True, cancel_futures=True)
                    break
                except KeyboardInterrupt as exc:
                    cancelled = True
                    interruption = interruption or exc
                    record.setdefault("error", _failure(exc))
                    control.cancel()
        for future, index in futures.items():
            try:
                collect(future, index)
            except BaseException as exc:
                # Keep a returned stage result even if its item index cannot be
                # written. The terminal batch index still attempts publication.
                interruption = interruption or exc
                record.setdefault("error", _failure(exc))
                if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                    cancelled = True
        for row in items:
            if row["status"] in {"pending", "running"}:
                row.update(status="cancelled", stop_reason="Batch stopped before this job completed.", finished_at=_now())
        if interruption is None:
            try:
                control.raise_if_cancelled()
            except CodexRunCancelled:
                cancelled = True
        statuses = {row["status"] for row in items}
        status: BatchStatus = ("cancelled" if cancelled else "failed" if interruption is not None else
            "completed" if statuses == {"completed"} else "partial" if "completed" in statuses else "failed")
        record["finished_at"] = _now()
        try:
            batch_ref = save(status, terminal=True)
        except BaseException as exc:
            if interruption is None:
                exc.add_note(f"Baseline batch artifacts: {directory}")
                raise
            interruption.add_note(f"Could not publish terminal batch index: {type(exc).__name__}: {exc}")
    if interruption is not None:
        interruption.add_note(f"Baseline batch artifacts: {directory}")
        raise interruption
    assert batch_ref is not None
    return BaselineBatchResult(status, directory, batch_ref, tuple(deepcopy(items)), record["elapsed_seconds"])


__all__ = ["BaselineBatchJob", "BaselineBatchResult", "run_baseline_reproduction_batch"]
