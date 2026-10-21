"""Local Git checkpoints owned by one serial workflow.

Use the existing clone and branch. No push, branch creation or model-generated
Git identity is involved. A commit message contains the call's JSON context;
Git-managed nonignored files are committed in its tree; references never force-add excluded files.
Private refs retain every checkpoint across an explicit restore. Environment
bodies, downloaded paper copies and rebuildable caches remain outside Git.
"""
from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.env_building_and_baseline_reproduction.git_operations import (
    GitCommitRequest, GitMergeRequest, GitOperationRequest, GitOperationResult, GitResetRequest,
)
from src.contracts.environment_capture import ENVIRONMENT_GIT_EXCLUDES, is_environment_path
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import DocumentReader, GitDocumentBytes
from src.contracts.validation.env_building_and_baseline_reproduction.git_operations import resolve_git_state
from .stage_records import WorkspaceAccess, local_reader, write_bytes, write_json
from .workspace_state import _git

if TYPE_CHECKING:
    from .sandbox_execution import WorkflowSandbox

_EXCLUDED = frozenset({".git", ".venv", ".ale-papers", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
_DOCUMENT_BATCH_SIZE = 128


def _read_document_batch(run: Any, repo_id: str, commit: str,
                         paths: list[str]) -> dict[str, bytes]:
    """Read one fixed tree and its blobs with two serial Git calls."""
    listing = run(repo_id, ["ls-tree", "-z", commit, "--", *paths])
    entries = {}
    for entry in listing.split(b"\0"):
        if entry:
            metadata, path = entry.split(b"\t", 1)
            _, kind, oid = metadata.split()
            entries[os.fsdecode(path)] = (kind, oid)
    blobs = [(path, entries[path][1]) for path in dict.fromkeys(paths)
             if path in entries and entries[path][0] == b"blob"]
    result = {}
    if blobs:
        output = run(repo_id, ["cat-file", "--batch"],
                     data=b"".join(oid + b"\n" for _, oid in blobs))
        offset = 0
        for path, _ in blobs:
            end = output.index(b"\n", offset)
            size = int(output[offset:end].split()[2])
            offset = end + 1
            result[path] = output[offset:offset + size]
            offset += size + 1
    for path in dict.fromkeys(paths):
        if path in entries and entries[path][0] != b"blob":
            result[path] = run(repo_id, ["show", "--no-ext-diff", "--no-textconv", f"{commit}:{path}"])
    return result


class GitCheckpointStore:
    def __init__(self, workspace: WorkspaceRef, directory: Path, *,
                 sandbox: WorkflowSandbox | None = None, timeout_s: float = 120.0) -> None:
        self.workspace, self.directory = workspace, directory
        self.sandbox, self.timeout_s = sandbox, timeout_s
        self.directory.mkdir(parents=True, exist_ok=False)
        self.heads: dict[str, str] = {}
        self.records: list[dict[str, Any]] = []
        self.namespace = uuid4().hex
        self._documents: dict[tuple[str, str], GitDocumentBytes] = {}
        self._bindings: dict[tuple[str, str], dict[str, str]] = {}

    def _save_current(self) -> None:
        temporary = self.directory / ("current-" + uuid4().hex + ".tmp")
        write_json(temporary, dict(namespace=self.namespace, heads=self.heads), record_root=self.directory)
        os.replace(temporary, self.directory / "current.json")

    @classmethod
    def open(cls, workspace: WorkspaceRef, directory: Path, *, access: WorkspaceAccess,
             sandbox: WorkflowSandbox | None = None, timeout_s: float = 120.0) -> GitCheckpointStore:
        """Reopen saved checkpoints against their original/restored local clones."""
        current = json.loads((directory / "current.json").read_bytes())
        store = cls.__new__(cls)
        store.workspace, store.directory = workspace, directory
        store.sandbox, store.timeout_s = sandbox, timeout_s
        store.namespace, store.heads = current["namespace"], current["heads"]
        store.records = [json.loads(path.read_bytes()) for path in sorted(directory.glob("[0-9]*/checkpoint.json"))]
        store._documents, store._bindings = {}, {}
        store._current_checkpoint_number()
        store.ensure_current(access)
        with store.commands(access) as run:
            for path in sorted(directory.glob("[0-9]*/document-bindings-*.json")):
                for row in json.loads(path.read_bytes()):
                    source = row.pop("source")
                    key = (source["ref"], source["sha256"])
                    if key in store._bindings:
                        continue
                    raw = GitDocumentBytes(run(row["repo_id"], ["show", "--no-ext-diff", "--no-textconv",
                        row["commit"] + ":" + row["path"]]))
                    store._bindings[key] = row
                    store._documents[key] = raw
                    store._documents[(row["copy"], row["copy_sha256"])] = raw
        return store

    def _root(self, repo_id: str) -> Path:
        repo = next(row for row in self.workspace.repositories if row.repo_id == repo_id)
        return Path(self.workspace.workspace_ref) / repo.repo_path

    @staticmethod
    def managed(path: str) -> bool:
        return not is_environment_path(path) and not any(part in _EXCLUDED for part in Path(path).parts)

    def locate(self, source: str) -> tuple[str, str] | None:
        path = Path(source)
        for repo in self.workspace.repositories:
            root = self._root(repo.repo_id)
            if self.sandbox is not None:
                guest = str(self.sandbox.controller.paths.guest_path(root))
                if source.startswith(guest + "/"):
                    path = root / source[len(guest) + 1:]
            if path.is_absolute() and path.is_relative_to(root):
                relative = path.relative_to(root).as_posix()
                if ".." not in Path(relative).parts and self.managed(relative):
                    return repo.repo_id, relative
        return None

    @contextmanager
    def commands(self, access: WorkspaceAccess, *, writable: bool = False) -> Iterator[Any]:
        access.require(self.workspace, exclusive_workspace=True)
        directory = self.directory / ("operation-" + uuid4().hex)
        directory.mkdir()
        (directory / "objects").mkdir()
        records: list[dict[str, Any]] = []
        deadline = time.monotonic() + self.timeout_s
        operation_deadline = getattr(self, "_operation_deadline", None)
        if operation_deadline is not None:
            deadline = min(deadline, operation_deadline)
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Git operation allocation is exhausted.")
            with (self.sandbox.git(access, timeout_s=remaining, writable=writable)
                  if self.sandbox is not None else nullcontext(None)) as runner:
                def run(repo_id: str, arguments: list[str], *, data: bytes | None = None,
                        allowed: tuple[int, ...] = (0,), isolated_index: bool = False) -> bytes:
                    return _git(self._root(repo_id), arguments, state_dir=directory,
                        deadline=deadline, records=records, input_bytes=data,
                        allowed=allowed, git_runner=runner,
                        index_path=directory / "patch-validation.index" if isolated_index else None).stdout
                yield run
        finally:
            write_json(directory / "commands.json", records, record_root=self.directory)

    def ensure_current(self, access: WorkspaceAccess, *, repo_ids: Sequence[str] | None = None) -> None:
        """Check real HEAD and managed worktree, not merely a declared history."""
        with self.commands(access) as run:
            for repo_id, expected in self.heads.items():
                if repo_ids is not None and repo_id not in repo_ids:
                    continue
                actual = run(repo_id, ["rev-parse", "--verify", "HEAD^{commit}"]).decode().strip()
                if actual != expected:
                    raise ValueError(f"{repo_id}: expected checkpoint {expected}, observed HEAD {actual}.")
                changes = run(repo_id, ["diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z", "HEAD", "--"])
                extra = run(repo_id, ["ls-files", "--others", "--exclude-standard", *ENVIRONMENT_GIT_EXCLUDES, "-z"])
                paths = [p.decode("utf-8") for p in (changes + extra).split(b"\0") if p]
                changed = [p for p in paths if self.managed(p)]
                if changed:
                    raise ValueError(f"{repo_id}: workspace differs from checkpoint {expected}: {changed[:10]}")

    def _current_checkpoint_number(self) -> int | None:
        if not self.heads:
            return None
        for record in reversed(self.records):
            if record["output_commits"] == self.heads:
                return record["number"]
        raise ValueError("Current commits do not reference a recorded checkpoint.")

    def _verify_patch(self, run: Any, repo_id: str, before: str, after: str, delta: bytes) -> dict[str, Any]:
        """Round-trip only the recorded Git trees, using a private index.

        No checkout, live-index update or comparison of ignored/extra files is
        involved. Empty patches are valid when both commits have the same tree.
        """
        old_tree = run(repo_id, ["rev-parse", before + "^{tree}"]).decode().strip()
        new_tree = run(repo_id, ["rev-parse", after + "^{tree}"]).decode().strip()
        if not delta:
            if old_tree != new_tree:
                raise ValueError(f"{repo_id}: empty patch cannot represent different Git trees.")
        else:
            run(repo_id, ["read-tree", before], isolated_index=True)
            for reverse, expected in ((False, new_tree), (True, old_tree)):
                args = ["apply", "--cached", "--whitespace=nowarn", *(["--reverse"] if reverse else [])]
                run(repo_id, [*args, "--check", "-"], data=delta, isolated_index=True)
                run(repo_id, [*args, "-"], data=delta, isolated_index=True)
                observed = run(repo_id, ["write-tree"], isolated_index=True).decode().strip()
                if observed != expected:
                    direction = "reverse" if reverse else "forward"
                    raise ValueError(f"{repo_id}: {direction} patch produced a different Git tree.")
        return dict(input_tree=old_tree, output_tree=new_tree, empty=not delta,
                    forward_checked=True, reverse_checked=True)

    def capture(self, access: WorkspaceAccess, *, context: Mapping[str, Any],
                copies: Mapping[tuple[str, str], DocumentRef] | None = None,
                repo_ids: Sequence[str] | None = None) -> dict[str, Any]:
        """Commit only the authorized repo set after a joined call."""
        selected = [repo for repo in self.workspace.repositories
                    if repo_ids is None or repo.repo_id in repo_ids]
        if repo_ids is not None and set(repo_ids) != {repo.repo_id for repo in selected}:
            raise ValueError("Unknown capture repository reference.")
        copies = {} if copies is None else copies
        number = len(self.records) + 1
        directory = self.directory / f"{number:05d}"
        directory.mkdir()
        previous = dict(self.heads)
        input_checkpoint = None
        current: dict[str, str] = dict(self.heads)
        trees: dict[str, str] = {}
        patches: dict[str, Any] = {}
        try:
            input_checkpoint = self._current_checkpoint_number()
            with self.commands(access, writable=True) as run:
                # Check ancestry before staging anything, including after a
                # restore. A worker may change files but cannot move HEAD.
                for repo in selected:
                    actual = run(repo.repo_id, ["rev-parse", "--verify", "HEAD^{commit}"]).decode().strip()
                    if repo.repo_id in self.heads and self.heads[repo.repo_id] != actual:
                        raise ValueError(f"{repo.repo_id}: HEAD no longer references the input checkpoint.")
                    previous[repo.repo_id] = actual
                message = ("ALE checkpoint " + str(number) + "\n\n" + json.dumps(dict(
                    workspace_id=self.workspace.workspace_id, input_checkpoint=input_checkpoint,
                    input_commits=previous, context=context), ensure_ascii=False, default=str, indent=2) + "\n").encode()
                for repo in selected:
                    repo_id = repo.repo_id
                    # The checkpoint records final managed files. A candidate's
                    # staging choices must not smuggle an excluded venv/cache
                    # into the commit; mixed reset leaves all working bytes.
                    run(repo_id, ["reset", "--mixed", "HEAD"])
                    # Previously selected artifacts can be tracked beneath an
                    # ignored directory. add -A can reject that ignored parent
                    # even when its tracked file is unchanged. Update tracked
                    # paths with -u (including deletions), then add only new,
                    # non-ignored paths. Keep both sets under managed().
                    for selection, mode in ((["--cached"], "-u"),
                                            (["--others", "--exclude-standard", *ENVIRONMENT_GIT_EXCLUDES], "-A")):
                        paths = run(repo_id, ["ls-files", *selection, "-z"])
                        names = sorted({p for p in paths.split(b"\0") if p and self.managed(p.decode("utf-8"))})
                        if names:
                            run(repo_id, ["add", mode, "--pathspec-from-file=-", "--pathspec-file-nul"], data=b"\0".join(names) + b"\0")
                    run(repo_id, ["commit", "--allow-empty", "--no-gpg-sign", "-F", "-"], data=message)
                    commit = run(repo_id, ["rev-parse", "--verify", "HEAD^{commit}"]).decode().strip()
                    current[repo_id] = commit
                    parent = run(repo_id, ["rev-parse", commit + "^"]).decode().strip()
                    if parent != previous[repo_id]:
                        raise ValueError(f"{repo_id}: checkpoint parent differs from its recorded input commit.")
                    trees[repo_id] = run(repo_id, ["rev-parse", "--verify", "HEAD^{tree}"]).decode().strip()
                    run(repo_id, ["update-ref", f"refs/ale/checkpoints/{self.namespace}/{number}", commit])
                    delta = run(repo_id, ["diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                                         "--src-prefix=a/", "--dst-prefix=b/", "--no-relative",
                                         previous[repo_id], commit, "--"])
                    patch = write_bytes(directory / f"repo-{len(patches) + 1:04d}.patch", delta, record_root=self.directory)
                    checks = self._verify_patch(run, repo_id, previous[repo_id], commit, delta)
                    patches[repo_id] = dict(patch_ref=patch.model_dump(mode="json"), **checks)
        except BaseException as exc:
            write_json(directory / "partial.json", dict(input_commits=previous,
                input_checkpoint=input_checkpoint, context=dict(context),
                committed=current, patches=patches, error=str(exc)), record_root=self.directory)
            raise
        record = dict(number=number, workspace_id=self.workspace.workspace_id,
                      input_checkpoint=input_checkpoint, input_commits=previous, output_commits=current,
                      trees=trees, patches=patches, context=dict(context), directory=str(directory))
        write_json(directory / "checkpoint.json", record, record_root=self.directory)
        self.heads = current
        self.records.append(record)
        self.ensure_current(access, repo_ids=repo_ids)
        self.bind_documents(access, copies, repo_ids=repo_ids)
        self._save_current()
        return record

    def bind_documents(self, access: WorkspaceAccess,
                       copies: Mapping[tuple[str, str], DocumentRef], *,
                       repo_ids: Sequence[str] | None = None) -> None:
        """Resolve saved bytes from the recorded commit once, before reuse.

        The SHA field only disambiguates legacy references. It is never compared
        with a mutable file. Historical aliases already bound stay on their commit.
        """
        pending = [(key, stored, self.locate(key[0])) for key, stored in copies.items()
                   if key not in self._documents and self.locate(key[0]) is not None]
        if not pending or not self.heads:
            return
        grouped = {}
        for key, stored, location in pending:
            assert location is not None
            repo_id, relative = location
            if repo_id not in self.heads or repo_ids is not None and repo_id not in repo_ids:
                continue
            grouped.setdefault((repo_id, self.heads[repo_id]), []).append((key, stored, relative))
        with self.commands(access) as run:
            for (repo_id, commit), documents in grouped.items():
                for start in range(0, len(documents), _DOCUMENT_BATCH_SIZE):
                    batch = documents[start:start + _DOCUMENT_BATCH_SIZE]
                    contents = _read_document_batch(run, repo_id, commit, [row[2] for row in batch])
                    for key, stored, relative in batch:
                        if relative not in contents:
                            continue
                        raw = contents[relative]
                        # An older input may not belong to this checkpoint; its existing
                        # immutable copy remains available, without silently rebinding it.
                        if raw != local_reader(Path(stored.ref).parent)(stored):
                            continue
                        content = GitDocumentBytes(raw)
                        binding = dict(repo_id=repo_id, commit=commit, path=relative,
                                       copy=stored.ref, copy_sha256=stored.sha256)
                        self._documents[key] = content
                        self._documents[(stored.ref, stored.sha256)] = content
                        self._bindings[key] = binding
        if self.records:
            path = Path(self.records[-1]["directory"]) / ("document-bindings-" + uuid4().hex + ".json")
            write_json(path, [dict(source=dict(ref=k[0], sha256=k[1]), **v)
                              for k, v in self._bindings.items()], record_root=self.directory)

    def binding(self, key: tuple[str, str]) -> dict[str, str] | None:
        return self._bindings.get(key)

    def read(self, reference: DocumentRef) -> GitDocumentBytes | None:
        return self._documents.get((reference.ref, reference.sha256))

    def execute_request(self, access: WorkspaceAccess, request: GitOperationRequest, *,
                        request_index: int, read_document: DocumentReader,
                        write_repo_ids: Collection[str], deadline: float | None = None) -> GitOperationResult:
        """Execute one explicit request after its attempt has been preserved.

        Historical references select saved Git objects, not a required current
        HEAD. Each outcome is a numbered transition, including harmless no-ops
        and failures restored to their recorded input. Unsafe recovery or record
        publication errors propagate: another agent must not run on unknown state.
        """
        previous_deadline = getattr(self, "_operation_deadline", None)
        original_timeout = self.timeout_s
        limits = [time.monotonic() + original_timeout]
        limits.extend(value for value in (deadline, previous_deadline) if value is not None)
        self._operation_deadline = min(limits)
        try:
            return self._execute_request(access, request, request_index=request_index,
                read_document=read_document, write_repo_ids=write_repo_ids)
        finally:
            self._operation_deadline = previous_deadline
            self.timeout_s = original_timeout

    def _execute_request(self, access: WorkspaceAccess, request: GitOperationRequest, *,
                         request_index: int, read_document: DocumentReader,
                         write_repo_ids: Collection[str]) -> GitOperationResult:
        if not self.heads:
            raise ValueError("A Git request requires an already captured attempt endpoint.")
        command_directories = set(self.directory.glob("operation-*"))
        self.ensure_current(access)
        previous = dict(self.heads)
        input_checkpoint = self._current_checkpoint_number()
        number = len(self.records) + 1
        directory = self.directory / f"{number:05d}"
        directory.mkdir()
        repo_id = request.repo_id
        context: dict[str, Any] = dict(kind="agent_git_operation", request_index=request_index,
            request=request.model_dump(mode="json"), status="completed", resolved_sources=[])
        mutation_started = False
        error: str | None = None

        def resolve(reference: Any, run: Any) -> str:
            saved = resolve_git_state(reference, read_document=read_document)
            if saved.repo_id != repo_id:
                raise ValueError("A Git operation can only use commits belonging to its selected repository.")
            # The semantic gate only checks saved reference availability. The
            # executor needs an immutable object ID, never a branch/revision or
            # an option supplied through a saved document.
            if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", saved.head_commit_sha) is None:
                raise ValueError("Saved Git identity is not a full commit object ID.")
            commit = run(repo_id, ["rev-parse", "--verify", "--end-of-options",
                saved.head_commit_sha + "^{commit}"]).decode("ascii").strip()
            context["resolved_sources"].append(dict(reference=reference.model_dump(mode="json"),
                commit=commit, tree=run(repo_id, ["rev-parse", commit + "^{tree}"]).decode("ascii").strip()))
            return commit

        try:
            if repo_id not in previous:
                raise ValueError(f"Unknown operation repository: {repo_id}")
            if repo_id not in set(write_repo_ids):
                raise ValueError(f"Git operation has no worker write grant for repository {repo_id}.")
            with self.commands(access, writable=True) as run:
                if not isinstance(request, GitMergeRequest):
                    resolve(request.before_state_ref, run)
                if isinstance(request, GitResetRequest):
                    target = resolve(request.target_state_ref, run)
                    arguments = ["reset", "--hard", target, "--"]
                    data = None
                elif isinstance(request, GitMergeRequest):
                    # The automatic call checkpoint already saved current work.
                    # Merge into this execution-time HEAD, including any prior
                    # request's effects; only incoming histories are resolved.
                    context["merge_target"] = "current_head"
                    sources = list(dict.fromkeys(resolve(source, run) for source in request.source_state_refs))
                    # Specify the builtin strategy rather than permitting a
                    # branch configuration to choose an external program.
                    strategy = "octopus" if len(sources) > 1 else "ort"
                    arguments = ["merge", "--no-ff", "--no-edit", "--no-gpg-sign", "--no-verify",
                        "--strategy=" + strategy, "-m", request.message or "ALE requested merge", "--", *sources]
                    data = None
                elif isinstance(request, GitCommitRequest):
                    arguments = ["commit", "--allow-empty", "--no-gpg-sign", "-F", "-"]
                    data = ((request.message or "ALE requested commit") + "\n").encode("utf-8")
                else:
                    raise ValueError("Unsupported Git operation request.")
                mutation_started = True
                run(repo_id, arguments, data=data)
        except Exception as exc:
            error = str(exc) or type(exc).__name__
            context.update(status="failed", error=error)
            # A timed-out mutation still needs bounded evidence, recovery and a
            # durable outcome. These steps share one short recovery allowance;
            # they do not restart the ordinary operation's expired allocation.
            self.timeout_s = min(30.0, max(5.0, self.timeout_s))
            self._operation_deadline = time.monotonic() + self.timeout_s
            if mutation_started:
                # Save conflict/index/worktree evidence before resetting only
                # this request's target. The ended attempt remains retained.
                evidence: dict[str, Any] = {}
                try:
                    with self.commands(access) as run:
                        for name, args in (
                            ("status", ["status", "--porcelain=v2", "-z"]),
                            ("unmerged", ["ls-files", "--unmerged", "-z"]),
                            ("diff", ["diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index", "HEAD", "--"]),
                        ):
                            raw = run(repo_id, args)
                            evidence[name + "_ref"] = write_bytes(directory / (name + ".bin"), raw,
                                record_root=self.directory).model_dump(mode="json")
                except Exception as diagnostic_error:
                    evidence["capture_error"] = str(diagnostic_error) or type(diagnostic_error).__name__
                context["failure_evidence"] = evidence
                try:
                    # Recovery gets its own bounded command context even if the
                    # original operation exhausted its command deadline.
                    with self.commands(access, writable=True) as run:
                        run(repo_id, ["reset", "--hard", previous[repo_id], "--"])
                    self.ensure_current(access)
                    context["rollback"] = dict(status="completed", commit=previous[repo_id])
                except Exception as recovery_error:
                    context["rollback"] = dict(status="failed", error=str(recovery_error))
                    write_json(directory / "partial.json", dict(input_commits=previous,
                        input_checkpoint=input_checkpoint, context=context), record_root=self.directory)
                    raise RuntimeError("Git request failed and its recorded input could not be restored.") from recovery_error

        current: dict[str, str] = {}
        trees: dict[str, str] = {}
        input_trees: dict[str, str] = {}
        parents: dict[str, list[str]] = {}
        input_parents: dict[str, list[str]] = {}
        patches: dict[str, Any] = {}
        try:
            with self.commands(access, writable=True) as run:
                for index, repo in enumerate(self.workspace.repositories, start=1):
                    key = repo.repo_id
                    commit = run(key, ["rev-parse", "--verify", "HEAD^{commit}"]).decode("ascii").strip()
                    current[key] = commit
                    trees[key] = run(key, ["rev-parse", commit + "^{tree}"]).decode("ascii").strip()
                    input_trees[key] = run(key, ["rev-parse", previous[key] + "^{tree}"]).decode("ascii").strip()
                    parents[key] = run(key, ["show", "-s", "--format=%P", commit]).decode("ascii").split()
                    input_parents[key] = run(key, ["show", "-s", "--format=%P", previous[key]]).decode("ascii").split()
                    run(key, ["update-ref", f"refs/ale/checkpoints/{self.namespace}/{number}", commit])
                    delta = run(key, ["diff", "--no-ext-diff", "--no-textconv", "--binary", "--full-index",
                        "--src-prefix=a/", "--dst-prefix=b/", "--no-relative", previous[key], commit, "--"])
                    patch = write_bytes(directory / f"repo-{index:04d}.patch", delta, record_root=self.directory)
                    patches[key] = dict(patch_ref=patch.model_dump(mode="json"),
                        **self._verify_patch(run, key, previous[key], commit, delta))
            context["command_records"] = [DocumentRef(ref=str(path / "commands.json"),
                sha256=sha256((path / "commands.json").read_bytes()).hexdigest()).model_dump(mode="json")
                for path in sorted(set(self.directory.glob("operation-*")) - command_directories)]
            record = dict(number=number, workspace_id=self.workspace.workspace_id,
                input_checkpoint=input_checkpoint, input_commits=previous, output_commits=current,
                input_trees=input_trees, trees=trees, input_parents=input_parents, parents=parents,
                patches=patches, context=context, directory=str(directory))
            record_ref = write_json(directory / "checkpoint.json", record, record_root=self.directory)
            self.heads = current
            self.records.append(record)
            self.ensure_current(access)
            self._save_current()
        except Exception as exc:
            write_json(directory / "partial.json", dict(input_commits=previous, input_checkpoint=input_checkpoint,
                output_commits=current, context=context, error=str(exc)), record_root=self.directory)
            raise
        return GitOperationResult(request_index=request_index, request=request,
            status="completed" if error is None else "failed", error=error,
            input_commit_sha=previous.get(repo_id), output_commit_sha=current.get(repo_id),
            input_tree_sha=input_trees.get(repo_id), output_tree_sha=trees.get(repo_id),
            parent_commit_shas=parents.get(repo_id, []), record_ref=record_ref)

    def restore(self, access: WorkspaceAccess, number: int) -> dict[str, str]:
        """Explicit local reset to a retained checkpoint; never reset on failure.

        Require a recorded clean endpoint before reset so unrecorded work cannot
        be discarded. Non-Git environments/ignored caches are left in place.
        """
        target = next(row for row in self.records if row["number"] == number)
        self.ensure_current(access)
        old = dict(self.heads)
        restored: dict[str, str] = {}
        try:
            with self.commands(access, writable=True) as run:
                for repo_id, commit in target["output_commits"].items():
                    run(repo_id, ["reset", "--hard", commit])
                    restored[repo_id] = run(repo_id, ["rev-parse", "HEAD"]).decode().strip()
            self.heads = dict(target["output_commits"])
            self.ensure_current(access)
            self._save_current()
        finally:
            write_json(self.directory / ("restore-" + uuid4().hex + ".json"),
                dict(input_commits=old, target=number, restored=restored), record_root=self.directory)
        return dict(self.heads)
