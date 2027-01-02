"""One workflow, one persistent VM, serial supervised jobs and state captures.

The VM mounts the workflow repos once. Agent adapters restrict each call's
writable roots with the inner CLI sandbox; stage locks serialize checkpoints.
The owner must call close() after finalisation, including exceptional exits.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, TypeVar, cast
from uuid import uuid4

from pydantic import BaseModel

from src.config.sandbox_options import BaselineSandboxOptions
from src.contracts.models.env_building_and_baseline_reproduction.agent_context import BaselineAgentContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.environment_capture import CACHE_DIRECTORY_NAMES, ENVIRONMENT_DIRECTORY_ROOTS
from src.contracts.models.workspace import WorkspaceRef
from src.sandbox.builder import probe_python_environment
from src.sandbox.resources import AccessMode, SandboxLimits, SandboxMount, SandboxNetwork, SandboxSpec, canonical_path
from src.sandbox.runner import SandboxCleanupError, SandboxSession, sandbox_session
from src.sandbox.workspace import (
    GitCollectionCommand, GitCheckpointCommand, GitOutputPath, audit_workspace, git_collection,
    read_workspace_file,
)
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import environment_history_reference, read_nonempty_reference
from .stage_records import WorkspaceAccess, require_separate, write_bytes, write_json
from .agent_boundary import AgentCallOutcome, AgentBoundaryHook, AgentBoundaryCaptureError, AgentBoundaryStartHook

T = TypeVar("T")
_INPUT_BYTE_LIMIT = 256 * 1024 * 1024


class WorkflowSandbox:
    def __init__(self, workspace: WorkspaceRef, *, directory: Path,
                 snapshots: Mapping[str, Path], options: BaselineSandboxOptions,
                 read_document: Callable[[DocumentRef], bytes]) -> None:
        self.workspace = workspace.model_copy(deep=True)
        self.directory = canonical_path(directory, "sandbox directory", must_exist=False)
        require_separate(self.directory, Path(workspace.workspace_ref), "Sandbox/workspace")
        self.factory_root = Path(__file__).resolve().parents[3]
        require_separate(Path(workspace.workspace_ref), self.factory_root, "Workspace/factory")
        self.options, self.controller = options, options.controller()
        self.snapshots = dict(snapshots)
        self.read_document = read_document
        self._gate = threading.RLock()
        self._active: SandboxSession | None = None
        self._poisoned: SandboxCleanupError | None = None
        self._execution: SandboxSession | None = None
        self._context: Any = None
        self._closed = False
        self.output_copies: dict[tuple[str, str], DocumentRef] = {}
        self.input_copies: dict[tuple[str, str], DocumentRef] = {}
        self.document_diagnostics: list[dict[str, str]] = []
        self.directory.mkdir(parents=True, exist_ok=False)
        for name in ("control", "exchange", "inputs", "outputs", "collectors"):
            (self.directory / name).mkdir()

    def ensure_quiescent(self) -> None:
        if self._poisoned is not None:
            raise self._poisoned
        if self._active is not None:
            raise RuntimeError("Join the workflow's sandbox call before capture or another dispatch.")

    def _poison(self, error: SandboxCleanupError) -> None:
        self._poisoned = error
        write_json(self.directory / ("quarantine-" + uuid4().hex + ".json"), dict(
            workspace_id=self.workspace.workspace_id, sandbox_name=error.name,
            state_dir=str(error.state_dir), quiescent=False, error=str(error)))

    def start(self, access: WorkspaceAccess) -> SandboxSession:
        """Create the workflow's one fixed VM lazily, after repo materialization."""
        with self._gate:
            self.ensure_quiescent()
            access.require(self.workspace)
            if self._closed:
                raise RuntimeError("The workflow sandbox has already been closed.")
            if self._execution is not None:
                self._execution.finish_operation()
                return self._execution
            root = Path(self.workspace.workspace_ref)
            mounts: dict[Path, AccessMode] = {}
            for repo in self.workspace.repositories:
                path = root / repo.repo_path
                if path.is_dir():
                    canonical_path(path, "workflow repository")
                    audit_workspace(path, guest_symlink_roots=ENVIRONMENT_DIRECTORY_ROOTS,
                                    guest_cache_directory_names=CACHE_DIRECTORY_NAMES,
                                    inspect_guest_environment_contents=False)
                    mounts[path] = "rw"
            for path in self.snapshots.values():
                if path.is_dir():
                    canonical_path(path, "source snapshot")
                    if self.factory_root.is_relative_to(path) or path in mounts:
                        raise ValueError("Source snapshot mount overlaps the factory or a writable repository.")
                    audit_workspace(path)
                    mounts[path] = "ro"
            mounts[self.directory / "inputs"] = "ro"
            spec = SandboxSpec(workspace_id=self.workspace.workspace_id,
                environment_id=self.workspace.workspace_id + ":sandbox",
                template=self.options.template, primary_workspace=self.directory / "exchange",
                mounts=tuple(SandboxMount(host_path=p, mode=mode) for p, mode in sorted(mounts.items())),
                limits=SandboxLimits(cpus=self.options.cpus, memory_mib=self.options.memory_mib),
                network=SandboxNetwork(allow_hosts=self.options.allow_hosts, deny_hosts=self.options.deny_hosts))
            context = sandbox_session(spec, state_dir=self.directory / "control" / "workflow", options=self.controller)
            try:
                self._execution = context.__enter__()
            except SandboxCleanupError as exc:
                self._poison(exc)
                raise
            self._context = context
            return self._execution

    def close(self) -> None:
        """The workflow owner closes the VM once, after finalisation or abort."""
        with self._gate:
            if self._active is not None:
                raise RuntimeError("Join the active workflow task before shutdown.")
            if self._closed:
                return
            self._closed = True
            context, self._context = self._context, None
            if context is not None:
                try:
                    context.__exit__(None, None, None)
                except SandboxCleanupError as exc:
                    self._poison(exc)
                    raise

    @contextmanager
    def borrow(self, access: WorkspaceAccess, *, write_repo_ids: Sequence[str] = (),
               read_repo_ids: Sequence[str] | None = None) -> Iterator[SandboxSession]:
        """Borrow a job slot; per-call CLI permissions do not change VM mounts."""
        with self._gate:
            self.ensure_quiescent()
            writers = tuple(sorted(set(write_repo_ids)))
            readers = tuple(sorted(access.read_repo_ids if read_repo_ids is None else set(read_repo_ids)))
            access.require(self.workspace, read_repo_ids=readers, write_repo_ids=writers)
            execution = self.start(access)
            self._active = execution
            try:
                try:
                    yield execution
                finally:
                    execution.finish_operation()
            except SandboxCleanupError as exc:
                self._poison(exc)
                raise
            finally:
                self._active = None

    def _documents(self, payload: Any) -> list[dict[str, str]]:
        """Materialize readable, nonempty refs, preferring already retained copies."""
        self.document_diagnostics = []
        seen: set[tuple[str, str]] = set()
        locations: list[dict[str, str]] = []
        total = 0
        deferred: list[Any] = []

        def walk(value: Any, *, artifact: bool = False, defer: bool = False, opaque: bool = False) -> Any:
            nonlocal total
            if isinstance(value, BaseModel):
                value = value.model_dump(mode="json")
            if isinstance(value, Mapping):
                if "instance_id" in value and "content_ref" in value and "content_kind" in value:
                    walk(value["content_ref"], artifact=True)
                    return
                if isinstance(value.get("ref"), str) and isinstance(value.get("sha256"), str):
                    key = (value["ref"], value["sha256"])
                    if key in seen:
                        return
                    seen.add(key)
                    if len(seen) > 4096:
                        self.document_diagnostics.append(dict(ref=key[0], reason="Input expansion limit reached; reference was not materialized."))
                        return
                    try:
                        ref = DocumentRef(ref=key[0], sha256=key[1])
                        cached = None if artifact else self.input_copies.get(key) or self.output_copies.get(key)
                        raw = self._read_current_artifact(ref) if artifact else None
                        if raw is None:
                            raw = (read_workspace_file(Path(cached.ref).parent, Path(cached.ref).name).data
                                   if cached is not None else self.read_document(ref))
                        raw = read_nonempty_reference(ref, lambda _: raw)
                    except (ValueError, OSError, KeyError, TypeError) as exc:
                        self.document_diagnostics.append(dict(ref=key[0],
                            reason=f"Referenced material is unavailable or empty: {exc}"))
                        return
                    digest = sha256(raw).hexdigest()
                    if total + len(raw) > _INPUT_BYTE_LIMIT:
                        self.document_diagnostics.append(dict(ref=ref.ref, reason="Input expansion byte limit reached; reference was not materialized."))
                        return
                    total += len(raw)
                    if cached is not None and Path(cached.ref).is_relative_to(self.directory / "inputs"):
                        path = Path(cached.ref)
                    else:
                        path = self.directory / "inputs" / digest
                        if path.exists():
                            # Refs are availability-only. Retain the bytes just
                            # read without comparing or overwriting an old copy.
                            path = path.with_name(digest + "-" + uuid4().hex)
                        with path.open("xb") as stream:
                            stream.write(raw)
                    self.input_copies[key] = DocumentRef(ref=str(path), sha256=digest)
                    locations.append(dict(ref=ref.ref, sha256=ref.sha256, host_path=str(path)))
                    if artifact or opaque:
                        return  # Do not interpret manifest contents or metadata as dependencies.
                    try:
                        document = json.loads(raw)
                    except (ValueError, UnicodeError):
                        pass
                    else:
                        if defer:
                            deferred.append(document)
                            return document
                        walk(document)
                # Saved directory indexes are records, not requests to reopen files.
                if isinstance(value.get("root_path"), str) and isinstance(value.get("entries"), list):
                    return
                for key, item in value.items():
                    if key not in {"ignored_paths", "ignore_sources", "ignored_provenance"}:
                        walk(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)
        # A single result can link an entire checkpoint tree. Make the
        # summaries' direct targets available before expanding those trees.
        view = payload.get("agent_context") if isinstance(payload, Mapping) else None
        if isinstance(view, BaselineAgentContext):
            attempts = [*view.history, *([view.latest] if view.latest else [])]
            attempts.sort(key=lambda row: (row.contract_status == "valid", -row.attempt_index))
            logs, artifacts = [], []
            for row in attempts:
                for ref in (row.raw_output_ref, row.result_ref, row.execution_log_ref, row.validation_ref):
                    if ref is not None:
                        walk(ref, defer=True)
                runtime = walk(row.runtime_ref, defer=True)
                if isinstance(runtime, dict) and isinstance(runtime.get("runtime_logs"), dict):
                    logs.extend(runtime["runtime_logs"].values())
                report = walk(row.artifact_report_ref, defer=True)
                if isinstance(report, dict) and isinstance(report.get("items"), list):
                    artifacts.extend(item.get("stored_ref") for item in report["items"] if isinstance(item, dict))
            for ref in (*logs, *artifacts):
                walk(ref, opaque=True)
        walk(payload)
        for document in deferred:
            walk(document)
        return locations

    def call(self, method: Callable[..., T], *, access: WorkspaceAccess,
             write_repo_ids: Sequence[str] = (), agent_role: str | None = None,
             **arguments: Any) -> T:
        with self._gate:
            self.ensure_quiescent()
            control = arguments.get("run_control")
            if control is not None:
                control.raise_if_cancelled()
            # Router decisions use inline summaries and stage receipts only.
            # Materialize external references for tool-using calls, not routing.
            is_router = (agent_role or getattr(method, "__name__", "")) == "route_baseline_reproduction"
            documents = [] if is_router else self._documents(arguments)
            if control is not None:
                control.raise_if_cancelled()
            with self.borrow(access, write_repo_ids=write_repo_ids) as execution:
                runtime = dict(arguments["runtime_context"])
                runtime["sandbox_execution"] = dict(
                    backend="sbx", sandbox_name=execution.name,
                    environment_id=execution.spec.environment_id,
                    mounts=execution.spec.manifest(execution.options.paths)["mounts"],
                    git_policy="Stage owns checkpoint commits, parent/patch checks and restore. "
                        "Work on files in the current clone; do not commit, reset, switch branches, or push. "
                        "Read historical documents through the supplied version copies. Empty patches and "
                        "changes in ignored/untracked classification do not invalidate a call.",
                    scope_note="One persistent workflow VM owns all repo venvs and shared system packages. "
                        "RW mounts are the workflow boundary; this call may write only its CLI writable_roots.")
                if not is_router:
                    document_rows = [dict(ref=row["ref"], sha256=row["sha256"],
                        guest_path=execution.guest_path(row["host_path"])) for row in documents]
                    index_path = self.directory / "inputs" / ("document-index-" + uuid4().hex + ".json")
                    write_json(index_path, dict(documents=document_rows,
                        material_copies=runtime.get("material_copies", []),
                        document_diagnostics=list(self.document_diagnostics)), record_root=self.directory)
                    runtime["sandbox_execution"].update(
                        documents=document_rows,
                        documents_index=dict(guest_path=execution.guest_path(index_path),
                            document_count=len(document_rows), diagnostic_count=len(self.document_diagnostics)),
                        document_diagnostics=list(self.document_diagnostics))
                arguments["runtime_context"] = runtime
                result = method(execution=execution, **arguments)
            # Publish after the guest supervisor confirms no remaining writers.
            # The VM remains alive; source bindings and identities stay intact.
            access.require(self.workspace, write_repo_ids=write_repo_ids)
            return self._preserve_result(result, arguments.get("run_dir"), write_repo_ids)

    def _preserve_result(self, result: T, run_dir: Any, writers: Sequence[str]) -> T:
        if not isinstance(result, BaseModel):
            return result
        root = Path(self.workspace.workspace_ref)
        roots = [root / repo.repo_path for repo in self.workspace.repositories]
        copies: list[dict[str, Any]] = []
        retained: dict[tuple[str, str], DocumentRef] = {}

        def preserve(value: Any, *, follow_document_references: bool = True) -> Any:
            if isinstance(value, dict):
                if "instance_id" in value and "content_ref" in value and "content_kind" in value:
                    return value  # Stage captures current bytes independently, including rejected outputs.
                if set(value) == {"ref", "sha256"} and isinstance(value["ref"], str):
                    path = Path(value["ref"])
                    for host_root in roots:
                        guest_root = str(self.controller.paths.guest_path(host_root))
                        if value["ref"] == guest_root or value["ref"].startswith(guest_root + "/"):
                            path = Path(str(host_root) + value["ref"][len(guest_root):])
                            break
                    admitted = next((p for p in roots if path.is_absolute() and path.is_relative_to(p)), None)
                    if admitted is not None:
                        key = (value["ref"], value["sha256"])
                        historical = self.output_copies.get(key) or self.input_copies.get(key)
                        if key not in retained and historical is not None:
                            retained[key] = historical
                            copies.append(dict(source=value, stored=retained[key]))
                        if key not in retained:
                            entry = read_workspace_file(admitted, path.relative_to(admitted).as_posix())
                            raw = entry.data
                            if raw is None:
                                raise ValueError(f"Sandbox output document is unavailable: {path}")
                            digest = sha256(raw).hexdigest()
                            destination = self.directory / "outputs" / digest
                            if destination.exists():
                                existing = read_workspace_file(destination.parent, destination.name).data
                                if existing != raw:
                                    raise ValueError("Immutable sandbox output copy was changed.")
                                stored = DocumentRef(ref=str(destination), sha256=digest)
                            else:
                                stored = write_bytes(destination, raw, record_root=self.directory)
                            retained[key] = stored
                            self.output_copies[key] = stored
                            copies.append(dict(source=value, stored=stored))
                            # Keep authored document bytes/hash intact. Nested
                            # refs resolve through the persisted stage copy map.
                            if follow_document_references:
                                try:
                                    nested = json.loads(raw)
                                except (ValueError, UnicodeError):
                                    pass
                                else:
                                    preserve(nested)
                        return retained[key].model_dump(mode="json")
                if isinstance(value.get("root_path"), str) and isinstance(value.get("entries"), list):
                    return value
                return {key: preserve(item) for key, item in value.items()
                        if key not in {"ignored_paths", "ignore_sources", "ignored_provenance"}}
            if isinstance(value, list):
                return [preserve(item) for item in value]
            return value

        data = result.model_dump(mode="json")
        followups = data.pop("git_operation_followups", []) if isinstance(result, BaselineReproductionAttemptResult) else None
        histories = ([row.pop("environment") for row in data["repository_states"]]
                     if isinstance(result, (BaselineReproductionAttemptResult, BaselineReproductionResult)) else None)
        data = preserve(data)
        if histories is not None:
            for row, saved, environment in zip(result.repository_states, data["repository_states"], histories):
                reference = environment_history_reference(row.environment)
                if reference is not None:
                    retained_reference = preserve(reference.model_dump(mode="json"), follow_document_references=False)
                    environment = (retained_reference if isinstance(row.environment, DocumentRef)
                                   else {**environment, "manifest_ref": retained_reference})
                saved["environment"] = environment
        if followups is not None:
            for followup in followups:
                evidence = []
                for reference in followup["evidence_refs"]:
                    try:
                        evidence.append(preserve(reference))
                    except (ValueError, OSError, KeyError, TypeError):
                        # Retain the authored bad reference for stage feedback;
                        # an optional disposition cannot discard other results.
                        evidence.append(reference)
                followup["evidence_refs"] = evidence
            data["git_operation_followups"] = followups
        if not copies:
            return result
        assembled = type(result).model_validate(data)
        directory = canonical_path(Path(run_dir), "agent records")
        if not directory.is_relative_to(self.directory.parent):
            raise ValueError("Agent output publication must belong to the owning stage run.")
        outputs = list(directory.glob("codex-*/result.json"))
        if len(outputs) > 1:
            raise ValueError("One adapter call unexpectedly produced multiple results.")
        if outputs:
            path = outputs[0]
            original = read_workspace_file(path.parent, path.name).data
            if original is None:
                raise ValueError("Missing agent result bytes.")
            write_bytes(path.with_name("agent_result.json"), original, record_root=directory)
            # result.json is the runtime transport file, not a published stage
            # artifact. Its original bytes are now retained beside it.
            path.write_text(assembled.model_dump_json(indent=2) + "\n", encoding="utf-8")
        write_json(directory / "sandbox_document_copies.json", dict(copies=copies), record_root=directory)
        return cast(T, assembled)

    def read_artifact(self, reference: DocumentRef, *, access: WorkspaceAccess) -> bytes | None:
        """Read a declared artifact after any worker outcome, including rejection.

        The stage saves these bytes independently of the full output contract.
        None means the reference is outside the mounted workflow repositories;
        it must then be resolved by the stage's existing authorized reader.
        Cleanup failures and missing/unsafe files propagate, never fall back to
        a different path or bypass the supervisor's stopped-writer boundary.
        """
        with self._gate:
            self.ensure_quiescent()
            access.require(self.workspace, exclusive_workspace=True)
            return self._read_current_artifact(reference)

    def _read_current_artifact(self, reference: DocumentRef) -> bytes | None:
        """Resolve a mounted live path without consulting historical copy maps."""
        root = Path(self.workspace.workspace_ref)
        for repo in self.workspace.repositories:
            host_root = root / repo.repo_path
            guest_root = str(self.controller.paths.guest_path(host_root))
            path = Path(reference.ref)
            if reference.ref == guest_root or reference.ref.startswith(guest_root + "/"):
                path = Path(str(host_root) + reference.ref[len(guest_root):])
            if path.is_absolute() and path.is_relative_to(host_root):
                entry = read_workspace_file(host_root, path.relative_to(host_root).as_posix())
                if entry.data is None:
                    raise ValueError(f"Sandbox artifact is unavailable: {reference.ref}")
                return entry.data
        return None

    def probe(self, access: WorkspaceAccess, *, repo_id: str, timeout_s: float,
              python_name: str = "python") -> dict[str, Any]:
        # Probe the VM in which the latest writable scope ran; never host Python.
        writers: tuple[str, ...] = ()
        repo = next(r for r in self.workspace.repositories if r.repo_id == repo_id)
        with self.borrow(access, write_repo_ids=writers) as execution:
            result = probe_python_environment(execution, repo=Path(self.workspace.workspace_ref) / repo.repo_path,
                timeout_s=timeout_s, python_name=python_name)
            if not result.succeeded:
                raise ValueError(result.failure or "Sandbox Python environment probe failed.")
            return dict(sandbox_name=result.sandbox_name, expected_prefix=result.expected_prefix,
                record_path=str(result.record_path), reported=None if result.reported is None else asdict(result.reported))

    @contextmanager
    def git(self, access: WorkspaceAccess, *, timeout_s: float, writable: bool = False) -> Iterator[Callable[..., subprocess.CompletedProcess[bytes]]]:
        """Collect in the same idle VM, without creating or stopping collectors."""
        writers = [repo.repo_id for repo in self.workspace.repositories] if writable else ()
        with self.borrow(access, write_repo_ids=writers) as execution, ExitStack() as stack:
            deadline = time.monotonic() + timeout_s
            collector = None
            current: Path | None = None

            def run(repo: Path, arguments: Sequence[str], *, input_bytes: bytes | None = None,
                    allowed: tuple[int, ...] = (0,), index_path: Path | None = None) -> subprocess.CompletedProcess[bytes]:
                nonlocal collector, current
                registered = next((r for r in self.workspace.repositories
                    if Path(self.workspace.workspace_ref) / r.repo_path == repo), None)
                if registered is None:
                    raise ValueError("Git collection requires a registered workflow repository.")
                access.require(self.workspace, read_repo_ids=[registered.repo_id])
                if current != repo:
                    stack.close()
                    parent = self.directory / "exchange" / ("git-" + uuid4().hex)
                    parent.mkdir()
                    collector = stack.enter_context(git_collection(repo,
                        workspace_id=self.workspace.workspace_id,
                        environment_id=self.workspace.workspace_id + ":sandbox",
                        template=self.options.template, output_directory=parent / "output",
                        state_dir=self.directory / "collectors" / parent.name,
                        writers=(), options=self.controller, execution=execution,
                        guest_symlink_roots=ENVIRONMENT_DIRECTORY_ROOTS,
                        guest_cache_directory_names=CACHE_DIRECTORY_NAMES, writable=writable,
                        timeout_s=max(0.001, deadline - time.monotonic())))
                    current = repo
                assert collector is not None
                args: list[Any] = list(arguments)
                bundle: Path | None = None
                if args[0] == "bundle" and len(args) > 2:
                    bundle = Path(args[2])
                    if not bundle.is_absolute() or not bundle.is_relative_to(self.directory.parent):
                        raise ValueError("Git bundle destination must belong to this run's private records.")
                    args[2] = GitOutputPath(path=sha256(str(bundle).encode()).hexdigest() + ".bundle")
                command_type = GitCheckpointCommand if args[0] in {"add", "commit", "reset", "merge", "update-ref", "read-tree", "write-tree", "apply"} else GitCollectionCommand
                index_options = {} if index_path is None else {"index_path":
                    GitOutputPath(path=sha256(str(index_path).encode()).hexdigest() + ".index")}
                result = collector.run(command_type(arguments=tuple(args), stdin=input_bytes,
                    allowed_returncodes=allowed, **index_options))
                if bundle is not None and arguments[1] == "create" and result.command.returncode == 0:
                    bundle.write_bytes(collector.read_export(args[2].path))
                stdout = result.stdout
                if arguments[0] == "rev-parse" and any(a in arguments for a in ("--show-toplevel", "--absolute-git-dir")):
                    guest = execution.guest_path(repo).encode()
                    if stdout.startswith(guest + b"/") or stdout == guest + b"\n":
                        stdout = str(repo).encode() + stdout[len(guest):]
                return subprocess.CompletedProcess(result.command.argv, result.command.returncode, stdout, result.stderr)
            yield run


def call_agent(method: Callable[..., T], *, sandbox: WorkflowSandbox | None,
               access: WorkspaceAccess | None, write_repo_ids: Sequence[str] = (),
               after_call: AgentBoundaryHook | None = None, agent_role: str | None = None,
               before_call: AgentBoundaryStartHook | None = None,
               **arguments: Any) -> T:
    if before_call is not None:
        before_call(access)
    result: Any = None
    error: BaseException | None = None
    try:
        if sandbox is None:
            result = method(**arguments)
        else:
            if access is None:
                raise ValueError("A sandbox agent requires a live workspace grant.")
            result = sandbox.call(method, access=access, write_repo_ids=write_repo_ids,
                agent_role=agent_role, **arguments)
        return cast(T, result)
    except BaseException as exc:
        error = exc
        raise
    finally:
        if after_call is not None:
            try:
                after_call(AgentCallOutcome(agent_role or getattr(method, "__name__", "agent"),
                    Path(arguments["run_dir"]), access, tuple(write_repo_ids), result, error))
            except BaseException as capture_error:
                if error is None:
                    raise
                if isinstance(capture_error, AgentBoundaryCaptureError) and not isinstance(error, SandboxCleanupError):
                    raise capture_error from error
                error.add_note(f"Agent boundary capture also failed: {type(capture_error).__name__}: {capture_error}")
