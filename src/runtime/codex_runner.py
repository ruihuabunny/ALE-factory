from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from threading import BoundedSemaphore, Event
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from src.sandbox.runner import SandboxSession


class CodexRunCancelled(RuntimeError):
    """The caller cancelled this run (including while it was queued)."""


class CodexRunControl:
    """Share a process limit across workflows, with local cancellation scopes.

    A child shares its parent's semaphore. Cancelling a child stops only that
    workflow; cancelling a parent also stops all its children. No process-wide
    environment or signal handlers are changed, so worker threads can use it.
    """

    def __init__(self, max_concurrent: int = 4) -> None:
        if isinstance(max_concurrent, bool) or not isinstance(max_concurrent, int) or max_concurrent < 1:
            raise ValueError("max_concurrent must be a positive integer")
        self._slots = BoundedSemaphore(max_concurrent)
        self._local_slots: tuple[BoundedSemaphore, ...] = ()
        self._cancelled = Event()
        self._parent: CodexRunControl | None = None
        self._before_start: Callable[[], None] | None = None

    def child(self, *, before_start: Callable[[], None] | None = None, max_concurrent: int | None = None) -> CodexRunControl:
        """Optionally check a shared allocation after queueing, before launch.

        Admission checks are inherited by descendants and never run while a
        process is already executing. They must not acquire another run slot.
        """
        if max_concurrent is not None and (type(max_concurrent) is not int or max_concurrent < 1):
            raise ValueError("Child max_concurrent must be a positive integer.")
        child = CodexRunControl.__new__(CodexRunControl)
        child._slots = self._slots
        child._local_slots = (*self._local_slots, *(() if max_concurrent is None else (BoundedSemaphore(max_concurrent),)))
        child._cancelled = Event()
        child._parent = self
        child._before_start = before_start
        return child

    def _check_admission(self) -> None:
        if self._parent is not None:
            self._parent._check_admission()
        if self._before_start is not None:
            self._before_start()

    def cancel(self) -> None:
        self._cancelled.set()

    def raise_if_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise CodexRunCancelled("Codex run cancelled by caller")
        if self._parent is not None:
            self._parent.raise_if_cancelled()

    @contextmanager
    def slot(self):
        acquired: list[BoundedSemaphore] = []
        try:
            # Queue locally first so a busy workflow cannot occupy global slots.
            for gate in (*self._local_slots, self._slots):
                while True:
                    self.raise_if_cancelled()
                    if gate.acquire(timeout=0.1):
                        acquired.append(gate)
                        break
            self.raise_if_cancelled()
            self._check_admission()
            yield
        finally:
            for gate in reversed(acquired):
                gate.release()



class CodexRunError(RuntimeError):
    """One invocation failed; the stage can use kind and attempt_dir to locate its cause and logs."""

    def __init__(self, kind: str, message: str, attempt_dir: Path) -> None:
        self.kind = kind
        self.attempt_dir = attempt_dir
        super().__init__(f"{message} [kind={kind}; logs={attempt_dir}]")

def _write_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )

def _reject_non_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")

def _read_events(path: Path) -> dict[str, Any]:
    """Read logs line by line instead of loading an entire long trajectory; retain terminal status and usage."""
    summary: dict[str, Any] = {
        "thread_id": None,
        "terminal_event": None,
        "usage": None,
        "malformed_event_lines": 0,
    }
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                summary["malformed_event_lines"] += 1
                continue
            if not isinstance(event, dict):
                summary["malformed_event_lines"] += 1
                continue
            kind = event.get("type")
            if kind == "thread.started":
                summary["thread_id"] = event.get("thread_id")
            elif kind in {"turn.completed", "turn.failed"}:
                summary["terminal_event"] = kind
                if kind == "turn.completed":
                    summary["usage"] = event.get("usage")
            # An error event may recover later; determine failure from final turn status and exit code.
            # Other events are retained in full in events.jsonl; the runner does not interpret their business semantics.
    return summary

def _stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """Linux/WSL: terminate this process group, including ordinary shell/tool children."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    # Even if the main process exited, clean up group children that ignore SIGTERM.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    # Daemons that deliberately leave the process group are unmanaged; use containers/cgroups for strict resource isolation.

def _prepare_codex_output_schema(schema: dict[str, Any]) -> None:
    """Adapt the schema exported by the current contract in place."""

    # Defaults are handled by the local Pydantic model
    schema.pop("default", None)
    
    if "$ref" in schema:
        schema.pop("description", None)
        schema.pop("title", None)

    # uri is not in the officially supported format list;
    # URL validity is still checked by the returned result's HttpUrl type
    if schema.get("format") == "uri":
        schema.pop("format")

    # Require explicit output of every field defined on the current object
    properties = schema.get("properties")
    if properties is not None:
        schema["required"] = list(properties)

    # Continue processing fields and referenced model definitions
    for keyword in ("properties", "$defs"):
        for child in schema.get(keyword, {}).values():
            _prepare_codex_output_schema(child)

    # Process array elements
    items = schema.get("items")
    if isinstance(items, dict):
        _prepare_codex_output_schema(items)

    # Process union types, including string or null
    for child in schema.get("anyOf", []):
        _prepare_codex_output_schema(child)


def _validate_sandbox_paths(
    execution: SandboxSession,
    workspace: Path,
    extra_roots: Sequence[Path],
    log_root: Path,
    sandbox: str,
) -> None:
    """Check an existing grant; never add mounts or infer permissions."""
    from src.sandbox.resources import paths_overlap

    mounts = execution.spec.all_mounts
    if any(paths_overlap(log_root, mount.host_path) for mount in mounts):
        raise ValueError("Runner logs must be separate from every sandbox mount.")
    for path in (workspace, *extra_roots):
        execution.guest_path(path)  # Also rejects unmapped/noncanonical paths.
        if sandbox == "workspace-write" and not any(
            mount.mode == "rw" and path.is_relative_to(mount.host_path)
            for mount in mounts
        ):
            raise ValueError(f"Writable path is not covered by an RW sandbox mount: {path}")


def _collect_sandbox_result(io_dir: Path, result_path: Path, attempt_dir: Path) -> None:
    """After confirmed job cleanup, archive ordinary bytes without following links.

    A missing output is classified by the common exit/event checks below.
    Keep partial output on failed commands when it can be read safely.
    """
    from src.sandbox.workspace import WorkspaceSafetyError, read_workspace_file

    try:
        entry = read_workspace_file(io_dir, "result.json")
    except FileNotFoundError:
        return
    except WorkspaceSafetyError as exc:
        raise CodexRunError(
            "unsafe_output", "Sandbox response failed safe file collection", attempt_dir
        ) from exc
    if entry.data is None:
        raise CodexRunError("missing_output", "Sandbox response has no file bytes", attempt_dir)
    result_path.write_bytes(entry.data)


def run_codex(
    prompt: str,
    schema_path: Path,
    workspace: Path,
    run_dir: Path,
    timeout_s: float,
    *,
    model: str | None = "gpt-6-astra",
    reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"] | None = "max",
    sandbox: Literal["read-only", "workspace-write"] = "read-only",
    web_search: Literal["disabled", "cached", "live"] = "disabled",
    network_access: bool = False,
    profile: str | None = None,
    codex_bin: str = "codex",
    env: Mapping[str, str] | None = None,
    skip_git_repo_check: bool = False,
    output_validator: Callable[[str], Any] | None = None,
    output_transformer: Callable[[str], str] | None = None,
    run_control: CodexRunControl | None = None,
    writable_roots: Sequence[str | Path] = (),
    execution: SandboxSession | None = None,
) -> Path:
    """Execute one Codex task; return the absolute path to final JSON on success, or raise on failure.

    timeout_s limits the local Codex process or sandbox exec call, including inference, tool calls, and CLI
    internal waits. Queueing is excluded; local termination cleanup adds about 5 seconds. Sandbox identity
    lookup, lifecycle operations, and stop confirmation use their respective SbxOptions timeouts. Output collection
    and schema/business validation are outside the execution budget, which is not the stage's cumulative time allocation.
    output_validator receives raw JSON text and must raise on validation failure (its return value is unused).
    Without output_validator, local checking covers JSON syntax only; the CLI requests schema output.
    Parameter/input file errors raise ValueError/OSError before launch; the model is not called.
    run_control shares concurrent process quotas and cancellation signals; queueing is excluded from timeout_s.
    Each call still uses a separate attempt_dir and stdout/stderr files.
    writable_roots supplies additional independent working directories only for workspace-write; the caller
    binds and validates their business ownership. Each becomes --add-dir without granting their common parent.
    network_access controls command networking inside the workspace-write sandbox independently
    of web_search; explicitly off by default, it requires workspace-write when enabled and does not widen write scope.

    execution=None retains local execution; otherwise borrow an open, idle SandboxSession.
    The caller must have exclusive use of the session and hold the stage workspace/repository lock throughout.
    This function does not create, close, remove, or extend session mounts. After workflow session execution, confirm task children are reclaimed before collecting results; the workflow closes the VM.
    SandboxCleanupError propagates unchanged: the caller must not continue collecting or scheduling that workspace.
    The session primary_workspace holds a separate schema/result exchange directory for each call;
    run_dir must be separate from all mounts, and the successful return remains the host result.json path.
    In the sandbox branch codex_bin is the guest executable; env passes explicit values only without copying
    the host environment. The runner translates CLI paths; the caller must pre-map paths in prompt text.
    sandbox/network_access remain inner Codex settings; the session determines the outer network policy.
    On failure, retain exchange directories and sandbox operations logs; their locations are recorded in run.json.
    """
    if os.name != "posix":
        raise NotImplementedError("This runner targets Linux/WSL; run it inside WSL.")
    if not prompt.strip():
        raise ValueError("prompt must not be empty")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a finite positive number")
    if sandbox not in {"read-only", "workspace-write"}:
        raise ValueError("sandbox must be read-only or workspace-write")
    if web_search not in {"disabled", "cached", "live"}:
        raise ValueError("web_search must be disabled, cached, or live")
    if not isinstance(network_access, bool):
        raise ValueError("network_access must be a boolean")
    if network_access and sandbox != "workspace-write":
        raise ValueError("network_access=True requires workspace-write sandbox")
    if reasoning_effort not in {None, "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
        raise ValueError("Unsupported reasoning_effort")
    if writable_roots and sandbox != "workspace-write":
        raise ValueError("Additional writable roots require workspace-write sandbox.")
    if isinstance(writable_roots, (str, bytes, Path)):
        raise TypeError("writable_roots must be a sequence of directory paths.")

    if execution is not None:
        from src.sandbox.resources import canonical_path
        from src.sandbox.runner import SandboxSession as SessionType

        if not isinstance(execution, SessionType):
            raise TypeError("execution must be an opened SandboxSession or None.")
        workspace = canonical_path(Path(workspace).expanduser().absolute(), "workspace")
    else:
        workspace = Path(workspace).expanduser().resolve(strict=True)
    schema_path = Path(schema_path).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    extra_roots: list[Path] = []
    for value in writable_roots:
        root = Path(value).expanduser()
        if not root.is_absolute():
            raise ValueError("Each writable root must be an absolute path.")
        if execution is not None:
            from src.sandbox.resources import canonical_path

            root = canonical_path(root, "writable root")
        else:
            root = root.resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        if any(root == other or root in other.parents or other in root.parents
               for other in [workspace, *extra_roots]):
            raise ValueError("Writable roots must be distinct and disjoint from the main workspace.")
        extra_roots.append(root)
    log_root = Path(run_dir).expanduser().resolve()
    if any(root == log_root or root in log_root.parents or log_root in root.parents for root in extra_roots):
        raise ValueError("Additional writable roots must be separate from runner logs.")
    if execution is not None:
        _validate_sandbox_paths(execution, workspace, extra_roots, log_root, sandbox)
    schema = json.loads(
        schema_path.read_text(encoding="utf-8"),
        parse_constant=_reject_non_json_constant,
    )
    if not isinstance(schema, dict) or not schema:
        raise ValueError("schema_path must contain a nonempty JSON Schema object")

    # Adapt before saving and passing to Codex
    _prepare_codex_output_schema(schema)

    if execution is None:
        child_env = os.environ.copy()
        if env is not None:
            child_env.update(env)
        executable = shutil.which(codex_bin, path=child_env.get("PATH", os.defpath))
        if executable is None:
            raise FileNotFoundError(f"Cannot find Codex executable: {codex_bin}")
        executable = str(Path(executable).resolve())
    else:
        # This executable and these explicit environment values belong to guest.
        executable = codex_bin
        child_env = dict(env or {})

    run_dir = Path(run_dir).expanduser().resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    attempt_dir = Path(tempfile.mkdtemp(prefix="codex-", dir=run_dir))
    prompt_path = attempt_dir / "prompt.txt"
    schema_copy = attempt_dir / "output_schema.json"
    result_path = attempt_dir / "result.json"
    events_path = attempt_dir / "events.jsonl"
    stderr_path = attempt_dir / "stderr.log"
    metadata_path = attempt_dir / "run.json"
    prompt_path.write_text(prompt, encoding="utf-8")
    _write_json(schema_copy, schema)
    # Keep the established log files even when cancellation happens in queue.
    events_path.touch()
    stderr_path.touch()

    metadata: dict[str, Any] = {
        "schema_version": "0.2",  # Log format version for this file, not a business contract version
        "attempt_id": attempt_dir.name,
        "status": "queued",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace),
        "writable_roots": [str(root) for root in extra_roots],
        "schema_source": str(schema_path),
        "command": None,
        "execution_backend": "local" if execution is None else "sbx",
        "requested_model": model,
        "reasoning_effort": reasoning_effort,
        "network_access": network_access,
        "profile": profile,
        "timeout_s": timeout_s,
        "contract_validated": False,
        "returncode": None,
        "error_kind": None,
        "queue_wait_s": None,
    }
    if execution is not None:
        metadata.update(
            sandbox_name=execution.name,
            sandbox_state_dir=str(execution.state_dir),
            sandbox_operations_dir=str(execution.state_dir / "operations"),
            sandbox_io_dir=None,
            sandbox_command_record=None,
            quiescent=execution.quiescent,
        )
    _write_json(metadata_path, metadata)
    started = time.monotonic()
    process: subprocess.Popen[bytes] | None = None
    returncode: int | None = None
    control = run_control if run_control is not None else CodexRunControl(1)
    try:
        with control.slot():
            io_dir: Path | None = None
            if execution is None:
                command_workspace = str(workspace)
                command_schema = str(schema_copy)
                command_result = str(result_path)
                command_roots = [str(root) for root in extra_roots]
            else:
                from src.sandbox.runner import SandboxBusyError

                # Preparation must not race a previous writer or another borrower.
                if not execution.quiescent:
                    raise SandboxBusyError("Borrow an idle, exclusively held sandbox session.")
                execution.spec.validate_paths(private_directory=attempt_dir)
                _validate_sandbox_paths(execution, workspace, extra_roots, run_dir, sandbox)
                io_dir = Path(tempfile.mkdtemp(prefix="codex-", dir=execution.spec.primary_workspace))
                metadata["sandbox_io_dir"] = str(io_dir)
                _write_json(io_dir / "output_schema.json", schema)
                command_workspace = execution.guest_path(workspace)
                command_schema = execution.guest_path(io_dir / "output_schema.json")
                command_result = execution.guest_path(io_dir / "result.json")
                command_roots = [execution.guest_path(root) for root in extra_roots]
                metadata.update(guest_workspace=command_workspace, guest_writable_roots=command_roots)

            # argv is passed without a shell; '-' reads the prompt through stdin.
            command = [
                executable, "exec",
                "--cd", command_workspace,
                "--sandbox", sandbox,
                "--json",
                "--color", "never",
                "--output-schema", command_schema,
                "--output-last-message", command_result,
                "-c", 'approval_policy="never"',
                "-c", f"web_search={json.dumps(web_search)}",
            ]
            if sandbox == "workspace-write":
                command.extend(["-c", f"sandbox_workspace_write.network_access={json.dumps(network_access)}"])
            if model is not None:
                command.extend(["--model", model])
            if reasoning_effort is not None:
                command.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
            if profile is not None:
                command.extend(["--profile", profile])
            if skip_git_repo_check:
                command.append("--skip-git-repo-check")
            for root in command_roots:
                command.extend(["--add-dir", root])
            command.append("-")

            metadata.update(status="running", queue_wait_s=round(time.monotonic() - started, 3),
                            process_started_at=datetime.now(timezone.utc).isoformat(), command=command)
            _write_json(metadata_path, metadata)
            if execution is None:
                # Spool streams directly; long traces cannot fill a PIPE.
                with prompt_path.open("rb") as stdin, events_path.open("wb") as stdout, \
                        stderr_path.open("wb") as stderr:
                    process = subprocess.Popen(
                        command,
                        cwd=workspace,
                        env=child_env,
                        stdin=stdin,
                        stdout=stdout,
                        stderr=stderr,
                        start_new_session=True,
                    )
                    deadline = time.monotonic() + timeout_s
                    try:
                        while True:
                            control.raise_if_cancelled()
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise subprocess.TimeoutExpired(command, timeout_s)
                            try:
                                process.wait(timeout=min(0.1, remaining))
                                break
                            except subprocess.TimeoutExpired:
                                continue
                    except subprocess.TimeoutExpired as exc:
                        _stop_process_group(process)
                        raise CodexRunError("timeout", "Codex exceeded timeout_s", attempt_dir) from exc
                    except BaseException:
                        _stop_process_group(process)
                        raise

                    # Stop ordinary tool children before releasing the slot.
                    _stop_process_group(process)
                    returncode = process.returncode
            else:
                # Lazy imports preserve the original local-only import path.
                from src.sandbox.runner import (
                    SandboxCancelledError, SandboxCleanupError, SandboxTimeoutError,
                )

                try:
                    outcome = execution.run(
                        command, cwd=workspace, env=child_env,
                        stdin=prompt.encode("utf-8"), timeout_s=timeout_s,
                        cancel_check=control.raise_if_cancelled, check=False,
                    )
                    try:
                        returncode = outcome.returncode
                        metadata.update(
                            sandbox_command_record=str(outcome.record_path),
                            sandbox_stdout_path=str(outcome.stdout_path),
                            sandbox_stderr_path=str(outcome.stderr_path),
                        )
                    finally:
                        # A workflow job supervises and reaps its descendants.
                        # Legacy sessions retain their stop-before-read behavior.
                        execution.finish_operation()
                except SandboxCleanupError:
                    metadata.update(status="failed", error_kind="sandbox_cleanup", quiescent=False)
                    raise
                except SandboxTimeoutError as exc:
                    raise CodexRunError(
                        "timeout", "Sandbox Codex execution timed out; see sandbox operations", attempt_dir
                    ) from exc
                except SandboxCancelledError as exc:
                    raise CodexRunCancelled("Sandbox Codex run cancelled") from exc

                shutil.copyfile(outcome.stdout_path, events_path)
                shutil.copyfile(outcome.stderr_path, stderr_path)
                if io_dir is not None:
                    _collect_sandbox_result(io_dir, result_path, attempt_dir)

        control.raise_if_cancelled()
        if returncode != 0:
            raise CodexRunError("process_failed", "Codex exited unsuccessfully; see stderr.log", attempt_dir)
        events = _read_events(events_path)
        if events["malformed_event_lines"] or events["terminal_event"] != "turn.completed":
            raise CodexRunError("incomplete_turn", "Missing successful terminal event or invalid event stream", attempt_dir)
        if not result_path.is_file():
            raise CodexRunError("missing_output", "Codex did not write a final response", attempt_dir)
        try:
            output_text = result_path.read_text(encoding="utf-8")
            json.loads(output_text, parse_constant=_reject_non_json_constant)
        except (UnicodeError, ValueError) as exc:
            raise CodexRunError("invalid_json", "Final response is not valid JSON", attempt_dir) from exc
        if output_transformer is not None:
            # Preserve guest bytes before applying a caller-owned path transport.
            (attempt_dir / "guest_result.json").write_text(output_text, encoding="utf-8")
            output_text = output_transformer(output_text)
            json.loads(output_text, parse_constant=_reject_non_json_constant)
            result_path.write_text(output_text, encoding="utf-8")
        if output_validator is not None:
            try:
                output_validator(output_text)
            except Exception as exc:
                raise CodexRunError("invalid_output", "Final response failed output_validator", attempt_dir) from exc
            metadata["contract_validated"] = True
        metadata["status"] = "completed"
        return result_path
    except CodexRunError as exc:
        metadata.update(status="failed", error_kind=exc.kind)
        raise
    except (CodexRunCancelled, KeyboardInterrupt, SystemExit):
        metadata.update(status="cancelled", error_kind="cancelled")
        raise
    except OSError as exc:
        metadata.update(status="failed", error_kind="io_error")
        raise CodexRunError("io_error", "Could not launch Codex or read/write run files", attempt_dir) from exc
    except Exception:
        # Preserve infrastructure classifications, especially cleanup uncertainty.
        if metadata["error_kind"] is None:
            metadata.update(status="failed", error_kind="runner_error")
        raise
    finally:
        # Failed diagnostics must never hide SandboxCleanupError (or cancellation).
        active_error = sys.exception()
        try:
            metadata["finished_at"] = datetime.now(timezone.utc).isoformat()
            metadata["elapsed_s"] = round(time.monotonic() - started, 3)
            metadata["returncode"] = process.returncode if process is not None else returncode
            if execution is not None:
                metadata["quiescent"] = execution.quiescent
            if events_path.exists():
                metadata.update(_read_events(events_path))
            _write_json(metadata_path, metadata)
        except Exception as log_error:
            if active_error is None:
                raise
            active_error.add_note(f"Could not finalise Codex run metadata: {log_error}")
