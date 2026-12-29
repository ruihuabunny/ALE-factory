"""Local Git commands for a NEW writable repository directory.

GitHub API calls and taskspace receipts live in their owning modules. Snapshot
publication below creates a fresh local history and pushes without force.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import os
from pathlib import Path
import re
import subprocess
import time
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ClonedRepository:
    """Internal return value, not a replacement for WorkspaceRef/StateRef."""

    repository_path: Path
    source_commit_sha: str
    head_commit_sha: str
    branch: str
    fork_url: str | None
    upstream_url: str | None


def run_git(
    arguments: list[str],
    *,
    cwd: Path | None = None,
    timeout_s: float = 120.0,
    check: bool = True,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Start Git as a child process and wait for it to exit.

    Each list element is ONE argument. shell=False means no shell expansion.
    cwd affects only this child process, unlike process-wide os.chdir().
    """
    if timeout_s <= 0:
        raise TimeoutError("No Git execution time remains.")
    child_env = os.environ.copy()
    if env is not None:
        child_env.update(env)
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


@dataclass(frozen=True)
class GitSnapshot:
    repository_path: Path
    branch: str
    commit_sha: str


@dataclass(frozen=True)
class GitPublication:
    repository_path: Path
    remote_url: str
    branch: str
    commit_sha: str


def initialize_snapshot_repository(
    repository_path: str | Path,
    *,
    branch: str = "main",
    author_name: str = "ALE-factory",
    author_email: str = "ale-factory@users.noreply.github.com",
    message: str = "Initial candidate snapshot",
    timeout_s: float = 600.0,
) -> GitSnapshot:
    """Commit a caller-owned clean export, without importing source history.

    repository_path is an independent EXPORT directory, not the original
    snapshot, Stage 5 workspace or candidate. A retry may reuse the existing
    initial commit in that same export. It does not recommit changed content.
    All exported files are added, including files matched by source .gitignore:
    a tracked file from a source archive may itself match an ignore pattern.
    No size-based pruning is applied; Git/GitHub errors go to the caller.
    """
    repository = Path(repository_path).expanduser().resolve(strict=True)
    if not repository.is_dir():
        raise NotADirectoryError(repository)
    deadline = time.monotonic() + timeout_s

    def command(*args: str, check: bool = True):
        return run_git(
            ["-c", "core.hooksPath=/dev/null", *args], cwd=repository,
            timeout_s=deadline - time.monotonic(), check=check,
        )

    command("check-ref-format", "--branch", branch)
    metadata = repository / ".git"
    if metadata.is_symlink() or (metadata.exists() and not metadata.is_dir()):
        raise ValueError("Snapshot export must use its own local .git directory.")
    if not metadata.exists():
        command("init", f"--initial-branch={branch}", ".")
    else:
        actual = command("rev-parse", "--show-toplevel").stdout.strip()
        if Path(actual).resolve() != repository:
            raise ValueError("Snapshot export is not an independent repository.")

    current_branch = command("symbolic-ref", "--short", "HEAD").stdout.strip()
    if current_branch != branch:
        raise ValueError("An existing export belongs to a different branch.")
    head = command("rev-parse", "--verify", "HEAD", check=False)
    if head.returncode == 0:
        # The publication remains bound to this frozen commit across retries.
        return GitSnapshot(repository, branch, head.stdout.strip())

    command("-c", "core.autocrlf=false", "add", "--force", "--all", "--", ".")
    command(
        "-c", f"user.name={author_name}", "-c", f"user.email={author_email}",
        "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", message,
    )
    commit = command("rev-parse", "HEAD").stdout.strip()
    return GitSnapshot(repository, branch, commit)


def push_snapshot_repository(
    snapshot: GitSnapshot,
    remote_url: str,
    *,
    token: str | None = None,
    timeout_s: float = 600.0,
) -> GitPublication:
    """Push the recorded snapshot commit, without force or embedded credentials.

    With token=None, use the caller's existing Git authentication (also useful
    for local bare remotes). With a token, HTTPS authentication is supplied
    through a temporary askpass program and a child-only environment. The token
    is not put in URLs, argv, repository config or the helper's file contents.
    """
    parts = urlsplit(remote_url)
    if (not remote_url or remote_url.startswith("-")
            or "\n" in remote_url or "\r" in remote_url
            or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment):
        raise ValueError("Use a credential-free Git remote URL.")
    if token is not None and (parts.scheme != "https" or not parts.hostname):
        raise ValueError("Token authentication requires an HTTPS remote URL.")
    deadline = time.monotonic() + timeout_s

    def command(*args: str, env: Mapping[str, str] | None = None, check: bool = True):
        return run_git(
            ["-c", "core.hooksPath=/dev/null", *args],
            cwd=snapshot.repository_path, timeout_s=deadline - time.monotonic(),
            env=env, check=check,
        )

    command("check-ref-format", "--branch", snapshot.branch)
    existing = command("remote", "get-url", "origin", check=False)
    if existing.returncode == 0:
        if existing.stdout.strip() != remote_url:
            raise ValueError("Snapshot export already has a different origin.")
    else:
        command("remote", "add", "origin", remote_url)

    refspec = f"{snapshot.commit_sha}:refs/heads/{snapshot.branch}"
    if token is None:
        command("push", "--porcelain", "origin", refspec)
    else:
        with TemporaryDirectory(prefix="ale-git-auth-") as temporary:
            askpass = Path(temporary) / "askpass"
            askpass.write_text(
                '#!/bin/sh\n'
                'case "$1" in\n'
                '  *Username*) printf "%s\\n" "x-access-token" ;;\n'
                '  *) printf "%s\\n" "$ALE_FACTORY_GIT_TOKEN" ;;\n'
                'esac\n',
                encoding="utf-8",
            )
            askpass.chmod(0o700)
            command(
                "-c", "credential.helper=", "-c", "credential.username=x-access-token",
                "push", "--porcelain", "origin", refspec,
                env={"GIT_ASKPASS": str(askpass), "GIT_ASKPASS_REQUIRE": "force",
                     "ALE_FACTORY_GIT_TOKEN": token, "LC_ALL": "C"},
            )
    return GitPublication(
        snapshot.repository_path, remote_url, snapshot.branch, snapshot.commit_sha,
    )
