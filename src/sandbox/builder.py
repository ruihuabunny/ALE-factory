"""Build and observe environments through an explicitly borrowed sandbox.

Stage allocates environment IDs, admits resources and holds repository locks
around the ENTIRE sandbox_session context. This module neither launches host
application code nor opens/reuses sandboxes, acquires locks, calls agents, or
publishes EnvironmentManifest/WorkspaceState records. Agents may build using
the same runner handle; probe_python_environment then observes their result.

run_build_steps executes a caller-supplied recipe, stopping at the first nonzero
exit. It does not discover dependencies or choose a scientific readiness verdict.
Partial environments and all command logs remain available after failure; no
rollback, deletion, implicit installation or host-execution fallback occurs.

Both operations stop and verify the borrowed VM before returning, without
closing its lease or removing its filesystem. Later commands may restart that
same VM under the same grant. Caller must exclusively borrow the session for
the whole operation, including against direct runner/agent calls. A cleanup
failure propagates as SandboxCleanupError: stage must block further workspace
writers/capture, not treat it as an ordinary failed build. Input validation
before admission does not change session state.

Receipts live under the runner's private state_dir/environment directory, never
in agent mounts. Stage must archive them into its own immutable records. Env
values are omitted from recipe metadata; argv/stdin/stdout/stderr may still
contain secrets and must not be published blindly. Time budgets cover command
work and are checked between operations; runner control/cleanup calls and host
filesystem durability retain their own timing bounds.
"""
from __future__ import annotations

from _thread import LockType
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import threading
import time
from types import MappingProxyType
from typing import Any, Literal
from uuid import uuid4
from weakref import WeakKeyDictionary

from .resources import canonical_path, positive_seconds
from .runner import (
    SandboxBusyError, SandboxCleanupError, SandboxCommandResult, SandboxSession,
    SandboxTimeoutError,
)


_BORROWS: WeakKeyDictionary[SandboxSession, LockType] = WeakKeyDictionary()
_BORROWS_LOCK = threading.Lock()
_PROBE_LIMIT = 64 * 1024
_PYTHON_PROBE = """import json, os, sys
print(json.dumps({
    'protocol': 'ale-python-environment-v1',
    'prefix': sys.prefix,
    'resolved_prefix': os.path.realpath(sys.prefix),
    'base_prefix': getattr(sys, 'base_prefix', sys.prefix),
    'executable': sys.executable,
    'version': sys.version,
    'implementation': sys.implementation.name,
}, ensure_ascii=True))
"""


@dataclass(frozen=True, kw_only=True)
class EnvironmentBuildStep:
    """One explicit guest command, with a host cwd inside a granted mount.

    argv is already guest argv: paths in arguments are NOT rewritten. env is
    forwarded only to this command. A setup cwd requires a RW grant; a check
    may use RO. These labels describe intent, not per-command permissions:
    every command still sees ALL mounts of its session. timeout_s optionally
    caps this step within the overall run budget. Shells require explicit argv.
    """

    step_id: str
    argv: tuple[str, ...]
    cwd: Path
    phase: Literal["setup", "check"] = "setup"
    timeout_s: float | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    stdin: bytes | None = None

    def __post_init__(self) -> None:
        if (not isinstance(self.step_id, str) or not self.step_id.strip()
                or any(ord(c) < 32 for c in self.step_id)):
            raise ValueError("step_id must be nonempty text without control characters.")
        if isinstance(self.argv, (str, bytes)):
            raise TypeError("argv must be a sequence of guest arguments, not a shell string.")
        argv = tuple(self.argv)
        if (not argv or any(not isinstance(a, str) or "\0" in a for a in argv)
                or not argv[0]):
            raise ValueError("argv must have a nonempty executable and strings without NUL.")
        cwd = canonical_path(self.cwd, "build cwd")
        if not cwd.is_dir():
            raise NotADirectoryError(cwd)
        if self.phase not in {"setup", "check"}:
            raise ValueError("phase must be 'setup' or 'check'.")
        if self.timeout_s is not None:
            positive_seconds(self.timeout_s, "step timeout_s")
        if not isinstance(self.env, Mapping):
            raise TypeError("env must be an explicit mapping.")
        env = dict(self.env)
        for key, value in env.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError("Invalid guest environment variable name.")
            if not isinstance(value, str) or "\0" in value:
                raise ValueError("Guest environment values must be strings without NUL.")
        if self.stdin is not None and not isinstance(self.stdin, bytes):
            raise TypeError("stdin must be bytes or None.")
        object.__setattr__(self, "argv", argv)
        object.__setattr__(self, "cwd", cwd)
        object.__setattr__(self, "env", MappingProxyType(env))


@dataclass(frozen=True, kw_only=True)
class EnvironmentStepResult:
    step_id: str
    phase: Literal["setup", "check"]
    command: SandboxCommandResult


@dataclass(frozen=True, kw_only=True)
class EnvironmentBuildResult:
    """Completed command evidence, not environment readiness or reproducibility.

    Returned only after a confirmed stop. The files persist, and restart is
    possible; this receipt does not promise continued quiescence after return.
    Infrastructure/timeout/cancellation exceptions propagate with logs retained.
    """

    workspace_id: str
    environment_id: str
    sandbox_name: str
    spec_fingerprint: str
    steps: tuple[EnvironmentStepResult, ...]
    failed_step_id: str | None
    skipped_step_ids: tuple[str, ...]
    record_path: Path

    @property
    def succeeded(self) -> bool:
        return self.failed_step_id is None


@dataclass(frozen=True, kw_only=True)
class PythonEnvironmentInfo:
    """Values reported by the invoked interpreter, not a trusted attestation."""

    prefix: str
    resolved_prefix: str
    base_prefix: str
    executable: str
    version: str
    implementation: str


@dataclass(frozen=True, kw_only=True)
class PythonEnvironmentProbe:
    """A bounded observation with raw evidence, returned after a confirmed stop.

    failure is set on nonzero exit, malformed output or a prefix mismatch.
    reported may be retained on mismatch to diagnose the wrong environment.
    A successful probe says nothing about installed-package completeness.
    """

    workspace_id: str
    environment_id: str
    sandbox_name: str
    spec_fingerprint: str
    repo: Path
    expected_prefix: str
    command: SandboxCommandResult
    reported: PythonEnvironmentInfo | None
    failure: str | None
    record_path: Path

    @property
    def succeeded(self) -> bool:
        return self.failure is None


def _write_json(path: Path, value: Any) -> None:
    """Create a private receipt once; never replace an earlier observation."""
    raw = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _command_record(result: SandboxCommandResult) -> dict[str, Any]:
    return dict(sandbox_name=result.sandbox_name, argv=list(result.argv),
                guest_cwd=result.guest_cwd, returncode=result.returncode,
                elapsed_s=result.elapsed_s, stdout_path=str(result.stdout_path),
                stderr_path=str(result.stderr_path), record_path=str(result.record_path))


@dataclass
class _Operation:
    directory: Path
    binding: dict[str, Any]
    facts: dict[str, Any] = field(default_factory=dict)

    @property
    def record_path(self) -> Path:
        return self.directory / "result.json"


@contextmanager
def _operation(execution: SandboxSession, kind: str, request: dict[str, Any]) -> Iterator[_Operation]:
    # Serializes builder calls, not arbitrary calls made directly to runner.
    with _BORROWS_LOCK:
        mutex = _BORROWS.setdefault(execution, threading.Lock())
    if not mutex.acquire(blocking=False):
        raise SandboxBusyError("Another environment operation is borrowing this session.")
    try:
        execution.spec.validate_paths(private_directory=execution.state_dir)
        parent = canonical_path(execution.state_dir / "environment", "environment receipts", must_exist=False)
        parent.mkdir(mode=0o700, exist_ok=True)
        directory = parent / uuid4().hex
        directory.mkdir(mode=0o700)
        binding = dict(workspace_id=execution.spec.workspace_id,
                       environment_id=execution.spec.environment_id, sandbox_name=execution.name,
                       spec_fingerprint=execution.spec.fingerprint(execution.options.paths))
        operation = _Operation(directory, binding, dict(status="running", commands=[]))
        started = time.monotonic()
        failure: BaseException | None = None
        try:
            _write_json(directory / "request.json", dict(version=1, kind=kind, **binding,
                sandbox_spec=execution.spec.manifest(execution.options.paths), **request))
            yield operation
        except BaseException as exc:
            failure = exc
            operation.facts.update(status="interrupted", error_type=type(exc).__name__, error=str(exc))
            raise
        finally:
            cleanup: SandboxCleanupError | None = None
            try:
                execution.stop()
            except BaseException as exc:
                cleanup = exc if isinstance(exc, SandboxCleanupError) else SandboxCleanupError(
                    "Could not stop the borrowed environment sandbox; retain locks/quarantine the workspace.",
                    name=execution.name, state_dir=execution.state_dir)
                if cleanup is not exc:
                    cleanup.__cause__ = exc
                operation.facts.update(status="cleanup_failed", cleanup_error_type=type(exc).__name__,
                                       cleanup_error=str(exc))
            operation.facts.update(quiescent=cleanup is None, elapsed_s=time.monotonic() - started)
            try:
                _write_json(operation.record_path, dict(version=1, kind=kind, **binding,
                    runner_operations_dir=str(execution.state_dir / "operations"), **operation.facts))
            except Exception as record_error:
                retained_error = cleanup if cleanup is not None else failure
                if retained_error is None:
                    raise
                retained_error.add_note(f"Cannot finish environment receipt {operation.record_path}: {record_error}")
            if cleanup is not None:
                raise cleanup
    finally:
        mutex.release()


def _validate_execution(execution: SandboxSession, cancel_check: Callable[[], None] | None) -> None:
    if not isinstance(execution, SandboxSession) or not execution.name:
        raise TypeError("execution must be a session opened by sandbox_session().")
    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable or None.")


def _remaining(deadline: float, cancel_check: Callable[[], None] | None) -> float:
    if cancel_check is not None:
        cancel_check()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SandboxTimeoutError("Environment operation exhausted its command budget.")
    return remaining


def run_build_steps(
    execution: SandboxSession, steps: Sequence[EnvironmentBuildStep], *, timeout_s: float,
    cancel_check: Callable[[], None] | None = None,
) -> EnvironmentBuildResult:
    """Run a nonempty explicit recipe, retaining failures and stopping the VM.

    All steps are validated before running any command. A nonzero exit returns
    a failed result and skips the remaining steps. Timeout/cancellation/runner
    failures propagate unchanged if cleanup succeeds; their partial receipts
    remain under state_dir/environment. No command is retried automatically.
    """
    _validate_execution(execution, cancel_check)
    seconds = positive_seconds(timeout_s, "timeout_s")
    if isinstance(steps, (str, bytes)):
        raise TypeError("steps must be a sequence of EnvironmentBuildStep objects.")
    recipe = tuple(steps)
    if not recipe or any(not isinstance(step, EnvironmentBuildStep) for step in recipe):
        raise ValueError("A recipe must contain at least one EnvironmentBuildStep.")
    if len({step.step_id for step in recipe}) != len(recipe):
        raise ValueError("step_id must be unique within a recipe.")
    for step in recipe:
        execution.guest_path(step.cwd)
        grant = next(m for m in execution.spec.all_mounts if step.cwd.is_relative_to(m.host_path))
        if step.phase == "setup" and grant.mode != "rw":
            raise ValueError("Setup commands require a writable cwd grant.")
    request = dict(timeout_s=seconds, steps=[dict(step_id=s.step_id, phase=s.phase,
        argv=list(s.argv), host_cwd=str(s.cwd), guest_cwd=execution.guest_path(s.cwd),
        timeout_s=s.timeout_s, environment_keys=sorted(s.env),
        stdin_bytes=None if s.stdin is None else len(s.stdin)) for s in recipe])
    deadline = time.monotonic() + seconds
    results: list[EnvironmentStepResult] = []
    failed: str | None = None

    def check_budget() -> None:
        _remaining(deadline, cancel_check)

    with _operation(execution, "build_steps", request) as operation:
        operation.facts["pending_step_ids"] = [s.step_id for s in recipe]
        for index, step in enumerate(recipe):
            operation.facts["active_step_id"] = step.step_id
            remaining = _remaining(deadline, cancel_check)
            command = execution.run(step.argv, cwd=step.cwd, env=step.env, stdin=step.stdin,
                timeout_s=min(remaining, step.timeout_s) if step.timeout_s is not None else remaining,
                check=False, cancel_check=check_budget)
            results.append(EnvironmentStepResult(step_id=step.step_id, phase=step.phase, command=command))
            observation = dict(step_id=step.step_id, phase=step.phase, command=_command_record(command))
            operation.facts["commands"].append(observation)
            operation.facts["pending_step_ids"] = [s.step_id for s in recipe[index + 1:]]
            _write_json(operation.directory / f"step-{index + 1:04d}.json", observation)
            if command.returncode != 0:
                failed = step.step_id
                break
        operation.facts.update(status="succeeded" if failed is None else "failed",
                               active_step_id=None, failed_step_id=failed)
    return EnvironmentBuildResult(**operation.binding, steps=tuple(results), failed_step_id=failed,
        skipped_step_ids=tuple(s.step_id for s in recipe[len(results):]), record_path=operation.record_path)


def _guest_absolute(value: str, label: str) -> str:
    """Lexical guest validation only: NEVER resolve a guest path on the host."""
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        raise ValueError(f"Python observation contains an invalid {label}.")
    path = PurePosixPath(value)
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts:
        raise ValueError(f"Python observation contains a non-absolute {label}.")
    return str(path)


def _probe_info(path: Path) -> PythonEnvironmentInfo:
    """Read only a bounded regular stdout file owned by the runner."""
    canonical_path(path.parent, "probe output directory")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > _PROBE_LIMIT:
            raise ValueError("Python observation is not a bounded regular output file.")
        raw = stream.read(_PROBE_LIMIT + 1)
        after = os.fstat(stream.fileno())
        fields = ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns", "st_nlink")
        if len(raw) > _PROBE_LIMIT or any(getattr(before, k) != getattr(after, k) for k in fields):
            raise ValueError("Python observation changed while being read or exceeded its size limit.")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Python observation contains duplicate JSON keys.")
            result[key] = value
        return result

    def reject_constant(value: str) -> Any:
        raise ValueError("Python observation contains a non-finite JSON value.")

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=reject_constant)
    except (UnicodeError, RecursionError, ValueError) as exc:
        raise ValueError("Python observation is not one valid JSON object; see raw stdout.") from exc
    keys = {"prefix", "resolved_prefix", "base_prefix", "executable", "version", "implementation"}
    if (not isinstance(data, dict) or set(data) != keys | {"protocol"}
            or data["protocol"] != "ale-python-environment-v1"
            or any(not isinstance(data[k], str) or not data[k].strip() for k in keys)):
        raise ValueError("Python observation does not match the probe protocol.")
    values = {k: data[k] for k in keys}
    for key in ("prefix", "resolved_prefix", "base_prefix", "executable"):
        values[key] = _guest_absolute(values[key], key)
    return PythonEnvironmentInfo(**values)


def probe_python_environment(
    execution: SandboxSession, *, repo: Path, timeout_s: float,
    venv_relative: str = ".venv", python_name: str = "python",
    cancel_check: Callable[[], None] | None = None,
) -> PythonEnvironmentProbe:
    """Observe a repo-local POSIX venv inside the same explicitly granted VM.

    repo must be one explicit repository mount, RO or RW, not primary task IO.
    The venv and bin directories must not traverse host symlinks. The Python
    executable itself MAY be a normal venv symlink to a guest interpreter: map
    its parent and append the filename without resolving that link on the host.
    The fixed -I -B -c probe ignores caller-provided interpreter arguments. It
    still executes environment code (including possible site hooks) in the VM;
    -I is not a security boundary, and the JSON response is untrusted evidence.

    No packages are installed and no Git/manifest/readiness checks are inferred.
    Existing host-created venvs are not migrated by this function. The chosen
    environment must actually be executable inside this sandbox.
    """
    _validate_execution(execution, cancel_check)
    seconds = positive_seconds(timeout_s, "timeout_s")
    root = canonical_path(repo, "repo")
    if not root.is_dir() or not any(m.host_path == root for m in execution.spec.mounts):
        raise ValueError("repo must be an explicitly mounted repository directory.")
    if (not isinstance(venv_relative, str) or not venv_relative
            or any(ord(c) < 32 for c in venv_relative) or "\\" in venv_relative):
        raise ValueError("venv_relative must be a canonical relative POSIX directory.")
    relative = PurePosixPath(venv_relative)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts or str(relative) != venv_relative:
        raise ValueError("venv_relative must be a canonical relative POSIX directory.")
    if not isinstance(python_name, str) or not re.fullmatch(r"python(?:\d+(?:\.\d+)*)?", python_name):
        raise ValueError("python_name must be a Python executable basename, without arguments.")
    venv = canonical_path(root / venv_relative, "venv", must_exist=False)
    bin_dir = canonical_path(venv / "bin", "venv bin", must_exist=False)
    expected = execution.guest_path(venv)
    guest_python = str(PurePosixPath(execution.guest_path(bin_dir)) / python_name)
    argv = (guest_python, "-I", "-B", "-c", _PYTHON_PROBE)
    request = dict(host_repo=str(root), guest_repo=execution.guest_path(root),
                   expected_prefix=expected, argv=list(argv), timeout_s=seconds)
    deadline = time.monotonic() + seconds
    reported: PythonEnvironmentInfo | None = None
    failure: str | None = None

    def check_budget() -> None:
        _remaining(deadline, cancel_check)

    with _operation(execution, "python_probe", request) as operation:
        command = execution.run(argv, cwd=root, timeout_s=_remaining(deadline, cancel_check),
                                check=False, cancel_check=check_budget)
        operation.facts["commands"].append(_command_record(command))
        if command.returncode != 0:
            failure = f"Python probe exited {command.returncode}; see command stdout/stderr."
        else:
            try:
                reported = _probe_info(command.stdout_path)
                if reported.prefix != expected or reported.resolved_prefix != expected:
                    failure = "Python prefix differs from this repository's declared guest venv."
            except (ValueError, OSError) as exc:
                failure = str(exc)
        operation.facts.update(status="observed" if failure is None else "failed", failure=failure,
            expected_prefix=expected, reported=None if reported is None else dict(
                prefix=reported.prefix, resolved_prefix=reported.resolved_prefix,
                base_prefix=reported.base_prefix, executable=reported.executable,
                version=reported.version, implementation=reported.implementation))
    return PythonEnvironmentProbe(**operation.binding, repo=root, expected_prefix=expected,
        command=command, reported=reported, failure=failure, record_path=operation.record_path)


__all__ = ["EnvironmentBuildStep", "EnvironmentStepResult", "EnvironmentBuildResult",
           "PythonEnvironmentInfo", "PythonEnvironmentProbe", "run_build_steps", "probe_python_environment"]
