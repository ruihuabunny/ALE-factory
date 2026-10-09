"""Capture immutable artifact versions and reuse verified historical materials.

The stage allocates a NEW absolute artifact_dir beneath PROJECT_ROOT/runs, e.g.
runs/env_building_and_baseline_reproduction/<run_id>/attempts/<attempt_id>/artifacts/<version>.
Its real parent must already exist. This stage does not publish into outputs yet.
Bytes live in objects/<sha256>; directories also have directory_manifest.json.
capture.json records the source selection, actual references and limitations.
The caller publishes returned ReproductionArtifact records in attempts/registry.

Borrow live WorkspaceAccess; stop/join relevant writers before capture. Repo
reads need the relevant repo access, shared material needs workspace-exclusive
access. These are cooperative locks, not a sandbox. Detected source changes
abort publication; already-written materials remain for diagnosis, not retry.

A supplied captured_state_ref must describe the SAME continuously frozen whole
workspace boundary. This is a stage precondition: validating stored hashes alone
does not establish that a historical checkpoint matches the live workspace.
Without that boundary pass None. Never backfill an earlier artifact's state.

No Git operations, environment installs, restore, scheduling, scientific verdicts
or automatic agent tool registration occur here. Keep source IDs and histories
unchanged. Directory instance_ids must be supplied to the existing validator's
directory_artifact_ids parameter. Partial directory captures retain gaps; the
consumer decides whether required material is sufficient. File capture preserves
bytes only; use a directory manifest for modes, empty directories and link text.
The existing bytes writer/validator loads individual files into memory.
"""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import stat
from typing import Any, Literal

from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import (
    ReproductionArtifact, ReproductionRecordRef,
)
from src.contracts.models.env_building_and_baseline_reproduction.workspace_manifest import (
    DirectoryEntry, DirectoryManifest,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, nonempty_text, raise_issues, strict_json_loads, unique_ids,
)
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import resolve_pointer
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    read_verified, validate_directory_manifest, validate_workspace_state,
)
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_semantics import (
    canonical_path, path_repository, validate_workspace,
)
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_state_semantics import (
    validate_directory_semantics,
)
from .stage_records import WorkspaceAccess, local_reader, require_separate, write_bytes, write_json


_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_RUNS_ROOT = _PROJECT_ROOT / "runs"


class _SourceChanged(RuntimeError):
    """Observed material changed; never turn this into a partial success."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _absolute(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute() or path.anchor != "/" or ".." in path.parts or "\0" in str(path):
        raise ValueError("Artifact paths must be absolute POSIX paths without '..'.")
    return path


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    """Pin each real directory component; do not resolve away symlink boundaries."""
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise NotImplementedError("Artifact capture requires POSIX O_NOFOLLOW.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open("/", flags)
    try:
        for part in _absolute(path).parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _stat(path: Path) -> os.stat_result:
    with _directory(path.parent) as parent:
        return os.stat(path.name, dir_fd=parent, follow_symlinks=False)


def _check(path: Path, expected: tuple[int, ...] | None) -> None:
    try:
        actual = _fingerprint(_stat(path))
    except FileNotFoundError:
        actual = None
    except OSError as exc:
        raise _SourceChanged(f"Cannot recheck previously observed material: {path}") from exc
    if actual != expected:
        raise _SourceChanged(f"Material changed during artifact capture: {path}")


def _read_regular(path: Path, before: os.stat_result) -> bytes:
    """Bound the read by the initial size and reject replacement or concurrent edits."""
    expected = _fingerprint(before)
    try:
        with _directory(path.parent) as parent:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                current = os.fstat(stream.fileno())
                if not stat.S_ISREG(current.st_mode) or _fingerprint(current) != expected:
                    raise _SourceChanged(f"File was replaced before reading: {path}")
                raw = stream.read(before.st_size + 1)
                if len(raw) != before.st_size or _fingerprint(os.fstat(stream.fileno())) != expected:
                    raise _SourceChanged(f"File changed while reading: {path}")
    except OSError:
        _check(path, expected)
        raise
    _check(path, expected)
    return raw


def _selection_path(path: str, label: str, *, root: bool = False) -> str:
    canonical_path(path, label, root=root)
    path.encode("utf-8", errors="strict")
    if any(part.casefold() == ".venv" for part in path.split("/")):
        raise ValueError("Capture an environment manifest, not the .venv body.")
    return path


def _sequence(values: Sequence[str], label: str) -> list[str]:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{label} must be a sequence of strings.")
    result = list(values)
    if any(not isinstance(value, str) for value in result):
        raise TypeError(f"{label} must contain strings.")
    return result


class _Capture:
    """One capture's borrowed access, source observations and immutable output."""

    def __init__(self, workspace: WorkspaceRef, access: WorkspaceAccess, *,
                 artifact_dir: Path, instance_id: str, artifact_id: str | None,
                 repository_ids: Sequence[str], description: str,
                 read_document: DocumentReader, captured_state_ref: WorkspaceStateRef | None):
        if not isinstance(access, WorkspaceAccess):
            raise TypeError("access must be issued by stage_records.")
        if not callable(read_document):
            raise TypeError("read_document must be an authorized byte reader.")
        self.workspace = WorkspaceRef.model_validate_json(workspace.model_dump_json())
        self.catalog = validate_workspace(self.workspace)
        self.access = access
        self.access.require(self.workspace)
        self.repository_ids = _sequence(repository_ids, "repository_ids")
        unique_ids(self.repository_ids, "repository_ids")
        if set(self.repository_ids) - set(self.catalog):
            raise ValueError("Artifact provenance contains unregistered repository IDs.")
        nonempty_text(instance_id, "instance_id")
        if artifact_id is not None:
            nonempty_text(artifact_id, "artifact_id")
        nonempty_text(description, "description")
        self.root, self.output = _absolute(self.workspace.workspace_ref), _absolute(artifact_dir)
        if self.output == _RUNS_ROOT or not self.output.is_relative_to(_RUNS_ROOT):
            raise ValueError(f"Current-stage artifacts must be placed beneath {_RUNS_ROOT}.")
        require_separate(self.root, _PROJECT_ROOT, "Workspace/factory")
        require_separate(self.output, self.root, "Artifact records/workspace")
        for repo in self.workspace.repositories:
            snapshot = Path(repo.snapshot_ref)
            if not snapshot.is_absolute() and ":" not in repo.snapshot_ref:
                snapshot = _PROJECT_ROOT / snapshot
            if snapshot.is_absolute():
                require_separate(self.output, snapshot, "Artifact records/source snapshot")
        self.state = None
        if captured_state_ref is not None:
            self.state = WorkspaceStateRef.model_validate_json(captured_state_ref.model_dump_json())
            self.access.require(self.workspace, exclusive_workspace=True)
            validate_workspace_state(self.state, workspace=self.workspace, read_document=read_document)
        self.metadata: dict[str, Any] = dict(instance_id=instance_id, artifact_id=artifact_id,
                             repository_ids=self.repository_ids, captured_state_ref=self.state,
                             source_record_ref=None)
        self.description, self.started_at = description, _now()
        self.probes: dict[Path, tuple[int, ...] | None] = {}
        self.listings: dict[Path, tuple[str, ...]] = {}
        with _directory(self.root) as fd:
            info = os.fstat(fd)
            self.root_identity = (info.st_dev, info.st_ino)

    def require_path(self, path: str) -> None:
        owner = path_repository(path, self.catalog, "artifact source")
        if owner is not None and owner not in self.repository_ids:
            raise ValueError(f"Artifact provenance omits the source repository: {owner}")
        self.access.require(self.workspace, read_repo_ids=() if owner is None else (owner,),
                            exclusive_workspace=owner is None or self.state is not None)

    def reserve(self) -> None:
        with _directory(self.output.parent) as parent:
            os.mkdir(self.output.name, mode=0o700, dir_fd=parent)
            os.fsync(parent)
        with _directory(self.output) as fd:
            os.mkdir("objects", mode=0o700, dir_fd=fd)
            os.fsync(fd)

    def put(self, raw: bytes) -> DocumentRef:
        digest = sha256(raw).hexdigest()
        reference = DocumentRef(ref=str(self.output / "objects" / digest), sha256=digest)
        try:
            saved = write_bytes(Path(reference.ref), raw, record_root=self.output)
        except FileExistsError:
            saved = reference
        if read_verified(saved, local_reader(self.output)) != raw:
            raise RuntimeError("Published artifact bytes differ from their content address.")
        return saved

    def verify(self) -> None:
        self.access.require(self.workspace, exclusive_workspace=self.state is not None)
        with _directory(self.root) as fd:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != self.root_identity:
                raise _SourceChanged("Workspace directory was replaced during capture.")
        for path, expected in self.probes.items():
            _check(path, expected)
        for path, expected in self.listings.items():
            try:
                with _directory(path) as fd:
                    names = tuple(sorted(os.listdir(fd), key=os.fsencode))
            except OSError as exc:
                raise _SourceChanged(f"Directory became unavailable during capture: {path}") from exc
            if names != expected:
                raise _SourceChanged(f"Directory entries changed during capture: {path}")

    def finish(self, *, content_kind: Literal["file", "manifest"], content_ref: DocumentRef, scope: dict,
               gaps: Sequence[str]) -> ReproductionArtifact:
        self.verify()
        description = self.description + f" [Captured selection: {scope!r}.]"
        if gaps:
            description += " Capture limitations: " + "; ".join(gaps)
        artifact = ReproductionArtifact(**self.metadata, content_kind=content_kind,
                                        content_ref=content_ref, description=description)
        write_json(self.output / "capture.json", dict(workspace_id=self.workspace.workspace_id,
            started_at=self.started_at, finished_at=_now(), selection=scope,
            artifact=artifact, capture_gaps=list(gaps)), record_root=self.output)
        return artifact


def capture_file_artifact(
    workspace: WorkspaceRef,
    access: WorkspaceAccess,
    *,
    workspace_path: str,
    artifact_dir: Path,
    instance_id: str,
    artifact_id: str | None,
    repository_ids: Sequence[str],
    description: str,
    read_document: DocumentReader,
    captured_state_ref: WorkspaceStateRef | None = None,
) -> ReproductionArtifact:
    """Save exact ordinary-file bytes under runs; never return a failed placeholder.

    workspace_path is canonical and relative to the workspace root. Symlinks,
    special files, .git and .venv bodies are rejected. Ignored files are allowed.
    The caller supplies a fresh artifact_dir with an existing real parent, IDs,
    provenance and optional same-boundary checkpoint; see the module contract.
    Read, lock, hash and publication failures propagate; partial output stays.
    """
    _selection_path(workspace_path, "workspace_path")
    capture = _Capture(workspace, access, artifact_dir=artifact_dir, instance_id=instance_id,
        artifact_id=artifact_id, repository_ids=repository_ids, description=description,
        read_document=read_document, captured_state_ref=captured_state_ref)
    capture.require_path(workspace_path)
    source = capture.root / workspace_path
    before = _stat(source)
    if not stat.S_ISREG(before.st_mode):
        raise ValueError("File artifacts require an ordinary file; use a manifest for symlink text.")
    capture.probes[source] = _fingerprint(before)
    capture.reserve()
    reference = capture.put(_read_regular(source, before))
    return capture.finish(content_kind="file", content_ref=reference,
                          scope=dict(workspace_path=workspace_path), gaps=())


def capture_directory_artifact(
    workspace: WorkspaceRef,
    access: WorkspaceAccess,
    *,
    root_path: str,
    selected_paths: Sequence[str],
    artifact_dir: Path,
    instance_id: str,
    artifact_id: str | None,
    repository_ids: Sequence[str],
    description: str,
    read_document: DocumentReader,
    captured_state_ref: WorkspaceStateRef | None = None,
) -> ReproductionArtifact:
    """Save an explicit material selection and a verified DirectoryManifest.

    root_path is workspace-relative ('.' is allowed only here). selected_paths
    are literal paths relative to it: directories recurse, links never do.
    Empty, duplicate or ancestor/descendant selections are errors, never globs.
    root_path is a traversal base, not permission to scan unselected siblings.
    Cross-repo selections require all touched repo access; shared paths need
    exclusive access. Missing/unreadable selections retain gaps. Observed source
    changes, authorization errors and publication failures always propagate.
    """
    _selection_path(root_path, "root_path", root=True)
    selection = _sequence(selected_paths, "selected_paths")
    if not selection or len(set(selection)) != len(selection):
        raise ValueError("selected_paths must be nonempty and unique.")
    for path in selection:
        _selection_path(path, "selected_paths")
        if any(path.startswith(other + "/") for other in selection if path != other):
            raise ValueError("selected_paths must not overlap by ancestry.")
    prefix = "" if root_path == "." else root_path + "/"
    capture = _Capture(workspace, access, artifact_dir=artifact_dir, instance_id=instance_id,
        artifact_id=artifact_id, repository_ids=repository_ids, description=description,
        read_document=read_document, captured_state_ref=captured_state_ref)
    for path in selection:
        capture.require_path(prefix + path)
    source_root = capture.root if root_path == "." else capture.root / root_path
    with _directory(source_root):
        pass  # A missing/inaccessible selection ROOT is a request failure.
    capture.reserve()
    entries: list[DirectoryEntry] = []
    omissions: dict[str, str] = {}
    gaps: list[str] = []

    def omit(path: str, reason: str) -> None:
        omissions[path] = reason
        gaps.append(f"{path}: {reason}")

    def visit(relative: str) -> None:
        # Git paths cannot appear even in omitted_paths under the current schema.
        name = relative.rsplit("/", 1)[-1]
        if name.casefold() == ".git":
            gaps.append(f"{relative!r}: Git metadata excluded; history capture belongs to workspace_state.")
            return
        try:
            canonical_path(relative, "directory entry")
            relative.encode("utf-8", errors="strict")
        except (ValueError, UnicodeError):
            gaps.append(f"Unsupported source path {relative!r}; no content accessed.")
            return
        capture.require_path(prefix + relative)
        source = source_root / relative
        try:
            info = _stat(source)
        except FileNotFoundError:
            capture.probes[source] = None
            gaps.append(f"Selected/observed path unavailable at capture: {relative!r}.")
            return
        except OSError as exc:
            gaps.append(f"Cannot inspect {relative!r}: {exc}")
            return
        capture.probes[source] = _fingerprint(info)
        if name.casefold() == ".venv":
            omit(relative, "Environment body excluded; use the per-repo environment manifest.")
            return
        mode = stat.S_IMODE(info.st_mode) & 0o777
        if not stat.S_ISLNK(info.st_mode) and stat.S_IMODE(info.st_mode) & ~0o777:
            gaps.append(f"{relative}: special permission bits are not retained.")
        if stat.S_ISDIR(info.st_mode):
            try:
                with _directory(source) as fd:
                    if _fingerprint(os.fstat(fd)) != _fingerprint(info):
                        raise _SourceChanged(f"Directory was replaced: {source}")
                    children = tuple(sorted(os.listdir(fd), key=os.fsencode))
                _check(source, _fingerprint(info))
            except OSError as exc:
                _check(source, _fingerprint(info))
                omit(relative, f"Directory scan unavailable: {exc}")
                return
            capture.listings[source] = children
            entries.append(DirectoryEntry(path=relative, kind="directory", content_ref=None,
                                          mode=mode, symlink_target=None))
            for child in children:
                visit(relative + "/" + child)
        elif stat.S_ISREG(info.st_mode):
            try:
                raw = _read_regular(source, info)
            except OSError as exc:
                omit(relative, f"File bytes unavailable: {exc}")
                return
            # Publication failures must not be caught as local observation gaps.
            reference = capture.put(raw)
            entries.append(DirectoryEntry(path=relative, kind="file", content_ref=reference,
                                          mode=mode, symlink_target=None))
            if info.st_nlink > 1:
                gaps.append(f"{relative}: bytes retained without hard-link relationships.")
        elif stat.S_ISLNK(info.st_mode):
            try:
                with _directory(source.parent) as fd:
                    target = os.readlink(source.name, dir_fd=fd)
                _check(source, _fingerprint(info))
                target.encode("utf-8", errors="strict")
            except (OSError, UnicodeError) as exc:
                _check(source, _fingerprint(info))
                omit(relative, f"Symlink text unavailable: {exc}")
                return
            entries.append(DirectoryEntry(path=relative, kind="symlink", content_ref=None,
                                          mode=None, symlink_target=target))
            if Path(target).is_absolute() or ".." in target.split("/"):
                gaps.append(f"{relative}: link text retained; target not accessed or validated.")
        else:
            omit(relative, "Special file excluded; devices, FIFOs and sockets are never opened.")

    for path in sorted(selection):
        visit(path)
    capture.verify()
    manifest = DirectoryManifest(root_path=root_path, entries=sorted(entries, key=lambda e: e.path),
        omitted_paths=omissions, capture_gaps=list(dict.fromkeys(gaps)))
    raise_issues(validate_directory_semantics(manifest))
    reference = write_json(capture.output / "directory_manifest.json", manifest, record_root=capture.output)
    validate_directory_manifest(reference, read_document=local_reader(capture.output))
    return capture.finish(content_kind="manifest", content_ref=reference,
        scope=dict(root_path=root_path, selected_paths=selection), gaps=manifest.capture_gaps)


def reuse_artifact(
    source_record_ref: ReproductionRecordRef,
    *,
    instance_id: str,
    is_directory_manifest: bool,
    read_document: DocumentReader,
) -> ReproductionArtifact:
    """Verify a source artifact and return an independent current-result record.

    Read the source document and exact JSON Pointer; verify file bytes or every
    DirectoryManifest file reference. is_directory_manifest is trusted stage
    metadata. Generic environment/other manifest schemas are not supported here.
    Preserve source content/provenance/state/description, replacing only the local
    instance ID and immediate source_record_ref. The stage checks ID uniqueness.
    This does not restore bytes, grant present/stored status or reuse a pass.
    No workspace lock, file publication or unbounded history traversal occurs.
    """
    nonempty_text(instance_id, "instance_id")
    if type(is_directory_manifest) is not bool:
        raise TypeError("is_directory_manifest must be an explicit boolean.")
    if not callable(read_document):
        raise TypeError("read_document must be an authorized byte reader.")
    source = ReproductionRecordRef.model_validate_json(source_record_ref.model_dump_json())
    document = strict_json_loads(read_verified(source.document_ref, read_document))
    original = resolve_pointer(document, source.pointer, "source_record_ref.pointer")
    artifact = ReproductionArtifact.model_validate(original)
    if artifact.model_dump(mode="json") != original:
        raise ValueError("Source artifact requires normalization; do not silently rewrite its record.")
    if is_directory_manifest:
        if artifact.content_kind != "manifest":
            raise ValueError("A directory artifact must have content_kind='manifest'.")
        validate_directory_manifest(artifact.content_ref, read_document=read_document)
    elif artifact.content_kind == "file":
        read_verified(artifact.content_ref, read_document)
    else:
        raise ValueError("Manifest reuse requires a supported and explicitly declared DirectoryManifest.")
    data = artifact.model_dump(mode="json")
    data.update(instance_id=instance_id, source_record_ref=source.model_dump(mode="json"))
    return ReproductionArtifact.model_validate(data)


__all__ = ["capture_file_artifact", "capture_directory_artifact", "reuse_artifact"]
