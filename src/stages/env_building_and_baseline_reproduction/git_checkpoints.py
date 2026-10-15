"""Local Git checkpoints owned by one serial workflow.

Use the existing clone and branch. No push, branch creation or model-generated
Git identity is involved. A commit message contains the call's JSON context;
normal files and explicitly referenced output files are committed in its tree.
Private refs retain every checkpoint across an explicit restore. Environment
bodies, downloaded paper copies and rebuildable caches remain outside Git.
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import time
from typing import Any, TYPE_CHECKING
from uuid import uuid4

from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import GitDocumentBytes
from .stage_records import WorkspaceAccess, local_reader, write_bytes, write_json
from .workspace_state import _git

if TYPE_CHECKING:
    from .sandbox_execution import WorkflowSandbox

_EXCLUDED = frozenset({".git", ".venv", ".ale-papers", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})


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
        return not any(part in _EXCLUDED for part in Path(path).parts)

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
        with (self.sandbox.git(access, timeout_s=self.timeout_s, writable=writable)
              if self.sandbox is not None else nullcontext(None)) as runner:
            def run(repo_id: str, arguments: list[str], *, data: bytes | None = None,
                    allowed: tuple[int, ...] = (0,), isolated_index: bool = False) -> bytes:
                return _git(self._root(repo_id), arguments, state_dir=directory,
                    deadline=deadline, records=records, input_bytes=data,
                    allowed=allowed, git_runner=runner,
                    index_path=directory / "patch-validation.index" if isolated_index else None).stdout
            try:
                yield run
            finally:
                write_json(directory / "commands.json", records, record_root=self.directory)

    def ensure_current(self, access: WorkspaceAccess) -> None:
        """Check real HEAD and managed worktree, not merely a declared history."""
        with self.commands(access) as run:
            for repo_id, expected in self.heads.items():
                actual = run(repo_id, ["rev-parse", "--verify", "HEAD^{commit}"]).decode().strip()
                if actual != expected:
                    raise ValueError(f"{repo_id}: expected checkpoint {expected}, observed HEAD {actual}.")
                changes = run(repo_id, ["diff", "--no-ext-diff", "--no-textconv", "--name-only", "-z", "HEAD", "--"])
                extra = run(repo_id, ["ls-files", "--others", "--exclude-standard", "-z"])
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
                copies: Mapping[tuple[str, str], DocumentRef] | None = None) -> dict[str, Any]:
        """Commit every repo after a joined agent call, including failed calls."""
        copies = {} if copies is None else copies
        number = len(self.records) + 1
        directory = self.directory / f"{number:05d}"
        directory.mkdir()
        previous = dict(self.heads)
        input_checkpoint = None
        current: dict[str, str] = {}
        trees: dict[str, str] = {}
        patches: dict[str, Any] = {}
        try:
            input_checkpoint = self._current_checkpoint_number()
            with self.commands(access, writable=True) as run:
                # Check ancestry before staging anything, including after a
                # restore. A worker may change files but cannot move HEAD.
                for repo in self.workspace.repositories:
                    actual = run(repo.repo_id, ["rev-parse", "--verify", "HEAD^{commit}"]).decode().strip()
                    if self.heads and self.heads.get(repo.repo_id) != actual:
                        raise ValueError(f"{repo.repo_id}: HEAD no longer references the input checkpoint.")
                    previous[repo.repo_id] = actual
                message = ("ALE checkpoint " + str(number) + "\n\n" + json.dumps(dict(
                    workspace_id=self.workspace.workspace_id, input_checkpoint=input_checkpoint,
                    input_commits=previous, context=context), ensure_ascii=False, default=str, indent=2) + "\n").encode()
                for repo in self.workspace.repositories:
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
                                            (["--others", "--exclude-standard"], "-A")):
                        paths = run(repo_id, ["ls-files", *selection, "-z"])
                        names = sorted({p for p in paths.split(b"\0") if p and self.managed(p.decode("utf-8"))})
                        if names:
                            run(repo_id, ["add", mode, "--pathspec-from-file=-", "--pathspec-file-nul"], data=b"\0".join(names) + b"\0")
                    # Necessary ignored outputs are selected by the stage's
                    # already-preserved document catalog, not by blanket add -f.
                    explicit = set()
                    for source, _digest in copies:
                        location = self.locate(source)
                        if location is None or location[0] != repo_id:
                            continue
                        relative = location[1]
                        if (self._root(repo_id) / relative).is_file():
                            explicit.add(relative.encode())
                    if explicit:
                        run(repo_id, ["add", "-f", "--pathspec-from-file=-", "--pathspec-file-nul"], data=b"\0".join(sorted(explicit)) + b"\0")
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
                    patch = write_bytes(directory / f"repo-{len(current):04d}.patch", delta, record_root=self.directory)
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
        self.ensure_current(access)
        self.bind_documents(access, copies)
        self._save_current()
        return record

    def bind_documents(self, access: WorkspaceAccess,
                       copies: Mapping[tuple[str, str], DocumentRef]) -> None:
        """Resolve saved bytes from the recorded commit once, before reuse.

        The SHA field only disambiguates legacy references. It is never compared
        with a mutable file. Historical aliases already bound stay on their commit.
        """
        pending = [(key, stored, self.locate(key[0])) for key, stored in copies.items()
                   if key not in self._documents and self.locate(key[0]) is not None]
        if not pending or not self.heads:
            return
        with self.commands(access) as run:
            for key, stored, location in pending:
                assert location is not None
                repo_id, relative = location
                commit = self.heads[repo_id]
                listing = run(repo_id, ["ls-tree", "-z", commit, "--", relative])
                if not listing:
                    continue
                raw = run(repo_id, ["show", "--no-ext-diff", "--no-textconv", f"{commit}:{relative}"])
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
