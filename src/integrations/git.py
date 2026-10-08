"""Local Git commands for a NEW writable repository directory.

This module does not call GitHub APIs, allocate workspace IDs, push branches,
save artifacts, or claim that the experiment environment is ready.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ClonedRepository:
    """Internal return value, not a replacement for WorkspaceRef/StateRef."""

    repository_path: Path
    source_commit_sha: str
    head_commit_sha: str
    branch: str
    fork_url: str
    upstream_url: str


def run_git(
    arguments: list[str],
    *,
    cwd: Path | None = None,
    timeout_s: float = 120.0,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Start Git as a child process and wait for it to exit.

    Each list element is ONE argument. shell=False means no shell expansion.
    cwd affects only this child process, unlike process-wide os.chdir().
    """
    if timeout_s <= 0:
        raise TimeoutError("No Git execution time remains.")
    child_env = os.environ.copy()
    child_env["GIT_TERMINAL_PROMPT"] = "0"
    # A caller's Git-specific path overrides must not redirect this workspace.
    for key in (
        "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    ):
        child_env.pop(key, None)
    return subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        env=child_env,
        shell=False,
        check=check,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )


def clone_pinned_repository(
    *,
    fork_url: str,
    upstream_url: str,
    source_commit_sha: str,
    destination: Path,
    branch: str,
    timeout_s: float = 600.0,
) -> ClonedRepository:
    """Clone a fork and start a NEW branch at the exact discovery commit.

    destination must not exist. On failure, a newly created partial directory
    can remain for diagnosis; this function never resets or deletes an existing
    workspace. The stage must not register a successful state after an exception.

    Only the main repository is prepared here. Submodule repositories, external
    datasets, and any missing LFS payloads need explicit preparation and evidence.
    timeout_s bounds the Git commands together, not the whole stage.
    """
    if not re.fullmatch(r"[0-9a-fA-F]{40}", source_commit_sha):
        raise ValueError("Expected a full, 40-character GitHub commit SHA.")
    source_commit_sha = source_commit_sha.lower()
    if timeout_s <= 0:
        raise ValueError("timeout_s must be positive.")
    for url in (fork_url, upstream_url):
        parts = urlsplit(url)
        if not url or url.startswith("-") or "\n" in url or "\r" in url:
            raise ValueError("Invalid Git repository URL.")
        if parts.username is not None or parts.password is not None or parts.query:
            raise ValueError("Do not embed credentials in Git repository URLs.")

    destination = Path(destination).expanduser().absolute()
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Repository destination already exists: {destination}")

    deadline = time.monotonic() + timeout_s

    def command(*args: str, in_repo: bool = True, check: bool = True):
        return run_git(
            list(args),
            cwd=destination if in_repo else None,
            timeout_s=deadline - time.monotonic(),
            check=check,
        )

    # Validate the branch name before starting any download.
    command("check-ref-format", "--branch", branch, in_repo=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.mkdir()  # Exclusive creation; never clone over an existing repo.

    # --no-checkout avoids populating the current default-branch version first.
    command(
        "clone", "--no-checkout", "--origin", "origin", "--",
        fork_url, str(destination), in_repo=False,
    )
    command("remote", "add", "upstream", upstream_url)

    result = command("cat-file", "-t", source_commit_sha, check=False)
    if result.returncode != 0 or result.stdout.strip() != "commit":
        # An old fork may not contain the pinned commit. Fetch THAT commit,
        # never silently substitute upstream/main or the fork's current HEAD.
        command("fetch", "--no-tags", "upstream", source_commit_sha)
        if command("cat-file", "-t", source_commit_sha).stdout.strip() != "commit":
            raise ValueError("The pinned object is not a commit.")

    command("switch", "-c", branch, source_commit_sha)
    actual_head = command("rev-parse", "HEAD").stdout.strip()
    if actual_head != source_commit_sha:
        raise RuntimeError(f"HEAD {actual_head} does not match {source_commit_sha}.")
    if command("status", "--porcelain=v1", "--untracked-files=all").stdout.strip():
        raise RuntimeError("The new repository has unexpected local changes.")

    return ClonedRepository(
        repository_path=destination,
        source_commit_sha=source_commit_sha,
        head_commit_sha=actual_head,
        branch=branch,
        fork_url=fork_url,
        upstream_url=upstream_url,
    )