"""Safe immutable records and cooperative locks for one workflow workspace.

Local POSIX filesystems (including Linux/WSL) are supported. Record publication
requires hard links and directory fsync; unsupported filesystems fail closed.

Lock order: run ownership -> workspace barrier -> sorted repository locks.
One stage process owns a WorkspaceSession; its threads may operate on separate
repos concurrently. Agent subprocesses run *inside* a parent's access context.
Do not transfer sessions/access handles to another process, detach writers, or
release access before all commands using it have finished.

These are advisory coordination locks, not filesystem permissions or a sandbox.
The runtime must enforce declared access, stop writers before state capture,
and retain immutable materials before publishing their manifests. This module
does not capture commands, states, environments, or experiment outcomes.

Compatibility:
* write_json(path, value) authorizes the destination's parent, as before. New
  callers should supply record_root explicitly.
* workspace_writer(root) retains whole-workspace exclusive behavior and the
  existing ownership lock filename. Use workspace_session/repository_access
  when the stage is ready to declare individual repo access.
"""
from __future__ import annotations

from src.contracts.environment_capture import ENVIRONMENT_DIRECTORY_ROOTS, is_environment_path

from collections.abc import Collection, Iterator
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import errno
import json
import math
import os
from pathlib import Path
import stat
import threading
import time
from uuid import uuid4

from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader,
    json_value,
)


class LockTimeoutError(TimeoutError, RuntimeError):
    """A nonblocking or bounded lock request could not be granted."""


class LockUsageError(RuntimeError):
    """Expired, foreign, nested, or insufficient lock access."""


class RecordPublicationError(OSError):
    """Complete bytes were published, but final cleanup/durability failed.

    reference identifies the published bytes. Do not overwrite or delete them
    as a retry strategy; inspect/reconcile the existing record explicitly.
    """

    def __init__(self, reference: DocumentRef):
        self.reference = reference
        super().__init__(
            f"Record published but final durability was not confirmed: {reference.ref}"
        )


def absolute_path(value: str | Path, label: str, *, base: Path | None = None) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        if base is None or not Path(base).is_absolute():
            raise ValueError(f"{label} requires an absolute path or absolute base.")
        path = Path(base) / path
    return path.resolve()


def require_separate(left: Path, right: Path, label: str) -> None:
    left, right = Path(left).resolve(), Path(right).resolve()
    if left == right or left in right.parents or right in left.parents:
        raise ValueError(f"{label} must be separate, non-overlapping directories.")


def _path(value: str | Path, label: str) -> Path:
    """Keep lexical paths: resolving symlinks would erase the access boundary."""
    path = Path(value).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"{label} must be absolute and contain no '..' components.")
    if path.anchor != "/" or "\0" in str(path):
        raise ValueError(f"{label} must be an ordinary absolute POSIX path.")
    return path


def _directory_flags() -> int:
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise NotImplementedError("Safe stage record I/O requires POSIX O_NOFOLLOW.")
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    """Pin every directory component without following symbolic links."""
    flags = _directory_flags()
    fd = os.open("/", flags)
    try:
        for name in path.parts[1:]:
            child = os.open(name, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _parent(path: Path, root: Path) -> Iterator[tuple[int, str]]:
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Record is outside authorized root {root}: {path}") from exc
    if not relative.parts:
        raise ValueError("A record must name a file below its authorized root.")
    # Opening the full parent through directory FDs also checks root ancestors.
    with _directory(root) as root_fd:
        with ExitStack() as stack:
            fd = root_fd
            for name in relative.parts[:-1]:
                fd = os.open(name, _directory_flags(), dir_fd=fd)
                stack.callback(os.close, fd)
            yield fd, relative.name


def write_bytes(path: Path, raw: bytes, *, record_root: Path) -> DocumentRef:
    """Publish complete bytes once, without replacing an existing destination.

    The authorized root and destination parent must already exist. Components
    may not be symlinks. A same-directory temporary is fsynced and linked into
    place with no overwrite; the temporary is removed and the directory synced.
    A crash may leave an unreferenced temporary or a complete published record,
    never a partly written final record. Multiple files are not a transaction.
    """
    if not isinstance(raw, bytes):
        raise TypeError("raw must be immutable bytes.")
    path, root = _path(path, "path"), _path(record_root, "record_root")
    reference = DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())
    with _parent(path, root) as (parent_fd, name):
        temporary = f".ale-record-{uuid4().hex}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        flags |= getattr(os, "O_CLOEXEC", 0)
        fd = os.open(temporary, flags, 0o600, dir_fd=parent_fd)
        temporary_exists, published = True, False
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            # link() atomically fails if name already exists, including symlinks.
            os.link(
                temporary, name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                follow_symlinks=False,
            )
            published = True
            os.unlink(temporary, dir_fd=parent_fd)
            temporary_exists = False
            os.fsync(parent_fd)
        except Exception as exc:
            if published:
                raise RecordPublicationError(reference) from exc
            raise
        finally:
            if temporary_exists:
                try:
                    os.unlink(temporary, dir_fd=parent_fd)
                except OSError:
                    # Never mask the original failure or remove a final record.
                    pass
    return reference


def write_json(
    path: Path, value: object, *, record_root: Path | None = None,
) -> DocumentRef:
    """Serialize as before and publish atomically; existing records never change.

    Omitting record_root is a compatibility path for existing trusted stage
    callers, not a general authorization policy for arbitrary agent paths.
    """
    path = Path(path).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    raw = (
        json.dumps(json_value(value), ensure_ascii=False, indent=2, allow_nan=False)
        + "\n"
    ).encode("utf-8")
    return write_bytes(path, raw, record_root=path.parent if record_root is None else record_root)


def local_reader(*roots: Path, max_bytes: int | None = None) -> DocumentReader:
    """Return a bounded, no-symlink reader for regular files under given roots.

    Roots are opened lazily: a run directory may be created after this factory
    is called. Each read pins directory/file descriptors instead of checking a
    resolved name and reopening it. Hash/schema checks remain in read_verified
    and the existing validators; this adapter only supplies observed bytes.
    """
    authorized = tuple(_path(root, "reader root") for root in roots)
    if not authorized:
        raise ValueError("At least one authorized reader root is required.")
    if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 0):
        raise ValueError("max_bytes must be a nonnegative integer or None.")

    def read(reference: DocumentRef) -> bytes:
        path = _path(reference.ref, "local DocumentRef")
        matches = [root for root in authorized if path.is_relative_to(root)]
        if not matches:
            raise ValueError(f"Document is outside the authorized roots: {reference.ref}")
        root = max(matches, key=lambda candidate: len(candidate.parts))
        with _parent(path, root) as (parent_fd, name):
            # NONBLOCK prevents a hostile FIFO from blocking before fstat.
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            flags |= getattr(os, "O_CLOEXEC", 0)
            fd = os.open(name, flags, dir_fd=parent_fd)
            with os.fdopen(fd, "rb") as handle:
                before = os.fstat(handle.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError(f"Document must be a regular file: {path}")
                if max_bytes is not None and before.st_size > max_bytes:
                    raise ValueError(f"Document exceeds max_bytes: {path}")
                pieces, size = [], 0
                while True:
                    limit = 1024 * 1024
                    if max_bytes is not None:
                        limit = min(limit, max_bytes - size + 1)
                    chunk = handle.read(limit)
                    if not chunk:
                        break
                    pieces.append(chunk)
                    size += len(chunk)
                    if max_bytes is not None and size > max_bytes:
                        raise ValueError(f"Document exceeds max_bytes: {path}")
                after = os.fstat(handle.fileno())
                if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns
                ):
                    raise OSError(f"Document changed during reading: {path}")
                return b"".join(pieces)

    return read


def reject_escaping_links(root: Path) -> None:
    """Reject linked source files; venv executables may link to base Python.

    Preserve the existing source check. Call it while holding suitable access.
    Git internals and venv contents are not source-isolation evidence, and this
    scan does not replace a sandbox or a directory snapshot.
    """
    root = root.resolve(strict=True)
    for directory, dirs, files in os.walk(root, followlinks=False):
        parent = Path(directory)
        for name in [*dirs, *files]:
            path = parent / name
            if path.is_symlink() and not path.resolve().is_relative_to(root):
                raise ValueError(f"Workspace source link escapes its repository: {path}")
            if path.is_file() and not path.is_symlink() and path.stat().st_nlink > 1:
                raise ValueError(f"Workspace source file is hard-linked: {path}")
        dirs[:] = [name for name in dirs if name not in {".git", ".venv"}
                   and not is_environment_path((parent / name).relative_to(root).as_posix())]
    for name in ENVIRONMENT_DIRECTORY_ROOTS:
        if (root / name).is_symlink():
            raise ValueError(f"The repository environment directory cannot be a symlink: {name}")


def _deadline(timeout_s: float) -> float:
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise ValueError("timeout_s must be a finite nonnegative number.")
    if not math.isfinite(timeout_s) or timeout_s < 0:
        raise ValueError("timeout_s must be a finite nonnegative number.")
    return time.monotonic() + timeout_s


def _pause(deadline: float, label: str) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise LockTimeoutError(f"Could not acquire {label} within the lock budget.")
    time.sleep(min(0.02, remaining))


@contextmanager
def _file_lock(
    parent_fd: int, name: str, *, exclusive: bool, deadline: float,
    check_active=None,
) -> Iterator[None]:
    import fcntl

    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
    flags |= getattr(os, "O_CLOEXEC", 0)
    fd = os.open(name, flags, 0o600, dir_fd=parent_fd)
    pid, acquired = os.getpid(), False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Lock must be a regular, unlinked control file: {name}")
        os.set_inheritable(fd, False)
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        while True:
            if check_active is not None:
                check_active()
            try:
                fcntl.flock(fd, mode | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EINTR}:
                    raise
                _pause(deadline, name)
        yield
    finally:
        try:
            # An inherited open-file description must not unlock its parent.
            if acquired and os.getpid() == pid:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


@contextmanager
def record_lock(
    record_root: Path, *, create: bool = False, timeout_s: float = 0.0,
) -> Iterator[int]:
    """Serialize short metadata transactions under an absolute record directory.

    The root's real parent must exist. With create=True, create only the root
    itself and sync its parent. Yield a borrowed directory FD (file descriptor) for relative
    mkdir/list operations; callers must not close it or retain it after exit.
    All processes/threads must use this lock and keep the directory and lock
    file in place. Never nest this lock or acquire workspace/repo access while
    holding it. This is independent of workspace ownership and grants no
    permission to read or modify a workspace. Existing records stay immutable.
    """
    if type(create) is not bool:
        raise TypeError("create must be a boolean.")
    root, deadline = _path(record_root, "record_root"), _deadline(timeout_s)
    if root == root.parent:
        raise ValueError("A filesystem root cannot be a record directory.")
    with _directory(root.parent) as parent_fd:
        if create:
            try:
                os.mkdir(root.name, mode=0o700, dir_fd=parent_fd)
            except FileExistsError:
                pass
            os.fsync(parent_fd)
        fd = os.open(root.name, _directory_flags(), dir_fd=parent_fd)
        try:
            with _file_lock(fd, ".records.lock", exclusive=True, deadline=deadline):
                yield fd
        finally:
            os.close(fd)


def _workspace_spec(workspace: WorkspaceRef) -> tuple[Path, str, dict[str, str]]:
    if not isinstance(workspace, WorkspaceRef):
        raise TypeError("workspace must be a WorkspaceRef.")
    root = _path(workspace.workspace_ref, "workspace_ref")
    catalog: dict[str, str] = {}
    paths: list[Path] = []
    for repository in workspace.repositories:
        name, relative = repository.repo_id, repository.repo_path
        parts = relative.split("/")
        if (
            not name or name in catalog or "\\" in relative or "\0" in relative
            or any(part in {"", ".", ".."} for part in parts)
        ):
            raise ValueError("Repository IDs/paths must be unique, local POSIX names.")
        candidate = Path(*parts)
        if candidate.is_absolute() or any(
            candidate == previous or candidate in previous.parents or previous in candidate.parents
            for previous in paths
        ):
            raise ValueError("Repository paths must be distinct and non-overlapping.")
        catalog[name] = relative
        paths.append(candidate)
    if not catalog:
        raise ValueError("The workspace must have a nonempty frozen repo catalog.")
    binding = json.dumps(json_value(workspace), sort_keys=True, ensure_ascii=False, allow_nan=False)
    return root, binding, catalog


def _repo_sets(
    read_repo_ids: Collection[str], write_repo_ids: Collection[str],
    catalog: dict[str, str],
) -> tuple[frozenset[str], frozenset[str]]:
    for values in (read_repo_ids, write_repo_ids):
        if isinstance(values, (str, bytes)) or not isinstance(values, Collection):
            raise TypeError("Repository selections must be collections of repo IDs.")
        if any(not isinstance(value, str) or value not in catalog for value in values):
            raise ValueError("Repository selection contains an unregistered repo ID.")
    writers = frozenset(write_repo_ids)
    return frozenset(read_repo_ids) - writers, writers


_FACTORY = object()


class WorkspaceSession:
    """Process-local run ownership; share with stage threads, not subprocesses.

    Instances are issued only by the context managers below. run_id is audit
    metadata, not a credential. The frozen catalog/binding cannot be replaced
    by passing another WorkspaceRef with the same root.
    """

    def __init__(
        self, key: object, *, root: Path, run_id: str, binding: str | None,
        catalog: dict[str, str], control_fd: int, resources: ExitStack,
    ):
        if key is not _FACTORY:
            raise TypeError("Use workspace_session() to acquire a session.")
        self._root, self._run_id = root, run_id
        self._binding, self._catalog = binding, dict(catalog)
        self._control_fd, self._resources = control_fd, resources
        self._pid = os.getpid()
        self._condition = threading.Condition()
        self._active, self._closing = True, False
        self._requests: set[int] = set()
        self._accesses: set[WorkspaceAccess] = set()
        self._exclusive_requests = 0

    @property
    def workspace_root(self) -> Path:
        return self._root

    @property
    def run_id(self) -> str:
        return self._run_id

    def _check_process(self) -> None:
        if os.getpid() != self._pid:
            raise LockUsageError("A workspace session cannot be transferred across processes.")

    def _check_open(self) -> None:
        self._check_process()
        with self._condition:
            if not self._active or self._closing:
                raise LockUsageError("Workspace session is closing or already closed.")

    @contextmanager
    def _request(self, *, exclusive: bool, deadline: float) -> Iterator[None]:
        self._check_open()
        thread_id = threading.get_ident()
        with self._condition:
            self._check_open()
            if thread_id in self._requests:
                raise LockUsageError(
                    "Nested access/lock upgrades are forbidden; pass the existing access "
                    "handle or request the complete repo set in one call."
                )
            self._requests.add(thread_id)
            if exclusive:
                self._exclusive_requests += 1
        try:
            if not exclusive:
                with self._condition:
                    # A waiting snapshot prevents an endless stream of new readers.
                    while self._exclusive_requests:
                        self._check_open()
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise LockTimeoutError("Workspace has a pending exclusive operation.")
                        self._condition.wait(remaining)
            self._check_open()
            yield
        finally:
            resources = None
            with self._condition:
                self._requests.remove(thread_id)
                if exclusive:
                    self._exclusive_requests -= 1
                if self._closing and not self._requests:
                    self._active = False
                    resources, self._resources = self._resources, None
                self._condition.notify_all()
            if resources is not None:
                resources.close()

    def _close(self) -> None:
        self._check_process()
        with self._condition:
            self._closing = True
            self._condition.notify_all()
            if self._requests:
                # Keep run ownership until the last child releases its access.
                # Reporting misuse must never unlock a still-running worker.
                raise LockUsageError(
                    "Session exited with active/pending accesses; ownership remains held "
                    "until they finish. Join workers before leaving workspace_session()."
                )
            self._active = False
            resources, self._resources = self._resources, None
        if resources is not None:
            resources.close()


class WorkspaceAccess:
    """Live whole-workspace or repo-scoped access, invalid after context exit."""

    def __init__(
        self, key: object, session: WorkspaceSession, *,
        exclusive_workspace: bool, readers: frozenset[str], writers: frozenset[str],
    ):
        if key is not _FACTORY:
            raise TypeError("Acquire access with workspace_exclusive/repository_access.")
        self._session, self._pid = session, os.getpid()
        self._exclusive_workspace = exclusive_workspace
        self._readers, self._writers = readers, writers

    @property
    def exclusive_workspace(self) -> bool:
        return self._exclusive_workspace

    @property
    def read_repo_ids(self) -> frozenset[str]:
        if self._exclusive_workspace:
            return frozenset(self._session._catalog)
        return self._readers | self._writers

    @property
    def write_repo_ids(self) -> frozenset[str]:
        if self._exclusive_workspace:
            return frozenset(self._session._catalog)
        return self._writers

    def require(
        self, workspace: WorkspaceRef, *,
        read_repo_ids: Collection[str] = (), write_repo_ids: Collection[str] = (),
        exclusive_workspace: bool = False,
    ) -> None:
        session = self._session
        session._check_process()
        with session._condition:
            if not session._active or self not in session._accesses or self._pid != os.getpid():
                raise LockUsageError("Workspace access is expired or foreign.")
            root, binding, catalog = _workspace_spec(workspace)
            if root != session._root or (
                session._binding is not None and binding != session._binding
            ):
                raise LockUsageError("Access belongs to another workspace binding.")
            readers, writers = _repo_sets(read_repo_ids, write_repo_ids, catalog)
            if exclusive_workspace and not self._exclusive_workspace:
                raise LockUsageError("Whole-workspace exclusive access is required.")
            if not self._exclusive_workspace and (
                not readers <= self.read_repo_ids or not writers <= self._writers
            ):
                raise LockUsageError("Access does not cover the requested repositories.")


@contextmanager
def _session(
    root: Path, *, run_id: str, binding: str | None, catalog: dict[str, str],
    deadline: float,
) -> Iterator[WorkspaceSession]:
    if root == root.parent:
        raise ValueError("A filesystem root cannot be a workflow workspace.")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("run_id must be nonempty.")
    resources = ExitStack()
    try:
        parent_fd = resources.enter_context(_directory(root.parent))
        try:
            info = os.stat(root.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass  # Ownership can be reserved before workspace creation.
        else:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("Workspace root must be a real directory, not a link.")
        resources.enter_context(_file_lock(
            parent_fd, f".{root.name}.writer.lock", exclusive=True, deadline=deadline,
        ))
        control_name = f".{root.name}.locks"
        try:
            os.mkdir(control_name, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass
        control_fd = os.open(control_name, _directory_flags(), dir_fd=parent_fd)
        resources.callback(os.close, control_fd)
        session = WorkspaceSession(
            _FACTORY, root=root, run_id=run_id, binding=binding, catalog=catalog,
            control_fd=control_fd, resources=resources,
        )
    except BaseException:
        resources.close()
        raise
    try:
        yield session
    finally:
        session._close()


@contextmanager
def workspace_session(
    workspace: WorkspaceRef, *, run_id: str, timeout_s: float = 0.0,
) -> Iterator[WorkspaceSession]:
    """Claim one run; children use access contexts without reacquiring ownership.

    The root may not exist yet, but its parent must exist. No workspace/repo
    directory is created here. All control files remain outside the workspace.
    """
    deadline = _deadline(timeout_s)
    root, binding, catalog = _workspace_spec(workspace)
    with _session(root, run_id=run_id, binding=binding, catalog=catalog, deadline=deadline) as session:
        yield session


@contextmanager
def _access(
    session: WorkspaceSession, *, readers: frozenset[str], writers: frozenset[str],
    exclusive: bool, deadline: float,
) -> Iterator[WorkspaceAccess]:
    if not isinstance(session, WorkspaceSession):
        raise TypeError("session must be an active WorkspaceSession.")
    with session._request(exclusive=exclusive, deadline=deadline):
        with ExitStack() as stack:
            stack.enter_context(_file_lock(
                session._control_fd, "workspace.lock", exclusive=exclusive,
                deadline=deadline, check_active=session._check_open,
            ))
            # Order by frozen repo path, never by the caller's request order.
            for repo_id in sorted(readers | writers, key=session._catalog.__getitem__):
                name = "repo-" + sha256(session._catalog[repo_id].encode("utf-8")).hexdigest() + ".lock"
                stack.enter_context(_file_lock(
                    session._control_fd, name, exclusive=repo_id in writers,
                    deadline=deadline, check_active=session._check_open,
                ))
            access = WorkspaceAccess(
                _FACTORY, session, exclusive_workspace=exclusive,
                readers=readers, writers=writers,
            )
            with session._condition:
                session._check_open()
                session._accesses.add(access)
            try:
                yield access
            finally:
                with session._condition:
                    session._accesses.remove(access)


@contextmanager
def workspace_exclusive(
    session: WorkspaceSession, *, timeout_s: float = 0.0,
) -> Iterator[WorkspaceAccess]:
    """Freeze all cooperative repo activity for creation, restore, or capture.

    Stop scheduling new work and join writers before capture. This waits for
    access contexts, not detached processes, and does not capture any files.
    """
    with _access(
        session, readers=frozenset(), writers=frozenset(),
        exclusive=True, deadline=_deadline(timeout_s),
    ) as access:
        yield access


@contextmanager
def repository_access(
    session: WorkspaceSession, *, read_repo_ids: Collection[str] = (),
    write_repo_ids: Collection[str] = (), timeout_s: float = 0.0,
) -> Iterator[WorkspaceAccess]:
    """Take shared workspace admission plus all declared repo locks together.

    Overlap in read/write selections is promoted to write. Unregistered IDs and
    empty selections are rejected. No extra repo lock or upgrade may be nested;
    reuse an existing access handle after require() checks. Shared directories
    outside the repo catalog require workspace_exclusive() in this version.
    """
    deadline = _deadline(timeout_s)
    if not isinstance(session, WorkspaceSession):
        raise TypeError("session must be an active WorkspaceSession.")
    session._check_open()
    readers, writers = _repo_sets(read_repo_ids, write_repo_ids, session._catalog)
    if not readers and not writers:
        raise ValueError("Declare at least one repository to access.")
    with _access(
        session, readers=readers, writers=writers, exclusive=False, deadline=deadline,
    ) as access:
        yield access


@contextmanager
def workspace_writer(root: Path, *, timeout_s: float = 0.0) -> Iterator[WorkspaceAccess]:
    """Compatibility wrapper: ownership AND whole-workspace exclusive access.

    Existing with workspace_writer(root) callers remain serialized. The handle
    is root-bound; new code should use a WorkspaceRef-bound workspace_session.
    """
    deadline = _deadline(timeout_s)
    root = Path(root).expanduser()
    if not root.is_absolute():
        root = Path.cwd() / root
    root = _path(root, "workspace root")
    with _session(
        root, run_id="legacy-workspace-writer", binding=None, catalog={}, deadline=deadline,
    ) as session:
        with _access(
            session, readers=frozenset(), writers=frozenset(),
            exclusive=True, deadline=deadline,
        ) as access:
            yield access


__all__ = [
    "absolute_path", "require_separate", "write_bytes", "write_json", "local_reader",
    "reject_escaping_links", "LockTimeoutError", "LockUsageError", "RecordPublicationError",
    "WorkspaceSession", "WorkspaceAccess", "workspace_session", "workspace_exclusive",
    "repository_access", "workspace_writer", "record_lock",
]
