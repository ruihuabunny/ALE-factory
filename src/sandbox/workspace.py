"""Safe workspace bytes, fresh materialization, and sandbox Git collection.

Stage owns admission, repository locks, writer enumeration, state IDs, manifests,
history and registry publication. Hold its access grant for the ENTIRE operation,
including stopping writers, reading files and cleaning up the collector. Never
restart a borrowed writer concurrently. These helpers do not acquire stage locks
and cannot freeze unrelated host processes.

Host reads use pinned directory descriptors and never follow symbolic links.
Snapshots contain selected raw bytes, not a WorkspaceStateManifest. Materialize
or restore into a NEW directory; stage decides when to publish/switch to it.
No archive extraction, hard-link copying, host Git, package installation, source
deletion or implicit environment rebuild is performed. Python venvs/system
packages are not made portable by copying their bytes; use builder separately.

Git borrows the idle workflow VM when supplied; otherwise it opens an offline
collector with one RO repository and a separate RW output directory. Commands
are trusted stage requests, never candidate requests. Exports are read only
after job cleanup is confirmed. Cleanup uncertainty propagates as
SandboxCleanupError, so the stage must block capture/publication. The workflow
owner alone closes a borrowed VM. Logs and failed output directories remain.

This is POSIX/WSL code. Mount parents and private destinations must be controlled
by stage, not writable by agents. No directory-FD scheme protects against a
privileged host actor relocating a mounted root. Limits bound host collection,
not guest disk usage. Timeout budgets are cooperative between host I/O chunks;
runner lifecycle/cleanup calls retain their own bounds.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path, PurePosixPath
import stat
import time
from typing import Literal

from .resources import (
    SandboxLimits, SandboxMount, SandboxNetwork, SandboxSpec,
    canonical_path, paths_overlap, positive_seconds,
)
from .runner import (
    SandboxCleanupError, SandboxCommandResult, SandboxSession,
    SandboxTimeoutError, SbxOptions, sandbox_session,
)


class WorkspaceSafetyError(ValueError):
    """A path, file type, link, or changing observation cannot be admitted."""


class WorkspaceLimitError(WorkspaceSafetyError):
    """A byte/entry/depth bound was exceeded; no complete snapshot is returned."""


@dataclass(frozen=True, kw_only=True)
class WorkspaceLimits:
    max_file_bytes: int = 4 * 1024 * 1024 * 1024
    max_total_bytes: int = 16 * 1024 * 1024 * 1024
    max_entries: int = 100_000
    max_depth: int = 128

    def __post_init__(self) -> None:
        for name in ("max_file_bytes", "max_total_bytes", "max_entries", "max_depth"):
            if type(getattr(self, name)) is not int or getattr(self, name) < 1:
                raise ValueError(f"{name} must be a positive integer.")


@dataclass(frozen=True, kw_only=True)
class WorkspaceEntry:
    """One selected entry; only ordinary permission bits are retained."""

    path: str
    kind: Literal["file", "directory", "symlink"]
    mode: int = 0o644
    data: bytes | None = field(default=None, repr=False)
    target: str | None = None

    def __post_init__(self) -> None:
        _relative(self.path)
        if type(self.mode) is not int or self.mode < 0 or self.mode > 0o777:
            raise WorkspaceSafetyError("Only ordinary POSIX permission bits are supported.")
        if self.kind == "file":
            if not isinstance(self.data, bytes) or self.target is not None:
                raise TypeError("A file requires bytes and no symlink target.")
        elif self.kind == "directory":
            if self.data is not None or self.target is not None:
                raise TypeError("A directory cannot carry bytes or a symlink target.")
        elif self.kind == "symlink":
            if self.data is not None:
                raise TypeError("A symlink cannot carry file bytes.")
            _link_text(self.target)
        else:
            raise WorkspaceSafetyError("Unsupported workspace entry type.")

    @property
    def sha256(self) -> str | None:
        return None if self.data is None else sha256(self.data).hexdigest()


@dataclass(frozen=True, kw_only=True)
class WorkspaceSnapshot:
    """A complete selection in memory, not an authoritative stage checkpoint.

    Parents of selected files are included. root_mode describes the new copy's
    root. UID/GID, timestamps, ACLs, xattrs and hard-link relationships are not
    restored. Keep this object outside candidate-visible paths.
    """

    entries: tuple[WorkspaceEntry, ...]
    root_mode: int = 0o700

    def __post_init__(self) -> None:
        entries = tuple(self.entries)
        if any(not isinstance(e, WorkspaceEntry) for e in entries):
            raise TypeError("entries must contain WorkspaceEntry objects.")
        if type(self.root_mode) is not int or not 0 <= self.root_mode <= 0o777:
            raise WorkspaceSafetyError("Invalid root mode.")
        table = {e.path: e for e in entries}
        if len(table) != len(entries):
            raise WorkspaceSafetyError("Duplicate snapshot paths.")
        for entry in entries:
            for parent in PurePosixPath(entry.path).parents:
                if str(parent) != "." and (str(parent) not in table or table[str(parent)].kind != "directory"):
                    raise WorkspaceSafetyError(f"Missing real parent directory for {entry.path!r}.")
        _validate_links({e.path: e.target for e in entries if e.target is not None},
                        {e.path: e.kind for e in entries})
        object.__setattr__(self, "entries", tuple(sorted(entries, key=lambda e: e.path)))

    @property
    def total_bytes(self) -> int:
        return sum(len(e.data) for e in self.entries if e.data is not None)


@dataclass(frozen=True, kw_only=True)
class WorkspaceAudit:
    """Metadata observations for a mount; no file content or stage identity."""

    root: Path
    observations: tuple[tuple[str, tuple[int, ...], str | None], ...]


@dataclass
class _Budget:
    limits: WorkspaceLimits
    deadline: float
    cancel_check: Callable[[], None] | None
    count: int = 0
    size: int = 0

    def check(self) -> float:
        if self.cancel_check is not None:
            self.cancel_check()
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise SandboxTimeoutError("Workspace operation exhausted its budget.")
        return left

    def entry(self, name: str) -> None:
        self.check()
        self.count += 1
        if self.count > self.limits.max_entries or len(PurePosixPath(name).parts) > self.limits.max_depth:
            raise WorkspaceLimitError("Workspace entry/depth limit exceeded.")


def _budget(limits: WorkspaceLimits, timeout_s: float,
            cancel_check: Callable[[], None] | None) -> _Budget:
    if not isinstance(limits, WorkspaceLimits):
        raise TypeError("limits must be WorkspaceLimits.")
    if cancel_check is not None and not callable(cancel_check):
        raise TypeError("cancel_check must be callable or None.")
    return _Budget(limits, time.monotonic() + positive_seconds(timeout_s, "timeout_s"), cancel_check)


def _relative(value: str, *, root: bool = False) -> str:
    if not isinstance(value, str) or not value or "\0" in value:
        raise WorkspaceSafetyError("Expected a nonempty relative POSIX path without NUL.")
    try:
        value.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise WorkspaceSafetyError("Workspace paths must be UTF-8 representable.") from exc
    if value == "." and root:
        return value
    parts = value.split("/")
    if any(p in {"", ".", ".."} for p in parts) or "\\" in value:
        raise WorkspaceSafetyError(f"Noncanonical or escaping relative path: {value!r}")
    return value


def _link_text(value: str | None) -> str:
    if not isinstance(value, str) or not value or "\0" in value or "\\" in value:
        raise WorkspaceSafetyError("Invalid symlink target.")
    if PurePosixPath(value).is_absolute():
        raise WorkspaceSafetyError("Absolute symlinks cannot be mounted/materialized safely.")
    try:
        value.encode("utf-8", "strict")
    except UnicodeError as exc:
        raise WorkspaceSafetyError("Symlink targets must be UTF-8 representable.") from exc
    return value


def _validate_links(links: dict[str, str], kinds: dict[str, str],
                    opaque_directories: tuple[str, ...] = ()) -> None:
    # Resolve text against the selected tree, not against the host filesystem.
    # Expanding links BEFORE '..' is essential: lexical normalization alone is unsafe.
    for name, target in links.items():
        _link_text(target)
        resolved = list(PurePosixPath(name).parent.parts)
        if resolved == ["."]:
            resolved = []
        pending = deque(target.split("/"))
        hops = 0
        while pending:
            part = pending.popleft()
            if part in {"", "."}:
                continue
            if part == "..":
                if not resolved:
                    raise WorkspaceSafetyError(f"Symlink escapes the admitted root: {name!r}")
                resolved.pop()
                continue
            candidate = "/".join((*resolved, part))
            if candidate in opaque_directories:
                raise WorkspaceSafetyError(f"Symlink enters an uninspected environment: {name!r}")
            if candidate in links:
                hops += 1
                if hops > 40:
                    raise WorkspaceSafetyError(f"Symlink cycle/chain too long: {name!r}")
                pending.extendleft(reversed(links[candidate].split("/")))
            else:
                if pending and kinds.get(candidate) == "file":
                    raise WorkspaceSafetyError(f"Symlink traverses a regular file: {name!r}")
                resolved.append(part)


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _dir_flags() -> int:
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    raw = str(path)
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts or "\0" in raw:
        raise WorkspaceSafetyError("Root must be an absolute POSIX path without '..'.")
    fd = os.open("/", _dir_flags())
    try:
        for part in path.parts[1:]:
            child = os.open(part, _dir_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _relative_directory(root_fd: int, parts: Sequence[str]) -> Iterator[int]:
    fd = os.dup(root_fd)
    try:
        for part in parts:
            child = os.open(part, _dir_flags(), dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _regular(parent: int, name: str, expected: os.stat_result, budget: _Budget) -> bytes:
    # Check the inode type BEFORE open so devices are never opened speculatively.
    if not stat.S_ISREG(expected.st_mode) or expected.st_nlink != 1:
        raise WorkspaceSafetyError(f"Not a single-link regular file: {name!r}")
    if expected.st_size > budget.limits.max_file_bytes:
        raise WorkspaceLimitError(f"File byte limit exceeded: {name!r}")
    if budget.size + expected.st_size > budget.limits.max_total_bytes:
        raise WorkspaceLimitError("Workspace total byte limit exceeded.")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if _fingerprint(before) != _fingerprint(expected):
            raise WorkspaceSafetyError(f"File changed before reading: {name!r}")
        chunks: list[bytes] = []
        size = 0
        while True:
            budget.check()
            ceiling = min(budget.limits.max_file_bytes - size,
                          budget.limits.max_total_bytes - budget.size - size)
            block = stream.read(min(1024 * 1024, ceiling + 1))
            if not block:
                break
            size += len(block)
            if len(block) > ceiling:
                raise WorkspaceLimitError("Workspace byte limit exceeded during read.")
            chunks.append(block)
        if (_fingerprint(before) != _fingerprint(os.fstat(stream.fileno()))
                or _fingerprint(before) != _fingerprint(os.stat(name, dir_fd=parent, follow_symlinks=False))
                or size != before.st_size):
            raise WorkspaceSafetyError(f"File changed while reading: {name!r}")
    budget.size += size
    return b"".join(chunks)


def read_workspace_file(root: Path, relative_path: str, *,
                        limits: WorkspaceLimits = WorkspaceLimits(), timeout_s: float = 120.0,
                        cancel_check: Callable[[], None] | None = None) -> WorkspaceEntry:
    """Read one regular file; reject links in every path component and hard links."""
    parts = _relative(relative_path).split("/")
    budget = _budget(limits, timeout_s, cancel_check)
    budget.entry(relative_path)
    with _directory(Path(root)) as root_fd, _relative_directory(root_fd, parts[:-1]) as parent:
        info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        data = _regular(parent, parts[-1], info, budget)
        return WorkspaceEntry(path=relative_path, kind="file", mode=stat.S_IMODE(info.st_mode) & 0o777, data=data)


def _selection(paths: Sequence[str], excluded_paths: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    if isinstance(paths, (str, bytes)) or isinstance(excluded_paths, (str, bytes)):
        raise TypeError("Paths must be explicit sequences, not a string.")
    included = tuple(sorted({_relative(p, root=True) for p in paths}))
    excluded = tuple(sorted({_relative(p) for p in excluded_paths}))
    if not included:
        raise ValueError("Select at least one file/directory; use '.' only for an explicit full-tree copy.")
    return included, excluded


def _under(name: str, parent: str) -> bool:
    return parent == "." or name == parent or name.startswith(parent + "/")


def _scan(root: Path, selected: tuple[str, ...], excluded: tuple[str, ...], budget: _Budget,
          *, contents: bool, guest_symlink_roots: tuple[str, ...] = (),
          opaque_directories: tuple[str, ...] = (),
          opaque_directory_names: tuple[str, ...] = ()) -> tuple[tuple[WorkspaceEntry, ...], WorkspaceAudit, int]:
    if contents and (opaque_directories or opaque_directory_names):
        raise WorkspaceSafetyError("Snapshots cannot omit environment contents implicitly.")
    entries: dict[str, WorkspaceEntry] = {}
    observations: list[tuple[str, tuple[int, ...], str | None]] = []
    kinds: dict[str, str] = {}
    links: dict[str, str] = {}
    found: set[str] = set()
    opaque_roots = set(opaque_directories)

    def visit(parent: int, name: str, relative: str) -> None:
        if any(_under(relative, p) for p in excluded):
            return
        wanted = any(_under(relative, p) for p in selected)
        descendant = any(_under(p, relative) for p in selected)
        if not (wanted or descendant):
            return
        _relative(relative)
        budget.entry(relative)
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
        target = None
        opaque = relative in opaque_roots or name in opaque_directory_names
        if opaque and not stat.S_ISDIR(info.st_mode):
            raise WorkspaceSafetyError(f"Guest environment must remain an ordinary directory: {relative!r}")
        if stat.S_ISDIR(info.st_mode):
            kind = "directory"
            if opaque:
                opaque_roots.add(relative)
            child = os.open(name, _dir_flags(), dir_fd=parent)
            try:
                if _fingerprint(os.fstat(child)) != _fingerprint(info):
                    raise WorkspaceSafetyError(f"Directory changed before scan: {relative!r}")
                if not opaque:
                    walk(child, relative)
                if _fingerprint(os.fstat(child)) != _fingerprint(info):
                    raise WorkspaceSafetyError(f"Directory changed during scan: {relative!r}")
            finally:
                os.close(child)
            if contents:
                entries[relative] = WorkspaceEntry(path=relative, kind=kind, mode=stat.S_IMODE(info.st_mode) & 0o777)
        elif stat.S_ISREG(info.st_mode):
            kind = "file"
            if info.st_nlink != 1:
                raise WorkspaceSafetyError(f"Hard-linked file is not admitted: {relative!r}")
            if descendant and not wanted:
                raise WorkspaceSafetyError(f"Selected path traverses a file: {relative!r}")
            if contents:
                raw = _regular(parent, name, info, budget)
                entries[relative] = WorkspaceEntry(path=relative, kind=kind, mode=stat.S_IMODE(info.st_mode) & 0o777, data=raw)
        elif stat.S_ISLNK(info.st_mode):
            kind = "symlink"
            if descendant and not wanted:
                raise WorkspaceSafetyError(f"Selected path traverses a symlink: {relative!r}")
            target = os.readlink(name, dir_fd=parent)
            if not contents and any(relative.startswith(p + "/") for p in guest_symlink_roots):
                if not target or "\0" in target or "\\" in target:
                    raise WorkspaceSafetyError("Invalid guest symlink target.")
                target.encode("utf-8", "strict")
            else:
                target = _link_text(target)
            links[relative] = target
            if contents:
                entries[relative] = WorkspaceEntry(path=relative, kind=kind, target=target, mode=0o777)
        else:
            raise WorkspaceSafetyError(f"Special file is not admitted: {relative!r}")
        if _fingerprint(os.stat(name, dir_fd=parent, follow_symlinks=False)) != _fingerprint(info):
            raise WorkspaceSafetyError(f"Entry changed during scan: {relative!r}")
        kinds[relative] = kind
        observations.append((relative, _fingerprint(info), target))
        found.add(relative)

    def walk(fd: int, prefix: str) -> None:
        # Bound enumeration itself instead of first allocating an unbounded list.
        names: list[str] = []
        with os.scandir(fd) as scan:
            for item in scan:
                budget.check()
                names.append(item.name)
                if len(names) > budget.limits.max_entries:
                    raise WorkspaceLimitError("Directory enumeration limit exceeded.")
        for name in sorted(names):
            visit(fd, name, name if not prefix else prefix + "/" + name)

    with _directory(root) as fd:
        initial = os.fstat(fd)
        walk(fd, "")
        if _fingerprint(initial) != _fingerprint(os.fstat(fd)):
            raise WorkspaceSafetyError("Root changed during scan.")
        observations.append((".", _fingerprint(initial), None))
        with _directory(root) as fresh:
            if _fingerprint(os.fstat(fresh)) != _fingerprint(initial):
                raise WorkspaceSafetyError("Root path changed during scan.")
    for path in selected:
        if path != "." and path not in found and not any(_under(path, e) for e in excluded):
            raise FileNotFoundError(f"Selected path is unavailable: {path!r}")
    # These links are guest-only environment entries: never dereference them on the host.
    _validate_links({p: t for p, t in links.items()
                     if not any(p.startswith(root + "/") for root in guest_symlink_roots)}, kinds,
                    tuple(opaque_roots))
    audit = WorkspaceAudit(root=root, observations=tuple(sorted(observations)))
    return tuple(entries.values()), audit, stat.S_IMODE(initial.st_mode) & 0o777


def _audit_paths(values: Sequence[str] | str) -> tuple[str, ...]:
    """Accept a single directory or a collection, normalizing harmless slashes."""
    if isinstance(values, (str, bytes, os.PathLike)):
        values = (values,)
    return tuple(dict.fromkeys(_relative(PurePosixPath(os.fsdecode(value)).as_posix())
                               for value in values))


def audit_workspace(root: Path, *, guest_symlink_roots: Sequence[str] | str = (), limits: WorkspaceLimits = WorkspaceLimits(),
                    timeout_s: float = 120.0,
                    cancel_check: Callable[[], None] | None = None,
                    guest_cache_directory_names: Sequence[str] | str = (),
                    inspect_guest_environment_contents: bool = True) -> WorkspaceAudit:
    """Audit mounted entries; reject escaping links, hard links and devices.

    Relative internal/dangling symlinks are retained as text. Explicit guest-only
    environment directories may contain interpreter links. By default all entries
    are inspected without following links; hard links/devices are rejected.
    This option does not apply to snapshots, materialization or file reads.
    Workflow mount audits and Git collection can inspect only the explicitly
    admitted environment/cache directory boundaries. Single strings and
    collections are accepted; trailing/repeated slashes are normalized. Cache
    basenames match directory components at any depth; cache entries containing
    a slash select an explicit repo-relative directory. Their bodies are outside material
    capture; this does not establish package equality or readiness. Source
    snapshot audits and explicit file reads retain their full checks. Links from
    inspected material into an opaque environment
    are rejected because their eventual target cannot be established here.
    This is a filesystem boundary check, not a content/license/secret scanner.
    """
    path = canonical_path(root, "workspace root")
    roots = _audit_paths(guest_symlink_roots)
    caches = _audit_paths(guest_cache_directory_names)
    names = tuple(name for name in caches if "/" not in name)
    cache_roots = tuple(name for name in caches if "/" in name)
    for name in (*roots, *cache_roots):
        candidate = canonical_path(path / name, "guest environment", must_exist=False)
        if candidate.exists() and not candidate.is_dir():
            raise WorkspaceSafetyError("Guest environment must be an ordinary directory.")
    return _scan(path, (".",), (), _budget(limits, timeout_s, cancel_check),
                 contents=False, guest_symlink_roots=roots,
                 opaque_directories=() if inspect_guest_environment_contents else (*roots, *cache_roots),
                 opaque_directory_names=() if inspect_guest_environment_contents else names)[1]


def snapshot_workspace(root: Path, *, paths: Sequence[str], excluded_paths: Sequence[str] = (),
                       limits: WorkspaceLimits = WorkspaceLimits(), timeout_s: float = 120.0,
                       cancel_check: Callable[[], None] | None = None) -> WorkspaceSnapshot:
    """Capture explicit assets, checking metadata again after the last byte read.

    Directory selections recurse; exclusions are explicit subtree paths, never
    glob patterns. No default '.' or hidden-reference discovery. Unsafe objects
    in excluded/unselected subtrees are not read. Returned links are checked in
    the selected tree; their targets are never dereferenced on the host.
    """
    selected, excluded = _selection(paths, excluded_paths)
    budget = _budget(limits, timeout_s, cancel_check)
    path = canonical_path(root, "workspace root")
    entries, initial, mode = _scan(path, selected, excluded, budget, contents=True)
    final_budget = _Budget(limits, budget.deadline, cancel_check)
    final = _scan(path, selected, excluded, final_budget, contents=False)[1]
    if initial != final:
        raise WorkspaceSafetyError("Workspace changed during snapshot; no complete selection returned.")
    return WorkspaceSnapshot(entries=entries, root_mode=mode)


def materialize_workspace(snapshot: WorkspaceSnapshot, destination: Path, *,
                          limits: WorkspaceLimits = WorkspaceLimits(), timeout_s: float = 120.0,
                          cancel_check: Callable[[], None] | None = None) -> Path:
    """Create a fresh independent copy. Existing destinations are NEVER replaced.

    All validation precedes mkdir. An I/O/timeout failure leaves an unpublished
    partial directory for diagnosis; the exception names it. Stage must expose
    only a successful return. Symlinks are written last, never used for writes.
    No arbitrary transformation callback runs on the host: prepare changed
    entries explicitly, or run transformations using sandbox runner/builder.
    """
    if not isinstance(snapshot, WorkspaceSnapshot):
        raise TypeError("snapshot must be WorkspaceSnapshot.")
    # Revalidate the full graph even for snapshots supplied by another caller.
    snapshot = WorkspaceSnapshot(entries=snapshot.entries, root_mode=snapshot.root_mode)
    budget = _budget(limits, timeout_s, cancel_check)
    for entry in snapshot.entries:
        budget.entry(entry.path)
        if entry.data is not None:
            if len(entry.data) > limits.max_file_bytes:
                raise WorkspaceLimitError("Materialized file exceeds its byte limit.")
            budget.size += len(entry.data)
    if budget.size > limits.max_total_bytes:
        raise WorkspaceLimitError("Materialization exceeds its total byte limit.")
    destination = canonical_path(destination, "destination", must_exist=False)
    if destination == Path("/"):
        raise WorkspaceSafetyError("Cannot materialize a filesystem root.")
    with _directory(destination.parent) as parent:
        budget.check()
        os.mkdir(destination.name, 0o700, dir_fd=parent)
        fd = os.open(destination.name, _dir_flags(), dir_fd=parent)
        try:
            directories = sorted((e for e in snapshot.entries if e.kind == "directory"),
                                 key=lambda e: (len(PurePosixPath(e.path).parts), e.path))
            files = [e for e in snapshot.entries if e.kind == "file"]
            links = [e for e in snapshot.entries if e.kind == "symlink"]
            for entry in [*directories, *files, *links]:
                budget.check()
                parts = entry.path.split("/")
                with _relative_directory(fd, parts[:-1]) as directory:
                    if entry.kind == "directory":
                        os.mkdir(parts[-1], 0o700, dir_fd=directory)
                    elif entry.kind == "symlink":
                        assert entry.target is not None
                        os.symlink(entry.target, parts[-1], dir_fd=directory)
                    else:
                        assert entry.data is not None
                        child = os.open(parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                                        0o600, dir_fd=directory)
                        with os.fdopen(child, "wb") as stream:
                            for start in range(0, len(entry.data), 1024 * 1024):
                                budget.check()
                                stream.write(entry.data[start:start + 1024 * 1024])
                            stream.flush()
                            os.fchmod(stream.fileno(), entry.mode)
                            os.fsync(stream.fileno())
            # Apply restrictive directory modes only after populating children.
            for entry in reversed(directories):
                with _relative_directory(fd, entry.path.split("/")) as directory:
                    os.fchmod(directory, entry.mode)
                    os.fsync(directory)
            os.fchmod(fd, snapshot.root_mode)
            os.fsync(fd)
            os.fsync(parent)
            expected = os.fstat(fd)
            if _fingerprint(expected) != _fingerprint(os.stat(destination.name, dir_fd=parent, follow_symlinks=False)):
                raise WorkspaceSafetyError("Materialized root was replaced.")
        except BaseException as exc:
            exc.add_note(f"Unpublished partial workspace retained at {destination}")
            raise
        finally:
            os.close(fd)
    return destination


def restore_workspace(snapshot: WorkspaceSnapshot, destination: Path, *,
                      limits: WorkspaceLimits = WorkspaceLimits(), timeout_s: float = 120.0,
                      cancel_check: Callable[[], None] | None = None) -> Path:
    """Restore frozen bytes into a NEW rollout/replay directory, never in place."""
    return materialize_workspace(snapshot, destination, limits=limits,
                                 timeout_s=timeout_s, cancel_check=cancel_check)


@dataclass(frozen=True, kw_only=True)
class GitOutputPath:
    """An explicit output-path argument, mapped into the collector's RW mount."""

    path: str

    def __post_init__(self) -> None:
        _relative(self.path)


@dataclass(frozen=True, kw_only=True)
class GitCollectionCommand:
    """Trusted stage argv. GitOutputPath maps output arguments explicitly.

    Only collection verbs are exposed. The standalone collector mounts the repo
    RO; a borrowed workflow session also restricts config/remote/bundle actions.
    This is not a parser for Git's full grammar: never pass candidate commands.
    """

    arguments: tuple[str | GitOutputPath, ...]
    stdin: bytes | None = field(default=None, repr=False)
    allowed_returncodes: tuple[int, ...] = (0,)

    def __post_init__(self) -> None:
        if isinstance(self.arguments, (str, bytes)):
            raise TypeError("arguments must be a sequence of Git arguments.")
        args = tuple(self.arguments)
        verbs = {"rev-parse", "ls-files", "diff", "status", "check-ignore", "check-attr",
                 "config", "remote", "for-each-ref", "bundle", "show", "ls-tree", "cat-file"}
        if not args or not isinstance(args[0], str) or args[0] not in verbs:
            raise WorkspaceSafetyError("Unsupported Git collection command.")
        if any(not isinstance(a, (str, GitOutputPath)) or (isinstance(a, str) and "\0" in a) for a in args):
            raise ValueError("Invalid Git argument.")
        if self.stdin is not None and not isinstance(self.stdin, bytes):
            raise TypeError("stdin must be bytes or None.")
        codes = tuple(self.allowed_returncodes)
        if not codes or any(type(c) is not int for c in codes):
            raise ValueError("allowed_returncodes must be a nonempty integer sequence.")
        object.__setattr__(self, "arguments", args)
        object.__setattr__(self, "allowed_returncodes", codes)


@dataclass(frozen=True, kw_only=True)
class GitCheckpointCommand:
    """Stage-owned local mutations; never accepted by a read-only collector."""

    arguments: tuple[str, ...]
    stdin: bytes | None = field(default=None, repr=False)
    allowed_returncodes: tuple[int, ...] = (0,)
    index_path: GitOutputPath | None = None

    def __post_init__(self) -> None:
        if not self.arguments or self.arguments[0] not in {"add", "commit", "reset", "merge", "update-ref", "read-tree", "write-tree", "apply"}:
            raise WorkspaceSafetyError("Unsupported Git checkpoint command.")
        if any(not isinstance(arg, str) or "\0" in arg for arg in self.arguments):
            raise ValueError("Invalid Git checkpoint argument.")
        if self.index_path is not None and not isinstance(self.index_path, GitOutputPath):
            raise TypeError("Checkpoint index must use a private GitOutputPath.")
        if self.arguments[0] in {"read-tree", "write-tree", "apply"}:
            if self.index_path is None:
                raise WorkspaceSafetyError("Patch verification requires a private index.")
            if self.arguments[0] == "read-tree" and (len(self.arguments) != 2 or self.arguments[1].startswith("-")):
                raise WorkspaceSafetyError("Patch verification can only load a tree into its private index.")
            if self.arguments[0] == "write-tree" and len(self.arguments) != 1:
                raise WorkspaceSafetyError("Patch verification only writes its private index tree.")
            if self.arguments[0] == "apply" and ("--cached" not in self.arguments or "--index" in self.arguments):
                raise WorkspaceSafetyError("Patch verification cannot modify working files.")


@dataclass(frozen=True, kw_only=True)
class GitCommandEvidence:
    command: SandboxCommandResult
    stdout: bytes = field(repr=False)
    stderr: bytes = field(repr=False)


@dataclass(frozen=True, kw_only=True)
class GitCollectionResult:
    """Raw observations only. Stage interprets and publishes the evidence."""

    repository: Path
    output_directory: Path
    commands: tuple[GitCommandEvidence, ...]
    setup_commands: tuple[GitCommandEvidence, ...]
    exports: tuple[WorkspaceEntry, ...]
    failed_command_index: int | None
    skipped_commands: int

    @property
    def succeeded(self) -> bool:
        return self.failed_command_index is None


def quiesce_workspace_writers(writers: Sequence[SandboxSession]) -> None:
    """Stop explicitly borrowed writer sessions; never discover/steal a lease.

    An empty list is the stage's assertion that there are no sandbox writers.
    Join active calls before invoking. Stop all listed sessions even if another
    fails; propagate failure. Stage must also stop host/non-sandbox writers.
    """
    sessions = tuple(writers)
    if any(not isinstance(s, SandboxSession) or not s.name for s in sessions):
        raise TypeError("writers must contain opened SandboxSession handles.")
    if len({id(s) for s in sessions}) != len(sessions):
        raise ValueError("Duplicate writer handles.")
    failure: BaseException | None = None
    for session in sessions:
        try:
            session.stop()
            if not session.quiescent:
                raise SandboxCleanupError("Writer stop was not confirmed.", name=session.name, state_dir=session.state_dir)
        except BaseException as exc:
            if failure is None or isinstance(exc, SandboxCleanupError):
                if failure is not None:
                    exc.add_note(f"Another writer also failed to stop: {failure}")
                failure = exc
            else:
                failure.add_note(f"Another writer also failed to stop: {exc}")
    if failure is not None:
        raise failure


@dataclass(frozen=True)
class GitCollector:
    execution: SandboxSession
    output_directory: Path
    run: Callable[[GitCollectionCommand | GitCheckpointCommand], GitCommandEvidence]
    read_export: Callable[[str], bytes]
    setup_commands: tuple[GitCommandEvidence, ...]


@contextmanager
def git_collection(
    repository: Path, *,
    workspace_id: str, environment_id: str, template: str,
    output_directory: Path, state_dir: Path, writers: Sequence[SandboxSession],
    guest_symlink_roots: Sequence[str] | str = (), timeout_s: float = 120.0,
    guest_cache_directory_names: Sequence[str] | str = (),
    limits: WorkspaceLimits = WorkspaceLimits(), sandbox_limits: SandboxLimits = SandboxLimits(),
    options: SbxOptions | None = None, cancel_check: Callable[[], None] | None = None,
    execution: SandboxSession | None = None,
    writable: bool = False,
) -> Iterator[GitCollector]:
    """Run adaptive stage-owned Git queries in one serial collection context.

    A supplied execution stays alive and each supervised job ends before reads.
    Standalone collectors retain their stop-before-read lifecycle. The stage
    holds its workspace lock throughout, including bounded no-follow export reads.
    """
    budget = _budget(limits, timeout_s, cancel_check)
    if writable and execution is None:
        raise WorkspaceSafetyError("Checkpoint writes require the owning workflow session.")
    repo = canonical_path(repository, "repository")
    output = canonical_path(output_directory, "output_directory", must_exist=False)
    control = canonical_path(state_dir, "state_dir", must_exist=False)
    if repo == Path("/") or output == Path("/") or control == Path("/"):
        raise WorkspaceSafetyError("Collection roots cannot be filesystem roots.")
    if any(paths_overlap(a, b) for a, b in ((repo, output), (repo, control), (output, control))):
        raise WorkspaceSafetyError("Repository, output and private records must be disjoint.")
    sessions = tuple(writers)
    for session in sessions:
        if not isinstance(session, SandboxSession):
            raise TypeError("writers must contain SandboxSession handles.")
        for mount in session.spec.all_mounts:
            if paths_overlap(output, mount.host_path) or paths_overlap(control, mount.host_path):
                raise WorkspaceSafetyError("Collector output/records overlap a writer grant.")
    quiesce_workspace_writers(sessions)
    # Environment bodies are outside material capture for both borrowed workflow
    # VMs and standalone collectors. The default audit remains strict elsewhere.
    initial = audit_workspace(repo, guest_symlink_roots=guest_symlink_roots, limits=limits,
        guest_cache_directory_names=guest_cache_directory_names,
        timeout_s=budget.check(), cancel_check=cancel_check,
        inspect_guest_environment_contents=False)
    with _directory(repo / ".git"):
        pass  # No linked worktree, external gitdir, or submodule .git file.
    for pointer in (".git/commondir", ".git/objects/info/alternates", ".git/objects/info/http-alternates"):
        try:
            entry = read_workspace_file(repo, pointer, limits=limits, timeout_s=budget.check(), cancel_check=cancel_check)
        except FileNotFoundError:
            continue
        if entry.data:
            raise WorkspaceSafetyError(f"External Git object/common-directory indirection is unsupported: {pointer}")
    with _directory(output.parent) as fd:
        os.mkdir(output.name, 0o700, dir_fd=fd)
    if execution is not None:
        if not execution.options.workflow_lifetime or not execution.quiescent:
            raise WorkspaceSafetyError("Borrow an idle supervised workflow session for collection.")
        execution.guest_path(repo)
        execution.guest_path(output)
        control = execution.state_dir  # command streams are host-private
        owned = nullcontext(execution)
    else:
        spec = SandboxSpec(workspace_id=workspace_id, environment_id=environment_id, template=template,
            primary_workspace=output, mounts=(SandboxMount(host_path=repo, mode="ro"),),
            limits=sandbox_limits, network=SandboxNetwork(deny_hosts=("**",)), pull="never")
        owned = sandbox_session(spec, state_dir=control, options=options)
    setup: list[GitCommandEvidence] = []
    # One cumulative budget for stdout, stderr and exports (not one per command).
    io_budget = _Budget(limits, budget.deadline, cancel_check)
    with owned as execution:
        guest_repo = execution.guest_path(repo)
        prefix = ["/usr/bin/env", "-i", "PATH=/usr/local/bin:/usr/bin:/bin", "LC_ALL=C",
            "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_SYSTEM=/dev/null", "GIT_CONFIG_GLOBAL=/dev/null",
            "GIT_TERMINAL_PROMPT=0", "GIT_OPTIONAL_LOCKS=0", "GIT_NO_LAZY_FETCH=1",
            "GIT_NO_REPLACE_OBJECTS=1", "GIT_ATTR_NOSYSTEM=1", "GIT_PAGER=cat",
            "GIT_DIR=" + guest_repo + "/.git", "GIT_WORK_TREE=" + guest_repo,
            "git", "--no-pager", "--no-optional-locks",
            "-c", "safe.directory=" + guest_repo, "-c", "core.hooksPath=/dev/null",
            "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
            "-c", "core.filemode=true", "-c", "core.attributesFile=/dev/null",
            "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false",
            "-c", "user.name=ALE stage", "-c", "user.email=ale-stage@localhost",
            "-c", "core.excludesFile=/dev/null",
            "-c", "protocol.allow=never", "-c", "maintenance.auto=false", "-c", "gc.auto=0"]

        def read_output(path: Path, root: Path) -> bytes:
            # Runner outputs are private; exports are untrusted guest products.
            try:
                relative = path.relative_to(root)
            except ValueError as exc:
                raise WorkspaceSafetyError("Output path is outside its admitted root.") from exc
            parts = _relative(relative.as_posix()).split("/")
            io_budget.entry(relative.as_posix())
            with _directory(root) as fd, _relative_directory(fd, parts[:-1]) as parent:
                info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                return _regular(parent, parts[-1], info, io_budget)

        def observe(args: Sequence[str], stdin: bytes | None = None) -> GitCommandEvidence:
            for session in sessions:
                if not session.quiescent:
                    raise WorkspaceSafetyError("A borrowed writer was restarted during collection.")
            def check_cancelled() -> None:
                budget.check()
            try:
                result = execution.run(args, cwd=repo, stdin=stdin, timeout_s=budget.check(),
                                       cancel_check=check_cancelled, check=False)
            finally:
                execution.finish_operation()
            if not execution.quiescent:
                raise SandboxCleanupError("Collector job cleanup was not confirmed.", name=execution.name, state_dir=control)
            return GitCommandEvidence(command=result,
                stdout=read_output(result.stdout_path, control), stderr=read_output(result.stderr_path, control))

        # Git can run clean/process filters even during diff/status. Discover
        # effective filter names IN THE VM, then disable every driver explicitly.
        filters = observe([*prefix, "config", "--includes", "--name-only", "--null", "--get-regexp",
                           r"^filter\..*\.(clean|smudge|process|required)$"])
        setup.append(filters)
        if filters.command.returncode not in (0, 1):
            raise WorkspaceSafetyError("Cannot inspect Git filters; see retained runner logs.")
        overrides: list[str] = []
        try:
            keys = filters.stdout.decode("utf-8", "strict").split("\0")
            if filters.stdout and keys[-1] != "":
                raise ValueError("Missing filter-list NUL terminator.")
            for key in sorted({key.rsplit(".", 1)[0] for key in keys if key}):
                if not key.startswith("filter.") or any(ord(c) < 32 for c in key):
                    raise ValueError("Unrepresentable filter name.")
                for suffix, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
                    overrides.extend(("-c", key + "." + suffix + "=" + value))
        except (UnicodeError, ValueError) as exc:
            raise WorkspaceSafetyError("Cannot safely disable Git filters.") from exc
        merge_config = observe([*prefix, "config", "--includes", "--name-only", "--null", "--get-regexp",
                                r"^(merge\..*\.driver|branch\..*\.mergeoptions)$"])
        setup.append(merge_config)
        if merge_config.command.returncode not in (0, 1):
            raise WorkspaceSafetyError("Cannot inspect Git merge configuration; see retained runner logs.")
        try:
            keys = merge_config.stdout.decode("utf-8", "strict").split("\0")
            if merge_config.stdout and keys[-1] != "":
                raise ValueError("Missing merge-configuration NUL terminator.")
            for key in sorted({key for key in keys if key}):
                if "=" in key or any(ord(c) < 32 for c in key):
                    raise ValueError("Unrepresentable merge configuration key.")
                value = "false" if key.startswith("merge.") else ""
                overrides.extend(("-c", key + "=" + value))
        except (UnicodeError, ValueError) as exc:
            raise WorkspaceSafetyError("Cannot safely disable external Git merge configuration.") from exc
        overrides.extend(("-c", "merge.autoStash=false", "-c", "rerere.enabled=false"))
        def run(request: GitCollectionCommand | GitCheckpointCommand) -> GitCommandEvidence:
            if isinstance(request, GitCheckpointCommand) and not writable:
                raise WorkspaceSafetyError("Checkpoint writes require an explicit writable grant.")
            args = [execution.guest_path(output / arg.path) if isinstance(arg, GitOutputPath) else arg
                    for arg in request.arguments]
            # A persistent workflow grants RW repos to its workers. Stage
            # mutations require the explicit checkpoint grant above; config,
            # remotes and bundle destinations keep their collection restrictions.
            if execution.options.workflow_lifetime:
                verb, rest = args[0], args[1:]
                if verb == "config" and not any(x in rest for x in ("--get", "--get-all", "--get-regexp", "--list")):
                    raise WorkspaceSafetyError("Git collection cannot modify repository config.")
                if verb == "remote" and rest and rest not in (["-v"], ["--verbose"]) and rest[:1] != ["get-url"]:
                    raise WorkspaceSafetyError("Git collection permits only remote listing/get-url.")
                if verb == "bundle" and (not rest or rest[0] not in {"create", "verify", "list-heads"}
                        or len(request.arguments) < 3 or not isinstance(request.arguments[2], GitOutputPath)):
                    raise WorkspaceSafetyError("Git bundles must use the private export directory.")
            pathspecs = [] if args[0] == "check-ignore" else ["--literal-pathspecs"]
            safety = ["--no-ext-diff", "--no-textconv"] if args[0] == "diff" else []
            command_prefix = prefix
            if isinstance(request, GitCheckpointCommand) and request.index_path is not None:
                command_prefix = list(prefix)
                command_prefix.insert(command_prefix.index("git"),
                    "GIT_INDEX_FILE=" + execution.guest_path(output / request.index_path.path))
            return observe([*command_prefix, *pathspecs, *overrides, args[0], *safety, *args[1:]], request.stdin)

        collector = GitCollector(execution, output, run,
            lambda name: read_output(output / _relative(name), output), tuple(setup))
        yield collector
        final = audit_workspace(repo, guest_symlink_roots=guest_symlink_roots, limits=limits,
            guest_cache_directory_names=guest_cache_directory_names,
            timeout_s=budget.check(), cancel_check=cancel_check,
            inspect_guest_environment_contents=False)
        if not writable and initial != final:
            raise WorkspaceSafetyError("Repository changed during isolated collection.")
        if any(not session.quiescent for session in sessions):
            raise WorkspaceSafetyError("Writer restarted before collection finished.")

def collect_git_evidence(
    repository: Path, commands: Sequence[GitCollectionCommand], *,
    workspace_id: str, environment_id: str, template: str,
    output_directory: Path, state_dir: Path, writers: Sequence[SandboxSession],
    export_paths: Sequence[str] = (), timeout_s: float = 120.0,
    limits: WorkspaceLimits = WorkspaceLimits(), sandbox_limits: SandboxLimits = SandboxLimits(),
    options: SbxOptions | None = None, cancel_check: Callable[[], None] | None = None,
    guest_symlink_roots: Sequence[str] | str = (),
    guest_cache_directory_names: Sequence[str] | str = (),
) -> GitCollectionResult:
    """Run a fixed recipe using the same adaptive isolated collector."""
    if isinstance(commands, (str, bytes)) or not commands:
        raise ValueError("Supply at least one GitCollectionCommand.")
    recipe = tuple(commands)
    if len(recipe) > limits.max_entries or any(not isinstance(c, GitCollectionCommand) for c in recipe):
        raise ValueError("Invalid or excessive Git collection commands.")
    if isinstance(export_paths, (str, bytes)):
        raise TypeError("export_paths must be a sequence.")
    paths = tuple(_relative(p) for p in export_paths)
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate export paths.")
    evidence, captured, failed = [], [], None
    with git_collection(repository, workspace_id=workspace_id, environment_id=environment_id,
        template=template, output_directory=output_directory, state_dir=state_dir, writers=writers,
        timeout_s=timeout_s, limits=limits, sandbox_limits=sandbox_limits, options=options,
        cancel_check=cancel_check, guest_symlink_roots=guest_symlink_roots,
        guest_cache_directory_names=guest_cache_directory_names) as collector:
        for index, request in enumerate(recipe):
            observation = collector.run(request)
            evidence.append(observation)
            if observation.command.returncode not in request.allowed_returncodes:
                failed = index
                break
        if failed is None:
            captured = [WorkspaceEntry(path=p, kind="file", data=collector.read_export(p), mode=0o600) for p in paths]
    return GitCollectionResult(repository=Path(repository), output_directory=Path(output_directory),
        commands=tuple(evidence), setup_commands=collector.setup_commands, exports=tuple(captured),
        failed_command_index=failed, skipped_commands=len(recipe) - len(evidence))


__all__ = [
    "WorkspaceSafetyError", "WorkspaceLimitError", "WorkspaceLimits", "WorkspaceEntry",
    "WorkspaceSnapshot", "WorkspaceAudit", "read_workspace_file", "audit_workspace",
    "snapshot_workspace", "materialize_workspace", "restore_workspace",
    "GitOutputPath", "GitCollectionCommand", "GitCommandEvidence", "GitCollectionResult",
    "quiesce_workspace_writers", "collect_git_evidence", "GitCollector", "git_collection",
]
