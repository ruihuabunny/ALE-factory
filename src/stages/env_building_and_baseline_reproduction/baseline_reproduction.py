"""One workflow: serial preparation, bounded attempts and finalisation.

Configuration loading/resolution lives in src.config.config_loader; semantic
result gates live in contracts.validation.env_building_and_baseline_reproduction.
This entry only orchestrates supplied inputs, calls, locks, budgets and records.
Collection and batch scheduling belong to callers. The owning
WorkspaceSession spans this run; worker access declares complete repo read/write
sets, and whole-workspace captures follow release of worker access. These are
cooperative scheduling locks, not operating-system read isolation.

One worker dispatch is one Attempt, including invalid/cancelled calls. Router
and finaliser calls have independent limits and share the original time budget.
Raw responses survive rejection. Only the existing endpoint binder may assemble
a candidate; only independently validated final results are published.

All new records use fresh paths below PROJECT_ROOT/runs. Mutable workspace
DocumentRefs are archived by (original ref, hash); materials_ref records their
copies. Use baseline_document_reader to consume these saved results. No config
file, source snapshot, remote branch or existing workspace is modified on import.
"""
from __future__ import annotations

from contextlib import nullcontext

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from threading import Timer
import time
from typing import Any, Literal, TypeVar, cast
from uuid import uuid4

from pydantic import BaseModel

from src.agents import env_building_and_baseline_reproduction as agents
from src.config.baseline_options import (
    BaselineAgentOptions as BaselineAgentOptions, BaselineCallArguments,
    BaselineRunOptions as BaselineRunOptions, WORKER_ACTIONS as WORKER_ACTIONS,
)
from src.config.config_loader import baseline_runtime_snapshot, resolve_baseline_runtime
from src.contracts.models.env_building_and_baseline_reproduction.agent_context import BaselineAgentContext
from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.env_build import BuiltEnvironment, EnvBuildResult, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.git_operations import GitMergeRequest, GitOperationResult, GitResetRequest
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import (
    BaselineExecutionStatus, ReproductionArtifact, ReproductionRecordRef,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptDiagnostic, ReproductionAttemptRecord,
    ReproductionBudgetCounter, ReproductionBudgetSnapshot, ReproductionLoopState,
    ReproductionRepairTarget, ReproductionResumeContext,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState, RepositoryResumeState
from src.contracts.models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.agent_context import prepare_agent_context
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, WorkerAction, json_value, snapshot_payload, strict_json_loads, match_bindings, unique_ids,
)
from src.contracts.validation.env_building_and_baseline_reproduction.baseline_results import (
    make_baseline_attempt_validator, make_baseline_routing_validator,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    prepare_routing_call, prepare_worker_call, read_verified,
)
from src.integrations.github import GitHubClient
from src.integrations.papers import PaperClient
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl, CodexRunError
from . import attempt_history, registry, workspace_state
from .baseline_collection import PROJECT_ROOT, PreparedBaselineReproductionInput, repository_snapshot_roots, select_repository_input
from .build_repo_env import RepositoryEnvironmentRequest, WorkflowEnvironmentRun, build_workflow_env
from .connect_baseline_environment import connect_baseline_environment, make_reproduction_runtime_context
from .create_workspace import WorkspaceCreationRequest, WorkspaceCreationRun, create_workspaces
from .finalise import BaselineFinalisationRun, finalise_baseline
from .stage_records import (
    WorkspaceAccess, WorkspaceSession, local_reader, record_lock,
    repository_access, require_separate, workspace_exclusive, workspace_session, write_bytes, write_json,
)

RUNS_ROOT = PROJECT_ROOT / "runs"
T = TypeVar("T")

from src.sandbox.runner import SandboxCleanupError
from .sandbox_execution import WorkflowSandbox, call_agent
from .git_checkpoints import GitCheckpointStore
from .git_capture import GitCaptureRun, collect_git_state
from src.contracts.validation.env_building_and_baseline_reproduction.git_capture import can_recover_git_capture
from .git_operation_history import git_operation_history_context, prepare_git_operation_followups
from src.contracts.models.env_building_and_baseline_reproduction.git_capture import GitCaptureRequest
from src.contracts.validation.env_building_and_baseline_reproduction.common import GitDocumentBytes
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import (
    environment_history_reference, read_nonempty_reference,
)
from .agent_boundary import AgentCallOutcome, AgentBoundaryCaptureError

@dataclass(frozen=True)
class BaselineReproductionRun:
    """Runtime outcome; a saved report does not itself mean scientific pass."""
    status: BaselineExecutionStatus
    stop_reason: str
    result: BaselineReproductionResult | None
    result_ref: DocumentRef | None
    stage_input_ref: DocumentRef | None
    registry_ref: DocumentRef | None
    materials_ref: DocumentRef
    record_ref: DocumentRef
    run_dir: Path


@dataclass(frozen=True)
class _Call:
    result: Any
    error: BaseException | None
    raw_output: bytes | None
    record_ref: DocumentRef
    error_ref: DocumentRef | None
    status: BaselineExecutionStatus


class _ModelBudgetUnavailable(RuntimeError):
    """No model call is admitted; scientific completion remains undecided."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _reference(path: Path) -> DocumentRef:
    raw = local_reader(path.parent)(DocumentRef(ref=str(path), sha256="0" * 64))
    return DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())


def _diagnostic(error: BaseException) -> dict[str, Any]:
    chain, seen = [], set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        row: dict[str, Any] = dict(type=type(current).__name__, message=str(current))
        if isinstance(current, CodexRunError):
            row.update(kind=current.kind, attempt_dir=str(current.attempt_dir))
        issues = getattr(current, "issues", None)
        if issues is not None:
            row["issues"] = [dict(code=item.code, path=item.path, message=item.message) for item in issues]
        chain.append(row)
        current = current.__cause__ or current.__context__
    return dict(chain=chain)


def baseline_document_reader(
    run_dir: Path, *, materials_ref: DocumentRef, read_document: DocumentReader,
    _ancestors: frozenset[Path] = frozenset(),
) -> DocumentReader:
    """Resolve original workspace identities through verified saved copies.

    Copy catalogs record observed bytes. Declared hashes need not match those
    bytes; callers needing integrity checks use read_verified explicitly.
    Caller authorises this directory and external fixed input reader.
    """
    root = Path(run_dir)
    if root in _ancestors:
        raise ValueError("Cyclic baseline continuation lineage.")
    own = local_reader(root)
    lineage = root / "continuation.json"
    if lineage.is_file():
        source = Path(strict_json_loads(own(_reference(lineage)))["source_run_dir"])
        if not source.is_absolute() or not source.is_relative_to(RUNS_ROOT):
            raise ValueError("Continuation source is outside stage records.")
        metadata = strict_json_loads(local_reader(source)(_reference(source / "run.json")))
        read_document = baseline_document_reader(source,
            materials_ref=DocumentRef.model_validate(metadata["materials_ref"]), read_document=read_document,
            _ancestors=_ancestors | {root})
    catalog = strict_json_loads(read_verified(materials_ref, own))
    if not isinstance(catalog, dict) or catalog.get("kind") != "baseline_material_copies":
        raise ValueError("Invalid baseline material-copy catalog.")
    aliases: dict[tuple[str, str], DocumentRef] = {}
    git_versions: set[tuple[str, str]] = set()
    for row in catalog["copies"]:
        source, stored = DocumentRef.model_validate(row["source"]), DocumentRef.model_validate(row["stored"])
        if not Path(stored.ref).is_relative_to(root):
            raise ValueError("Material copy is outside the owning run directory.")
        key = (source.ref, source.sha256)
        if key in aliases and aliases[key] != stored:
            raise ValueError("Conflicting material copy binding.")
        aliases[key] = stored
        if row.get("git_version"):
            git_versions.add(key)
            git_versions.add((stored.ref, stored.sha256))

    def reader(reference: DocumentRef) -> bytes:
        copied = aliases.get((reference.ref, reference.sha256))
        if copied is not None:
            raw = read_verified(copied, own)
            return GitDocumentBytes(raw) if (reference.ref, reference.sha256) in git_versions else raw
        if Path(reference.ref).is_absolute() and Path(reference.ref).is_relative_to(root):
            if (reference.ref, reference.sha256) in git_versions:
                return GitDocumentBytes(read_verified(reference, own))
            return own(reference)
        return read_document(reference)

    return reader


class _BaselineRun:
    def __init__(self, prepared: PreparedBaselineReproductionInput, *, run_dir: Path,
                 options: BaselineRunOptions, runtime_context: Mapping[str, Any],
                 read_document: DocumentReader, run_control: CodexRunControl | None) -> None:
        self.prepared, self.context = deepcopy(prepared), deepcopy(prepared.reproduction_context)
        self.directory, self.options = Path(run_dir), deepcopy(options)
        self.allocation_directory = self.directory
        self.registry_directory = self.directory / "registry"
        self.router_offset = 0
        self.prior_runtime_paths: set[Path] = set()
        self.extra, self.external_reader = snapshot_payload(runtime_context, "runtime_context"), read_document
        self.control = (run_control if run_control is not None else CodexRunControl(1)).child(
            before_start=self.check_model_budget, max_concurrent=options.max_codex_per_workflow)
        self.started = time.monotonic()
        self.deadline = self.started + options.total_timeout_s
        self.worker_deadline = self.deadline - options.finalise_reserve_s
        self.workspace: WorkspaceRef | None = None
        self.session: WorkspaceSession | None = None
        self.sandbox: WorkflowSandbox | None = None
        self.checkpoints: GitCheckpointStore | None = None
        self.head: DocumentRef | None = None
        self.fixed_ref: DocumentRef | None = None
        self.fixed: dict[str, Any] = {}
        self.build: WorkflowEnvBuildResult | None = None
        self.resume: ReproductionResumeContext | None = None
        self.environment_run: WorkflowEnvironmentRun | None = None
        self.creation: WorkspaceCreationRun | None = None
        self.context_ref: DocumentRef | None = None
        self.constraints_ref: DocumentRef | None = None
        self.materials_ref: DocumentRef | None = None
        self.copies: dict[tuple[str, str], DocumentRef] = {}
        self.inherited_git_bindings: dict[tuple[str, str], Any] = {}
        self.attempt_offset = 0
        self.states: dict[tuple[str, str], WorkspaceStateRef] = {}
        self.events: list[DocumentRef] = []
        self.records: list[ReproductionAttemptRecord] = []
        self.inherited_runtime_refs: dict[str, DocumentRef] = {}
        self.request_pointers: dict[str, str] = {}
        self.routers = self.no_progress = self.repeated = self.counter = 0
        self.capture_count = 0
        self.agent_captures: dict[Path, WorkspaceStateRef | None] = {}
        self.recoverable_capture_calls: set[Path] = set()
        self.capture_recovery_feedback: dict[str, Any] | None = None
        self.boundary_environments: dict[str, BuiltEnvironment | None] = {}
        self.last_capture: WorkspaceStateRef | None = None
        self.last_boundary_state: WorkspaceStateRef | None = None
        self.last_request_key: str | None = None
        self.progress: set[str] = set()
        self.target_reached = False
        self.stop_reason = "Stage has not started."
        self.status: BaselineExecutionStatus = "blocked"
        self.last_router_error: DocumentRef | None = None
        self.git_operation_results_ref: DocumentRef | None = None
        self.git_operation_batch_refs: list[DocumentRef] = []
        self.git_operation_followup_refs: list[DocumentRef] = []
        self.finalisation: BaselineFinalisationRun | None = None

    def read(self, reference: DocumentRef) -> bytes:
        if self.checkpoints is not None:
            version = self.checkpoints.read(reference)
            if version is not None:
                return version
        copied = self.copies.get((reference.ref, reference.sha256))
        if copied is None and self.sandbox is not None:
            copied = (self.sandbox.output_copies.get((reference.ref, reference.sha256))
                      or self.sandbox.input_copies.get((reference.ref, reference.sha256)))
        if copied is not None:
            raw = read_verified(copied, local_reader(self.directory))
            return GitDocumentBytes(raw) if (reference.ref, reference.sha256) in self.inherited_git_bindings else raw
        path = Path(reference.ref)
        roots = [self.directory]
        if self.workspace is not None:
            roots.append(Path(self.workspace.workspace_ref))
        if path.is_absolute() and any(path.is_relative_to(root) for root in roots):
            return local_reader(*roots)(reference)
        return self.external_reader(reference)

    def save(self, name: str, value: Any) -> DocumentRef:
        root = self.allocation_directory if len(Path(name).parts) == 1 else self.directory
        return write_json(root / name, value, record_root=self.directory)

    def event(self, kind: str, value: Any) -> DocumentRef:
        self.counter += 1
        reference = self.save(f"events/{self.counter:05d}-{kind}.json", value)
        self.events.append(reference)
        return reference

    def error(self, kind: str, error: BaseException) -> DocumentRef:
        return self.event(kind, _diagnostic(error))

    def lock_timeout(self, *, terminal: bool = False) -> float:
        deadline = self.deadline if terminal else self.worker_deadline
        return min(self.options.lock_timeout_s, max(0.0, deadline - time.monotonic()))

    def archive(self, value: Any, *, follow_document_references: bool = True) -> None:
        """Preserve workspace bytes before another worker can replace them."""
        if isinstance(value, (BaselineReproductionAttemptResult, BaselineReproductionResult)):
            data = value.model_dump(mode="json")
            data.pop("git_operation_followups", None)
            data.pop("artifacts", None)  # Already captured independently; metadata is not a dependency.
            for row in data["repository_states"]:
                row.pop("environment")
            self.archive(data)
            for row in value.repository_states:
                reference = environment_history_reference(row.environment)
                if reference is not None:
                    self.archive(reference, follow_document_references=False)
            for followup in getattr(value, "git_operation_followups", ()):
                for reference in followup.evidence_refs:
                    try:
                        self.archive(reference)
                    except (ValueError, OSError, KeyError, TypeError):
                        # The disposition check retains the pending item and
                        # reports unavailable evidence after saving this attempt.
                        pass
            return
        if isinstance(value, BaseModel):
            value = value.model_dump(mode="json")
        if isinstance(value, dict):
            if {"ref", "sha256"} <= value.keys():
                reference = DocumentRef.model_validate({key: value[key] for key in ("ref", "sha256")})
                path = Path(reference.ref)
                if (self.workspace is not None and path.is_absolute()
                        and path.is_relative_to(Path(self.workspace.workspace_ref))):
                    key = (reference.ref, reference.sha256)
                    if key not in self.copies:
                        raw = self.read(reference)
                        destination = self.directory / "materials" / sha256(raw).hexdigest()
                        if destination.exists():
                            stored = DocumentRef(ref=str(destination), sha256=sha256(raw).hexdigest())
                            read_verified(stored, local_reader(self.directory))
                        else:
                            stored = write_bytes(destination, raw, record_root=self.directory)
                        self.copies[key] = stored
                        if follow_document_references:
                            try:
                                parsed = strict_json_loads(raw)
                            except ValueError:
                                pass
                            else:
                                self.archive(parsed)
            # A saved directory index must never reopen historical payloads.
            if isinstance(value.get("root_path"), str) and isinstance(value.get("entries"), list):
                return
            for key, item in value.items():
                if key not in {"ignored_paths", "ignore_sources", "ignored_provenance"}:
                    self.archive(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                self.archive(item)

    def save_materials(self) -> DocumentRef:
        if self.sandbox is not None:
            for key, stored in {**self.sandbox.input_copies, **self.sandbox.output_copies}.items():
                self.copies.setdefault(key, stored)
        self.materials_ref = self.event("materials", dict(kind="baseline_material_copies",
            copies=[dict(source=DocumentRef(ref=ref, sha256=digest), stored=stored,
                         git_version=(None if self.checkpoints is None else self.checkpoints.binding((ref, digest)))
                             or self.inherited_git_bindings.get((ref, digest)))
                    for (ref, digest), stored in sorted(self.copies.items())]))
        return self.materials_ref

    def capture(self, access: WorkspaceAccess, environments: Mapping[str, BuiltEnvironment | None],
                previous: WorkspaceStateRef | None, *, register: bool = True,
                capture_repo_ids: Sequence[str] | None = None) -> WorkspaceStateRef:
        assert self.workspace is not None
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("No stage allocation remains for a new workspace capture.")
        # A failed collector can leave its reserved directory behind.
        self.capture_count += 1
        number = self.capture_count
        if self.sandbox is not None:
            self.sandbox.ensure_quiescent()
        with (self.sandbox.git(access, timeout_s=min(self.options.capture_timeout_s, remaining))
              if self.sandbox is not None else nullcontext(None)) as git_runner:
            state = workspace_state.capture_workspace_state(self.workspace, access,
                state_id=f"{self.prepared.fixed_parameters['reproduction_id']}:state:{number}",
                state_dir=self.directory / "states" / f"{number:05d}",
                environment_manifest_refs={key: None if env is None else env.manifest_ref for key, env in environments.items()},
                read_document=self.read, previous_state_ref=previous, capture_repo_ids=capture_repo_ids,
                required_extra_paths=self.options.required_extra_paths,
                timeout_s=min(self.options.capture_timeout_s, remaining), git_runner=git_runner)
        self.states[(state.workspace_id, state.state_id)] = state
        self.last_capture = state
        if register and self.head is not None:
            self.head = registry.register_workspace_state(self.registry_directory, state_ref=state,
                expected_registry_ref=self.head, read_document=self.read, timeout_s=self.options.lock_timeout_s)
        return state

    def before_agent_call(self, access: WorkspaceAccess | None) -> None:
        if self.checkpoints is not None:
            if access is None:
                raise ValueError("Git checkpoints require live workspace access.")
            self.checkpoints.ensure_current(access)

    def after_environment_call(self, outcome: AgentCallOutcome) -> None:
        """Only writable environment builds create checkpoints, not inspection."""
        if outcome.write_repo_ids:
            self.collect_worker_state(outcome)

    def collect_worker_state(self, outcome: AgentCallOutcome, *,
                             environments: Mapping[str, BuiltEnvironment | None] | None = None) -> None:
        """Save the writable endpoint before requests can reset/merge its files.

        Worker invocation and raw-output retention have already ended. The
        caller supplies fresh exclusive access; readonly calls never enter here.
        """
        assert self.workspace is not None
        previous = self.last_capture
        selected = tuple(outcome.write_repo_ids) or None
        errors: list[dict[str, str]] = []
        declared_environments = (dict(environments) if environments is not None else
            {repo.repo_id: self.boundary_environments.get(repo.repo_id) for repo in self.context.repositories})
        # Keep the validated build declaration. Attempts cite environment history;
        # stage does not rediscover installations after either kind of call.
        if environments is None and isinstance(outcome.result, EnvBuildResult):
            environment = outcome.result.environment
            declared_environments[outcome.result.scope.repo_id] = (
                None if environment is None else environment.model_copy(deep=True))
        self.boundary_environments = declared_environments

        def checkpoint() -> Mapping[str, Any] | None:
            if isinstance(outcome.error, SandboxCleanupError):
                raise outcome.error
            if outcome.access is None:
                raise ValueError("Git collection has no live workspace access.")
            outcome.access.require(self.workspace, exclusive_workspace=True)
            if self.sandbox is not None:
                self.sandbox.ensure_quiescent()
            if self.checkpoints is not None and self.sandbox is not None:
                self.checkpoints.bind_documents(outcome.access, self.sandbox.input_copies, repo_ids=selected)
            if outcome.result is not None:
                try:
                    self.archive(outcome.result)
                except (ValueError, OSError) as exc:
                    errors.append(dict(step="archive", error_type=type(exc).__name__, error=str(exc) or type(exc).__name__))
            if self.checkpoints is None:
                return None
            copies = dict(self.copies)
            if self.sandbox is not None:
                copies.update(self.sandbox.output_copies)
            raw_result = outcome.result.model_dump(mode="json") if isinstance(outcome.result, BaseModel) else outcome.result
            return self.checkpoints.capture(outcome.access, context=dict(
                role=outcome.role, call_directory=str(outcome.run_dir), result=raw_result,
                error=None if outcome.error is None else _diagnostic(outcome.error)), copies=copies, repo_ids=selected)

        def capture_state() -> WorkspaceStateRef:
            assert outcome.access is not None
            return self.capture(outcome.access, declared_environments, previous, register=False, capture_repo_ids=selected)

        capture = collect_git_state(GitCaptureRequest(
            capture_id=str(outcome.run_dir.relative_to(self.directory)),
            phase="environment_build" if outcome.role == "build_environment" else "attempt_end",
            workspace_id=self.workspace.workspace_id, input_state_ref=previous),
            output_dir=outcome.run_dir, record_root=self.directory,
            checkpoint=checkpoint, capture_state=capture_state, register=self.register_capture,
            read_document=self.read, diagnostics=errors)
        state = capture.result.state_ref
        # A confirmed Git endpoint permits bounded recovery when saving its
        # manifest fails, including the first build/attempt. Other failures block.
        recoverable_capture = self.update_capture_feedback(capture, role=outcome.role)
        self.agent_captures[outcome.run_dir] = state
        reference = write_json(outcome.run_dir / "state_capture.json", dict(
            role=outcome.role, call_directory=str(outcome.run_dir),
            agent_status="completed" if outcome.error is None else "failed",
            agent_error=None if outcome.error is None else _diagnostic(outcome.error),
            input_state_ref=previous, output_state_ref=state, observed_state_ref=capture.observed_state_ref,
            agent_result=outcome.result, capture_ref=capture.result_ref,
            git_checkpoint_ref=capture.result.git_checkpoint_ref,
            status=capture.result.status, diagnostics=capture.result.diagnostics,
            registered=state is not None and self.head is not None,
            note="Stage observation of a writable endpoint before Git requests."), record_root=self.directory)
        self.events.extend([capture.result_ref, reference])
        if isinstance(capture.error, SandboxCleanupError):
            raise capture.error  # No more workspace reads or finalisation while writers are uncertain.
        if recoverable_capture:
            self.recoverable_capture_calls.add(outcome.run_dir)
        if state is None and not recoverable_capture:
            self.status, self.stop_reason = "blocked", f"Worker state capture failed; see {reference.ref}"
            if not isinstance(outcome.error, SandboxCleanupError):
                raise AgentBoundaryCaptureError(f"Worker state capture failed; see {reference.ref}")

    def update_capture_feedback(self, capture: GitCaptureRun, *, role: str) -> bool:
        """Carry the same saved capture failure into router/worker context on resume."""
        self.last_boundary_state = capture.result.state_ref
        recoverable = (can_recover_git_capture(capture.result, failed_step=capture.failed_step)
            and not isinstance(capture.error, SandboxCleanupError))
        if recoverable:
            self.capture_recovery_feedback = dict(source_ref=json_value(capture.result_ref),
                role=role, failed_step=capture.failed_step,
                diagnostics=json_value(capture.result.diagnostics), current_state_ref=None,
                git_checkpoint_ref=json_value(capture.result.git_checkpoint_ref), git_state_confirmed=True)
        elif capture.result.state_ref is not None:
            self.capture_recovery_feedback = None
        return recoverable

    def register_capture(self, state: WorkspaceStateRef) -> None:
        if self.head is not None:
            self.head = registry.register_workspace_state(self.registry_directory, state_ref=state,
                expected_registry_ref=self.head, read_document=self.read, timeout_s=self.options.lock_timeout_s)

    def usage(self) -> tuple[int | None, list[dict[str, Any]]]:
        total: int | None = 0
        receipts = []
        for path in sorted(self.directory.rglob("codex-*/run.json")):
            if path in self.prior_runtime_paths:
                continue
            reference = _reference(path)
            row = strict_json_loads(read_verified(reference, local_reader(self.directory)))
            receipts.append(dict(reference=reference, metadata=row))
            if row.get("process_started_at") is None:
                continue
            usage = row.get("usage")
            if not isinstance(usage, dict) or any(type(usage.get(key)) is not int or usage[key] < 0
                    for key in ("input_tokens", "output_tokens")):
                total = None
            elif total is not None:
                total += usage["input_tokens"] + usage["output_tokens"]
        return total, receipts

    def check_model_budget(self) -> None:
        # The runtime calls this after waiting for the shared Codex semaphore,
        # including environment/finaliser descendants and their retry calls.
        if self.options.max_total_tokens is not None:
            tokens, _ = self.usage()
            if tokens is None or tokens >= self.options.max_total_tokens:
                raise _ModelBudgetUnavailable("Token allocation is exhausted or its usage is unconfirmed.")

    def budget_and_loop(self, *, stop: bool = False) -> tuple[ReproductionBudgetSnapshot, ReproductionLoopState]:
        assert self.constraints_ref is not None
        consumed = max(0.0, time.monotonic() - self.started)
        tokens, receipts = self.usage()
        resources = [ReproductionBudgetCounter(metric="wall_time_s", unit="seconds",
            limit=self.options.total_timeout_s, consumed=consumed,
            remaining=max(0.0, self.options.total_timeout_s - consumed))]
        if self.options.max_total_tokens is not None:
            resources.append(ReproductionBudgetCounter(metric="total_tokens", unit="tokens",
                limit=self.options.max_total_tokens, consumed=tokens,
                remaining=None if tokens is None else max(0, self.options.max_total_tokens - tokens)))
        attempt_limit = self.attempt_offset + self.options.attempt_limit
        remaining = max(0, attempt_limit - len(self.records))
        exhausted = (remaining == 0 or time.monotonic() >= self.worker_deadline
                     or any(row.remaining == 0 for row in resources))
        unconfirmed = any(row.remaining is None for row in resources)
        dispatch: Literal["available", "exhausted", "unconfirmed"] = (
            "exhausted" if exhausted else "unconfirmed" if unconfirmed else "available")
        reason = ("Worker allocation exhausted or finalisation reserve reached." if exhausted else
                  "Configured token consumption could not be confirmed." if unconfirmed else "Worker allocation is available.")
        cancellation = False
        try:
            self.control.raise_if_cancelled()
        except CodexRunCancelled:
            cancellation = True
        limit_reason = ("No-progress limit reached." if self.options.no_progress_limit is not None
                        and self.no_progress >= self.options.no_progress_limit else
                        "Repeated-attempt limit reached." if self.options.repeated_attempt_limit is not None
                        and self.repeated >= self.options.repeated_attempt_limit else None)
        if not stop:
            if cancellation:
                self.status, self.stop_reason, stop = "cancelled", "Caller cancelled the workflow.", True
            elif dispatch != "available":
                self.status = "timed_out" if time.monotonic() >= self.worker_deadline else "blocked" if unconfirmed else "completed"
                self.stop_reason, stop = reason, True
            elif self.target_reached:
                self.status, self.stop_reason, stop = "completed", "Validated selected targets reached; final applicability still requires finalisation.", True
            elif limit_reason is not None:
                self.status, self.stop_reason, stop = "completed", limit_reason, True
            elif self.routers >= self.options.router_call_limit:
                self.status, self.stop_reason, stop = "blocked", "Router call limit reached.", True
        ledger = self.event("budget", dict(snapshot_at=_now(), attempts_started=len(self.records),
            router_calls=self.routers, resources=resources, runtime_receipts=receipts,
            stage_elapsed_s=consumed, worker_deadline_reached=time.monotonic() >= self.worker_deadline))
        decision = self.event("control", dict(decision="stop" if stop else "continue",
            reason=self.stop_reason if stop else reason, no_progress=self.no_progress,
            repeated_attempts=self.repeated, progress_keys=sorted(self.progress),
            previous_request_key=self.last_request_key, ledger_ref=ledger,
            complete_attempt_ids=[record.attempt_id for record in self.records]))
        return (ReproductionBudgetSnapshot(constraints_ref=self.constraints_ref, ledger_ref=ledger,
            snapshot_at=datetime.now(timezone.utc), attempt_limit=attempt_limit, attempts_started=len(self.records),
            attempts_remaining=remaining, resources=resources, dispatch_status=dispatch, reason=reason),
            ReproductionLoopState(consecutive_no_progress=self.no_progress, no_progress_limit=self.options.no_progress_limit,
                consecutive_repeated_attempts=self.repeated, repeated_attempt_limit=self.options.repeated_attempt_limit,
                decision="stop" if stop else "continue", reason=self.stop_reason if stop else reason, decision_ref=decision))

    def history(self, *, stop: bool = False) -> tuple[BaselineReproductionHistoryContext, DocumentRef]:
        assert self.head is not None and self.resume is not None
        budget, loop = self.budget_and_loop(stop=stop)
        targets = []
        if self.records:
            latest = self.records[-1]
            for number, diagnostic in enumerate(latest.diagnostics):
                targets.append(ReproductionRepairTarget(work_id=f"{latest.attempt_id}:diagnostic:{number}",
                    action="correct_result" if diagnostic.category in {"structure", "semantics"} else "inspect",
                    status="open", sources=[diagnostic.source_ref], milestone_refs=[], artifact_binding_ids=[],
                    requested_work=diagnostic.message, recheck_criteria_refs=[],
                    completion_requirement="Resolve the saved diagnostic and rerun the unchanged validation/acceptance requirements."))
        result = attempt_history.prepare_attempt_history(self.head, resume=self.resume, budget=budget,
            loop=loop, repair_targets=targets, read_document=self.read,
            summary="Continue from the observed checkpoint and complete ledger; rejected candidates are diagnostic material only.")
        return result, self.event("history", result)

    def invoke(self, role: str, call_dir: Path, options: BaselineAgentOptions,
               call: Callable[[BaselineCallArguments, CodexRunControl], T]) -> _Call:
        call_dir.mkdir()
        started = time.monotonic()
        result: T | None = None
        error: BaseException | None = None
        error_ref = None
        status: BaselineExecutionStatus = "failed"
        remaining = self.worker_deadline - started
        child = self.control.child()
        timer: Timer | None = None
        try:
            child.raise_if_cancelled()
            if remaining <= 0:
                raise TimeoutError("Worker/router allocation exhausted before dispatch.")
            timer = Timer(remaining, child.cancel)
            timer.daemon = True
            timer.start()
            result = call(options.arguments(role, remaining), child)
            child.raise_if_cancelled()
            if time.monotonic() >= self.worker_deadline:
                raise TimeoutError("Call exceeded the shared worker/router deadline.")
            status = "completed"
        except BaseException as exc:
            if isinstance(exc, SandboxCleanupError):
                raise
            error = exc
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                self.control.cancel()
            status = ("timed_out" if time.monotonic() >= self.worker_deadline or isinstance(exc, TimeoutError)
                      or isinstance(exc, CodexRunError) and exc.kind == "timeout" else
                      "cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit)) else "failed")
            error_ref = self.error(role + "-error", exc)
        finally:
            if timer is not None:
                timer.cancel()
        raw: bytes | None = None
        output_paths = sorted(call_dir.glob("codex-*/result.json"))
        if len(output_paths) > 1:
            raise ValueError("One adapter invocation unexpectedly created multiple runtime outputs.")
        if output_paths:
            raw = local_reader(call_dir)(_reference(output_paths[0]))
            origin = "runner_bytes"
        elif isinstance(result, BaseModel):
            raw, origin = result.model_dump_json().encode(), "adapter_model_serialization"
        else:
            origin = "unavailable"
        record = self.event(role + "-call", dict(role=role, status=status,
            elapsed_s=time.monotonic() - started, call_dir=str(call_dir), raw_origin=origin,
            runtime_logs=self._runtime_logs(call_dir) if role in WORKER_ACTIONS else {},
            error_ref=error_ref, finished_at=_now()))
        return _Call(result, error, raw, record, error_ref, status)

    def _runtime_logs(self, call_dir: Path) -> dict[str, DocumentRef]:
        """Expose nonblank runner files via the normal document index, including failed calls."""
        logs = {}
        for folder in sorted(call_dir.glob("codex-*")):
            for name in ("run.json", "stderr.log", "events.jsonl"):
                path = folder / name
                try:
                    raw = self.read(DocumentRef(ref=str(path), sha256="0" * 64))
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if raw.strip():
                    logs[name] = DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())
        return logs

    def _agent_context(self, history: BaselineReproductionHistoryContext,
                       worker_repo_ids: Sequence[str] | None = None) -> BaselineAgentContext:
        assert self.build is not None
        view = prepare_agent_context(self.build, history, worker_repo_ids=worker_repo_ids,
            read_document=self.read, inspection=self.environment_run.inspection_result if self.environment_run else None)
        # Older runs only recorded a host call_dir. Index their logs once on
        # continuation without changing the original ledger or following agent paths.
        for item in [*view.history, *([view.latest] if view.latest else [])]:
            if item.attempt_index > self.attempt_offset or item.runtime_ref is None:
                continue
            if item.attempt_id not in self.inherited_runtime_refs:
                self.inherited_runtime_refs[item.attempt_id] = item.runtime_ref
                try:
                    event = strict_json_loads(self.read(item.runtime_ref))
                    record = self.records[item.attempt_index - 1]
                    call_dir = Path(record.input_ref.ref).parent / "agent"
                    if (isinstance(event, dict) and "runtime_logs" not in event
                            and event.get("call_dir") == str(call_dir) and call_dir.is_relative_to(RUNS_ROOT)
                            and ".." not in call_dir.parts):
                        logs = self._runtime_logs(call_dir)
                        if logs:
                            self.inherited_runtime_refs[item.attempt_id] = self.event("inherited-worker-runtime",
                                dict(runtime_logs=logs, original_runtime_ref=item.runtime_ref))
                except (OSError, ValueError, KeyError, TypeError):
                    pass  # Missing legacy metadata does not change dispatch eligibility.
            item.runtime_ref = self.inherited_runtime_refs[item.attempt_id]
        return view

    def runtime_context(self, resume: ReproductionResumeContext, *, access: WorkspaceAccess | None = None,
                        write_repo_ids: Sequence[str] = ()) -> dict[str, Any]:
        assert self.build is not None
        roots = repository_snapshot_roots(self.prepared)
        mapped = {(repo.source_id, repo.commit_sha, repo.snapshot_ref): roots[repo.repo_id]
                  for repo in self.context.repositories}
        extra = deepcopy(self.extra)
        if self.capture_recovery_feedback is not None:
            extra["capture_recovery_feedback"] = deepcopy(self.capture_recovery_feedback)
        facts = dict(read_repo_ids=[repo.repo_id for repo in self.context.repositories] if access is None else sorted(access.read_repo_ids),
            write_repo_ids=list(write_repo_ids), whole_workspace_capture_allowed=False)
        if "stage_workspace_access" in extra:
            match_bindings(extra, dict(stage_workspace_access=facts), "runtime_context")
        extra["stage_workspace_access"] = facts
        extra["git_checkpoints"] = dict(input_commits={} if self.checkpoints is None else dict(self.checkpoints.heads),
            operation_results_ref=json_value(self.git_operation_results_ref),
            policy="Stage saves call records; writable worker endpoints create checkpoints. "
                "Stage executes accepted Git operation requests on the existing branches. "
                "It records actual parents and checks forward/reverse patches for recorded Git content. Empty patches are valid; "
                "ignored/untracked classifications and extra/environment manifests need not remain equal. "
                "Workers may preview merge conflicts without moving HEAD or the live index, and repair before requesting. "
                "When ready to request commit/reset/merge, end the attempt and return the complete JSON with "
                "git_operation_requests. Do not perform these operations, switch branches, or push yourself. "
                "Stage automatically checkpoints the ended attempt before requests. Merge specifies repo_id and "
                "historical source_state_refs only, into HEAD at that request's execution (after earlier requests). "
                "No current-state ref or additional commit request is needed for merge. "
                "Stage returns actual receipts; historical references alone do not request a merge. "
                "Unrecorded files and environments are outside Git restore guarantees.")
        if self.git_operation_results_ref is not None:
            batch = strict_json_loads(read_verified(self.git_operation_results_ref, self.read))
            # Router cannot open receipts itself. Inline the actual outcome for
            # both router and workers, while retaining the authoritative log.
            extra["git_checkpoints"]["operation_feedback"] = dict(
                attempt_id=batch["attempt_id"], requests=batch["requests"], results=batch["results"],
                batch_ref=json_value(self.git_operation_results_ref), attempt_result_ref=batch["attempt_result_ref"],
                result_refs=batch["result_refs"], error=batch["error"],
                unexecuted_request_indices=batch["unexecuted_request_indices"],
                unconfirmed_request_index=batch["unconfirmed_request_index"],
                git_state_confirmed=batch.get("git_state_confirmed", False),
                capture_ref=batch.get("capture_ref"),
                post_operation_state_ref=batch["output_state_ref"],
                current_resume_state_ref=json_value(resume.state_ref),
                pending_checks=list(resume.pending_checks),
                repository_pending_checks={row.repository.repo_id: list(row.pending_checks)
                    for row in resume.repository_resumes})
        extra["git_checkpoints"].update(git_operation_history_context(
            self.git_operation_batch_refs, self.git_operation_followup_refs, read_document=self.read))
        extra["material_copies"] = [dict(source=DocumentRef(ref=ref, sha256=digest), stored=stored)
                                   for (ref, digest), stored in sorted(self.copies.items())]
        extra["stage_recording_boundary"] = (
            ("Record actual commands, changes and necessary output references; Git self-checks are optional diagnostics. "
             "After this worker and its writers end, stage saves its endpoint before Git requests, then collects "
             "the post-operation state for the next router or finaliser. "
             if write_repo_ids else
             "This call has no repository write grant. Use supplied evidence; do not run worker Git self-checks, "
             "experiments, capture or restore commands. This readonly call creates no checkpoint or state capture. ")
            + "Do not enumerate all ignored outputs or require equal material inventories across calls. "
            "Do not acquire locks, spawn detached writers or invent capture tools. "
            "Leave unavailable root/per-repo output_state_ref null; stage may bind only those endpoints. "
            "Preserve real inner execution/check states and capture gaps. Save material versions without "
            "overwriting historical files. material_copies maps an original document+hash to retained bytes. "
            +("The persistent VM mounts workflow repos; the adapter grants only these writable roots to this Codex call."
              if self.sandbox is not None else
              "Repo locks are cooperative; the CLI sandbox itself still covers the shared workspace.")
        )
        return make_reproduction_runtime_context(self.build, resume, reproduction_context=self.context,
            snapshot_roots=mapped, extra=extra)

    def route(self, history: BaselineReproductionHistoryContext, history_ref: DocumentRef) -> BaselineReproductionRoutingDecision | None:
        build, workspace, session = self.build, self.workspace, self.session
        assert build is not None and workspace is not None and session is not None
        self.routers += 1
        request = dict(request_id=f"{self.fixed['reproduction_id']}:route:{self.router_offset + self.routers}", history_context_ref=history_ref,
            allowed_actions=[*WORKER_ACTIONS, "finalise", "stop"], stage_control=history.loop,
            finalisation_conditions={"partial_results_allowed": True, "unchanged_acceptance_required": True},
            authorizations={
                "scope": "stage_dispatched_workers",
                "workspace_id": workspace.workspace_id,
                "workspace_ref": workspace.workspace_ref,
                "sequence_ids": self.fixed["sequence_ids"],
                "repo_catalog": self.context.repositories,
                "sequence_repository_bindings": [binding for binding in self.context.sequence_repository_bindings
                    if binding.sequence_id in self.fixed["sequence_ids"]],
                "sandbox": "workspace-write",
                "operations": ["execute_fixed_plan", "bounded_local_repair", "verify_results"],
                "shared_writable_paths": [],
                "write_scope_rule": (
                    "On worker dispatch, stage grants write access only to repositories bound to the "
                    "selected sequence_ids, including their per-repository environments. Other repositories "
                    "and source snapshots remain read-only; the workspace root is not a writable output location. "
                    "An empty shared_writable_paths list does not remove selected-repository write access."
                ),
                "dispatch_conditions": (
                    "These are future worker permissions, not the current router lock/sandbox. Stage rechecks "
                    "budget, loop, actual resume and repository locks before dispatch. Fixed execution constraints "
                    "still apply; this does not assert that dependencies, network, data or licenses are available."
                ),
            },
            previous_routing_error_ref=self.last_router_error)
        prepared = prepare_routing_call(self.fixed, self.context, build, history, request,
            read_document=self.read, attempt_request_pointers=self.request_pointers)
        agent_context = self._agent_context(history)
        request = prepared[-2]
        expected = prepared[-1]
        input_ref = self.event("routing-input", dict(request=request, history_context_ref=history_ref,
            stage_input_ref=self.fixed_ref, registry_ref=self.head))
        call_dir = self.directory / "calls" / f"route-{self.router_offset + self.routers:04d}"
        with workspace_exclusive(session, timeout_s=self.lock_timeout()) as access:
            runtime = self.runtime_context(history.resume, access=access)
            call = self.invoke("route", call_dir, self.options.router, lambda settings, control:
                call_agent(agents.route_baseline_reproduction, sandbox=self.sandbox, access=access, before_call=self.before_agent_call, stage_input=self.fixed, reproduction_context=self.context,
                    agent_role="route_baseline_reproduction", agent_context=agent_context,
                    env_build_result=build, history_context=history, request=request,
                    runtime_context=runtime, workspace=Path(workspace.workspace_ref), run_dir=call_dir,
                    run_control=control, read_document=self.read, attempt_request_pointers=self.request_pointers, **settings))
        if call.raw_output is not None:
            write_bytes(call_dir / "raw_output.json", call.raw_output, record_root=self.directory)
        if call.error is not None:
            self.last_router_error = call.error_ref
            if call.status in {"timed_out", "cancelled"}:
                self.status, self.stop_reason = call.status, "Router ended before a valid routing decision."
            return None
        try:
            if call.raw_output is None:
                raise ValueError("Router produced no output.")
            validate = make_baseline_routing_validator(expected, allowed_actions=request["allowed_actions"],
                reproduction_context=self.context, history=history, sequence_ids=self.fixed["sequence_ids"])
            decision = validate(call.raw_output.decode("utf-8"))
            self.event("routing-result", dict(input_ref=input_ref, result=decision, call_ref=call.record_ref))
            self.last_router_error = None
            return decision
        except (ValueError, UnicodeError) as exc:
            self.last_router_error = self.error("routing-validation", exc)
            return None

    def _retain_command_log(self, candidate: BaselineReproductionAttemptResult | None,
                            raw_output: bytes | None) -> DocumentRef | None:
        """Retain a readable command log even if another field failed validation."""
        try:
            if candidate is not None:
                log = candidate.execution_log_ref
            elif raw_output is not None:
                data = strict_json_loads(raw_output)
                if not isinstance(data, dict) or not data.get("execution_log_ref"):
                    return None
                log = DocumentRef.model_validate(data["execution_log_ref"])
            else:
                return None
            if log is not None:
                read_nonempty_reference(log, self.read)
                self.archive(log, follow_document_references=False)
            return log
        except (OSError, ValueError, KeyError, TypeError):
            # The rejected bytes and runner logs remain available independently.
            return None

    def preserve_artifacts(self, source: DocumentRef, *, attempt_id: str,
                           access: WorkspaceAccess, directory: Path
                           ) -> tuple[DocumentRef, list[str], dict[int, DocumentRef]]:
        """Retain each current nonempty artifact independently of report validity.

        Metadata never binds the bytes to an old hash, identity or checkpoint.
        Each item gets an immutable copy; the raw declaration remains available.
        Call only with stopped writers and an exclusive workspace grant.
        """
        assert self.workspace is not None and self.head is not None
        access.require(self.workspace, exclusive_workspace=True)
        if self.sandbox is not None:
            self.sandbox.ensure_quiescent()
        directory.mkdir()
        root = Path(self.workspace.workspace_ref)
        rows: list[dict[str, Any]] = []
        errors: list[str] = []
        stored_refs: dict[int, DocumentRef] = {}

        def failed(label: str, error: BaseException) -> str:
            message = f"{label}: {type(error).__name__}: {error}"
            message = message.encode("utf-8", errors="backslashreplace").decode("utf-8")
            errors.append(message)
            return message

        try:
            document = strict_json_loads(read_verified(source, self.read))
            if not isinstance(document, dict) or not isinstance(document.get("artifacts"), list):
                raise ValueError("Worker output must contain an artifacts array for independent capture.")
            declared = document["artifacts"]
        except (ValueError, OSError) as exc:
            failed("artifacts", exc)
            declared = []
        for number, value in enumerate(declared):
            original = ReproductionRecordRef(document_ref=source, pointer=f"/artifacts/{number}")
            row: dict[str, Any] = dict(index=number, source_record_ref=original,
                artifact=None, stored_ref=None, record_ref=None,
                registration_status="failed", error=None)
            rows.append(row)
            try:
                if not isinstance(value, dict) or not isinstance(value.get("content_ref"), dict):
                    raise ValueError("Artifact must supply content_ref.ref.")
                location = value["content_ref"].get("ref")
                if not isinstance(location, str) or not location.strip():
                    raise ValueError("Artifact content_ref.ref must be nonempty.")
                # Only the location is required to capture a file. Even a bad
                # hash or malformed metadata must not hide readable output.
                reference = DocumentRef(ref=location, sha256="0" * 64)
                raw = (None if self.sandbox is None else
                       self.sandbox.read_artifact(reference, access=access))
                if raw is None:
                    path = Path(reference.ref)
                    # Mutable workspace paths always mean current bytes, even
                    # when an old cache entry has the same path and claimed hash.
                    reader = local_reader(root) if path.is_absolute() and path.is_relative_to(root) else self.read
                    raw = reader(reference)
                if not isinstance(raw, bytes) or not raw.strip():
                    raise ValueError("Artifact content must exist and be nonempty.")
                item_dir = directory / f"{number:04d}"
                item_dir.mkdir()
                suffix = Path(reference.ref).suffix
                if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix):
                    suffix = ".json" if value.get("content_kind") == "manifest" else ".bin"
                stored = write_bytes(item_dir / ("content" + suffix), raw, record_root=self.directory)
                try:
                    artifact = ReproductionArtifact.model_validate({**value, "content_ref": stored})
                except ValueError:
                    # The original metadata and parse errors remain in the raw
                    # report. A minimal stage record exposes the saved bytes.
                    artifact = ReproductionArtifact(instance_id=f"{attempt_id}:artifact:{number}",
                        artifact_id=None, content_kind="file", content_ref=stored,
                        repository_ids=[], captured_state_ref=None, source_record_ref=None,
                        description="Stage-retained artifact; original metadata is in source_record_ref.")
                stored_refs[number] = stored
                row.update(artifact=artifact, stored_ref=stored)
                record_ref = write_json(item_dir / "artifact.json",
                    dict(artifact=artifact, source_record_ref=original), record_root=self.directory)
                row["record_ref"] = record_ref
                self.head = registry.register_artifact(self.registry_directory,
                    source_record_ref=ReproductionRecordRef(document_ref=record_ref, pointer="/artifact"),
                    is_directory_manifest=False, expected_registry_ref=self.head, read_document=self.read)
                row["registration_status"] = "registered"
            except (ValueError, OSError, KeyError, TypeError) as exc:
                row["error"] = failed(f"artifacts[{number}]", exc)
        report = write_json(directory / "index.json", dict(kind="baseline_attempt_artifacts",
            attempt_id=attempt_id, source_ref=source, items=rows, errors=errors), record_root=self.directory)
        return report, errors, stored_refs

    def worker(self, decision: BaselineReproductionRoutingDecision,
               history: BaselineReproductionHistoryContext, history_ref: DocumentRef) -> None:
        workspace, session, build = self.workspace, self.session, self.build
        assert workspace is not None and session is not None and build is not None and self.head is not None
        action = cast(WorkerAction, decision.action)
        index = len(self.records) + 1
        attempt_id = f"{self.fixed['reproduction_id']}:attempt:{index}"
        request = dict(input_id=attempt_id + ":input", attempt_id=attempt_id, attempt_index=index,
            id_namespace=attempt_id, action=action, sequence_ids=decision.sequence_ids,
            milestone_refs=decision.milestone_refs, work_ids=decision.work_ids, instructions=decision.instructions,
            routing_request_id=decision.request_id, history_context_ref=history_ref,
            execution_constraints=self.fixed.get("execution_constraints", {}))
        prepared = prepare_worker_call(action, self.fixed, self.context, build, history, request, decision,
            read_document=self.read, attempt_request_pointers=self.request_pointers)
        task, expected = prepared[4], prepared[-1]
        selected = sorted({repo.repo_id for binding in self.context.sequence_repository_bindings
                           if binding.sequence_id in decision.sequence_ids for repo in binding.repositories})
        agent_context = self._agent_context(history, selected)
        readers = [repo.repo_id for repo in self.context.repositories if repo.repo_id not in selected]
        directory = self.directory / "attempts" / f"{index:04d}"
        if directory.exists():
            # A timeout before registry reservation can leave unregistered logs.
            # Retain them while using the same next logical attempt identity.
            directory = directory.with_name(f"{index:04d}-{uuid4().hex}")
        directory.mkdir()
        input_ref = write_json(directory / "input.json", dict(worker_request=task, routing=decision,
            history_context_ref=history_ref, stage_input_ref=self.fixed_ref, registry_ref=self.head,
            access=dict(read_repo_ids=readers, write_repo_ids=selected)), record_root=self.directory)
        # Routing consumes budget too. Do not launch on its older budget snapshot.
        self.control.raise_if_cancelled()
        if time.monotonic() >= self.worker_deadline:
            raise TimeoutError("Worker allocation expired after routing and before reservation.")
        try:
            self.check_model_budget()
        except _ModelBudgetUnavailable as exc:
            self.status, self.stop_reason = "blocked", str(exc)
            return
        self.head = registry.register_attempt_start(self.registry_directory, input_ref=input_ref,
            request_pointer="/worker_request", expected_registry_ref=self.head, read_document=self.read)
        self.request_pointers[attempt_id] = "/worker_request"
        call_dir = directory / "agent"
        method = getattr(agents, action)
        outcomes: list[AgentCallOutcome] = []
        call: _Call
        try:
            with workspace_exclusive(session, timeout_s=self.lock_timeout()) as access:
                runtime = self.runtime_context(history.resume, access=access, write_repo_ids=selected)
                call = self.invoke(action, call_dir, self.options.workers[action], lambda settings, control:
                    call_agent(method, sandbox=self.sandbox, access=access, write_repo_ids=selected,
                        after_call=outcomes.append, before_call=self.before_agent_call,
                        agent_role=action, agent_context=agent_context,
                        stage_input=self.fixed, reproduction_context=self.context, env_build_result=build,
                        history_context=history, request=task, routing=decision, runtime_context=runtime,
                        workspace=Path(workspace.workspace_ref), run_dir=call_dir, run_control=control,
                        read_document=self.read, attempt_request_pointers={key: value for key, value in self.request_pointers.items()
                            if key != attempt_id}, workspaces={workspace.workspace_id: workspace}, **settings))
        except BaseException as exc:
            if isinstance(exc, SandboxCleanupError):
                raise
            # A reservation must also end when lock admission fails before invoke.
            error_ref = self.error("worker-admission", exc)
            status: BaselineExecutionStatus = "cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit)) else "failed"
            call = _Call(None, exc, None, error_ref, error_ref, status)
        saved = attempt_history.save_attempt_output(output_dir=directory / "output", raw_output=call.raw_output)
        candidate = (None if saved.candidate_result_ref is None else
                     BaselineReproductionAttemptResult.model_validate_json(read_verified(saved.candidate_result_ref, self.read)))
        diagnostics: list[ReproductionAttemptDiagnostic] = []

        def problem(category: Literal["semantics", "execution", "workspace", "other"], error: BaseException) -> None:
            reference = self.error("attempt-" + category, error)
            diagnostics.append(ReproductionAttemptDiagnostic(category=category,
                source_ref=ReproductionRecordRef(document_ref=reference, pointer=""), message=str(error) or type(error).__name__))

        if call.error is not None and call.error_ref is not None:
            diagnostics.append(ReproductionAttemptDiagnostic(category="semantics" if isinstance(call.error, CodexRunError)
                and call.error.kind == "invalid_output" else "execution",
                source_ref=ReproductionRecordRef(document_ref=call.error_ref, pointer=""),
                message=json.dumps(_diagnostic(call.error), ensure_ascii=False)))
        previous = {row.repository.repo_id: row for row in history.resume.repository_resumes}
        environments: dict[str, BuiltEnvironment | None] = {}
        observed_gaps: dict[str, list[str]] = {}
        state = None
        capture_ok = False
        artifact_report_ref = None
        artifact_content_refs: dict[int, DocumentRef] = {}
        # This is a new acquisition, never an upgrade while holding repo locks.
        with workspace_exclusive(session, timeout_s=self.lock_timeout(terminal=True)) as access:
            # A01/A03: neither a complete candidate nor preliminary acceptance
            # is a prerequisite for retaining the declared artifact files.
            if saved.raw_output_ref is not None:
                try:
                    artifact_report_ref, artifact_errors, artifact_content_refs = self.preserve_artifacts(saved.raw_output_ref,
                        attempt_id=attempt_id, access=access, directory=directory / "artifacts")
                    for message in artifact_errors:
                        problem("semantics", ValueError(message))
                except (ValueError, OSError) as exc:
                    problem("semantics", exc)
            for repo in self.context.repositories:
                environments[repo.repo_id] = self.boundary_environments.get(repo.repo_id)
                observed_gaps[repo.repo_id] = ([] if environments[repo.repo_id] is not None else
                    ["No environment declaration is available from the build."])
            if candidate is not None:
                try:
                    self.archive(candidate)
                except (ValueError, OSError, KeyError) as exc:
                    problem("semantics", exc)
            command_log = self._retain_command_log(candidate, call.raw_output)
            try:
                # No boundary notification means admission failed before the
                # worker ran. Never checkpoint pre-existing unowned changes.
                self.collect_worker_state(AgentCallOutcome(role=action, run_dir=call_dir,
                    access=access if outcomes else None,
                    write_repo_ids=tuple(selected), result=call.result, error=call.error), environments=environments)
                state = self.agent_captures[call_dir]
                capture_ok = state is not None
                if not capture_ok:
                    problem("workspace", OSError("Worker boundary state capture is unavailable; see agent/state_capture.json."))
            except (ValueError, OSError, TimeoutError, AgentBoundaryCaptureError) as exc:
                problem("workspace", exc)
            if candidate is not None:
                try:
                    saved = attempt_history.bind_attempt_output_state(saved, workspace=workspace,
                        output_state_ref=state, artifact_content_refs=artifact_content_refs,
                        output_dir=directory / "assembled", read_document=self.read)
                    assert saved.candidate_result_ref is not None
                    candidate = BaselineReproductionAttemptResult.model_validate_json(read_verified(saved.candidate_result_ref, self.read))
                except (ValueError, OSError) as exc:
                    problem("semantics", exc)
        self.save_materials()
        rows = []
        for repo in self.context.repositories:
            gaps = list(observed_gaps[repo.repo_id])
            if history.resume.state_ref is None:
                gaps.append("No actual input checkpoint was available.")
            if state is None:
                gaps.append("Actual terminal workspace capture was unavailable.")
            rows.append(RepositoryExecutionState(repository=repo,
                input_state_ref=(previous[repo.repo_id].state_ref if repo.repo_id in previous else
                    None if history.resume.state_ref is None else
                    RepositoryStateRef(workspace_state_ref=history.resume.state_ref, repo_id=repo.repo_id)),
                output_state_ref=None if state is None else RepositoryStateRef(workspace_state_ref=state, repo_id=repo.repo_id),
                environment=environments[repo.repo_id] or self.event("environment-observation", dict(
                    repo_id=repo.repo_id, attempt_id=attempt_id,
                    environment=None, capture_gaps=gaps)), capture_gaps=gaps))
        execution_status = call.status
        accepted = False
        if candidate is not None and not diagnostics and call.error is None:
            try:
                # The adapter's clean return proves normal CLI completion; the
                # validated report describes whether the requested work ran or was
                # blocked. An outer timeout/cancellation always takes precedence.
                execution_status = candidate.execution_status
                validate = make_baseline_attempt_validator(expected, reproduction_context=self.context,
                    sequence_ids=task["sequence_ids"], reference_criteria_refs=self.fixed["reference_criteria_refs"],
                    history=history, env_build_result=build,
                    observed_repository_states=rows, read_document=self.read, workspaces={workspace.workspace_id: workspace})
                candidate = validate(candidate.model_dump_json())
                # Retain endpoint captures and build declarations even when the
                # accepted report omits repos. Preserve additional reported gaps.
                reported = {row.repository.repo_id: row for row in candidate.repository_states}
                rows = [row.model_copy(update={"capture_gaps": list(dict.fromkeys([
                    *row.capture_gaps, *(reported[row.repository.repo_id].capture_gaps
                        if row.repository.repo_id in reported else [])]))}, deep=True) for row in rows]
                accepted = True
            except (ValueError, OSError, KeyError) as exc:
                problem("semantics", exc)
                execution_status = call.status
        validation_ref = self.event("attempt-validation", dict(status="valid" if accepted else "needs_revision",
            raw_output_ref=saved.raw_output_ref, result_ref=saved.candidate_result_ref, binding_ref=saved.binding_ref,
            artifact_report_ref=artifact_report_ref,
            diagnostics=diagnostics, parse_diagnostics=saved.parse_diagnostics, runtime_ref=call.record_ref))
        assert self.head is not None
        record = attempt_history.build_attempt_record(self.head, saved_output=saved,
            contract_status="valid" if accepted else "needs_revision" if diagnostics or saved.parse_diagnostics
                or saved.candidate_result_ref is not None else "unavailable",
            validation_ref=validation_ref, diagnostics=diagnostics, execution_status=execution_status,
            input_state_ref=history.resume.state_ref, output_state_ref=state, repository_states=rows,
            execution_log_ref=command_log, summary=f"Worker {action} ended; saved all available candidate bytes, captures and diagnostics.",
            read_document=self.read)
        self.head = registry.register_attempt_end(self.registry_directory, record=record,
            expected_registry_ref=self.head, read_document=self.read)
        self.records.append(record)
        self.resume = ReproductionResumeContext(workspace=self.workspace, state_ref=state,
            source_state_refs=[] if state is None else [state], preparation_log_ref=None,
            effective_spec_sources=history.resume.effective_spec_sources,
            pending_checks=[] if capture_ok else ["Workspace capture is unavailable; reconcile it at a later writable boundary."],
            repository_resumes=[RepositoryResumeState(repository=row.repository, state_ref=row.output_state_ref,
                environment=row.environment, source_state_refs=[] if row.output_state_ref is None else [row.output_state_ref],
                preparation_log_ref=None, pending_checks=row.capture_gaps) for row in rows])
        self.update_progress(decision, candidate if accepted else None)
        if accepted and call.status == "completed" and candidate is not None and candidate.git_operation_followups:
            assert record.result_ref is not None
            followup = prepare_git_operation_followups(candidate.git_operation_followups,
                attempt_id=record.attempt_id, attempt_result_ref=record.result_ref,
                batch_refs=self.git_operation_batch_refs, read_document=self.read)
            self.git_operation_followup_refs.append(self.event("git-operation-followups", followup))
        if accepted and capture_ok and call.status == "completed" and candidate is not None and candidate.git_operation_requests:
            self.execute_git_requests(candidate, write_repo_ids=selected)
        elif candidate is not None and candidate.git_operation_requests:
            # Parseable requests may be retained even when the attempt cannot
            # dispatch them. Keep that distinction visible after latest_result
            # advances; never treat them as authorised retries.
            log = self.event("git-operation-batch", dict(attempt_id=record.attempt_id,
                attempt_result_ref=record.result_ref, input_state_ref=state, output_state_ref=state,
                requests=candidate.git_operation_requests, results=[], result_refs=[],
                unexecuted_request_indices=list(range(len(candidate.git_operation_requests))),
                unconfirmed_request_index=None, git_state_confirmed=capture_ok, capture_ref=None,
                error=dict(type="GitRequestsNotDispatched", message=(
                    f"Requests not executed: accepted={accepted}, capture_ok={capture_ok}, call_status={call.status}. "
                    "Inspect the attempt diagnostics; correct and explicitly resubmit or withdraw the original intent."))))
            self.git_operation_results_ref = log
            self.git_operation_batch_refs.append(log)
        if not capture_ok and call_dir not in self.recoverable_capture_calls:
            self.status, self.stop_reason = "blocked", "Actual workspace state requires reconciliation; no further worker is dispatched."
        elif call.status == "cancelled":
            self.control.cancel()
            self.status, self.stop_reason = "cancelled", "Worker was cancelled."

    def execute_git_requests(self, candidate: BaselineReproductionAttemptResult, *,
                             write_repo_ids: Sequence[str]) -> None:
        """Prepare the next resume after the completed attempt has been retained.

        Requests execute in order. A failure stops the remaining requests, while
        successful earlier operations remain recorded. Never rewrite the ended
        attempt or claim that a Git restore also restored its environment.
        """
        assert self.resume is not None and self.session is not None and self.workspace is not None
        prior = self.resume
        results: list[GitOperationResult] = []
        receipt_refs: list[DocumentRef] = []
        started_indices: list[int] = []
        state = prior.state_ref
        environments = {repo.repo_id: self.boundary_environments.get(repo.repo_id) for repo in self.context.repositories}
        pending: list[str] = []
        fatal: BaseException | None = None
        git_state_confirmed = False
        capture_run = None
        try:
            with workspace_exclusive(self.session, timeout_s=self.lock_timeout(terminal=True)) as access:
                if self.checkpoints is None:
                    raise ValueError("Git operation requests require the stage checkpoint store.")
                if self.sandbox is not None:
                    self.sandbox.ensure_quiescent()
                for index, request in enumerate(candidate.git_operation_requests):
                    self.control.raise_if_cancelled()
                    remaining = self.deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Stage allocation expired before the next Git operation.")
                    timeout = self.checkpoints.timeout_s
                    self.checkpoints.timeout_s = min(timeout, remaining)
                    try:
                        started_indices.append(index)
                        result = self.checkpoints.execute_request(access, request,
                            request_index=index, read_document=self.read, write_repo_ids=write_repo_ids,
                            deadline=self.deadline)
                    finally:
                        self.checkpoints.timeout_s = timeout
                    results.append(result)
                    receipt_refs.append(self.event("git-operation-result", result))
                    if result.status == "failed":
                        pending.append(f"Git request {index} failed: {result.error}; inspect the operation receipt.")
                        break
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Stage allocation expired before post-operation state observation.")
                timeout = self.checkpoints.timeout_s
                self.checkpoints.timeout_s = min(timeout, remaining)
                try:
                    self.checkpoints.ensure_current(access)
                    git_state_confirmed = True
                finally:
                    self.checkpoints.timeout_s = timeout
                self.boundary_environments.update(environments)
                capture_run = collect_git_state(GitCaptureRequest(
                    capture_id=candidate.attempt_id + ":post-operations", phase="post_operations",
                    workspace_id=self.workspace.workspace_id, input_state_ref=prior.state_ref),
                    output_dir=Path(self.records[-1].input_ref.ref).parent / "git_operations",
                    record_root=self.directory,
                    capture_state=lambda: self.capture(access, environments, prior.state_ref, register=False),
                    register=self.register_capture, read_document=self.read)
                self.events.append(capture_run.result_ref)
                state = capture_run.result.state_ref
                if capture_run.error is not None:
                    raise capture_run.error
                self.capture_recovery_feedback = None
        except Exception as exc:
            if isinstance(exc, SandboxCleanupError):
                raise
            # Do not advertise the old capture as current. A missing manifest
            # after confirmed Git execution is recoverable on a later call;
            # an unconfirmed mutation/rollback still cannot admit a writer.
            fatal, state = exc, None
            pending.append(f"Git preparation could not establish the current state: {exc}")
            if isinstance(exc, CodexRunCancelled):
                self.status, self.stop_reason = "cancelled", "Git preparation was cancelled."
            elif not git_state_confirmed:
                self.status, self.stop_reason = "blocked", "Git execution or rollback is unconfirmed; workspace reconciliation is required."
            elif capture_run is None or capture_run.failed_step != "capture":
                self.status, self.stop_reason = "blocked", "Git capture validation or registry publication failed; reconciliation is required."
            else:
                pending.append("Git HEAD and managed files are confirmed; the saved capture is unavailable. "
                    "A bounded worker may inspect/repair within its repo grant; stage will retry capture after the worker.")
        changed = any(result.input_tree_sha != result.output_tree_sha for result in results)
        if changed:
            pending.append("Git operations changed recorded content; recheck affected results and environment applicability.")
        if changed or pending:
            self.target_reached = False
        unexecuted = list(range(len(started_indices), len(candidate.git_operation_requests)))
        log = self.event("git-operation-batch", dict(attempt_id=candidate.attempt_id,
            attempt_result_ref=self.records[-1].result_ref, input_state_ref=prior.state_ref,
            output_state_ref=state, requests=candidate.git_operation_requests, results=results,
            result_refs=receipt_refs, unexecuted_request_indices=unexecuted,
            unconfirmed_request_index=(started_indices[-1] if len(started_indices) > len(results) else None),
            git_state_confirmed=git_state_confirmed,
            capture_ref=None if capture_run is None else capture_run.result_ref,
            error=None if fatal is None else _diagnostic(fatal)))
        self.git_operation_results_ref = log
        self.git_operation_batch_refs.append(log)
        sources: dict[tuple[str, str], WorkspaceStateRef] = {}
        if prior.state_ref is not None:
            sources[(prior.state_ref.workspace_id, prior.state_ref.state_id)] = prior.state_ref
        repo_sources: dict[str, list[RepositoryStateRef]] = {}
        for row in prior.repository_resumes:
            repo_sources[row.repository.repo_id] = [] if row.state_ref is None else [row.state_ref]
        for result in results:
            if result.status != "completed":
                continue
            request = result.request
            if isinstance(request, GitMergeRequest):
                refs = list(request.source_state_refs)
            else:
                refs = [request.before_state_ref]
                if isinstance(request, GitResetRequest):
                    refs.append(request.target_state_ref)
            repo_sources.setdefault(request.repo_id, []).extend(refs)
        rows = []
        for row in prior.repository_resumes:
            repo_id = row.repository.repo_id
            selected: dict[tuple[str, str], RepositoryStateRef] = {}
            for ref in repo_sources[repo_id]:
                whole = ref.workspace_state_ref
                if ref.repo_id != repo_id or whole.workspace_id != self.workspace.workspace_id:
                    continue
                key = (whole.workspace_id, whole.state_id)
                canonical = sources.setdefault(key, whole)
                selected.setdefault(key, RepositoryStateRef(workspace_state_ref=canonical, repo_id=repo_id))
            rows.append(row.model_copy(update=dict(
                state_ref=None if state is None else RepositoryStateRef(workspace_state_ref=state, repo_id=repo_id),
                environment=environments[repo_id] or log, source_state_refs=list(selected.values()),
                preparation_log_ref=log, pending_checks=list(dict.fromkeys([*row.pending_checks, *pending])))))
        self.resume = prior.model_copy(update=dict(state_ref=state, source_state_refs=list(sources.values()),
            preparation_log_ref=log, pending_checks=list(dict.fromkeys([*prior.pending_checks, *pending])),
            repository_resumes=rows))

    def update_progress(self, decision: BaselineReproductionRoutingDecision,
                        candidate: BaselineReproductionAttemptResult | None) -> None:
        # IDs, timestamps, free-form summaries and state IDs cannot reset counters.
        request_key = json.dumps(json_value(dict(action=decision.action,
            sequences=sorted(decision.sequence_ids), milestones=sorted(
                [(ref.sequence_id, ref.milestone_id) for ref in decision.milestone_refs]),
            established_progress=sorted(self.progress))), sort_keys=True)
        self.repeated = self.repeated + 1 if request_key == self.last_request_key else 1
        self.last_request_key = request_key
        observations: list[Any] = []
        if candidate is not None:
            hashes = {row.instance_id: row.content_ref.sha256 for row in candidate.artifacts}
            for evaluation in candidate.criterion_evaluations:
                if evaluation.result.status in {"pass", "fail"}:
                    observations.append(dict(criterion=evaluation.criterion_id, result=evaluation.result.status,
                        scalar=None if evaluation.observation is None else evaluation.observation.scalar_value,
                        material=sorted(hashes[key] for key in evaluation.artifact_instance_ids if key in hashes),
                        specification=None if evaluation.effective_spec_ref is None else evaluation.effective_spec_ref.sha256))
            for execution in candidate.milestone_executions:
                if execution.execution_status == "completed":
                    observations.append(dict(milestone=execution.milestone_ref,
                        outputs=sorted(hashes[key] for key in execution.output_artifact_instance_ids if key in hashes)))
            selected = {row.sequence_id: row for row in candidate.sequences}
            self.target_reached = (set(selected) == set(self.fixed["sequence_ids"])
                and all(row.reproduction.status == "pass" and row.completion.status == "pass" for row in selected.values())
                and not any(issue.status in {"open", "unknown"} for issue in candidate.issues))
        keys = {json.dumps(json_value(row), sort_keys=True, allow_nan=False) for row in observations}
        self.no_progress = 0 if keys - self.progress else self.no_progress + 1
        self.progress.update(keys)

    def prepare(self, requests: Sequence[WorkspaceCreationRequest], *, github: GitHubClient,
                verification_requirements: Mapping[str, Sequence[Mapping[str, Any]]],
                paper_client: PaperClient | None) -> None:
        assert self.workspace is not None and self.session is not None
        self.context_ref = self.save("context.json", self.context)
        self.constraints_ref = self.save("constraints.json", dict(
            allocation=baseline_runtime_snapshot(self.options),
            execution_constraints=self.prepared.fixed_parameters.get("execution_constraints", {}),
            inherited_budget_profile=self.prepared.fixed_parameters.get("budget_profile"),
            inherited_budget_source=self.prepared.fixed_parameters.get("budget_source"),
            progress_policy="New validated criterion observations or completed milestone/output versions; IDs and prose do not count.",
            scheduling="Serial creation, environments and baseline attempts; fixed repo read/write sets; exclusive captures."))
        self.save("preparation.json", dict(fixed_parameters=self.prepared.fixed_parameters,
            context_ref=self.context_ref, source_materials=self.prepared.source_materials,
            preparation_gaps=self.prepared.preparation_gaps, constraints_ref=self.constraints_ref))
        self.save_materials()
        self.control.raise_if_cancelled()
        remaining = self.worker_deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Preparation allocation exhausted before workspace creation.")
        self.creation = create_workspaces(requests, github=github, run_dir=self.directory / "creation",
            workspace_root=Path(self.workspace.workspace_ref), paper_client=paper_client,
            fork_wait_timeout_s=min(self.options.fork_wait_timeout_s, remaining),
            clone_timeout_s=min(self.options.clone_timeout_s, remaining), session=self.session,
            lock_timeout_s=self.lock_timeout(), deadline=self.worker_deadline, run_control=self.control)
        match_bindings(dict(workspace=self.creation.workspace), dict(workspace=self.workspace), "creation")
        self.events.append(self.creation.record_ref)
        initial = None
        try:
            with workspace_exclusive(self.session, timeout_s=self.lock_timeout()) as access:
                self.checkpoints = GitCheckpointStore(self.workspace, self.directory / "git_checkpoints",
                    sandbox=self.sandbox, timeout_s=self.options.capture_timeout_s)
                self.checkpoints.capture(access, context=dict(role="initial", status="created"))
                initial = self.capture(access, {repo.repo_id: None for repo in self.context.repositories}, None)
        except (ValueError, OSError, TimeoutError) as exc:
            self.error("initial-capture", exc)
        environment_dir = self.directory / "environment"
        identifier = self.prepared.fixed_parameters["reproduction_id"]
        repo_requests = [RepositoryEnvironmentRequest(prepared=select_repository_input(self.prepared, item.repository.repo_id),
            created=item, inspection_input_id=f"{identifier}:inspect:{number}",
            build_input_id=f"{identifier}:build-input:{number}", build_id=f"{identifier}:build:{number}",
            id_namespace=f"{identifier}:environment:{number}",
            verification_requirements=verification_requirements[item.repository.repo_id], runtime_context=self.extra)
            for number, item in enumerate(self.creation.created, 1)]
        def captured_environment_state(workspace: WorkspaceRef, access: WorkspaceAccess) -> WorkspaceStateRef | None:
            # Consume the endpoint already recorded by the boundary hook. A
            # missing endpoint stays null; never replace it with an older one.
            return self.last_boundary_state if self.agent_captures else initial

        # One shared deadline covers Codex queue time and both environment calls.
        # The existing wrapper owns serial per-repo ordering and final capture.
        child = self.control.child()
        remaining = self.worker_deadline - time.monotonic()
        timer = Timer(max(0.0, remaining), child.cancel)
        timer.daemon = True
        timer.start()
        try:
            self.environment_run = build_workflow_env(repo_requests, run_dir=environment_dir,
                inspection_input_id=identifier + ":workflow-inspection", build_input_id=identifier + ":workflow-build-input",
                build_id=identifier + ":workflow-build", workflow=self.context.workflow,
                sequence_ids=self.prepared.fixed_parameters["sequence_ids"], repositories=self.context.repositories,
                sequence_repository_bindings=self.context.sequence_repository_bindings,
                inspection_options=self.options.inspection, build_options=self.options.build,
                read_document=self.read, run_control=child, workspace=self.workspace,
                input_state_ref=initial, capture_output_state=captured_environment_state, session=self.session,
                lock_timeout_s=self.lock_timeout(), sandbox=self.sandbox, after_agent_call=self.after_environment_call, before_agent_call=self.before_agent_call)
        finally:
            timer.cancel()
        self.events.append(self.environment_run.record_ref)
        self.build = self.environment_run.env_build_result
        self.archive(self.build)
        self.save_materials()
        handoff = connect_baseline_environment(self.prepared, context_ref=self.context_ref,
            env_build_result=self.build, env_build_ref=self.environment_run.env_build_ref, read_document=self.read)
        self.fixed = handoff.stage_input
        self.fixed_ref = self.save("stage_input.json", self.fixed)
        self.head = registry.initialize_registry(self.registry_directory, stage_input_ref=self.fixed_ref,
            workspace=self.workspace, constraints_ref=self.constraints_ref, read_document=self.read)
        for state in list(self.states.values()):
            self.head = registry.register_workspace_state(self.registry_directory, state_ref=state,
                expected_registry_ref=self.head, read_document=self.read)
        state = self.build.output_state_ref
        if state is not None:
            self.states[(state.workspace_id, state.state_id)] = state
        environments = {repo.repo_id: self.boundary_environments.get(repo.repo_id) for repo in self.context.repositories}
        preparation_ref = self.event("environment-handoff", dict(environment_ref=self.environment_run.env_build_ref,
            state_ref=state, declared_environments=environments,
            note="Retained build declarations and the last agent checkpoint; no environment probe or new capture."))
        old = {row.repository.repo_id: row for row in handoff.resume.repository_resumes}
        rows = []
        for repo in self.context.repositories:
            prior = old.get(repo.repo_id)
            pending = [] if prior is None else list(prior.pending_checks)
            environment = environments[repo.repo_id]
            if environment is None:
                pending.append("No environment declaration is available from the build.")
            if state is None:
                pending.append("Current workflow checkpoint is unavailable.")
            rows.append(RepositoryResumeState(repository=repo,
                state_ref=None if state is None else RepositoryStateRef(workspace_state_ref=state, repo_id=repo.repo_id),
                environment=environment, source_state_refs=[] if prior is None else prior.source_state_refs,
                preparation_log_ref=preparation_ref, pending_checks=list(dict.fromkeys(pending))))
        self.resume = ReproductionResumeContext(workspace=self.workspace, state_ref=state,
            source_state_refs=handoff.resume.source_state_refs, preparation_log_ref=preparation_ref,
            effective_spec_sources=[], pending_checks=handoff.resume.pending_checks, repository_resumes=rows)
        self.boundary_environments = environments
        self.status = "completed"
        if not self.creation.created:
            self.status, self.stop_reason = "blocked", "Workspace preparation did not yield an observable executable workflow; finalise the retained gaps."

    def loop(self) -> None:
        while self.status == "completed":
            history, history_ref = self.history()
            if history.loop.decision != "continue":
                return
            decision = self.route(history, history_ref)
            if decision is None:
                continue
            if decision.action in {"stop", "finalise"}:
                self.status = ("cancelled" if decision.stop_reason == "cancelled" else
                               "blocked" if decision.stop_reason in {"blocked", "reconcile"} else "completed")
                self.stop_reason = f"Router selected {decision.action}: {decision.reason}"
                return
            self.worker(decision, history, history_ref)

    def finish(self) -> None:
        if self.sandbox is not None:
            self.sandbox.ensure_quiescent()
        if self.head is None or self.build is None or self.resume is None:
            return  # No valid fixed handoff exists; the caller still receives run.json.
        # Never close over an outstanding dispatch or use pre-worker history.
        index_ref, records = registry.read_attempt_history(self.head, read_document=self.read)
        self.records = records
        history, history_ref = self.history(stop=True)
        initial = records[0].input_state_ref if records else self.build.output_state_ref
        initial_rows = {row.repository.repo_id: row.input_state_ref for row in records[0].repository_states} if records else {}
        terminal = dict(workspace=self.resume.workspace, input_state_ref=initial, output_state_ref=self.resume.state_ref,
            repository_states=[RepositoryExecutionState(repository=row.repository,
                input_state_ref=initial_rows.get(row.repository.repo_id,
                    None if initial is None else RepositoryStateRef(workspace_state_ref=initial, repo_id=row.repository.repo_id)),
                output_state_ref=row.state_ref, environment=row.environment,
                capture_gaps=row.pending_checks) for row in self.resume.repository_resumes],
            execution_status=self.status, stop_reason=self.stop_reason,
            execution_log_ref=self.event("execution-index", dict(events=list(self.events),
                attempt_index_ref=index_ref, materials_ref=self.materials_ref)))
        terminal_ref = self.event("terminal", terminal)
        calls = self.options.max_finalise_calls
        tokens, _ = self.usage()
        if self.status == "cancelled" or (self.options.max_total_tokens is not None
                and (tokens is None or tokens >= self.options.max_total_tokens)):
            calls = 0
        assert self.workspace is not None
        settings = self.options.finalise
        assert self.session is not None
        with workspace_exclusive(self.session,
                timeout_s=min(self.options.lock_timeout_s, max(0.0, self.deadline - time.monotonic()))) as access:
            self.finalisation = finalise_baseline(registry_dir=self.registry_directory, expected_registry_ref=self.head,
                history_context_ref=history_ref, terminal_ref=terminal_ref, run_dir=self.allocation_directory / "finalise",
                read_document=self.read, runtime_workspace=Path(self.workspace.workspace_ref),
                runtime_context=self.runtime_context(history.resume), max_finalise_calls=calls,
                timeout_s=settings.timeout_s, remaining_time_s=max(0.0, self.deadline - time.monotonic()),
                model=settings.model, reasoning_effort=settings.reasoning_effort, run_control=self.control,
                network_access=settings.network_access,
                profile=settings.profile, codex_bin=settings.codex_bin, env=settings.env,
                sandbox=self.sandbox, access=access, before_agent_call=self.before_agent_call)
        self.head = self.finalisation.registry_ref
        self.events.append(self.finalisation.record_ref)
        if self.finalisation.result is None:
            self.status, self.stop_reason = "failed", "No final result passed finalisation; retain the finalisation diagnostics."


def run_baseline_reproduction(
    prepared: PreparedBaselineReproductionInput, *, workspace_requests: Sequence[WorkspaceCreationRequest],
    github: GitHubClient, run_dir: Path, options: BaselineRunOptions,
    verification_requirements: Mapping[str, Sequence[Mapping[str, Any]]],
    runtime_context: Mapping[str, Any], read_document: DocumentReader,
    workspaces_dir: Path | None = None, paper_client: PaperClient | None = None,
    run_control: CodexRunControl | None = None,
) -> BaselineReproductionRun:
    """Execute one fresh, fixed workflow; return its saved report or failure record.

    workspace_requests covers the full repo catalog, each using the same workflow
    and workspace ID. verification_requirements is keyed by repo_id and follows
    build_repo_env's existing policy format. Missing repos/results remain visible.
    read_document authorises fixed upstream material; local reads additionally
    cover this run and its workspace. Caller-owned clients remain open.

    The workspace and run directory must be new. This function does not reset,
    automatically resume or rerun an existing registry. A storage/registration
    failure can leave a pending reservation for explicit reconciliation; it never
    invents an ended attempt or publishes an incomplete final index.
    """
    options = resolve_baseline_runtime(options)
    requests = deepcopy(tuple(workspace_requests))
    request_ids = unique_ids([item.prepared.inspection_scope.repo_id for item in requests],
        "workspace_requests.repo_id", nonempty=True)
    directory = Path(run_dir)
    if (not directory.is_absolute() or directory.anchor != "/" or ".." in directory.parts
            or directory == RUNS_ROOT or not directory.is_relative_to(RUNS_ROOT)):
        raise ValueError(f"run_dir must be a new absolute child of {RUNS_ROOT}.")
    catalog = {repo.repo_id for repo in prepared.reproduction_context.repositories}
    match_bindings(dict(verification_requirements=set(verification_requirements), workspace_requests=set(request_ids)),
        dict(verification_requirements=catalog, workspace_requests=catalog), "baseline_input")
    workspace_id = requests[0].workspace_id
    if (not isinstance(workspace_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", workspace_id)
            or workspace_id in {".", ".."}):
        raise ValueError("workspace_id must be a safe directory name.")
    for item in requests:
        match_bindings(dict(workspace_id=item.workspace_id, reproduction_context=item.prepared.reproduction_context,
            fixed_parameters=item.prepared.fixed_parameters), dict(workspace_id=workspace_id,
            reproduction_context=prepared.reproduction_context, fixed_parameters=prepared.fixed_parameters), "workspace_request")
    container = (PROJECT_ROOT.parent / "ALE-factory-workspaces" / "workspaces"
                 if workspaces_dir is None else Path(workspaces_dir))
    if not container.is_absolute() or ".." in container.parts:
        raise ValueError("workspaces_dir must be an explicit absolute path without '..'.")
    root = container / workspace_id
    workspace = WorkspaceRef.model_validate(dict(workspace_id=workspace_id, workspace_ref=str(root),
        workflow=prepared.reproduction_context.workflow,
        repositories=[repo.model_dump(mode="json") for repo in prepared.reproduction_context.repositories],
        parent_state_ref=None))
    require_separate(root, PROJECT_ROOT, "Workspace/factory")
    require_separate(root, directory, "Workspace/run records")
    for source in repository_snapshot_roots(prepared).values():
        require_separate(root, source, "Workspace/source snapshot")
        require_separate(directory, source, "Records/source snapshot")
    if directory.exists() or directory.is_symlink() or root.exists() or root.is_symlink():
        raise FileExistsError("Both run_dir and workflow workspace must be new; no implicit resume/reset.")
    # Reserve records with the same no-follow, no-overwrite writer as other stages.
    directory.parent.mkdir(parents=True, exist_ok=True)
    with record_lock(directory.parent) as fd:
        os.mkdir(directory.name, 0o700, dir_fd=fd)
        os.fsync(fd)
    with record_lock(directory) as fd:
        for name in ("events", "states", "materials", "calls", "attempts"):
            os.mkdir(name, 0o700, dir_fd=fd)
        os.fsync(fd)
    run = _BaselineRun(prepared, run_dir=directory, options=options,
        runtime_context=runtime_context, read_document=read_document, run_control=run_control)
    run.workspace = workspace
    container.mkdir(parents=True, exist_ok=True)
    return _execute_baseline_run(run, prepare_run=lambda: run.prepare(requests, github=github,
        verification_requirements=verification_requirements, paper_client=paper_client))


def _execute_baseline_run(run: _BaselineRun, *, prepare_run: Callable[[], None]) -> BaselineReproductionRun:
    """Shared workflow lifetime for fresh runs and explicit continuations."""
    directory, options, workspace = run.directory, run.options, run.workspace
    assert workspace is not None
    with workspace_session(workspace, run_id=str(directory), timeout_s=run.lock_timeout(terminal=True)) as session:
        try:
            run.session = session
            try:
                if options.sandbox is not None:
                    sandbox_dir = directory / ("sandbox" if run.allocation_directory == directory else
                        "sandbox-resume-" + run.allocation_directory.name)
                    run.sandbox = WorkflowSandbox(workspace, directory=sandbox_dir,
                        snapshots=repository_snapshot_roots(run.prepared), options=options.sandbox,
                        read_document=run.read)
                prepare_run()
                run.loop()
            except BaseException as exc:
                run.error("stage-error", exc)
                if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit)):
                    run.control.cancel()
                    run.status = "cancelled"
                elif isinstance(exc, TimeoutError):
                    run.status = "timed_out"
                else:
                    run.status = "failed"
                run.stop_reason = f"Stage ended with {type(exc).__name__}: {exc}"
            try:
                run.finish()
            except (Exception, KeyboardInterrupt) as exc:
                run.error("finalisation-error", exc)
                run.status = "cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt)) else "failed"
                run.stop_reason = f"Finalisation could not publish a result: {exc}"
            materials_ref = run.save_materials()
            final = run.finalisation
            result = None if final is None else final.result
            result_ref = None if final is None else final.result_ref
            record_ref = run.save("run.json", dict(status=run.status, stop_reason=run.stop_reason,
                stage_input_ref=run.fixed_ref, registry_ref=run.head, result_ref=result_ref,
                resume=run.resume, boundary_environments=run.boundary_environments, progress_keys=sorted(run.progress),
                materials_ref=materials_ref, finalisation_ref=None if final is None else final.record_ref,
                git_operation_batch_refs=run.git_operation_batch_refs,
                git_operation_followup_refs=run.git_operation_followup_refs,
                events=run.events, elapsed_s=time.monotonic() - run.started, finished_at=_now()))
        finally:
            if run.sandbox is not None:
                try:
                    run.sandbox.close()
                except BaseException as exc:
                    run.error("workflow-sandbox-close", exc)
                    raise
    return BaselineReproductionRun(run.status, run.stop_reason, result, result_ref,
        run.fixed_ref, run.head, materials_ref, record_ref, directory)


__all__ = ["BaselineAgentOptions", "BaselineRunOptions", "BaselineReproductionRun",
           "baseline_document_reader", "run_baseline_reproduction"]
