"""Prepare candidate taskspaces and publish their independent private snapshots.

The stage selects Discovery snapshots and successful Stage 5 repo states and
owns task/repo locks. These helpers copy candidate/reference trees, prepare
reproduction/, and retain collection/publication receipts. They do not select
successful states, construct prompts/rubrics or run candidates.
"""

from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Sequence
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import shutil
import tarfile
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Any, Iterator
from uuid import uuid4

from .git import GitSnapshot, initialize_snapshot_repository, push_snapshot_repository
from .github import GitHubClient


_PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class PreparedCandidate:
    workflow_id: str
    task_id: str
    repo_id: str
    taskspace_path: Path
    candidate_root: Path
    repository_path: Path
    reproduction_path: Path
    preparation_record: Path


@dataclass(frozen=True)
class CollectedReferenceRepository:
    workflow_id: str
    task_id: str
    repo_id: str
    taskspace_path: Path
    source_repository_path: Path
    reference_root: Path
    repository_path: Path
    collection_record: Path


@dataclass(frozen=True)
class PublishedCandidate:
    candidate: PreparedCandidate
    repository_full_name: str
    repository_url: str
    clone_url: str
    branch: str
    commit_sha: str
    export_path: Path
    publication_record: Path
    reference: CollectedReferenceRepository | None = None


def _component(value: str, label: str) -> str:
    if (not value or value in {".", ".."}
            or any(c in value for c in "/\\\0\r\n")):
        raise ValueError(f"{label} must be a single nonempty path component.")
    return value


def _write_record(path: Path, data: dict[str, Any]) -> None:
    """Atomically replace a private operation receipt."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False,
    ) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_record(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def resolve_taskspaces_root(
    taskspaces_root: str | Path | None = None,
    *,
    project_root: str | Path | None = None,
) -> Path:
    """Default to project_root.parent/ALE-factory-workspaces/taskspaces."""
    project = Path(project_root or _PROJECT_ROOT).expanduser().resolve()
    root = (
        Path(taskspaces_root).expanduser().resolve()
        if taskspaces_root is not None
        else project.parent / "ALE-factory-workspaces" / "taskspaces"
    )
    if root.is_relative_to(project):
        raise ValueError("taskspaces_root must be outside the ALE-factory source repo.")
    return root


def _relative_candidate_path(value: str | Path) -> Path:
    relative = Path(value)
    if (relative.is_absolute() or not relative.parts
            or any(p in {".", "..", ".git"} for p in relative.parts)
            or "\\" in str(value)):
        raise ValueError("candidate_relative_path must stay beneath candidate/.")
    return relative


def _check_layout_path(path: Path, root: Path) -> None:
    """Keep layout paths within their declared root, without symlink aliases."""
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Taskspace path escapes its root: {path}")
    current = root
    for part in path.relative_to(root).parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Taskspace layout cannot traverse a symlink: {current}")


def _copy_tree(source: Path, destination: Path) -> None:
    """Copy actual files and internal links; strip .git at every depth.

    Ignore patterns and file sizes do not decide candidate content. Absolute
    internal links are rewritten relative to the new tree; links escaping the
    source tree are rejected rather than following host/private paths.
    """
    source = source.resolve(strict=True)

    def copy_directory(current: Path, target: Path) -> None:
        target.mkdir()
        for entry in current.iterdir():
            if entry.name == ".git":
                continue
            copied = target / entry.name
            if entry.is_symlink():
                link = os.readlink(entry)
                endpoint = (entry.parent / link).resolve()
                if not endpoint.is_relative_to(source):
                    raise ValueError(f"Snapshot symlink escapes its source tree: {entry}")
                if Path(link).is_absolute():
                    link = os.path.relpath(
                        destination / endpoint.relative_to(source), copied.parent,
                    )
                copied.symlink_to(link)
            elif entry.is_dir():
                copy_directory(entry, copied)
            elif entry.is_file():
                shutil.copy2(entry, copied)
            else:
                raise ValueError(f"Unsupported snapshot file type: {entry}")
        shutil.copystat(current, target)

    copy_directory(source, destination)


@contextmanager
def _snapshot_source(snapshot: Path, temporary_root: Path) -> Iterator[Path]:
    if snapshot.is_dir():
        yield snapshot
        return
    # Discovery's downloaded GitHub archives have one enclosing source directory.
    extraction = temporary_root / "extracted"
    extraction.mkdir()
    with tarfile.open(snapshot, mode="r:*") as archive:
        archive.extractall(extraction, filter="data")
    entries = list(extraction.iterdir())
    if len(entries) != 1 or not entries[0].is_dir() or entries[0].is_symlink():
        raise ValueError("Expected a GitHub archive with one source root directory.")
    yield entries[0]


def prepare_candidate_repository(
    snapshot_path: str | Path,
    *,
    workflow_id: str,
    task_id: str,
    repo_id: str,
    taskspaces_root: str | Path | None = None,
    project_root: str | Path | None = None,
    candidate_relative_path: str | Path | None = None,
) -> PreparedCandidate:
    """Copy an extracted Discovery repo root or its GitHub tarball.

    Default destination:
      <taskspaces_root>/<workflow_id>/<task_id>/candidate/repos/<repo_id>/

    candidate_relative_path overrides only the path BENEATH candidate/. For
    example, "repos/source" chooses candidate/repos/source. Source files and any
    pre-existing reproduction/ contents are preserved, except Git metadata.
    Empty reproduction/ is prepared locally; downstream clone/rollout assembly
    must recreate it because Git does not store empty directories.

    Successful copies are reused on retries, never overlaid/reset. Caller must
    serialize preparation/publication for the same task and repo.
    """
    workflow_id = _component(workflow_id, "workflow_id")
    task_id = _component(task_id, "task_id")
    repo_id = _component(repo_id, "repo_id")
    snapshot = Path(snapshot_path).expanduser().resolve(strict=True)
    root = resolve_taskspaces_root(taskspaces_root, project_root=project_root)
    relative = _relative_candidate_path(
        candidate_relative_path if candidate_relative_path is not None
        else Path("repos") / repo_id
    )
    task = root / workflow_id / task_id
    candidate_root = task / "candidate"
    repository = candidate_root / relative
    # Resolve existing symlink ancestors before any copy.
    if not repository.resolve().is_relative_to(candidate_root.resolve()):
        raise ValueError("Candidate destination escapes candidate/.")
    if repository.resolve().is_relative_to(snapshot) or snapshot.is_relative_to(repository.resolve()):
        raise ValueError("Snapshot source and candidate destination must be separate.")
    record_path = task / "records" / "candidates" / repo_id / "preparation.json"
    for path in (repository, record_path, task / "verifier"):
        _check_layout_path(path, root)
    prepared = PreparedCandidate(
        workflow_id, task_id, repo_id, task, candidate_root,
        repository, repository / "reproduction", record_path,
    )
    record = _read_record(record_path)
    if record:
        if (record["snapshot_path"] != str(snapshot)
                or record["repository_path"] != str(repository)):
            raise FileExistsError("This task/repo already records a different copy request.")
        if record["status"] in {"prepared", "copy_ready"} and repository.is_dir():
            prepared.reproduction_path.mkdir(exist_ok=True)
            record.update(status="prepared")
            _write_record(record_path, record)
            return prepared
    if repository.exists() or repository.is_symlink():
        raise FileExistsError(f"Candidate destination already exists: {repository}")

    task.mkdir(parents=True, exist_ok=True)
    (task / "verifier").mkdir(exist_ok=True)
    record = {
        "schema_version": "0.1", "workflow_id": workflow_id, "task_id": task_id,
        "repo_id": repo_id, "snapshot_path": str(snapshot),
        "repository_path": str(repository),
        "reproduction_path": str(prepared.reproduction_path), "status": "preparing",
    }
    _write_record(record_path, record)
    try:
        with TemporaryDirectory(prefix=".candidate-copy-", dir=task) as temporary:
            temporary_root = Path(temporary)
            staged = temporary_root / "repository"
            with _snapshot_source(snapshot, temporary_root) as source:
                _copy_tree(source, staged)
            reproduction = staged / "reproduction"
            if reproduction.is_symlink():
                raise ValueError("reproduction/ must be a directory, not a symlink.")
            reproduction.mkdir(exist_ok=True)
            repository.parent.mkdir(parents=True, exist_ok=True)
            record.update(status="copy_ready")
            _write_record(record_path, record)
            staged.rename(repository)
        record.update(status="prepared")
        _write_record(record_path, record)
    except Exception as exc:
        record.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        _write_record(record_path, record)
        raise
    return prepared



def _copy_reference_tree(
    source: Path,
    destination: Path,
    exclusions: tuple[Path, ...],
) -> dict[str, Any]:
    """Copy a private file tree without following external environment links."""
    statistics: dict[str, Any] = {
        "files_copied": 0, "directories_copied": 0, "symlinks_copied": 0,
        "external_symlinks": [],
    }

    def copy_directory(current: Path, target: Path) -> None:
        target.mkdir()
        statistics["directories_copied"] += 1
        for entry in current.iterdir():
            relative = entry.relative_to(source)
            if entry.name == ".git" or any(
                relative == excluded or relative.is_relative_to(excluded)
                for excluded in exclusions
            ):
                continue
            copied = target / entry.name
            if entry.is_symlink():
                original_link = os.readlink(entry)
                absolute_target = entry.parent / original_link
                try:
                    endpoint: Path | None = absolute_target.resolve()
                except (OSError, RuntimeError):
                    endpoint = None
                if endpoint is not None and endpoint.is_relative_to(source):
                    link = original_link
                    if Path(link).is_absolute():
                        link = os.path.relpath(
                            destination / endpoint.relative_to(source), copied.parent,
                        )
                else:
                    # Keep pointing at the original external location, not at a
                    # different path produced by relocating a relative link.
                    link = original_link if Path(original_link).is_absolute() else str(absolute_target)
                    statistics["external_symlinks"].append({
                        "relative_path": relative.as_posix(),
                        "original_link_target": original_link,
                        "copied_link_target": link,
                        "resolved_source_target": str(endpoint) if endpoint is not None else None,
                    })
                copied.symlink_to(link)
                statistics["symlinks_copied"] += 1
            elif entry.is_dir():
                copy_directory(entry, copied)
            elif entry.is_file():
                shutil.copy2(entry, copied)
                statistics["files_copied"] += 1
            else:
                raise ValueError(f"Unsupported reference file type: {entry}")
        shutil.copystat(current, target)

    copy_directory(source, destination)
    return statistics


def collect_reference_repository(
    source_repository_path: str | Path,
    *,
    workflow_id: str,
    task_id: str,
    repo_id: str,
    source_ref: str | None = None,
    taskspaces_root: str | Path | None = None,
    project_root: str | Path | None = None,
    reference_relative_path: str | Path | None = None,
    exclude_paths: Sequence[str | Path] = (),
) -> CollectedReferenceRepository:
    """Copy a stage-selected successful repo into verifier/reference/.

    Default destination:
      <taskspaces_root>/<workflow_id>/<task_id>/verifier/reference/repos/<repo_id>/

    reference_relative_path selects a path beneath verifier/reference/. The
    stage passes a repo already at the desired successful state (or a separately
    restored copy). This helper does not assume current HEAD is successful,
    select attempts, run Git recovery, rebuild environments or recheck science.

    Actual files are copied, including untracked/gitignored data and outputs.
    Only .git metadata is excluded automatically. exclude_paths optionally names
    explicit repo-relative files/directories, such as ".venv" or "build/cache".
    No size/extension/gitignore filtering is applied.

    Internal links are relocated; external links are preserved as links to
    their source locations and listed in the receipt. Their target contents
    are NOT implicitly copied or mounted. A copied .venv/build tree is retained
    material, not a claim that its environment remains executable after moving.

    source_ref optionally records the stage-selected state/report reference.
    It is provenance, not a success verdict or a hash comparison. Successful
    copies are frozen and reused on retries. Caller owns locks for the selected
    source state and this destination, so source writes cannot race collection.
    """
    workflow_id = _component(workflow_id, "workflow_id")
    task_id = _component(task_id, "task_id")
    repo_id = _component(repo_id, "repo_id")
    source = Path(source_repository_path).expanduser().resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(source)
    root = resolve_taskspaces_root(taskspaces_root, project_root=project_root)
    relative = Path(
        reference_relative_path if reference_relative_path is not None
        else Path("repos") / repo_id
    )
    if (relative.is_absolute() or not relative.parts
            or any(part in {".", "..", ".git"} for part in relative.parts)
            or "\\" in str(relative)):
        raise ValueError("reference_relative_path must stay beneath verifier/reference/.")
    if isinstance(exclude_paths, (str, bytes, Path)):
        raise TypeError("exclude_paths must be a sequence of repo-relative paths.")
    exclusions = tuple(sorted({Path(value) for value in exclude_paths}))
    for excluded in exclusions:
        if (excluded.is_absolute() or not excluded.parts or ".." in excluded.parts
                or "\\" in str(excluded)):
            raise ValueError("Excluded paths must be nonempty paths within the source repo.")

    task = root / workflow_id / task_id
    reference_root = task / "verifier" / "reference"
    repository = reference_root / relative
    record_path = task / "records" / "references" / repo_id / "collection.json"
    for path in (repository, record_path):
        _check_layout_path(path, root)
    if repository.resolve().is_relative_to(source) or source.is_relative_to(repository.resolve()):
        raise ValueError("Reference source and destination must be separate.")
    collected = CollectedReferenceRepository(
        workflow_id, task_id, repo_id, task, source, reference_root,
        repository, record_path,
    )
    request = {
        "source_repository_path": str(source), "repository_path": str(repository),
        "exclude_paths": [path.as_posix() for path in exclusions],
    }
    record = _read_record(record_path)
    if record:
        if record["request"] != request:
            raise FileExistsError("This task/repo already records a different reference copy request.")
        if record["status"] in {"collected", "copy_ready"} and repository.is_dir():
            record.update(status="collected")
            _write_record(record_path, record)
            return collected
    if repository.exists() or repository.is_symlink():
        raise FileExistsError(f"Reference destination already exists: {repository}")

    task.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": "0.1", "workflow_id": workflow_id, "task_id": task_id,
        "repo_id": repo_id, "source_ref": source_ref, "request": request,
        "source_repository_path": str(source), "repository_path": str(repository),
        "status": "collecting",
    }
    _write_record(record_path, record)
    try:
        with TemporaryDirectory(prefix=".reference-copy-", dir=task) as temporary:
            staged = Path(temporary) / "repository"
            statistics = _copy_reference_tree(source, staged, exclusions)
            repository.parent.mkdir(parents=True, exist_ok=True)
            record.update(status="copy_ready", **statistics)
            _write_record(record_path, record)
            staged.rename(repository)
        record.update(status="collected")
        _write_record(record_path, record)
    except Exception as exc:
        record.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        _write_record(record_path, record)
        raise
    return collected


def publish_candidate_repository(
    candidate: PreparedCandidate,
    github: GitHubClient,
    repository_name: str,
    *,
    organization: str | None = None,
    branch: str = "main",
    author_name: str = "ALE-factory",
    author_email: str = "ale-factory@users.noreply.github.com",
    timeout_s: float = 600.0,
) -> PublishedCandidate:
    """Freeze/export one candidate repo, then publish it as a private repo.

    The independent export and operation receipt live in records/, outside the
    candidate. A persisted publication key recovers ambiguous repository creation.
    A failed push keeps the same export, commit and remote for the next call.
    No force push, source resets or automatic updates to the frozen snapshot.
    Git operations each use timeout_s; this is not a stage-wide deadline.
    """
    record_path = candidate.preparation_record.parent / "publication.json"
    export = record_path.parent / "export"
    for path in (candidate.repository_path, record_path, export):
        _check_layout_path(path, candidate.taskspace_path)
    state = _read_record(record_path)
    request = {"repository_name": repository_name, "organization": organization,
               "branch": branch}
    if state:
        if state["request"] != request:
            raise FileExistsError("This candidate already has a different publication target.")
    else:
        state = {
            "schema_version": "0.1", "request": request,
            "publication_key": uuid4().hex,
            "candidate_path": str(candidate.repository_path),
            "export_path": str(export), "status": "preparing",
        }
        # Persist BEFORE the API request, including on an ambiguous timeout.
        _write_record(record_path, state)
    try:
        if not export.exists():
            with TemporaryDirectory(prefix=".publication-copy-", dir=record_path.parent) as temporary:
                staged = Path(temporary) / "export"
                _copy_tree(candidate.repository_path, staged)
                staged.rename(export)
        if state.get("commit_sha"):
            snapshot = GitSnapshot(export, branch, state["commit_sha"])
        else:
            snapshot = initialize_snapshot_repository(
                export, branch=branch, author_name=author_name, author_email=author_email,
                timeout_s=timeout_s,
            )
        state.update(status="snapshot_ready", commit_sha=snapshot.commit_sha)
        state.pop("error", None)
        _write_record(record_path, state)

        remote = github.ensure_private_repository(
            repository_name, organization=organization,
            publication_key=state["publication_key"],
        )
        # Save objective remote identity immediately, before attempting Git push.
        state.update(
            status="repository_ready", repository_id=remote["id"],
            repository_full_name=remote["full_name"],
            repository_url=remote["html_url"], clone_url=remote["clone_url"],
        )
        _write_record(record_path, state)
        push_snapshot_repository(
            snapshot, remote["clone_url"], token=github.token, timeout_s=timeout_s,
        )
        state.update(status="published")
        _write_record(record_path, state)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        if github.token:
            error = error.replace(github.token, "[REDACTED]")
        state.update(status="failed", error=error)
        _write_record(record_path, state)
        raise
    return PublishedCandidate(
        candidate, state["repository_full_name"], state["repository_url"],
        state["clone_url"], branch, state["commit_sha"], export, record_path,
    )


def prepare_and_publish_candidate(
    snapshot_path: str | Path,
    *,
    workflow_id: str,
    task_id: str,
    repo_id: str,
    github: GitHubClient,
    repository_name: str,
    organization: str | None = None,
    taskspaces_root: str | Path | None = None,
    project_root: str | Path | None = None,
    candidate_relative_path: str | Path | None = None,
    reference_repository_path: str | Path | None = None,
    reference_source_ref: str | None = None,
    reference_relative_path: str | Path | None = None,
    reference_exclude_paths: Sequence[str | Path] = (),
    branch: str = "main",
    author_name: str = "ALE-factory",
    author_email: str = "ale-factory@users.noreply.github.com",
    timeout_s: float = 600.0,
) -> PublishedCandidate:
    """Prepare candidate, optionally collect its private reference, then publish.

    Existing calls remain valid. With reference_repository_path, collect the
    selected Stage 5 repo before publication and return its receipt in
    PublishedCandidate.reference. No reference contents enter the Git export.
    """
    candidate = prepare_candidate_repository(
        snapshot_path, workflow_id=workflow_id, task_id=task_id, repo_id=repo_id,
        taskspaces_root=taskspaces_root, project_root=project_root,
        candidate_relative_path=candidate_relative_path,
    )
    reference = None
    if reference_repository_path is not None:
        reference = collect_reference_repository(
            reference_repository_path, workflow_id=workflow_id, task_id=task_id,
            repo_id=repo_id, source_ref=reference_source_ref,
            taskspaces_root=taskspaces_root, project_root=project_root,
            reference_relative_path=reference_relative_path,
            exclude_paths=reference_exclude_paths,
        )
    publication = publish_candidate_repository(
        candidate, github, repository_name, organization=organization, branch=branch,
        author_name=author_name, author_email=author_email, timeout_s=timeout_s,
    )
    return replace(publication, reference=reference)


__all__ = [
    "PreparedCandidate", "PublishedCandidate", "CollectedReferenceRepository",
    "resolve_taskspaces_root", "collect_reference_repository",
    "prepare_candidate_repository", "publish_candidate_repository",
    "prepare_and_publish_candidate",
]