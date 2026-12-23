"""Connect a loaded RepoManifest to an existing discovery workspace.

PROJECT_ROOT is the inner paper2ale-anon development repository containing src,
configs, and .git. The default snapshot_root is the adjacent
paper2ale-anon-workspaces/repo-discovery directory.

Use the existing discover.py layout without guessing from owner/name or cwd:
    <snapshot_root>/<run>/<candidate>/snapshot/<archive-root>  source
    <snapshot_root>/<run>/<candidate>/papers/                 paper cache

This module only locates directories, checks local paths, and creates papers/ as
needed. Upstream has loaded and validated the manifest; do not repeat business
semantic validation or reassess license/admission here. Path existence does not
prove source still matches commit_sha; snapshot integrity is not checked.

collection.py can use the returned value with the existing download interface:
    workspace = connect_ale_workspace(manifest)
    material = client.prepare_paper(
        paper,
        manifest_sha256=manifest_sha256,
        cache_root=workspace.papers_dir,
    )
The caller reading raw manifest bytes supplies manifest_sha256. This module does
not reserialize the manifest, add papers/ to the source snapshot, or modify
manifest.snapshot_ref.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest


PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ALEWorkspace:
    """Stage-internal absolute-path container, not a new JSON contract.

    snapshot_root: parent directory of the discovery batch workspace.
    repo_workspace: work directory for one candidate repo in one discovery run.
    source_dir: source root corresponding to manifest.snapshot_ref.
    papers_dir: directory passed as PaperClient.prepare_paper(cache_root=...).

    Workflows from one repo share papers_dir; separate runs/candidates are isolated.
    PaperClient manages manifest/paper/file hash hierarchy inside papers_dir.
    """

    snapshot_root: Path
    repo_workspace: Path
    source_dir: Path
    papers_dir: Path


def _existing_directory(path: Path, *, label: str) -> Path:
    """Resolve an existing directory; raise if missing rather than masking missing upstream material with mkdir."""
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"{label}  does not exist: {path}") from exc
    if not resolved.is_dir():
        raise NotADirectoryError(f"{label}  must be a directory: {resolved}")
    return resolved


def _from_project(value: str | Path, project_root: Path) -> Path:
    """As in existing stage configuration, resolve relative paths from the development repository root."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else project_root / path


def connect_ale_workspace(
    manifest: RepoManifest,
    *,
    project_root: str | Path = PROJECT_ROOT,
    snapshot_root: str | Path | None = None,
    create_papers_dir: bool = True,
) -> ALEWorkspace:
    """Locate the candidate from snapshot_ref and return its paper-cache directory.

    project_root must be absolute; the module installation location determines the
    default. Without snapshot_root, use the default discovery directory beside the
    development repository; pass the same value if discovery used a custom root.
    Relative snapshot_root and snapshot_ref paths are rooted at project_root,
    independent of launch cwd.

    Supports discover.py's <run>/<candidate>/snapshot/<archive-root> layout.
    Resolve symlinks before checking directory boundaries. papers/ must be a normal
    directory under that candidate; symlinks or redirection elsewhere are rejected.

    By default create only missing papers/; create_papers_dir=False does not write
    to the filesystem. Raise if the snapshot is absent, the layout is invalid, or
    the cache location is abnormal; do not download/rebuild snapshots or guess by
    scanning other runs, rewriting the manifest, or searching .git.
    """
    project = Path(project_root).expanduser()
    if not project.is_absolute():
        raise ValueError("project_root must be an absolute path to the inner paper2ale-anon repository.")
    project = _existing_directory(project, label="project_root")

    root_path = (
        project.parent / "paper2ale-anon-workspaces" / "repo-discovery"
        if snapshot_root is None
        else _from_project(snapshot_root, project)
    )
    root = _existing_directory(root_path, label="snapshot_root")
    if root.is_relative_to(project):
        raise ValueError(f"snapshot_root must be outside the paper2ale-anon development repository: {root}")

    source = _existing_directory(
        _from_project(manifest.snapshot_ref, project), label="manifest.snapshot_ref",
    )
    if source.is_relative_to(project):
        raise ValueError(f"The source snapshot must be outside the paper2ale-anon development repository: {source}")
    try:
        relative_source = source.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"manifest.snapshot_ref is outside the specified snapshot_root: {source}; "
            f"snapshot_root={root}. If discovery used a custom directory, pass the same value."
        ) from exc

    parts = relative_source.parts
    if len(parts) != 4 or parts[2] != "snapshot":
        raise ValueError(
            "Snapshot layout must be <snapshot_root>/<run>/<candidate>/snapshot/<archive-root>; "
            f"actual relative path is {relative_source}."
        )

    # source.parent is snapshot/; its parent is the candidate repository work directory.
    repo_workspace = source.parent.parent
    papers_dir = repo_workspace / "papers"
    if papers_dir.is_symlink() or papers_dir.resolve() != papers_dir:
        raise ValueError(f"papers_dir cannot point to another directory via a link: {papers_dir}")
    if papers_dir.exists() and not papers_dir.is_dir():
        raise NotADirectoryError(f"papers_dir exists but is not a directory: {papers_dir}")
    if create_papers_dir:
        # Discovery must already have created the parent; reconnecting does not clear existing papers.
        papers_dir.mkdir(exist_ok=True)

    return ALEWorkspace(
        snapshot_root=root,
        repo_workspace=repo_workspace,
        source_dir=source,
        papers_dir=papers_dir,
    )


__all__ = ["ALEWorkspace", "connect_ale_workspace"]