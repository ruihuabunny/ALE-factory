"""Local sbx sessions for stage-owned, bounded execution (Python 3.12/WSL).

This module knows nothing about repo IDs, plans, scores, or Codex flags. Stage
holds its existing repository_access/workspace_exclusive context around the
ENTIRE sandbox_session context (the workflow ownership lock for persistent VMs).
It supplies a SandboxSpec made from that grant.
An agent adapter/codex_runner may call execution.run(argv, ...); direct stage
environment probes use the same method. No application code runs on the host.

One session leases one VM and runs at most one command at a time. Parallel tasks
use separate state_dir/primary_workspace pairs. A host flock protects the lease;
it is not a replacement for stage's repo locks. Successful close stops the local
VM and checks sbx ls --json for its stopped state. Files/system packages remain.
Reuse is explicit, accepts only this runner's retained identity and exact grant,
and never silently attaches to a user-named sandbox or increases mount access.

Workflow sessions supervise each guest job and reap descendants before returning
without stopping the VM. Guest timeouts with a valid idle receipt also preserve
the VM. Cancellation/transport failure or uncertain job cleanup stops it before
returning the error. If stopping cannot be confirmed, SandboxCleanupError takes precedence:
its quiescent flag is False and state.json is marked uncertain. Stage must abort
workspace scheduling/capture and retain its failure evidence, not treat this as
an ordinary ended attempt. A crashed controller likewise leaves a non-reusable
in-flight lease marker. Recovery of uncertain VM state is explicit, outside this API.

The backend uses documented LOCAL sbx create/exec/stop/ls/rm/policy commands.
No cloud, shell interpolation, host Docker socket, or implicit global policy
changes. sbx JSON schemas are version-dependent: unknown inventory shapes/states
fail visibly rather than being mistaken for absence or successful cleanup.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import threading
import time
from typing import Any
from uuid import uuid4

from .resources import SandboxSpec, SbxPathMapping, canonical_path, positive_seconds


class SandboxError(RuntimeError):
    """An infrastructure failure; never a scientific reproduction verdict."""


class SandboxBusyError(SandboxError):
    pass


class SandboxReuseError(SandboxError):
    pass


class SandboxCleanupError(SandboxError):
    """The caller must not assume writers ended or capture a stable workspace."""

    quiescent = False

    def __init__(self, message: str, *, name: str, state_dir: Path) -> None:
        super().__init__(message)
        self.name, self.state_dir = name, state_dir


class SandboxTimeoutError(SandboxError, TimeoutError):
    pass


class SandboxCancelledError(SandboxError):
    pass


@dataclass(frozen=True, kw_only=True)
class SbxOptions:
    sbx_bin: str = "sbx"
    paths: SbxPathMapping = field(default_factory=SbxPathMapping)
    operation_timeout_s: float = 120.0
    cleanup_timeout_s: float = 30.0
    workflow_lifetime: bool = False
    poll_interval_s: float = 0.1

    def __post_init__(self) -> None:
        if type(self.workflow_lifetime) is not bool:
            raise TypeError("workflow_lifetime must be boolean.")
        if not isinstance(self.sbx_bin, str) or not self.sbx_bin or "\0" in self.sbx_bin:
            raise ValueError("sbx_bin must be an executable name or path.")
        if not isinstance(self.paths, SbxPathMapping):
            raise TypeError("paths must be SbxPathMapping.")
        for label in ("operation_timeout_s", "cleanup_timeout_s", "poll_interval_s"):
            positive_seconds(getattr(self, label), label)
        if self.poll_interval_s > 1:
            raise ValueError("poll_interval_s must be <= 1 second.")
        if self.sbx_bin.lower().endswith(".exe") and self.paths.wsl_distribution is None:
            raise ValueError("Windows sbx.exe requires an explicit WSL path mapping.")


@dataclass(frozen=True, kw_only=True)
class SandboxCommandResult:
    sandbox_name: str
    argv: tuple[str, ...]
    guest_cwd: str
    returncode: int
    elapsed_s: float
    stdout_path: Path
    stderr_path: Path
    record_path: Path


class SandboxCommandError(SandboxError):
    def __init__(self, result: SandboxCommandResult) -> None:
        super().__init__(f"Sandbox command exited {result.returncode}; see {result.record_path}")
        self.result = result


def _save(path: Path, value: Any) -> None:
    """Atomic controller state; this is not stage's immutable artifact store."""
    temp = path.parent / (".sandbox-" + uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as handle:
            os.chmod(temp, 0o600)
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def _read_state(path: Path) -> dict:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 1_000_000:
            raise SandboxReuseError("Invalid sandbox controller state file.")
        data = json.load(handle)
    if not isinstance(data, dict) or data.get("version") != 1:
        raise SandboxReuseError("Unsupported sandbox controller state.")
    return data


def _kill_client(process: subprocess.Popen) -> None:
    """Reap the host client. This NEVER substitutes for stopping the VM."""
    for sig, wait in ((signal.SIGTERM, 0.5), (signal.SIGKILL, 1.0)):
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass
        try:
            process.wait(timeout=wait)
            return
        except subprocess.TimeoutExpired:
            continue
    raise SandboxError("Could not reap the local sbx client process.")


def _inventory(raw: bytes) -> list[dict]:
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise SandboxError("sbx ls --json did not return valid JSON.") from exc
    if isinstance(value, dict):
        value = value.get("sandboxes")
    if not isinstance(value, list):
        raise SandboxError("Unsupported sbx inventory shape; expected an array or {'sandboxes': [...] }.")
    rows, names = [], set()
    for row in value:
        if not isinstance(row, dict):
            raise SandboxError("Malformed sbx inventory entry.")
        name = row.get("name")
        if not isinstance(name, str) or not name or name in names:
            raise SandboxError("Missing/duplicate name in sbx inventory.")
        names.add(name)
        rows.append(row)
    return rows


class SandboxSession:
    """Use sandbox_session() to acquire a live session. No implicit repo locks.

    workflow_lifetime=True keeps the VM running; run() supervises/reaps the whole
    guest job before marking it idle. Legacy sessions require finish_operation()
    to stop the VM before reading files. The owner retains the lease and locks
    until close(). Host/guest path conversions are always explicit.
    """

    def __init__(self, spec: SandboxSpec, state_dir: Path, options: SbxOptions) -> None:
        self.spec, self.state_dir, self.options = spec, state_dir, options
        executable = shutil.which(options.sbx_bin)
        if executable is None:
            raise FileNotFoundError(f"Sandbox executable not found: {options.sbx_bin}")
        self._executable = str(Path(executable).resolve())
        self._pid = os.getpid()
        self._mutex = threading.Lock()
        self._cancelled = threading.Event()
        self._active = False
        self._owned = False
        self._lock_fd: int | None = None
        self._state: dict[str, Any] = {}
        self.name = ""

    @property
    def quiescent(self) -> bool:
        """No owned guest job can still write; the workflow VM may be running."""
        return self._state.get("status") in {"stopped", "removed", "idle"}

    def finish_operation(self) -> None:
        """End a borrowed operation, keeping a supervised workflow VM alive."""
        if self.options.workflow_lifetime:
            if not self.quiescent:
                raise SandboxCleanupError("Guest job cleanup was not confirmed.",
                    name=self.name, state_dir=self.state_dir)
        else:
            self.stop()

    def guest_path(self, host_path: str | Path) -> str:
        return self.spec.guest_path(host_path, self.options.paths)

    def host_path(self, guest_path: str) -> Path:
        return self.spec.host_path(guest_path, self.options.paths)

    def cancel(self) -> None:
        """Thread-safe request; the running command performs VM cleanup."""
        self._cancelled.set()

    def _check(self) -> None:
        if not self._active or os.getpid() != self._pid:
            raise SandboxError("Sandbox session is inactive or belongs to another process.")
        if self._state.get("status") in {"uncertain", "removed"}:
            raise SandboxError("Sandbox session requires explicit recovery or has been removed.")

    def _mark(self, status: str, **facts: Any) -> None:
        self._state.update(status=status, updated_at=time.time(), **facts)
        _save(self.state_dir / "state.json", self._state)

    def _invoke(self, args: Sequence[str], *, timeout_s: float,
                cancel_check: Callable[[], None] | None = None,
                stdin: bytes | None = None) -> tuple[int, float, Path]:
        """Bounded client launch with unbounded streams spooled to private files."""
        directory = self.state_dir / "operations" / uuid4().hex
        directory.mkdir(mode=0o700, parents=True)
        command = [self._executable, *args]
        logged = list(command)
        for index, token in enumerate(logged[:-1]):
            if token == "--env":
                logged[index + 1] = logged[index + 1].split("=", 1)[0] + "=<redacted>"
        # WSL launches sbx.exe through Windows interop. A deeply nested log
        # directory can exceed Windows' current-directory limit before sbx runs.
        # Use the resolved executable's directory for the Windows client; all
        # mount paths and the guest --workdir remain explicit command arguments.
        host_cwd = (Path(self._executable).parent
                    if self._executable.lower().endswith(".exe") else self.state_dir)
        _save(directory / "request.json", {"argv": logged, "timeout_s": timeout_s,
                                           "host_cwd": str(host_cwd)})
        started = time.monotonic()
        process = None
        failure = None
        try:
            with (directory / "stdout.bin").open("xb") as out, (directory / "stderr.bin").open("xb") as err:
                with (directory / "stdin.bin").open("xb+") as inp:
                    if stdin is not None:
                        inp.write(stdin)
                        inp.seek(0)
                    child_env = os.environ.copy()
                    child_env.pop("SSH_AUTH_SOCK", None)
                    process = subprocess.Popen(command, stdin=inp if stdin is not None else subprocess.DEVNULL,
                        stdout=out, stderr=err, cwd=host_cwd, env=child_env,
                        start_new_session=True, close_fds=True)
                    while True:
                        if cancel_check is not None:
                            cancel_check()
                        remaining = timeout_s - (time.monotonic() - started)
                        if remaining <= 0:
                            raise SandboxTimeoutError(f"sbx operation timed out; see {directory}")
                        try:
                            returncode = process.wait(timeout=min(self.options.poll_interval_s, remaining))
                            break
                        except subprocess.TimeoutExpired:
                            pass
            return returncode, time.monotonic() - started, directory
        except BaseException as exc:
            failure = f"{type(exc).__name__}: {exc}"
            if process is not None:
                _kill_client(process)
            raise
        finally:
            _save(directory / "response.json", {"elapsed_s": time.monotonic() - started,
                "returncode": None if process is None else process.poll(), "error": failure})

    def _control(self, args: Sequence[str], *, deadline: float | None = None) -> bytes:
        remaining = self.options.operation_timeout_s if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            raise SandboxTimeoutError("Sandbox lifecycle deadline expired.")
        code, _, directory = self._invoke(args, timeout_s=remaining)
        if code:
            raise SandboxError(f"sbx {args[0]} exited {code}; see {directory}")
        path = directory / "stdout.bin"
        if path.stat().st_size > 8 * 1024 * 1024:
            raise SandboxError(f"Oversized sbx control response: {path}")
        return path.read_bytes()

    def _lookup(self, *, deadline: float | None = None) -> dict | None:
        rows = _inventory(self._control(["ls", "--json"], deadline=deadline))
        return next((row for row in rows if row["name"] == self.name), None)

    def _verify_identity(self, row: dict, *, verify_grant: bool = True) -> None:
        identifier = row.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise SandboxError("sbx inventory does not expose a usable sandbox id.")
        if self._state.get("sandbox_id") not in (None, identifier):
            raise SandboxReuseError("Sandbox name now identifies a different VM; refusing to operate on it.")
        self._state["sandbox_id"] = identifier
        if not verify_grant:
            return
        if row.get("agent") != "codex":
            raise SandboxReuseError("Sandbox agent differs from the recorded codex backend.")
        workspaces = row.get("workspaces")
        expected = self._mount_arguments()
        if not isinstance(workspaces, list) or workspaces != expected:
            raise SandboxReuseError("Actual sandbox mounts differ from the requested path/permission list.")

    def _mount_arguments(self) -> list[str]:
        return [self.options.paths.cli_path(m.host_path) + (":ro" if m.mode == "ro" else "")
                for m in self.spec.all_mounts]

    def _open(self, *, reuse: bool) -> None:
        if os.name != "posix":
            raise NotImplementedError("Run the sandbox controller in Linux/WSL.")
        self.spec.validate_paths(private_directory=self.state_dir)
        fd = os.open(self.state_dir / ".session.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SandboxError("Invalid sandbox lease file.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {errno.EAGAIN, errno.EACCES}:
                    raise SandboxBusyError("Another controller holds this sandbox session.") from exc
                raise
        except BaseException:
            os.close(fd)
            raise
        self._lock_fd = fd
        self._active = True
        deadline = time.monotonic() + self.options.operation_timeout_s
        path = self.state_dir / "state.json"
        binding = self.spec.manifest(self.options.paths)
        if path.exists():
            if not reuse:
                raise SandboxReuseError("state_dir already belongs to a sandbox; pass reuse=True explicitly.")
            self._state = _read_state(path)
            if self._state.get("spec") != binding or self._state.get("executable") != self._executable:
                raise SandboxReuseError("Cannot reuse a sandbox with changed mounts, environment, limits, or backend.")
            if self._state.get("status") != "stopped":
                raise SandboxReuseError("Only a confirmed stopped sandbox can be reused; recover uncertain/crashed sessions explicitly.")
            self.name = self._state.get("name", "")
            if not isinstance(self.name, str) or not re.fullmatch(r"ale-[a-f0-9]{32}", self.name):
                raise SandboxReuseError("Invalid runner-owned sandbox name.")
            row = self._lookup(deadline=deadline)
            if row is None or row.get("status", "").lower() != "stopped":
                raise SandboxReuseError("Recorded sandbox is missing or is no longer stopped.")
            self._verify_identity(row)
            self._owned = True
            self._mark("stopped", lease_active=True)
            return
        if reuse:
            raise SandboxReuseError("No retained sandbox exists in state_dir.")
        self.name = "ale-" + uuid4().hex
        if self._lookup(deadline=deadline) is not None:
            raise SandboxReuseError("Generated sandbox name already exists; refusing to adopt it.")
        self._state = {"version": 1, "name": self.name, "sandbox_id": None, "spec": binding,
                       "fingerprint": self.spec.fingerprint(self.options.paths),
                       "executable": self._executable, "lease_active": True}
        self._mark("creating")
        self._owned = True
        args = ["create", "--name", self.name, "--template", self.spec.template,
                "--pull", self.spec.pull, "--cpus", str(self.spec.limits.cpus),
                "--memory", f"{self.spec.limits.memory_mib}m", "--skills", "off"]
        for host in self.spec.network.deny_hosts:
            args.extend(["--deny-network", host])
        args.extend(["codex", *self._mount_arguments()])
        self._control(args, deadline=deadline)
        row = self._lookup(deadline=deadline)
        if row is None:
            raise SandboxError("Sandbox creation returned without a discoverable VM.")
        self._verify_identity(row)
        for host in self.spec.network.allow_hosts:
            self._control(["policy", "allow", "network", "--sandbox", self.name, host], deadline=deadline)
        self._mark("ready")
        if self.options.workflow_lifetime:
            self._mark("idle")
        else:
            self._stop()

    def _stop(self) -> None:
        """Called while the session lease and stage's access grant are held."""
        if not self._owned:
            return
        if self._state.get("status") in {"stopped", "removed"}:
            return  # The retained lease has already confirmed this stop.
        deadline = time.monotonic() + self.options.cleanup_timeout_s
        try:
            row = self._lookup(deadline=deadline)
            if row is None:
                if self._state.get("status") == "creating":
                    raise SandboxError("Create outcome is unknown; absence does not exclude delayed creation.")
                self._mark("removed", lease_active=False)
                return
            self._verify_identity(row, verify_grant=False)
            self._control(["stop", self.name], deadline=deadline)
            while True:
                row = self._lookup(deadline=deadline)
                if row is None:
                    self._mark("removed", lease_active=False)
                    return
                self._verify_identity(row, verify_grant=False)
                if str(row.get("status", "")).lower() == "stopped":
                    self._mark("stopped")
                    return
                if str(row.get("status", "")).lower() not in {"running", "starting", "stopping"}:
                    raise SandboxError(f"Unknown sandbox stop state: {row.get('status')!r}")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SandboxTimeoutError("Sandbox did not reach stopped state before the cleanup deadline.")
                time.sleep(min(self.options.poll_interval_s, remaining))
        except BaseException as exc:
            try:
                self._mark("uncertain", cleanup_error=f"{type(exc).__name__}: {exc}")
            finally:
                raise SandboxCleanupError(f"Sandbox stop could not be confirmed; see {self.state_dir}",
                    name=self.name, state_dir=self.state_dir) from exc

    def stop(self) -> None:
        """Quiesce this VM without deleting its environment or mounted files."""
        self._check()
        if not self._mutex.acquire(blocking=False):
            raise SandboxBusyError("Command is active; use cancel() and wait for it to return.")
        try:
            self._stop()
        finally:
            self._mutex.release()

    def run(self, argv: Sequence[str], *, timeout_s: float, cwd: Path | None = None,
            env: Mapping[str, str] | None = None, stdin: bytes | None = None,
            check: bool = False, cancel_check: Callable[[], None] | None = None) -> SandboxCommandResult:
        """Run guest argv without a shell; cwd is a HOST path in an authorized mount.

        Map path-valued arguments explicitly with guest_path(). env is forwarded
        only to this command; its values are redacted from controller metadata.
        Output is spooled to private host files. Nonzero exits are returned unless
        check=True. Guest jobs have a separate bounded descendant cleanup budget;
        transport/cancellation failures fall back to bounded VM cleanup.
        """
        self._check()
        seconds = positive_seconds(timeout_s, "timeout_s")
        if isinstance(argv, (str, bytes)) or not argv:
            raise TypeError("argv must be a nonempty sequence, not a shell string.")
        command = tuple(argv)
        if any(not isinstance(arg, str) or "\0" in arg for arg in command) or not command[0]:
            raise ValueError("argv must contain strings without NUL and a nonempty executable.")
        if stdin is not None and not isinstance(stdin, bytes):
            raise TypeError("stdin must be bytes or None.")
        environment = dict(env or {})
        for key, value in environment.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError("Invalid guest environment variable name.")
            if not isinstance(value, str) or "\0" in value:
                raise ValueError("Guest environment values must be strings without NUL.")
        host_cwd = self.spec.primary_workspace if cwd is None else canonical_path(cwd, "cwd")
        if not host_cwd.is_dir():
            raise NotADirectoryError(host_cwd)
        guest_cwd = self.guest_path(host_cwd)
        if not self._mutex.acquire(blocking=False):
            raise SandboxBusyError("A session may execute only one command at a time.")
        try:
            self._check()
            def cancelled() -> None:
                if self._cancelled.is_set():
                    raise SandboxCancelledError("Sandbox command was cancelled.")
                if cancel_check is not None:
                    cancel_check()
            cancelled()
            self.spec.validate_paths(private_directory=self.state_dir)
            # One workflow retains the identity-checked lease. Ordinary commands
            # do not need another expensive sbx inventory request.
            if not self.options.workflow_lifetime:
                row = self._lookup()
                if row is None:
                    raise SandboxReuseError("Sandbox disappeared before execution.")
                self._verify_identity(row)
            job_path = None
            invoked_command = command
            invoke_timeout = seconds
            if self.options.workflow_lifetime:
                jobs = self.spec.primary_workspace / "jobs"
                jobs.mkdir(exist_ok=True)
                job_id = uuid4().hex
                job_path = jobs / (job_id + ".json")
                source = Path(__file__).with_name("guest_job.py").read_text(encoding="utf-8")
                invoked_command = ("python3", "-I", "-c", source,
                    "--receipt", self.guest_path(job_path), "--job-id", job_id,
                    "--timeout", str(seconds), "--cleanup", str(self.options.cleanup_timeout_s), "--", *command)
                invoke_timeout += self.options.cleanup_timeout_s + 3.0
            self._mark("running")  # Crash leaves a non-reusable marker.
            args = ["exec", "--user", "agent", "--workdir", guest_cwd]
            if stdin is not None:
                args.append("--interactive")
            for key, value in environment.items():
                args.extend(["--env", f"{key}={value}"])
            args.extend([self.name, *invoked_command])
            try:
                code, elapsed, directory = self._invoke(args, timeout_s=invoke_timeout,
                    cancel_check=cancelled, stdin=stdin)
            except BaseException:
                self._stop()
                raise
            if job_path is not None:
                from .workspace import read_workspace_file
                try:
                    # WSL workspace synchronization can complete just after exec.
                    deadline = time.monotonic() + self.options.cleanup_timeout_s
                    while True:
                        try:
                            raw = read_workspace_file(job_path.parent, job_path.name).data
                            receipt = json.loads(raw or b"")
                            break
                        except FileNotFoundError:
                            if time.monotonic() >= deadline:
                                raise TimeoutError("Guest completion receipt did not synchronize")
                            time.sleep(self.options.poll_interval_s)
                    if receipt.get("job_id") != job_id or receipt.get("idle") is not True:
                        raise ValueError("Guest descendant cleanup could not be confirmed")
                    _save(directory / "guest_job.json", receipt)
                    self._mark("idle", last_job_id=job_id)
                except BaseException as exc:
                    self._stop()
                    raise SandboxCleanupError("Guest job receipt unavailable or unsafe; workflow stopped.",
                        name=self.name, state_dir=self.state_dir) from exc
                if receipt.get("timed_out"):
                    raise SandboxTimeoutError(f"Guest job exceeded its budget; see {directory}")
                if receipt.get("interrupted"):
                    raise SandboxCancelledError(f"Guest job was cancelled; see {directory}")
                if receipt.get("error"):
                    raise SandboxError(f"Guest command could not run: {receipt['error']}; see {directory}")
            result = SandboxCommandResult(sandbox_name=self.name, argv=command, guest_cwd=guest_cwd,
                returncode=code, elapsed_s=elapsed, stdout_path=directory / "stdout.bin",
                stderr_path=directory / "stderr.bin", record_path=directory / "command.json")
            _save(result.record_path, {"sandbox_name": self.name, "argv": command, "guest_cwd": guest_cwd,
                "environment_keys": sorted(environment), "returncode": code, "elapsed_s": elapsed,
                "stdout_path": str(result.stdout_path), "stderr_path": str(result.stderr_path)})
            if check and code:
                raise SandboxCommandError(result)
            return result
        finally:
            self._mutex.release()

    def remove(self) -> None:
        """Explicitly discard this owned VM; host mounts and controller logs remain.

        Call only after deciding the retained system environment is expendable.
        Context exit never removes it automatically.
        """
        self._check()
        if not self._mutex.acquire(blocking=False):
            raise SandboxBusyError("Cannot remove a sandbox with an active command.")
        try:
            self._stop()
            if self._state.get("status") == "removed":
                return
            deadline = time.monotonic() + self.options.cleanup_timeout_s
            self._control(["rm", "--force", self.name], deadline=deadline)
            if self._lookup(deadline=deadline) is not None:
                raise SandboxError("Sandbox removal has not completed.")
            self._mark("removed", lease_active=False)
        finally:
            self._mutex.release()

    def close(self) -> None:
        if not self._active:
            return
        if os.getpid() != self._pid:
            raise SandboxError("A sandbox lease cannot be closed by a child process.")
        if not self._mutex.acquire(blocking=False):
            raise SandboxBusyError("Join the active command before closing its sandbox session.")
        try:
            if self._owned and self._state.get("status") != "removed":
                self._stop()
                self._mark(self._state["status"], lease_active=False)
        finally:
            self._active = False
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None
            self._mutex.release()


@contextmanager
def sandbox_session(spec: SandboxSpec, *, state_dir: Path,
                    options: SbxOptions | None = None, reuse: bool = False) -> Iterator[SandboxSession]:
    """Acquire a VM under stage's existing lock context; stop before releasing it.

    state_dir is host-only, outside all mounts; new directories are created. Use
    a different directory per concurrent execution session. reuse=True requires
    a stopped VM previously created here, matching every spec field. A context
    that failed to open never stops/removes somebody else's sandbox.
    """
    if not isinstance(spec, SandboxSpec):
        raise TypeError("spec must be SandboxSpec.")
    if type(reuse) is not bool:
        raise TypeError("reuse must be boolean.")
    path = canonical_path(state_dir, "state_dir", must_exist=False)
    if path == Path("/"):
        raise ValueError("state_dir cannot be a filesystem root.")
    # Check separation before creating control files in any authorized mount.
    from .resources import paths_overlap
    if any(paths_overlap(path, mount.host_path) for mount in spec.all_mounts):
        raise ValueError("state_dir must be separate from every sandbox mount.")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    spec.validate_paths(private_directory=path)
    chosen = SbxOptions() if options is None else options
    if not isinstance(chosen, SbxOptions):
        raise TypeError("options must be SbxOptions.")
    execution = SandboxSession(spec, path, chosen)
    try:
        execution._open(reuse=reuse)
        yield execution
    finally:
        execution.close()


__all__ = ["SbxOptions", "SandboxCommandResult", "SandboxError", "SandboxBusyError",
           "SandboxReuseError", "SandboxCleanupError", "SandboxTimeoutError",
           "SandboxCancelledError", "SandboxCommandError", "SandboxSession", "sandbox_session"]
