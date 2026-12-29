"""Materialize a single pinned commit from a host-provided local Git path."""

from hashlib import new
from pathlib import Path
import re
import time

from .git import ClonedRepository, run_git


def _verify_tree(root: Path, tree: str, *, checkout: bool = False) -> None:
    """Compare the complete regular-file inventory, executable bits and Git blob IDs."""
    expected = {}
    for entry in tree.split("\0"):
        if not entry:
            continue
        header, name = entry.split("\t", 1)
        mode, kind, oid = header.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"Unsupported local Git link or submodule: {name}")
        expected[name] = (mode, oid)

    def walk(directory: Path):
        for path in directory.iterdir():
            if checkout and path == root / ".git":
                continue
            if path.is_symlink():
                raise ValueError(f"Unexpected symlink: {path}")
            if path.is_dir():
                yield from walk(path)
            else:
                yield path

    for path in walk(root):
        name = path.relative_to(root).as_posix()
        if name not in expected or not path.is_file():
            raise ValueError(f"Unexpected file in local Git snapshot: {name}")
        mode, oid = expected.pop(name)
        stat = path.stat()
        # Git hashes the blob header together with the unfiltered bytes.
        digest = new("sha1" if len(oid) == 40 else "sha256")
        digest.update(f"blob {stat.st_size}\0".encode())
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != oid or bool(stat.st_mode & 0o100) != (mode == "100755"):
            raise ValueError(f"Local Git snapshot differs from the pinned commit: {name}")
    if expected:
        raise ValueError(f"Missing file in local Git snapshot: {next(iter(expected))}")


def clone_local_repository(
    *, source: Path, snapshot: Path, source_commit_sha: str, destination: Path,
    branch: str, timeout_s: float = 600,
) -> ClonedRepository:
    """Fetch only the pinned tree, without a remote, hardlinks, or unrelated history."""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", source_commit_sha):
        raise ValueError("Local Git requires a full commit SHA")
    source = source.resolve(strict=True)
    snapshot = snapshot.resolve(strict=True)
    destination = destination.absolute()
    if not source.is_dir() or not snapshot.is_dir():
        raise ValueError("Local Git source and snapshot must be directories")
    if any(destination.resolve().is_relative_to(p) for p in (source, snapshot)):
        raise ValueError("Local checkout must be separate from the source and snapshot")
    deadline = time.monotonic() + timeout_s

    def command(*args: str, cwd: Path = destination) -> str:
        return run_git(
            ["--no-replace-objects", "-c", "core.hooksPath=/dev/null", *args],
            cwd=cwd, timeout_s=deadline - time.monotonic(),
            env={"GIT_ALLOW_PROTOCOL": "file", "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_OPTIONAL_LOCKS": "0"},
        ).stdout

    if command("rev-parse", "--is-bare-repository", cwd=source).strip() == "true":
        root = command("rev-parse", "--absolute-git-dir", cwd=source)
    else:
        root = command("rev-parse", "--show-toplevel", cwd=source)
    if Path(root.rstrip("\n")) != source:
        raise ValueError("Expected the root of a local Git repository")
    command("check-ref-format", "--branch", branch, cwd=source)
    destination.mkdir(parents=True, exist_ok=False)
    algorithm = "sha1" if len(source_commit_sha) == 40 else "sha256"
    command("init", "--quiet", "--template=", f"--object-format={algorithm}")
    command("fetch", "--depth=1", "--no-tags", "--no-write-fetch-head",
            "--no-recurse-submodules", source.as_uri(), source_commit_sha)
    if command("cat-file", "-t", source_commit_sha).strip() != "commit":
        raise ValueError("The pinned local Git object is not a commit")
    tree = command("ls-tree", "-rz", source_commit_sha)
    _verify_tree(snapshot, tree)
    command("switch", "-c", branch, source_commit_sha)
    _verify_tree(destination, tree, checkout=True)
    head = command("rev-parse", "HEAD").strip()
    if head != source_commit_sha or command("remote").strip():
        raise ValueError("Expected the pinned commit and no remotes in the local checkout")
    return ClonedRepository(destination, source_commit_sha, head, branch, None, None)
