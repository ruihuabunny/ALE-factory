"""Local, immutable stage records and one writer per workspace.

These helpers persist actual bytes; they do not capture experiment commands,
workspace state, or dependency manifests on behalf of runtime.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path

from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import json_value
import json


def absolute_path(value: str | Path, label: str, *, base: Path | None = None) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        if base is None:
            raise ValueError(f"{label} must be an absolute path.")
        path = base / path
    return path.resolve()


def require_separate(left: Path, right: Path, label: str) -> None:
    if left == right or left in right.parents or right in left.parents:
        raise ValueError(f"{label} must be separate, non-overlapping directories.")


def write_json(path: Path, value: object) -> DocumentRef:
    """Exclusive creation: a DocumentRef always binds the bytes actually saved."""
    raw = (json.dumps(json_value(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    path = path.absolute()
    with path.open("xb") as handle:
        handle.write(raw)
    return DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())


def local_reader(*roots: Path):
    authorized = tuple(root.resolve() for root in roots)

    def read(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        if not path.is_absolute():
            raise ValueError("A local DocumentRef must use an absolute path.")
        path = path.resolve(strict=True)
        if not any(path.is_relative_to(root) for root in authorized):
            raise ValueError(f"Document is outside the authorized roots: {reference.ref}")
        return path.read_bytes()

    return read


def reject_escaping_links(root: Path) -> None:
    """Reject linked source files; venv executables may link to base Python.

    The .venv DIRECTORY must remain local. Git internals and venv contents are
    not source isolation evidence; neither is this a replacement for a sandbox.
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
        dirs[:] = [name for name in dirs if name not in {".git", ".venv"}]
    if (root / ".venv").is_symlink():
        raise ValueError("The repository .venv directory cannot be a symlink.")


@contextmanager
def workspace_writer(root: Path):
    """Non-blocking POSIX lock shared by cooperating stage processes/threads."""
    import fcntl

    lock = root.parent / f".{root.name}.writer.lock"
    with lock.open("a+b") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError(f"Workspace already has an active stage writer: {root}") from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


__all__ = ["absolute_path", "require_separate", "write_json", "local_reader",
           "reject_escaping_links", "workspace_writer"]