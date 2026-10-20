"""Capture immutable multi-repository workspace checkpoints under borrowed access.

The owning stage must stop/join writers before calling this module. Advisory
locks coordinate stage workers; they do not freeze unrelated processes. This
module never acquires/upgrades locks, installs packages, commits, fetches,
restores files, or changes the frozen workspace/source registration.

Git history uses self-contained bundles; patches describe the final worktree
relative to HEAD, not the separate index state. Untracked/ignored files and
shared material are captured separately. Reserved environment bodies and rebuildable caches
are omitted explicitly. Environment references are supplied by the stage after
checking applicability; verifying their bytes alone does not verify a live venv.

state_dir must be new, absolute, and have an existing real parent directory.
The stage owns state_id uniqueness across its registry. This collector rejects
an existing directory and reuse of the supplied preceding state's ID. The
reader must authorize existing environment/history material; new local records
are read through stage_records.local_reader. A returned reference may describe
partial capture: callers must inspect gaps and validate required materials.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile
import time
from typing import Literal

from src.contracts.models.env_building_and_baseline_reproduction.workspace_manifest import (
    DirectoryEntry, DirectoryManifest, GitFileInventory, GitHistoryRef,
    GitIgnoreSource, GitStateManifest, RepositoryStateManifest,
    WorkspacePathDeletion, WorkspaceStateManifest,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.environment_capture import (
    ENVIRONMENT_DIRECTORY_ROOTS, ENVIRONMENT_GIT_EXCLUDES, is_environment_path,
    under_roots, workspace_environment_roots,
)
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, raise_issues, strict_json_loads,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    read_verified, validate_directory_manifest, validate_workspace_state,
)
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import read_nonempty_reference
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_semantics import (
    canonical_path, validate_workspace,
)
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_state_semantics import (
    validate_directory_semantics, validate_state_semantics,
)
from .stage_records import WorkspaceAccess, local_reader, require_separate, write_bytes, write_json


_CACHES = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
_DIFF = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-relative",
         "--no-renames", "--ignore-submodules=all", "--src-prefix=a/", "--dst-prefix=b/"]


class _ObservationError(RuntimeError):
    """A live observation was unavailable; publication errors are NOT this type."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _ObservationError("Workspace capture observation budget exhausted.")
    return remaining


def _absolute(path: str | Path) -> Path:
    value = Path(path)
    if not value.is_absolute() or value.anchor != "/" or ".." in value.parts or "\0" in str(value):
        raise ValueError("Capture paths must be absolute POSIX paths without '..'.")
    return value


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    """Pin a directory without traversing symlinks in any component."""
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


def _read_regular(path: Path, deadline: float) -> bytes:
    """Read exact regular-file bytes, rejecting symlinks and concurrent edits."""
    try:
        _remaining(deadline)
        with _directory(path.parent) as parent:
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=parent)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise _ObservationError(f"Not a regular file: {path}")
                chunks = []
                while True:
                    _remaining(deadline)
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    chunks.append(chunk)
                after = os.fstat(stream.fileno())
                if _fingerprint(before) != _fingerprint(after):
                    raise _ObservationError(f"File changed during capture: {path}")
                return b"".join(chunks)
    except OSError as exc:
        raise _ObservationError(f"Cannot read {path}: {exc}") from exc


def _fingerprint(info: os.stat_result) -> tuple[int, ...]:
    return (info.st_dev, info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _put(raw: bytes, state_dir: Path) -> DocumentRef:
    """Deduplicate only after comparing actual already-published bytes."""
    digest = sha256(raw).hexdigest()
    path = state_dir / "objects" / digest
    reference = DocumentRef(ref=str(path), sha256=digest)
    try:
        return write_bytes(path, raw, record_root=state_dir)
    except FileExistsError:
        if read_verified(reference, local_reader(state_dir)) != raw:
            raise RuntimeError("Existing immutable object differs from its content address.")
        return reference


def _put_json(value: object, state_dir: Path) -> DocumentRef:
    return _put((json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False) + "\n").encode(), state_dir)


def _git(
    repo: Path, arguments: Sequence[str], *, state_dir: Path, deadline: float,
    records: list[dict], input_bytes: bytes | None = None, allowed: tuple[int, ...] = (0,),
    git_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
    index_path: Path | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Byte-preserving offline Git, with reaped process groups and real receipts."""
    if git_runner is not None:
        _remaining(deadline)
        index_options = {} if index_path is None else {"index_path": index_path}
        result = git_runner(repo, arguments, input_bytes=input_bytes, allowed=allowed, **index_options)
        records.append(dict(argv=list(result.args), cwd=str(repo), backend="sbx", returncode=result.returncode,
            stdin_ref=None if input_bytes is None else _put(input_bytes, state_dir).model_dump(mode="json"),
            stdout_ref=_put(result.stdout, state_dir).model_dump(mode="json"),
            stderr_ref=_put(result.stderr, state_dir).model_dump(mode="json"),
            path_transport="rev-parse root/gitdir translated to host identity; raw guest receipts retained by sandbox"))
        if result.returncode not in allowed:
            raise _ObservationError(f"Isolated Git {arguments[0]} returned {result.returncode}.")
        return result
    # A diff/status may run a configured clean/process filter while hashing the
    # worktree. Disable these programs, not just external diff and textconv.
    overrides: list[str] = []
    if arguments[0] in {"diff", "status", "add", "commit", "reset", "merge"}:
        filters = _git(repo, ["config", "--name-only", "--null", "--get-regexp",
                             r"^filter\..*\.(clean|smudge|process|required)$"],
                       state_dir=state_dir, deadline=deadline, records=records, allowed=(0, 1))
        try:
            prefixes = {key.decode("utf-8").rsplit(".", 1)[0] for key in filters.stdout.split(b"\0") if key}
        except UnicodeError as exc:
            raise _ObservationError("Configured filter names cannot be safely disabled.") from exc
        for prefix in sorted(prefixes):
            for suffix, value in (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false")):
                overrides.extend(["-c", f"{prefix}.{suffix}={value}"])
    if arguments[0] == "merge":
        configuration = _git(repo, ["config", "--includes", "--name-only", "--null", "--get-regexp",
                                   r"^(merge\..*\.driver|branch\..*\.mergeoptions)$"],
                             state_dir=state_dir, deadline=deadline, records=records, allowed=(0, 1))
        try:
            keys = configuration.stdout.decode("utf-8", "strict").split("\0")
            if configuration.stdout and keys[-1] != "":
                raise ValueError("Missing merge-configuration NUL terminator.")
            for key in sorted({key for key in keys if key}):
                if "=" in key or any(ord(c) < 32 for c in key):
                    raise ValueError("Unrepresentable merge configuration key.")
                value = "false" if key.startswith("merge.") else ""
                overrides.extend(["-c", key + "=" + value])
        except (UnicodeError, ValueError) as exc:
            raise _ObservationError("Cannot safely disable external Git merge configuration.") from exc
        overrides.extend(["-c", "merge.autoStash=false", "-c", "rerere.enabled=false"])
    budget = _remaining(deadline)
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith("GIT_"):
            env.pop(key)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
    if index_path is not None:
        env["GIT_INDEX_FILE"] = str(index_path)
    # check-ignore accepts literal filenames, and rejects Git's pathspec magic.
    pathspecs = [] if arguments[0] == "check-ignore" else ["--literal-pathspecs"]
    argv = ["git", "--no-optional-locks", *pathspecs,
            "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
            "-c", "user.name=ALE stage", "-c", "user.email=ale-stage@localhost",
            "-c", "core.autocrlf=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false",
            "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
            "-c", "core.filemode=true", "-c", "protocol.allow=never", *overrides, *arguments]
    started = _now()
    try:
        process = subprocess.Popen(argv, cwd=repo, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as exc:
        records.append(dict(argv=argv, cwd=str(repo), started_at=started,
                            finished_at=_now(), error=str(exc)))
        raise _ObservationError(f"Cannot start Git in {repo}: {exc}") from exc
    timed_out = False
    try:
        stdout, stderr = process.communicate(input_bytes, timeout=budget)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = process.communicate()
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        raise
    records.append(dict(argv=argv, cwd=str(repo), index_path=None if index_path is None else str(index_path),
                        started_at=started, finished_at=_now(),
                        returncode=process.returncode, timed_out=timed_out,
                        stdin_ref=None if input_bytes is None else _put(input_bytes, state_dir).model_dump(mode="json"),
                        stdout_ref=_put(stdout, state_dir).model_dump(mode="json"),
                        stderr_ref=_put(stderr, state_dir).model_dump(mode="json")))
    if timed_out or process.returncode not in allowed:
        raise _ObservationError(f"Git {arguments[0]} {'timed out' if timed_out else 'returned ' + str(process.returncode)} in {repo}; see command receipt.")
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def _paths(raw: bytes, gaps: list[str], label: str) -> list[str]:
    """Do not replace undecodable characters or interpret folded directories as files."""
    result = []
    if raw and not raw.endswith(b"\0"):
        gaps.append(f"{label}: missing NUL terminator; classification not used.")
        return result
    for value in raw.split(b"\0")[:-1]:
        try:
            text = value.decode("utf-8", errors="strict")
            canonical_path(text, label)
        except (UnicodeError, ValueError):
            gaps.append(f"{label}: unsupported or folded path bytes {value!r}.")
        else:
            result.append(text)
    return sorted(set(result))


def _capture_repository_state(
    workspace: WorkspaceRef,
    access: WorkspaceAccess,
    *,
    repo_id: str,
    state_dir: Path,
    environment_manifest_ref: DocumentRef | None,
    read_document: DocumentReader,
    deadline: float,
    git_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
) -> RepositoryStateManifest:
    """Capture one registered ordinary clone, retaining its row on local failure.

    HEAD and the index are observed separately from the frozen source binding.
    The supplied environment reference is verified, never inferred or rebuilt.
    Failed observations become gaps; invalid references and write failures raise.
    """
    access.require(workspace, exclusive_workspace=True)
    registered = next((r for r in workspace.repositories if r.repo_id == repo_id), None)
    if registered is None:
        raise ValueError(f"Unknown repository: {repo_id}")
    root = _absolute(workspace.workspace_ref)
    repo = root / registered.repo_path
    gaps: list[str] = []
    records: list[dict] = []
    probes: list[dict] = []
    environment = environment_manifest_ref
    if environment is None:
        gaps.append("No current, verified environment manifest supplied for this repository.")
    else:
        # Preserve the caller's saved record; never infer live package equality.
        if Path(environment.ref).is_absolute() and Path(environment.ref).is_relative_to(root):
            raise ValueError("Environment manifest must not reference the mutable workspace.")
        read_nonempty_reference(environment, read_document)

    def observe(args: list[str], *, probe: bool = False, allowed=(0,), input_bytes=None) -> bytes:
        result = _git(repo, args, state_dir=state_dir, deadline=deadline, records=records, git_runner=git_runner,
                      allowed=allowed, input_bytes=input_bytes)
        if probe:
            probes.append(dict(arguments=args, allowed=list(allowed),
                               stdout_sha256=sha256(result.stdout).hexdigest(), returncode=result.returncode))
        return result.stdout

    try:
        try:
            with _directory(repo), _directory(repo / ".git"):
                pass
        except OSError as exc:
            raise _ObservationError(f"Ordinary repository directory unavailable: {exc}") from exc
        top = observe(["rev-parse", "--show-toplevel"]).removesuffix(b"\n").decode("utf-8")
        gitdir = observe(["rev-parse", "--absolute-git-dir"]).removesuffix(b"\n").decode("utf-8")
        if Path(top) != repo or Path(gitdir) != repo / ".git":
            raise _ObservationError("Git top-level/gitdir differs from the registered ordinary clone.")
        head = observe(["rev-parse", "--verify", "HEAD^{commit}"], probe=True).strip().decode("ascii")
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
            raise _ObservationError("No representable complete HEAD commit SHA.")
        tree_sha = observe(["rev-parse", "--verify", "HEAD^{tree}"], probe=True).strip().decode("ascii")
    except (UnicodeError, _ObservationError) as exc:
        gaps.append(f"Git unavailable: {exc}")
        _put_json(dict(repo_id=repo_id, commands=records, capture_gaps=gaps), state_dir)
        return RepositoryStateManifest(repo_id=repo_id, git=None,
                                       environment_manifest_ref=environment, capture_gaps=gaps)

    inventory_gaps: list[str] = []
    tracked: list[str] | None = None
    submodules: list[str] = []
    unmerged = False
    unsafe_index = False
    try:
        index_raw = observe(["ls-files", "--stage", "-z"], probe=True)
        tracked = []
        try:
            for entry in index_raw.split(b"\0")[:-1]:
                prefix, filename = entry.split(b"\t", 1)
                mode, _, stage = prefix.split()
                names = _paths(filename + b"\0", inventory_gaps, "index")
                tracked.extend(names)
                unmerged |= stage != b"0"
                if mode == b"160000":
                    submodules.extend(names)
        except ValueError as exc:
            raise _ObservationError("Malformed index listing.") from exc
        tracked = sorted(set(tracked))
        flags = observe(["ls-files", "-v", "-z"], probe=True)
        unsafe_index = any(row[:1] == b"S" or row[:1].islower() for row in flags.split(b"\0") if row)
        if unsafe_index or unmerged:
            inventory_gaps.append("Unmerged/skip-worktree/assume-unchanged index prevents trustworthy final-worktree differences and deletion classification.")
        if submodules:
            gaps.append("Submodule object stores and worktrees are not captured; gitlinks alone are not their contents.")
    except _ObservationError as exc:
        inventory_gaps.append(f"Index classification incomplete: {exc}")
        tracked = None

    def listing(args: list[str], label: str) -> list[str]:
        try:
            return _paths(observe(args, probe=True), inventory_gaps, label)
        except _ObservationError as exc:
            inventory_gaps.append(str(exc))
            return []

    # Positive top-level pathspecs prune the repo's environment before Git walks
    # them. Exclusion-only pathspecs may filter output AFTER traversing environments.
    # Keep literal pathspec handling, including filenames containing glob syntax.
    inventory_roots: list[str] = []
    try:
        with _directory(repo) as fd, os.scandir(fd) as scan:
            for entry in scan:
                _remaining(deadline)
                if entry.name != ".git" and not is_environment_path(entry.name):
                    inventory_roots.append(entry.name)
        inventory_roots.sort(key=os.fsencode)
    except (OSError, _ObservationError) as exc:
        inventory_gaps.append(f"Inventory scope unavailable: {exc}")
        inventory_roots = []
    untracked = listing(["ls-files", "--others", "--exclude-standard", *ENVIRONMENT_GIT_EXCLUDES,
                         "-z", "--", *inventory_roots], "untracked") if inventory_roots else []
    ignored = listing(["ls-files", "--others", "--ignored", "--exclude-standard",
                       "-z", "--", *inventory_roots], "ignored") if inventory_roots else []
    deleted = listing([*_DIFF, "--name-only", "--diff-filter=D", "-z", "HEAD", "--"], "tracked deletion")
    overlap = set(untracked) & set(ignored)
    if overlap:
        inventory_gaps.append("Classification changed during observation; overlapping paths removed.")
        untracked = [p for p in untracked if p not in overlap]
        ignored = [p for p in ignored if p not in overlap]

    patch_ref = None
    changes = "unknown"
    patch_args = [*_DIFF, "--binary", "--full-index", "HEAD", "--"]
    try:
        # Untracked/ignored paths are already captured within the scope above.
        observe(["status", "--porcelain=v2", "-z", "--untracked-files=no", "--ignored=no", "--ignore-submodules=all"])
        observe([*_DIFF, "--cached", "--name-status", "-z", "--"])
        observe([*_DIFF, "--name-status", "-z", "--"])
        if not (unsafe_index or unmerged) and tracked is not None:
            patch = observe(patch_args, probe=True)
            changes = "modified" if patch else "clean"
            if patch:
                patch_ref = _put(patch, state_dir)
        else:
            gaps.append("Tracked difference could not be captured with a trustworthy index.")
    except _ObservationError as exc:
        gaps.append(f"Tracked difference unavailable: {exc}")
    if deleted and changes == "clean":
        raise RuntimeError("Tracked deletion and clean patch observations disagree.")

    rules: list[GitIgnoreSource] = []
    rule_probes: list[dict] = []

    def save_rule(kind: Literal["gitignore", "info_exclude", "global_excludes", "command_line"], location: str, path: Path) -> None:
        try:
            raw = _read_regular(path, deadline)
        except _ObservationError as exc:
            inventory_gaps.append(f"Ignore source not captured: {exc}")
            return
        reference = _put(raw, state_dir)
        rules.append(GitIgnoreSource(kind=kind, location=location, content_ref=reference))
        rule_probes.append(dict(path=str(path), sha256=reference.sha256))

    # Git's own listings and check-ignore decide which nested rule files can apply.
    for name in sorted(set((tracked or []) + untracked + ignored)):
        if is_environment_path(name) or name.split("/")[-1] != ".gitignore":
            continue
        parent = name.rpartition("/")[0]
        try:
            if parent:
                response = _git(repo, ["check-ignore", "-q", "--no-index", "--", parent + "/"],
                                state_dir=state_dir, deadline=deadline, records=records, git_runner=git_runner, allowed=(0, 1))
                if response.returncode == 0:
                    continue  # Rules inside an ignored directory are not traversed by Git.
            try:
                info = (repo / name).lstat()
            except OSError as exc:
                raise _ObservationError(f"Cannot inspect {name}: {exc}") from exc
            if stat.S_ISLNK(info.st_mode):
                continue  # Git does not follow .gitignore symlinks.
            save_rule("gitignore", name, repo / name)
        except _ObservationError as exc:
            inventory_gaps.append(f"Cannot determine effective rule {name}: {exc}")
    external_rules: list[tuple[Literal["info_exclude", "global_excludes"], Path]] = [
        ("info_exclude", repo / ".git" / "info" / "exclude")]
    try:
        configured = _git(repo, ["config", "--path", "--get", "core.excludesFile"],
                          state_dir=state_dir, deadline=deadline, records=records, git_runner=git_runner, allowed=(0, 1))
        if configured.returncode == 0:
            raw_path = configured.stdout.removesuffix(b"\n")
            if raw_path and git_runner is None:
                path = Path(raw_path.decode("utf-8"))
                external_rules.append(("global_excludes", path if path.is_absolute() else repo / path))
        elif git_runner is None:
            config_root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
            external_rules.append(("global_excludes", config_root / "git" / "ignore"))
    except (UnicodeError, _ObservationError) as exc:
        inventory_gaps.append(f"Global excludes could not be resolved: {exc}")
    for kind, path in external_rules:
        try:
            with _directory(path.parent) as fd:
                os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError as exc:
            inventory_gaps.append(f"Ignore source {path} cannot be inspected: {exc}")
            continue
        save_rule(kind, str(path), path)

    try:
        # Restricted config queries avoid dumping unrelated credential/helper configuration.
        observe(["remote"], probe=True)
        observe(["config", "--null", "--get-regexp", r"^(remote\..*\.(url|pushurl|fetch)|branch\..*\.(remote|merge))$"],
                probe=True, allowed=(0, 1))
        observe(["for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes/"], probe=True)
        if tracked:
            attributes = observe(["check-attr", "--all", "-z", "--stdin"],
                                 input_bytes=b"".join(p.encode() + b"\0" for p in tracked))
            triples = attributes.split(b"\0")[:-1]
            if any(triples[i + 1] in {b"filter", b"text", b"eol", b"ident", b"working-tree-encoding"}
                   and triples[i + 2] not in {b"unset", b"unspecified"} for i in range(0, len(triples) - 2, 3)):
                gaps.append("Git attributes enable content conversion/filters; raw working bytes, LFS payloads and filter programs are not guaranteed by HEAD+patch.")
        conversion = observe(["config", "--get", "core.autocrlf"], allowed=(0, 1)).strip()
        if conversion not in {b"", b"false"}:
            gaps.append("core.autocrlf is active; Git-normalized bytes do not alone retain raw worktree line endings.")
    except _ObservationError as exc:
        gaps.append(f"Supplementary Git observations incomplete: {exc}")

    history = None
    try:
        if observe(["rev-parse", "--is-shallow-repository"], probe=True).strip() != b"false":
            raise _ObservationError("Shallow history cannot be archived as a self-contained complete HEAD history.")
        with tempfile.TemporaryDirectory(prefix=".git-bundle-", dir=state_dir) as temporary:
            bundle = Path(temporary) / "history.bundle"
            observe(["bundle", "create", str(bundle), "HEAD", "--glob=refs/ale/checkpoints/*"])
            observe(["bundle", "verify", str(bundle)])
            heads = observe(["bundle", "list-heads", str(bundle)])
            raw = _read_regular(bundle, deadline)
            header = raw.split(b"\n\n", 1)[0].splitlines()
            if not header or header[0] not in {b"# v2 git bundle", b"# v3 git bundle"} or any(l.startswith(b"-") for l in header):
                raise _ObservationError("Bundle is not a supported self-contained archive.")
            if not any(line.split() == [head.encode(), b"HEAD"] for line in heads.splitlines()):
                raise _ObservationError("Bundle does not retain the observed HEAD.")
            history = GitHistoryRef(kind="bundle", repository_ref=None, retained_ref=None,
                                    bundle_ref=_put(raw, state_dir))
    except _ObservationError as exc:
        gaps.append(f"Git history not retained: {exc}")

    if inventory_gaps:
        gaps.extend(inventory_gaps)
    evidence = _put_json(dict(repo_id=repo_id, commands=records, probes=probes,
                             rule_probes=rule_probes, tracked_paths=tracked, submodule_paths=submodules,
                             inventory_scope=dict(excluded_directory_roots=list(ENVIRONMENT_DIRECTORY_ROOTS),
                                 roots=inventory_roots, environment_body_observed=False),
                             excluded_git_environment_keys="GIT_* cleared; capture uses explicit offline command settings",
                             inventory_gaps=inventory_gaps), state_dir)
    inventory = GitFileInventory(status="partial" if inventory_gaps else "complete",
        untracked_paths=untracked, ignored_paths=ignored, deleted_tracked_paths=deleted,
        ignore_sources=rules, evidence_ref=evidence, capture_gaps=inventory_gaps)
    git = GitStateManifest(repo_path=registered.repo_path, head_commit_sha=head, tree_sha=tree_sha, history=history,
                           tracked_changes=changes, diff_ref=patch_ref, file_inventory=inventory)
    return RepositoryStateManifest(repo_id=repo_id, git=git, environment_manifest_ref=environment,
                                   capture_gaps=list(dict.fromkeys(gaps)))


def _repository_evidence(row: RepositoryStateManifest, state_dir: Path) -> dict:
    if row.git is None or row.git.file_inventory is None or row.git.file_inventory.evidence_ref is None:
        return {}
    return strict_json_loads(read_verified(row.git.file_inventory.evidence_ref, local_reader(state_dir)))


def _capture_extra_files(
    workspace: WorkspaceRef,
    access: WorkspaceAccess,
    *,
    repositories: Sequence[RepositoryStateManifest],
    state_dir: Path,
    required_extra_paths: Sequence[str],
    deadline: float,
) -> DirectoryManifest:
    """Save selected extra/shared material using this capture's repository facts.

    This is a complete version of selected material, not a delta. Links retain
    their literal target; tracked files are represented by Git. Every observed
    inventory path is either saved or explained by a concrete omission.
    """
    access.require(workspace, exclusive_workspace=True)
    root = _absolute(workspace.workspace_ref)
    required = set(required_extra_paths)
    entries: list[DirectoryEntry] = []
    omitted: dict[str, str] = {}
    gaps: list[str] = []
    tracked: set[str] = set()
    submodules: set[str] = set()
    uncertain: set[str] = set()
    expected: set[str] = set()
    repo_paths = {r.repo_id: r.repo_path for r in workspace.repositories}
    environment_roots = workspace_environment_roots(repo_paths.values())
    for row in repositories:
        prefix = repo_paths[row.repo_id]
        evidence = _repository_evidence(row, state_dir)
        if row.git is not None and evidence.get("tracked_paths") is None:
            uncertain.add(prefix)
        tracked.update(prefix + "/" + p for p in evidence.get("tracked_paths") or [])
        submodules.update(prefix + "/" + p for p in evidence.get("submodule_paths") or [])
        if row.git and row.git.file_inventory:
            expected.update(prefix + "/" + p for p in [*row.git.file_inventory.untracked_paths, *row.git.file_inventory.ignored_paths])
    if required & tracked:
        raise ValueError("required_extra_paths must not contain tracked files: " + repr(sorted(required & tracked)))

    def omit(path: str, reason: str) -> None:
        if not any(path == p or path.startswith(p + "/") for p in omitted):
            omitted[path] = reason

    def walk(directory: Path, relative: str = "") -> None:
        with ExitStack() as stack:
            try:
                _remaining(deadline)
                parent = stack.enter_context(_directory(directory))
                with os.scandir(parent) as scan:
                    children = sorted((item.name for item in scan), key=os.fsencode)
            except (OSError, _ObservationError) as exc:
                location = relative or "."
                gaps.append(f"Directory scan incomplete at {location}: {exc}")
                return
            for name in children:
                path = name if not relative else relative + "/" + name
                if name.casefold() == ".git":
                    continue  # Git metadata is represented by the repo history, never raw entries.
                try:
                    canonical_path(path, "material path")
                    path.encode("utf-8", errors="strict")
                except (ValueError, UnicodeError):
                    gaps.append(f"Unsupported material path {os.fsencode(path)!r}; not captured.")
                    continue
                if path in uncertain or path in submodules:
                    omit(path, "Repository index unavailable or independent submodule content not captured.")
                    continue
                needed_below = any(p == path or p.startswith(path + "/") for p in required)
                if under_roots(path, environment_roots) or name == ".venv" or (name in _CACHES and not needed_below):
                    omit(path, "Environment body/rebuildable cache excluded by fixed capture rules.")
                    continue
                try:
                    _remaining(deadline)
                    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
                except (_ObservationError, OSError) as exc:
                    omit(path, f"Cannot inspect material: {exc}")
                    continue
                if stat.S_ISDIR(info.st_mode):
                    if path in required:
                        raise ValueError(f"required_extra_paths must name files/symlinks, not directory {path}")
                    entries.append(DirectoryEntry(path=path, kind="directory", content_ref=None,
                                                  mode=stat.S_IMODE(info.st_mode) & 0o777, symlink_target=None))
                    walk(directory / name, path)
                elif path in tracked:
                    continue
                elif stat.S_ISREG(info.st_mode):
                    try:
                        raw = _read_regular(directory / name, deadline)
                        after = os.stat(name, dir_fd=parent, follow_symlinks=False)
                        if _fingerprint(info) != _fingerprint(after):
                            raise _ObservationError("File changed during observation.")
                    except (_ObservationError, OSError) as exc:
                        omit(path, str(exc))
                        continue
                    entries.append(DirectoryEntry(path=path, kind="file", content_ref=_put(raw, state_dir),
                                                  mode=stat.S_IMODE(info.st_mode) & 0o777, symlink_target=None))
                    if info.st_nlink > 1 or stat.S_IMODE(info.st_mode) & ~0o777:
                        gaps.append(f"{path}: hard-link relationships/special permission bits are not retained.")
                elif stat.S_ISLNK(info.st_mode):
                    try:
                        target = os.readlink(name, dir_fd=parent)
                        target.encode("utf-8", errors="strict")
                        if _fingerprint(info) != _fingerprint(os.stat(name, dir_fd=parent, follow_symlinks=False)):
                            raise _ObservationError("Symlink changed during observation.")
                    except (OSError, UnicodeError, _ObservationError) as exc:
                        omit(path, f"Cannot capture symlink text: {exc}")
                        continue
                    entries.append(DirectoryEntry(path=path, kind="symlink", content_ref=None, mode=None, symlink_target=target))
                    if Path(target).is_absolute() or ".." in Path(target).parts:
                        gaps.append(f"{path}: symlink text retained without accessing or validating its target.")
                else:
                    omit(path, "Unsupported special file; no device/FIFO/socket is opened.")

    walk(root)
    saved = {e.path for e in entries if e.kind != "directory"}
    for path in sorted(expected - saved):
        if not any(path == p or path.startswith(p + "/") for p in omitted):
            omit(path, "Observed in Git inventory but bytes were unavailable during extra-material capture.")
    for path in sorted(required - saved):
        gaps.append(f"Required extra material not saved: {path}")
    if omitted:
        gaps.append("Some observed material was excluded or unavailable; see omitted_paths.")
    result = DirectoryManifest(root_path=".", entries=entries, omitted_paths=omitted,
                               capture_gaps=list(dict.fromkeys(gaps)))
    raise_issues(validate_directory_semantics(result))
    return result


def _missing_path(root: Path, relative: str) -> tuple[bool, str]:
    """Only ENOENT under accessible real ancestors proves absence; never follow links."""
    parts = relative.split("/")
    with _directory(root) as original:
        fd = os.dup(original)
        try:
            for index, part in enumerate(parts):
                try:
                    info = os.stat(part, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    return True, "/".join(parts[:index + 1])
                if index < len(parts) - 1:
                    if not stat.S_ISDIR(info.st_mode):
                        raise _ObservationError("An ancestor is a file/link; absence is not established through it.")
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
                    os.close(fd)
                    fd = child
            return False, relative
        finally:
            os.close(fd)


def _collect_extra_deletions(
    workspace: WorkspaceRef,
    access: WorkspaceAccess,
    *,
    previous_state_ref: WorkspaceStateRef | None,
    repositories: Sequence[RepositoryStateManifest],
    current_files: DirectoryManifest,
    state_dir: Path,
    read_document: DocumentReader,
    deadline: float,
) -> tuple[list[WorkspacePathDeletion], list[str]]:
    """Record proven absence of previously saved extra paths; never delete files.

    Missing inventory entries, omissions, unreadable ancestors and dangling
    symlinks are not deletion evidence. Validation reads only the bounded prior
    dependencies, not a recursive history. Parent-state provenance is untouched.
    """
    access.require(workspace, exclusive_workspace=True)
    if previous_state_ref is None:
        return [], []
    if previous_state_ref.workspace_id != workspace.workspace_id:
        raise ValueError("Previous state must belong to this registered workspace.")
    previous = validate_workspace_state(previous_state_ref, workspace=workspace, read_document=read_document)
    if previous.files_manifest_ref is None:
        return [], ["Previous state has no extra-file manifest; deletion comparison unavailable."]
    environment_roots = workspace_environment_roots(r.repo_path for r in workspace.repositories)
    before = validate_directory_manifest(previous.files_manifest_ref, read_document=read_document,
        excluded_content_roots=environment_roots)
    tracked_deleted = {row.git.repo_path + "/" + p for row in repositories if row.git and row.git.file_inventory
                       for p in row.git.file_inventory.deleted_tracked_paths}
    current = {entry.path for entry in current_files.entries}
    skipped = set(current_files.omitted_paths)
    deleted: list[WorkspacePathDeletion] = []
    gaps: list[str] = []
    for entry in sorted(before.entries, key=lambda e: (len(e.path.split("/")), e.path)):
        path = entry.path
        if under_roots(path, environment_roots):
            continue  # Environment omission/removal is not a material deletion.
        if path in current or any(path == d.path or path.startswith(d.path + "/") for d in deleted):
            continue
        if any(path == p or path.startswith(p + "/") or p.startswith(path + "/") for p in skipped):
            continue  # Omission must not be reinterpreted as deletion.
        if any(p == path or p.startswith(path + "/") for p in tracked_deleted):
            continue
        try:
            _remaining(deadline)
            missing, absent_component = _missing_path(_absolute(workspace.workspace_ref), path)
        except (OSError, _ObservationError) as exc:
            gaps.append(f"Deletion not established for {path}: {exc}")
            continue
        if missing:
            evidence = _put_json(dict(workspace_id=workspace.workspace_id, path=path,
                previous_state_ref=previous_state_ref.model_dump(mode="json"),
                observed_at=_now(), observation="ENOENT under real accessible ancestors",
                first_absent_component=absent_component), state_dir)
            deleted.append(WorkspacePathDeletion(path=path, previous_state_ref=previous_state_ref, evidence_ref=evidence))
    return deleted, gaps


def _verify_git_stability(workspace: WorkspaceRef, rows: Sequence[RepositoryStateManifest],
                          state_dir: Path, deadline: float, git_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None) -> None:
    """Reject observed interleaving instead of publishing a mixed checkpoint."""
    paths = {repo.repo_id: repo.repo_path for repo in workspace.repositories}
    for row in rows:
        records: list[dict] = []
        evidence = _repository_evidence(row, state_dir)
        repo = _absolute(workspace.workspace_ref) / paths[row.repo_id]
        for probe in evidence.get("probes", []):
            observed = _git(repo, probe["arguments"], state_dir=state_dir, deadline=deadline,
                            records=records, allowed=tuple(probe["allowed"]), git_runner=git_runner)
            if observed.returncode != probe["returncode"] or sha256(observed.stdout).hexdigest() != probe["stdout_sha256"]:
                _put_json(dict(commands=records, error="Git state changed during workspace capture"), state_dir)
                raise RuntimeError(f"Repository {row.repo_id} changed during capture; no checkpoint published.")
        for rule in evidence.get("rule_probes", []):
            if sha256(_read_regular(Path(rule["path"]), deadline)).hexdigest() != rule["sha256"]:
                raise RuntimeError(f"Ignore source changed during capture: {rule['path']}")
        if row.git and row.git.file_inventory and evidence:
            evidence["final_git_stability"] = dict(verified_at=_now(), commands=records)
            row.git.file_inventory.evidence_ref = _put_json(evidence, state_dir)


def capture_workspace_state(
    workspace: WorkspaceRef,
    access: WorkspaceAccess,
    *,
    state_id: str,
    state_dir: Path,
    environment_manifest_refs: Mapping[str, DocumentRef | None],
    read_document: DocumentReader,
    previous_state_ref: WorkspaceStateRef | None = None,
    required_extra_paths: Sequence[str] = (),
    timeout_s: float = 120.0,
    git_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None,
) -> WorkspaceStateRef:
    """Publish one whole-workspace checkpoint, or raise without returning a fake ref.

    Local observation failures retain gaps. Invalid identity/access, changed
    capture boundaries, corrupt supplied references and publication failures
    propagate. On failure already-written immutable material is retained for
    diagnosis; retry in a new state_dir with a fresh stage-assigned state_id.
    timeout_s is shared by all observations, child commands and byte reads;
    filesystem durability calls are synchronous and cannot be forcibly timed out.

    Args:
        workspace: Frozen workflow/repository registration with an absolute root.
        access: Borrowed live exclusive access; no locks are acquired or upgraded.
        state_id: Fresh identity allocated by the owning stage/registry.
        state_dir: New absolute directory outside workspace and source snapshots.
        environment_manifest_refs: Current, applicable immutable refs by repo ID;
            absent/null entries create gaps. Applicability is the stage's check.
        read_document: Authorized byte reader for existing refs, including prior
            states. Newly published material uses a separate bounded local reader.
        previous_state_ref: Same-workspace deletion basis; not creation lineage.
        required_extra_paths: Canonical workspace-relative file/link paths. Missing
            material produces gaps; the consumer validates admission requirements.
        timeout_s: Positive shared observation budget, in seconds.

    Returns:
        A verified reference whose hash binds the actual final manifest bytes.
        Partial material capture is explicit in repository and workspace gaps.
    """
    if not isinstance(access, WorkspaceAccess):
        raise TypeError("access must be a live WorkspaceAccess issued by stage_records.")
    workspace = WorkspaceRef.model_validate_json(workspace.model_dump_json())
    validate_workspace(workspace)
    access.require(workspace, exclusive_workspace=True)
    if not isinstance(state_id, str) or not state_id.strip() or state_id != state_id.strip() or "\0" in state_id:
        raise ValueError("state_id must be a nonempty stage-assigned identifier without surrounding whitespace.")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be finite and positive.")
    deadline = time.monotonic() + timeout_s
    root, state_dir = _absolute(workspace.workspace_ref), _absolute(state_dir)
    require_separate(root, state_dir, "State records/workspace")
    require_separate(root, Path(__file__).resolve().parents[3], "Workspace/factory")
    for repository in workspace.repositories:
        snapshot = Path(repository.snapshot_ref)
        if snapshot.is_absolute():
            require_separate(root, snapshot, "Workspace/source snapshot")
            require_separate(state_dir, snapshot, "State records/source snapshot")
    if not isinstance(environment_manifest_refs, Mapping):
        raise TypeError("environment_manifest_refs must map repo IDs to current document references.")
    catalog = {r.repo_id for r in workspace.repositories}
    if set(environment_manifest_refs) - catalog:
        raise ValueError("Environment reference map contains unregistered repo IDs.")
    environments = {key: None if value is None else DocumentRef.model_validate_json(value.model_dump_json())
                    for key, value in environment_manifest_refs.items()}
    if isinstance(required_extra_paths, (str, bytes)):
        raise TypeError("required_extra_paths must be a sequence of paths.")
    required = tuple(required_extra_paths)
    if len(set(required)) != len(required):
        raise ValueError("required_extra_paths must be unique.")
    environment_roots = workspace_environment_roots(r.repo_path for r in workspace.repositories)
    for path in required:
        canonical_path(path, "required_extra_paths")
        if under_roots(path, environment_roots):
            raise ValueError("required_extra_paths cannot select environment bodies; save manifests/results outside the reserved roots.")
    if previous_state_ref is not None:
        previous_state_ref = WorkspaceStateRef.model_validate_json(previous_state_ref.model_dump_json())
        if previous_state_ref.workspace_id != workspace.workspace_id or previous_state_ref.state_id == state_id:
            raise ValueError("Previous state must be an earlier state of this same workspace.")
    with _directory(state_dir.parent) as parent:
        os.mkdir(state_dir.name, mode=0o700, dir_fd=parent)  # Exclusive; no overwrite or symlink following.
        os.fsync(parent)
    with _directory(state_dir) as fd:
        os.mkdir("objects", mode=0o700, dir_fd=fd)
        os.fsync(fd)
    new_reader = local_reader(state_dir)

    def reader(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        return new_reader(reference) if path.is_absolute() and path.is_relative_to(state_dir) else read_document(reference)

    rows = [_capture_repository_state(workspace, access, repo_id=repo.repo_id, state_dir=state_dir,
             environment_manifest_ref=environments.get(repo.repo_id), read_document=reader, deadline=deadline, git_runner=git_runner)
            for repo in workspace.repositories]
    files = _capture_extra_files(workspace, access, repositories=rows, state_dir=state_dir,
                                 required_extra_paths=required, deadline=deadline)
    deletions, deletion_gaps = _collect_extra_deletions(workspace, access,
        previous_state_ref=previous_state_ref, repositories=rows, current_files=files,
        state_dir=state_dir, read_document=reader, deadline=deadline)
    _verify_git_stability(workspace, rows, state_dir, deadline, git_runner=git_runner)
    access.require(workspace, exclusive_workspace=True)
    _remaining(deadline)
    files_ref = write_json(state_dir / "files_manifest.json", files, record_root=state_dir)
    gaps = [f"{row.repo_id}: {gap}" for row in rows for gap in row.capture_gaps]
    gaps.extend(files.capture_gaps)
    gaps.extend(deletion_gaps)
    manifest = WorkspaceStateManifest(workspace_id=workspace.workspace_id, state_id=state_id,
        captured_at=datetime.now(timezone.utc), repositories=rows, files_manifest_ref=files_ref,
        deleted_paths=deletions, capture_gaps=list(dict.fromkeys(gaps)))
    # The semantic checker only reads identity/path fields of this provisional ref.
    # Its hash is calculated from the SAME serializer bytes used by write_json.
    raw = (json.dumps(manifest.model_dump(mode="json"), ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    reference = WorkspaceStateRef(workspace_id=workspace.workspace_id, state_id=state_id,
        manifest_ref=str(state_dir / "workspace_state_manifest.json"), manifest_sha256=sha256(raw).hexdigest())
    raise_issues(validate_state_semantics(manifest, workspace=workspace, state_ref=reference, files=files))
    write_bytes(Path(reference.manifest_ref), raw, record_root=state_dir)
    validate_workspace_state(reference, workspace=workspace, read_document=reader)
    return reference


__all__ = ["capture_workspace_state"]
