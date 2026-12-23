"""Deterministic helpers for GitHub identities and pinned source archives."""

import os
from fnmatch import fnmatchcase
from pathlib import Path
import re
import tarfile
from urllib.parse import urlparse


FILE_PATTERNS = {
    "readme_files": ("readme", "readme.*"),
    "license_files": ("license*", "licence*", "copying*", "copyright*", "notice*"),
    "dependency_files": (
        "pyproject.toml", "setup.py", "setup.cfg", "requirements*.txt",
        "requirements*.in", "requirement.lock", "poetry.lock", "uv.lock",
        "pipfile", "pipfile.lock", "environment*.yml", "environment*.yaml",
        "conda*.yml", "conda*.yaml", "package.json", "package-lock.json",
        "yarn.lock", "pnpm-lock.yaml", "cargo.toml", "cargo.lock", "go.mod",
        "go.sum", "cmakelists.txt", "makefile", "meson.build", "meson_options.txt",
        "project.toml", "manifest.toml", "description", "renv.lock",
        "pom.xml", "build.gradle", "build.gradle.kts", "gemfile", "gemfile.lock",
        "dockerfile", "dockerfile.*", ".gitmodules",
    ),
}


def resolve_snapshot_root(path: Path, project_root: Path) -> Path:
    """Resolve symlinks before checking that downloads stay outside this project."""
    root = path.expanduser().resolve()
    if root.is_relative_to(project_root.resolve()):
        raise ValueError(f"snapshot_root must be outside the paper2ale-anon Git repository: {root}")
    return root


def parse_github_repository(repo_url: str) -> tuple[str, str]:
    parsed = urlparse(repo_url)
    parts = parsed.path.strip("/").split("/")
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname != "github.com"
        or parsed.username or parsed.password or parsed.port
        or parsed.query or parsed.fragment or len(parts) != 2
    ):
        raise ValueError(f"Expected GitHub repository root URL https://github.com/owner/repo; received {repo_url}")
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in {".", ".."}
           for part in (owner, repo)):
        raise ValueError(f"Invalid GitHub owner/repo: {repo_url}")
    return owner, repo


def extract_snapshot(archive_path: Path, destination: Path) -> Path:
    """Extract without allowing archive paths or links to escape the destination."""
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive_path, mode="r:gz") as archive:
        archive.extractall(path=destination, filter="data")
    entries = list(destination.iterdir())
    if len(entries) != 1 or not entries[0].is_dir() or entries[0].is_symlink():
        raise ValueError(f"Expected GitHub snapshot to contain one source root: {destination}")
    return entries[0].resolve()


def collect_snapshot_files(workspace: Path) -> dict:
    """Inventory filenames only; analysis owns reading and interpreting contents."""
    files: dict[str, list[str]] = {key: [] for key in FILE_PATTERNS}
    pending: list[str] = []

    def on_error(error: OSError) -> None:
        pending.append(f"Directory inventory failed: {error}")

    for directory, directories, filenames in os.walk(workspace, onerror=on_error, followlinks=False):
        root = Path(directory)
        for name in sorted(directories):
            if (root / name).is_symlink():
                pending.append(f"Directory symlink not traversed: {(root / name).relative_to(workspace)}")
        directories[:] = sorted(name for name in directories if not (root / name).is_symlink())
        for name in sorted(filenames):
            path = root / name
            relative = path.relative_to(workspace).as_posix()
            for key, patterns in FILE_PATTERNS.items():
                if any(fnmatchcase(name.lower(), pattern) for pattern in patterns):
                    files[key].append(relative)
            if name == ".gitmodules":
                pending.append(f"Check submodule sources declared in {relative}; GitHub tarballs omit their contents.")

    return {
        **{key: sorted(paths) for key, paths in files.items()},
        "collection_scope": [
            "Verified repository identity and default-branch commit through the GitHub API.",
            "Downloaded and extracted the archive at that full commit SHA.",
            "Recursively inventoried README, dependency/build and license filenames; "
            "did not read their contents or follow directory symlinks.",
        ],
        "collection_status": "partial" if pending else "complete",
        "collection_pending_checks": pending,
    }
