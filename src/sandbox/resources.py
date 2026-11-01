"""Explicit filesystem and resource grants for local Docker Sandboxes (sbx).

The owning stage chooses repository access and holds its existing locks. This
module receives concrete paths, never infers permissions from prompts/repo IDs,
and never acquires repository locks. A write grant also permits reading.

Only local POSIX/WSL control processes are supported. For Windows sbx.exe, use
SbxPathMapping(wsl_distribution="Ubuntu"). This maps WSL paths to the UNC form
accepted by sbx.exe and the guest form observed by Docker Sandboxes. Native
Windows drive mounts and arbitrary host:guest remapping are deliberately absent.
Stage must reject escaping links/hard links in untrusted repository contents;
mount-root validation here is not a recursive content audit.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
from pathlib import Path, PurePosixPath
import re
from typing import Literal


AccessMode = Literal["ro", "rw"]


def _text(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
        raise ValueError(f"{label} must be nonempty text without control characters.")
    return value


def positive_seconds(value: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{label} must be a finite positive number.")
    return float(value)


def canonical_path(value: str | Path, label: str, *, must_exist: bool = True) -> Path:
    """Require an explicit canonical POSIX path; never expand a grant via links."""
    if not isinstance(value, (str, Path)):
        raise TypeError(f"{label} must be a path.")
    raw = str(value)
    _text(raw, label)
    path = Path(raw)
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts:
        raise ValueError(f"{label} must be an absolute POSIX path without '..'.")
    resolved = path.resolve(strict=must_exist)
    if path != resolved:
        raise ValueError(f"{label} must not traverse a symbolic link: {path}")
    return path


def paths_overlap(a: Path | PurePosixPath, b: Path | PurePosixPath) -> bool:
    return a == b or a.is_relative_to(b) or b.is_relative_to(a)


@dataclass(frozen=True, kw_only=True)
class SandboxMount:
    """A stage-authorized directory. Permissions concern the original host bytes."""

    host_path: Path
    mode: AccessMode

    def __post_init__(self) -> None:
        root = canonical_path(self.host_path, "mount host_path")
        if root == Path("/") or not root.is_dir():
            raise ValueError("Mounts must be existing non-root directories.")
        if self.mode not in {"ro", "rw"}:
            raise ValueError("Mount mode must be 'ro' or 'rw'.")
        if ":" in str(root) or "\\" in str(root):
            raise ValueError("Mount paths cannot contain sbx mode separators or backslashes.")
        object.__setattr__(self, "host_path", root)


@dataclass(frozen=True, kw_only=True)
class SbxPathMapping:
    """None: native sbx on Linux; a distro name: Windows sbx.exe from WSL.

    Do not use this adapter for /mnt/<drive> paths. Keep controlled workspaces
    and records on the WSL filesystem. Guest argv is never rewritten implicitly.
    """

    wsl_distribution: str | None = None

    def __post_init__(self) -> None:
        if self.wsl_distribution is not None and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", self.wsl_distribution):
            raise ValueError("wsl_distribution must be an explicit WSL distribution name.")

    def cli_path(self, path: Path) -> str:
        if self.wsl_distribution is None:
            return str(path)
        if re.match(r"^/mnt/[A-Za-z](?:/|$)", str(path)):
            raise ValueError("Windows drive mounts are not supported by the WSL path adapter.")
        return "\\\\wsl.localhost\\" + self.wsl_distribution + str(path).replace("/", "\\")

    def guest_path(self, path: Path) -> PurePosixPath:
        self.cli_path(path)  # Apply the same supported-path check.
        if self.wsl_distribution is None:
            return PurePosixPath(path)
        return PurePosixPath("/wsl.localhost") / self.wsl_distribution / str(path).lstrip("/")


@dataclass(frozen=True, kw_only=True)
class SandboxLimits:
    """Per-VM CPU/memory limits. Command and lifecycle deadlines are separate.

    Disk/GPU quotas are not implemented; this object does not claim to enforce
    them. Stage continues to own cumulative scientific/time/token allocations.
    """

    cpus: int = 2
    memory_mib: int = 4096

    def __post_init__(self) -> None:
        if type(self.cpus) is not int or self.cpus < 1:
            raise ValueError("cpus must be a positive integer.")
        if type(self.memory_mib) is not int or self.memory_mib < 512:
            raise ValueError("memory_mib must be an integer >= 512.")


@dataclass(frozen=True, kw_only=True)
class SandboxNetwork:
    """Additional sandbox-scoped rules over Docker's existing network policy.

    Empty tuples inherit Docker's policy; they do NOT mean offline. Allow rules
    cannot override organization/host denies. deny_hosts=("**",) denies all egress,
    including model APIs. This is distinct from Codex's command-network option.
    The backend never resets or edits global network policy.
    """

    allow_hosts: tuple[str, ...] = ()
    deny_hosts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in ("allow_hosts", "deny_hosts"):
            values = getattr(self, name)
            if isinstance(values, (str, bytes)):
                raise TypeError(f"{name} must be a sequence of network patterns.")
            values = tuple(values)
            for value in values:
                _text(value, name)
                if value == "*" or value.startswith("-") or any(c.isspace() for c in value):
                    raise ValueError("Network patterns cannot be flags or contain whitespace.")
            if len(set(values)) != len(values):
                raise ValueError(f"Duplicate {name} entries.")
            object.__setattr__(self, name, values)


@dataclass(frozen=True, kw_only=True)
class SandboxSpec:
    """A fixed execution grant, supplied by stage before a session is opened.

    primary_workspace is a task-owned scratch/IO directory, always RW. Mount
    each authorized repository separately in mounts, including pure readers.
    All roots must be disjoint, avoiding parent mounts that bypass a child RO
    grant. Different tasks must receive different primary workspaces.

    environment_id is a stage-assigned identity, not an assertion of readiness.
    Reuse requires the exact spec AND retained sandbox identity. Existing system
    dependencies/guest venvs persist when a session closes; no environments are
    silently rebuilt, cloned, or transferred between differently scoped VMs.
    """

    workspace_id: str
    environment_id: str
    template: str
    primary_workspace: Path
    mounts: tuple[SandboxMount, ...] = ()
    limits: SandboxLimits = field(default_factory=SandboxLimits)
    network: SandboxNetwork = field(default_factory=SandboxNetwork)
    pull: Literal["never", "missing", "always"] = "never"

    def __post_init__(self) -> None:
        for name in ("workspace_id", "environment_id", "template"):
            _text(getattr(self, name), name)
        if self.template.startswith("-") or any(c.isspace() for c in self.template):
            raise ValueError("template must be one explicit image reference.")
        primary = SandboxMount(host_path=self.primary_workspace, mode="rw")
        if isinstance(self.mounts, (str, bytes)):
            raise TypeError("mounts must contain SandboxMount objects.")
        mounts = tuple(self.mounts)
        if any(not isinstance(m, SandboxMount) for m in mounts):
            raise TypeError("mounts must contain SandboxMount objects.")
        roots = [primary.host_path, *(m.host_path for m in mounts)]
        for i, root in enumerate(roots):
            if any(paths_overlap(root, earlier) for earlier in roots[:i]):
                raise ValueError("Mount roots must be distinct and disjoint; never mount their common parent.")
        if not isinstance(self.limits, SandboxLimits) or not isinstance(self.network, SandboxNetwork):
            raise TypeError("limits/network must be SandboxLimits/SandboxNetwork.")
        if self.pull not in {"never", "missing", "always"}:
            raise ValueError("Invalid template pull policy.")
        object.__setattr__(self, "primary_workspace", primary.host_path)
        object.__setattr__(self, "mounts", mounts)

    @property
    def all_mounts(self) -> tuple[SandboxMount, ...]:
        return (SandboxMount(host_path=self.primary_workspace, mode="rw"), *self.mounts)

    def validate_paths(self, *, private_directory: Path) -> None:
        """Recheck before launch: mutable host paths may have changed since init."""
        private = canonical_path(private_directory, "private_directory")
        if not private.is_dir() or private == Path("/"):
            raise ValueError("private_directory must be a non-root directory.")
        for mount in self.all_mounts:
            SandboxMount(host_path=mount.host_path, mode=mount.mode)
            if paths_overlap(private, mount.host_path):
                raise ValueError("Sandbox control records must be outside every mounted directory.")

    def guest_path(self, host_path: str | Path, mapping: SbxPathMapping) -> str:
        path = canonical_path(host_path, "host_path", must_exist=False)
        if not any(path.is_relative_to(m.host_path) for m in self.all_mounts):
            raise ValueError("Path is not inside an authorized mount.")
        return str(mapping.guest_path(path))

    def host_path(self, guest_path: str, mapping: SbxPathMapping) -> Path:
        """Reverse an explicit guest reference inside an existing grant."""
        path = PurePosixPath(guest_path)
        if not path.is_absolute() or ".." in path.parts:
            raise ValueError("Expected an absolute guest path without '..'.")
        for mount in self.all_mounts:
            root = mapping.guest_path(mount.host_path)
            if path.is_relative_to(root):
                return canonical_path(mount.host_path / path.relative_to(root),
                                      "guest result path", must_exist=False)
        raise ValueError("Guest path is not inside an authorized mount.")

    def require_read_only(self, paths: Sequence[str | Path]) -> None:
        """Check the caller's existing grant; never add or widen a mount."""
        for value in paths:
            path = canonical_path(value, "read-only material", must_exist=False)
            if not any(m.mode == "ro" and path.is_relative_to(m.host_path)
                       for m in self.all_mounts):
                raise ValueError(f"Material requires a read-only sandbox mount: {path}")

    def manifest(self, mapping: SbxPathMapping) -> dict:
        return {
            "workspace_id": self.workspace_id, "environment_id": self.environment_id,
            "template": self.template, "pull": self.pull,
            "wsl_distribution": mapping.wsl_distribution,
            "mounts": [{"host_path": str(m.host_path), "cli_path": mapping.cli_path(m.host_path),
                        "guest_path": str(mapping.guest_path(m.host_path)), "mode": m.mode}
                       for m in self.all_mounts],
            "limits": {"cpus": self.limits.cpus, "memory_mib": self.limits.memory_mib},
            "network": {"allow_hosts": list(self.network.allow_hosts), "deny_hosts": list(self.network.deny_hosts)},
        }

    def fingerprint(self, mapping: SbxPathMapping) -> str:
        raw = json.dumps(self.manifest(mapping), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return sha256(raw.encode("utf-8")).hexdigest()


__all__ = ["AccessMode", "SandboxMount", "SbxPathMapping", "SandboxLimits", "SandboxNetwork", "SandboxSpec"]
