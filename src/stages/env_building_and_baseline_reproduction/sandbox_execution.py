"""Stage-owned grants and lifecycle for one workflow's sandbox execution.

The existing WorkspaceAccess is mandatory. Repo mounts reflect the complete
read/write set, never the workspace parent. Exact grants retain their VM and
system dependencies; a changed grant uses a separate, explicitly identified VM.
One workflow activates at most one VM (including probes/collectors) at a time.
The attempt/state chain is serial: each workflow has one Codex call at a time.
Concurrency across independent workflows uses separate sandbox instances.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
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
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.sandbox.builder import probe_python_environment
from src.sandbox.resources import AccessMode, SandboxLimits, SandboxMount, SandboxNetwork, SandboxSpec, canonical_path
from src.sandbox.runner import SandboxCleanupError, SandboxSession, sandbox_session
from src.sandbox.workspace import (
    GitCollectionCommand, GitOutputPath, audit_workspace, git_collection,
    read_workspace_file,
)
from .stage_records import WorkspaceAccess, require_separate, write_bytes, write_json

T = TypeVar("T")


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
        self._written_grants: dict[str, tuple[str, ...]] = {}
        self.output_copies: dict[tuple[str, str], DocumentRef] = {}
        self._used: set[str] = set()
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

    @contextmanager
    def borrow(self, access: WorkspaceAccess, *, write_repo_ids: Sequence[str] = (),
               read_repo_ids: Sequence[str] | None = None) -> Iterator[SandboxSession]:
        """Hold the caller's grant through open, command completion and close."""
        with self._gate:
            self.ensure_quiescent()
            writers = tuple(sorted(set(write_repo_ids)))
            readers = tuple(sorted(access.read_repo_ids if read_repo_ids is None else set(read_repo_ids)))
            access.require(self.workspace, read_repo_ids=readers, write_repo_ids=writers)
            root = Path(self.workspace.workspace_ref)
            mounts: dict[Path, AccessMode] = {}
            for repo in self.workspace.repositories:
                if repo.repo_id not in set(readers) | set(writers):
                    continue
                path = root / repo.repo_path
                if not path.exists() and repo.repo_id not in writers:
                    continue  # An absent repo remains an explicit stage gap.
                canonical_path(path, "authorized repository")
                audit_workspace(path, guest_symlink_roots=(".venv",))
                mounts[path] = "rw" if repo.repo_id in writers else "ro"
            for path in self.snapshots.values():
                if path.is_dir():
                    canonical_path(path, "source snapshot")
                    if self.factory_root.is_relative_to(path):
                        raise ValueError("A snapshot grant cannot expose the factory source tree.")
                    audit_workspace(path)
                    if path in mounts:
                        raise ValueError("A source snapshot cannot also be a live workspace repository.")
                    mounts[path] = "ro"
            mounts[self.directory / "inputs"] = "ro"
            key = sha256(json.dumps(sorted((str(p), mode) for p, mode in mounts.items())).encode()).hexdigest()[:24]
            exchange = self.directory / "exchange" / key
            exchange.mkdir(exist_ok=True)
            spec = SandboxSpec(workspace_id=self.workspace.workspace_id,
                environment_id=self.workspace.workspace_id + ":sandbox:" + key,
                template=self.options.template, primary_workspace=exchange,
                mounts=tuple(SandboxMount(host_path=p, mode=mode) for p, mode in sorted(mounts.items())),
                limits=SandboxLimits(cpus=self.options.cpus, memory_mib=self.options.memory_mib),
                network=SandboxNetwork(allow_hosts=self.options.allow_hosts, deny_hosts=self.options.deny_hosts))
            control = self.directory / "control" / key
            try:
                with sandbox_session(spec, state_dir=control, options=self.controller, reuse=key in self._used) as execution:
                    self._active = execution
                    self._used.add(key)
                    for repo_id in writers:
                        self._written_grants[repo_id] = writers
                    access.require(self.workspace, read_repo_ids=readers, write_repo_ids=writers)
                    yield execution
            except SandboxCleanupError as exc:
                self._poison(exc)
                raise
            finally:
                self._active = None

    def _documents(self, payload: Any) -> list[dict[str, str]]:
        """Copy only hash-bound inputs through the stage's authorized reader."""
        seen: set[tuple[str, str]] = set()
        locations: list[dict[str, str]] = []
        total = 0

        def walk(value: Any) -> None:
            nonlocal total
            if isinstance(value, BaseModel):
                value = value.model_dump(mode="json")
            if isinstance(value, Mapping):
                if isinstance(value.get("ref"), str) and isinstance(value.get("sha256"), str):
                    key = (value["ref"], value["sha256"])
                    if key in seen:
                        return
                    seen.add(key)
                    if len(seen) > 4096:
                        raise ValueError("Sandbox input document graph is too large.")
                    ref = DocumentRef(ref=key[0], sha256=key[1])
                    try:
                        raw = self.read_document(ref)
                    except (ValueError, OSError):
                        return  # Existing validators retain missing-source diagnostics.
                    if sha256(raw).hexdigest() != ref.sha256:
                        raise ValueError("Sandbox input document hash mismatch.")
                    total += len(raw)
                    if total > 256 * 1024 * 1024:
                        raise ValueError("Sandbox input documents exceed 256 MiB.")
                    path = self.directory / "inputs" / ref.sha256
                    if not path.exists():
                        with path.open("xb") as stream:
                            stream.write(raw)
                    elif sha256(read_workspace_file(path.parent, path.name).data or b"").hexdigest() != ref.sha256:
                        raise ValueError("Retained sandbox input was changed.")
                    locations.append(dict(ref=ref.ref, sha256=ref.sha256, host_path=str(path)))
                    try:
                        document = json.loads(raw)
                    except (ValueError, UnicodeError):
                        pass
                    else:
                        walk(document)
                for item in value.values():
                    walk(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    walk(item)
        walk(payload)
        return locations

    def call(self, method: Callable[..., T], *, access: WorkspaceAccess,
             write_repo_ids: Sequence[str] = (), **arguments: Any) -> T:
        with self._gate:
            self.ensure_quiescent()
            control = arguments.get("run_control")
            if control is not None:
                control.raise_if_cancelled()
            documents = self._documents(arguments)
            if control is not None:
                control.raise_if_cancelled()
            with self.borrow(access, write_repo_ids=write_repo_ids) as execution:
                runtime = dict(arguments["runtime_context"])
                runtime["sandbox_execution"] = dict(
                    backend="sbx", sandbox_name=execution.name,
                    environment_id=execution.spec.environment_id,
                    mounts=execution.spec.manifest(execution.options.paths)["mounts"],
                    documents=[dict(ref=row["ref"], sha256=row["sha256"],
                        guest_path=execution.guest_path(row["host_path"])) for row in documents],
                    scope_note="Only an identical mount grant reuses this VM and its system packages. "
                        "Repo venv bytes persist, but changed grants do not inherit VM-local packages. "
                        "Verify dependencies in this VM before using an earlier environment readiness claim.")
                arguments["runtime_context"] = runtime
                result = method(execution=execution, **arguments)
            # Host-owned publication happens only after the VM context confirms
            # stop. Source bindings and workspace identities are never rewritten.
            access.require(self.workspace, write_repo_ids=write_repo_ids)
            return self._preserve_result(result, arguments.get("run_dir"), write_repo_ids)

    def _preserve_result(self, result: T, run_dir: Any, writers: Sequence[str]) -> T:
        if not isinstance(result, BaseModel) or not writers:
            return result
        root = Path(self.workspace.workspace_ref)
        roots = [root / repo.repo_path for repo in self.workspace.repositories if repo.repo_id in writers]
        copies: list[dict[str, Any]] = []
        retained: dict[tuple[str, str], DocumentRef] = {}

        def preserve(value: Any) -> Any:
            if isinstance(value, dict):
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
                        if key not in retained and key in self.output_copies:
                            retained[key] = self.output_copies[key]
                            copies.append(dict(source=value, stored=retained[key]))
                        if key not in retained:
                            entry = read_workspace_file(admitted, path.relative_to(admitted).as_posix())
                            raw = entry.data
                            if raw is None or sha256(raw).hexdigest() != value["sha256"]:
                                raise ValueError("Sandbox output document differs from its declared hash.")
                            destination = self.directory / "outputs" / value["sha256"]
                            if destination.exists():
                                existing = read_workspace_file(destination.parent, destination.name).data
                                if existing != raw:
                                    raise ValueError("Immutable sandbox output copy was changed.")
                                stored = DocumentRef(ref=str(destination), sha256=value["sha256"])
                            else:
                                stored = write_bytes(destination, raw, record_root=self.directory)
                            retained[key] = stored
                            self.output_copies[key] = stored
                            copies.append(dict(source=value, stored=stored))
                            # Keep authored document bytes/hash intact. Nested
                            # refs resolve through the persisted stage copy map.
                            try:
                                nested = json.loads(raw)
                            except (ValueError, UnicodeError):
                                pass
                            else:
                                preserve(nested)
                        return retained[key].model_dump(mode="json")
                return {key: preserve(item) for key, item in value.items()}
            if isinstance(value, list):
                return [preserve(item) for item in value]
            return value

        data = preserve(result.model_dump(mode="json"))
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

    def probe(self, access: WorkspaceAccess, *, repo_id: str, timeout_s: float,
              python_name: str = "python") -> dict[str, Any]:
        # Probe the VM in which the latest writable scope ran; never host Python.
        writers = self._written_grants.get(repo_id, ())
        repo = next(r for r in self.workspace.repositories if r.repo_id == repo_id)
        with self.borrow(access, write_repo_ids=writers) as execution:
            result = probe_python_environment(execution, repo=Path(self.workspace.workspace_ref) / repo.repo_path,
                timeout_s=timeout_s, python_name=python_name)
            if not result.succeeded:
                raise ValueError(result.failure or "Sandbox Python environment probe failed.")
            return dict(sandbox_name=result.sandbox_name, expected_prefix=result.expected_prefix,
                record_path=str(result.record_path), reported=None if result.reported is None else asdict(result.reported))

    @contextmanager
    def git(self, access: WorkspaceAccess, *, timeout_s: float) -> Iterator[Callable[..., subprocess.CompletedProcess[bytes]]]:
        """One stopped-before-read collector at a time, reused for adaptive queries.

        Switching repos closes the previous collector. Each contiguous repo query
        group uses one VM, including its bundle create/verify/export operations.
        """
        with self._gate:
            self.ensure_quiescent()
            deadline = time.monotonic() + timeout_s
            context = collector = None
            current: Path | None = None
            try:
                def run(repo: Path, arguments: Sequence[str], *, input_bytes: bytes | None = None,
                        allowed: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess[bytes]:
                    nonlocal context, collector, current
                    registered = next((r for r in self.workspace.repositories
                        if Path(self.workspace.workspace_ref) / r.repo_path == repo), None)
                    if registered is None:
                        raise ValueError("Git collection requires a registered workflow repository.")
                    access.require(self.workspace, read_repo_ids=[registered.repo_id])
                    if current != repo:
                        if context is not None:
                            context.__exit__(None, None, None)
                            context = collector = None
                            self._active = None
                        parent = self.directory / "collectors" / uuid4().hex
                        parent.mkdir()
                        context = git_collection(repo, workspace_id=self.workspace.workspace_id,
                            environment_id=self.workspace.workspace_id + ":collector",
                            template=self.options.template, output_directory=parent / "output",
                            state_dir=parent / "control", writers=(), options=self.controller,
                            sandbox_limits=SandboxLimits(cpus=self.options.cpus, memory_mib=self.options.memory_mib),
                            guest_symlink_roots=(".venv",), timeout_s=max(0.001, deadline - time.monotonic()))
                        collector = context.__enter__()
                        self._active = collector.execution
                        current = repo
                    assert collector is not None
                    args: list[Any] = list(arguments)
                    bundle: Path | None = None
                    if args[0] == "bundle" and len(args) > 2:
                        bundle = Path(args[2])
                        if not bundle.is_absolute() or not bundle.is_relative_to(self.directory.parent):
                            raise ValueError("Git bundle destination must belong to this run's private records.")
                        args[2] = GitOutputPath(path=sha256(str(bundle).encode()).hexdigest() + ".bundle")
                    result = collector.run(GitCollectionCommand(arguments=tuple(args), stdin=input_bytes,
                        allowed_returncodes=allowed))
                    if bundle is not None and arguments[1] == "create" and result.command.returncode == 0:
                        bundle.write_bytes(collector.read_export(args[2].path))
                    stdout = result.stdout
                    if arguments[0] == "rev-parse" and any(a in arguments for a in ("--show-toplevel", "--absolute-git-dir")):
                        # Stage path comparisons use canonical host identities; receipts retain guest bytes.
                        guest = collector.execution.guest_path(repo).encode()
                        if stdout.startswith(guest + b"/") or stdout == guest + b"\n":
                            stdout = str(repo).encode() + stdout[len(guest):]
                    return subprocess.CompletedProcess(result.command.argv, result.command.returncode, stdout, result.stderr)
                yield run
            except SandboxCleanupError as exc:
                self._poison(exc)
                raise
            finally:
                try:
                    if context is not None:
                        context.__exit__(None, None, None)
                except SandboxCleanupError as exc:
                    self._poison(exc)
                    raise
                finally:
                    self._active = None


def call_agent(method: Callable[..., T], *, sandbox: WorkflowSandbox | None,
               access: WorkspaceAccess, write_repo_ids: Sequence[str] = (), **arguments: Any) -> T:
    if sandbox is None:
        return method(**arguments)
    return sandbox.call(method, access=access, write_repo_ids=write_repo_ids, **arguments)
