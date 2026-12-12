"""Minimal immutable manifests for workspace states and selected directories.

Dependency direction: execution result -> WorkspaceStateRef -> WorkspaceStateManifest -> materials.
Commands, cwd, environment entry points, times, exit codes, stdout/stderr, bug reports,
validation, and repairs remain in execution_log_ref, validation_ref, diagnostics, issues,
and changes. Execution records link input/output_state_ref; this manifest does not refer
back to reports, log indices, or environment reports containing its own state reference,
preventing cyclic file-hash dependencies.

This module declares fields, types, basic constraints, and semantic conventions only.
Git operations, file I/O, hash collection, restoration, locks, and registry registration
belong to storage / integrations / runtime; cross-field, path, provenance, and material
verification belongs to independent contracts/validation.

Later validator/runtime should verify:
1. (workspace_id, state_id) matches WorkspaceStateRef; the outer manifest_sha256 binds
   this file's final bytes. The file contains neither its own hash nor its own StateRef.
2. workspace_id resolves to the registered WorkspaceRef; workflow, complete repo catalog,
   and creation-time parent_state_ref remain registered as-is, not rewritten for new HEAD
   or successive execution, and a fork does not replace original provenance.
3. Pause workspace writers during capture; publish the manifest and state reference after
   materials are pinned. captured_at comes from runtime; time or Git HEAD alone does not
   prove consistent capture.
4. All DocumentRefs bind actual immutable bytes; recheck referenced files and Git objects.
   Retained Git objects, patch bases, and extra-file versions must match this capture.
5. Relative paths use POSIX separators with no absolute paths, backslashes, or '.'/'..'
   components; only directory root root_path='.' means workspace root. Validate duplicates,
   ancestor conflicts, link escapes, and actual file types; path strings and content hashes
   do not themselves provide filesystem isolation.
6. null / [] do not automatically imply completeness, recoverability, or environment
   readiness; preserve known capture gaps. One HEAD may correspond to different environment/
   artifact states; no repo HEAD substitutes for the overall state_id.

This records captured materials, not a process, container, or entire machine snapshot.
Schema success only means structural parsing; restoration and experimental reproduction
still require real execution and independent verification.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, Field, StringConstraints

from ..quality_suitability_triage.common import (
    ContractModel,
    GitCommitSha,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceStateRef


# Filenames and symlink targets may contain meaningful whitespace; do not inherit automatic stripping.
# An independent validator checks relative-path/link recoverability; this contract does not access the filesystem.
ManifestPath = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]
PermissionBits = Annotated[int, Field(strict=True, ge=0, le=0o777)]


class DirectoryEntry(ContractModel):
    """An actually saved or recorded entry in a directory manifest.

    kind=file: content_ref points to immutable bytes, mode records ordinary rwx bits,
    and symlink_target=null. Empty files have real byte hashes and cannot use null.
    kind=directory: content_ref=null, mode records directory rwx bits, and
    symlink_target=null; empty directories may be retained explicitly. Ancestors can
    be created implicitly, but must be listed explicitly to retain their permissions.
    kind=symlink: preserve symlink_target text exactly, content_ref/mode=null; do not
    dereference or automatically save target contents. Restore must verify authorization
    and target scope.

    File/directory mode may be null if not captured but must be explained in capture_gaps.
    Entries without obtained file bytes are gaps, not saved files with content_ref=null.
    Independent semantic validation checks cross-field combinations. This version does not
    retain owner, ACL, xattrs, special permission bits, devices, or hard-link relationships;
    if tasks need them, record gaps and do not claim complete restoration.
    """

    path: ManifestPath = Field(description="Unique POSIX path relative to DirectoryManifest.root_path; not '.', with no silent normalization.")
    kind: Literal["file", "directory", "symlink"]
    content_ref: DocumentRef | None = Field(description="Actual pinned file bytes and SHA-256 for file; null for directory/symlink.")
    mode: PermissionBits | None = Field(description="Actually observed ordinary permission bits as an integer, e.g. 420=0644 or 493=0755; null for symlink, explain other missing values.")
    symlink_target: ManifestPath | None = Field(description="Original symlink target text, relative or absolute; null for other kinds. Saving text does not authorize accessing the link.")


class DirectoryManifest(ContractModel):
    """Pinned inventory of selected directory materials, shared by state and ReproductionArtifact.

    root_path is relative to workspace root; entries.path is relative to root_path.
    For WorkspaceStateManifest.files_manifest_ref, root_path must be '.', so entries.path
    is workspace-relative, e.g. repos/repo_a/check_result.py or outputs/metrics.json.
    Directory artifacts may use root_path='outputs'.

    entries precisely describes captured items, not necessarily every directory file.
    Unlisted paths do not imply absence or a need for deletion. This is not a directory
    delta against a previous state: list all selected entries actually retained in this
    version; unchanged content may reuse the same DocumentRef. The restorer must not
    interpret the inventory as an instruction to delete other workspace files.

    capture_gaps describes known missing items, deliberate exclusions, and impacts; for
    example, state if outputs are saved without dependency caches. Content hashes bind
    bytes only, not scientific acceptance.
    """

    schema_version: Literal["0.2"] = "0.2"
    root_path: ManifestPath = Field(description="Material directory path relative to workspace root; '.' means workspace root, independent of process cwd.")
    entries: list[DirectoryEntry] = Field(description="Entries actually captured for this version, with unique paths. [] means no captured entries, not proof the original directory was empty.")
    omitted_paths: dict[ManifestPath, NonEmptyStr] = Field(
        description="Observed but unsaved paths/directories with explicit reasons, relative to root_path; directory entries cover subtrees and do not overlap saved entries. {} does not imply a complete scan.",
    )
    capture_gaps: list[NonEmptyStr] = Field(description="Known missing items, excluded scope, uncaptured attributes, and restoration limits; explicitly [] if no known gaps.")


class GitHistoryRef(ContractModel):
    """Two minimal ways to retain actual commit/tree/blob objects and reachable history.

    kind=repository: repository_ref points to runtime-registered persistent Git object
    storage, and retained_ref is an immovable/nondeletable ref reserved for this state,
    resolving directly to recorded head_commit_sha; bundle_ref=null. A movable working
    branch, remote URL, or git log text alone does not prove object retention. Storage may
    be shared; no repository copy is required for each state.
    kind=bundle: bundle_ref points to an actually saved self-contained Git bundle covering
    recorded HEAD and reachable history; repository_ref/retained_ref=null. This minimum
    version does not use incremental bundles requiring external prerequisite objects.

    All branches/reflogs, index, or workspace files are not guaranteed. Submodule object
    stores, LFS data, and external data are not automatically available from repo history;
    save separately or record gaps. Runtime registers and verifies history references;
    agents do not invent repositories, refs, or bundles.
    """

    kind: Literal["repository", "bundle"]
    repository_ref: NonEmptyStr | None = Field(description="Registered Git object storage in repository mode; null in bundle mode.")
    retained_ref: NonEmptyStr | None = Field(description="Fixed Git ref reserved for this state in repository mode; null in bundle mode.")
    bundle_ref: DocumentRef | None = Field(description="Self-contained archive and actual byte hash in bundle mode; null in repository mode.")


class GitIgnoreSource(ContractModel):
    """Compatibility type for ignore rules in old records; new capture does not collect or verify them."""

    kind: Literal["gitignore", "info_exclude", "global_excludes", "command_line"]
    location: ManifestPath = Field(description="Original rule source location; gitignore uses a repo-relative path, while other types may use actual external paths or argument locations.")
    content_ref: DocumentRef = Field(description="Pinned copy of raw bytes of effective rules; command-line rules save original arguments and order.")


class GitFileInventory(ContractModel):
    """Git-provided non-ignored untracked files and tracked deletion paths.

    Do not enumerate ignored files, environment installations, or rule sources.
    ignored_paths/ignore_sources are old-input compatibility fields only, not validated,
    read, or emitted. complete only means the Git query for selected non-ignored scope
    finished; it does not mean the environment or whole disk was verified.
    """

    status: Literal["complete", "partial", "unknown"]
    untracked_paths: list[ManifestPath]
    ignored_paths: Any = Field(default=None, exclude=True, description="Old-input compatibility field; not validated or emitted.")
    deleted_tracked_paths: list[ManifestPath]
    ignore_sources: Any = Field(default=None, exclude=True, description="Old-input compatibility field; not validated or emitted.")
    evidence_ref: DocumentRef | None = Field(description="Original record of the non-ignored file inventory query; null if unavailable, retaining the gap.")
    capture_gaps: list[NonEmptyStr]


class GitStateManifest(ContractModel):
    """Current repo HEAD, tracked-content diff, and actual retained history at capture.

    head_commit_sha is current HEAD; original commit_sha remains registered under the
    corresponding repo in WorkspaceRef.repositories. diff_ref is an applicable patch
    against HEAD representing final tracked workspace contents, including index additions,
    modifications, deletions, type/executable-bit changes, and binary changes. Disable
    external diff/textconv; a human-readable summary is not a restoration patch. It does
    not preserve separate index/worktree states, conflicted index, or edit order.

    tracked_changes=clean: confirmed no difference from HEAD in scope; diff_ref=null.
    tracked_changes=modified: observed differences; normal capture should provide a complete
    diff_ref; null is allowed on failure with WorkspaceStateManifest.capture_gaps explaining.
    tracked_changes=unknown: check incomplete or no consistent diff; diff_ref=null, with
    gaps retained. Do not treat failed diff commands as an empty patch or clean.

    Non-ignored untracked code and necessary outputs are saved via files_manifest_ref;
    clean does not imply an unchanged workspace. The additional inventory must not silently
    overwrite repo content defined by HEAD+patch; validator checks overlap and consistency.
    Git filters, submodules, LFS, or other restoration mechanisms require extra materials
    or explicit gaps when relevant.
    """

    repo_path: ManifestPath = Field(description="Current Git repo path relative to workspace root, e.g. repos/repo_a; must match the registered path for repo_id and is not the workspace root.")
    head_commit_sha: GitCommitSha = Field(description="Complete current HEAD SHA actually observed by runtime; do not rewrite the original source SHA.")
    tree_sha: GitCommitSha | None = Field(default=None, description="HEAD tree observed by runtime; read-only call checkpoints may have different commits with the same tree. Old records may be null.")
    history: GitHistoryRef | None = Field(description="Retained Git objects and history; null if no actual reference was created, explained in state capture_gaps.")
    tracked_changes: Literal["clean", "modified", "unknown"] = Field(description="Capture status of current repo tracked workspace contents relative to recorded HEAD, excluding untracked files/environment.")
    diff_ref: DocumentRef | None = Field(description="Pinned applicable patch against head_commit_sha and byte hash; tracked_changes and capture_gaps determine the meaning of null.")
    file_inventory: GitFileInventory | None = Field(description="Actual untracked/ignored/deleted items and ignore rule inventory; null if not captured, explained in state capture_gaps.")


class WorkspacePathDeletion(ContractModel):
    """Record that an extra-material path actually disappeared relative to a saved state.

    path is workspace-relative; previous_state_ref must locate a previously existing
    entry, and evidence_ref saves actual deletion/before-and-after verification records.
    Do not infer deletion merely because an inventory omits a path, gitignore hides it,
    or selected scope changes; old referenced materials remain immutable. This list records
    final absence, not intermediate deletion followed by recreation, which goes into the
    execution log. Do not duplicate tracked deletions expressed by the patch. The restorer
    must check base version and authorization; do not turn this into arbitrary rm/rmtree or
    clean snapshots or .git.
    """

    path: ManifestPath
    previous_state_ref: WorkspaceStateRef
    evidence_ref: DocumentRef


class RepositoryStateManifest(ContractModel):
    """One registered repo in an overall workspace state, retained even when preparation fails.

    repo_id is unique within WorkspaceStateManifest.repositories and resolves source
    version and repo_path through the WorkspaceRef for outer workspace_id. git.repo_path
    must match registration; history, patches, and ignore rules must not cross repos.
    The environment manifest belongs to this repo's .venv/runtime, not a shared installation.
    It is a saved environment record, not a .venv/build.env-runtime tree snapshot; later
    package installation/upgrades are permitted. Worker and stage records may differ;
    each reference need only exist and be nonempty. Required runtime checks establish
    availability; Git capture does not prove identical packages or scientific acceptance.
    Extra files enter the outer files_manifest_ref with full workspace-relative paths.
    """

    repo_id: NonEmptyStr
    git: GitStateManifest | None = Field(description="Actual Git state for this repo; null when not cloned or capture fails, with explicit capture_gaps.")
    environment_manifest_ref: DocumentRef | None = Field(description="Actually saved environment-material inventory and hash for this repo; null if unavailable, not implying ready. Do not refer back to a result containing this state.")
    capture_gaps: list[NonEmptyStr] = Field(description="Git, environment, or necessary-material capture gaps for this repo; missing repos retain entries and reasons.")


class WorkspaceStateManifest(ContractModel):
    """One overall workflow workspace capture including registered repos and selected non-ignored materials.

    repositories must exactly cover WorkspaceRef.repositories; never omit repos for
    clone/capture failure. Preserve each repo's HEAD, history, patch, and environment
    records separately. One files_manifest_ref binds shared and per-repo extra files
    using workspace-relative paths. Unchanged repo materials may be reused, but overall
    modifications create a new state_id.

    Runtime must pause or coordinate all relevant writers for consistent capture; this
    invocation recaptures only the currently authorized repo and reuses saved descriptions
    for other repos without rereading their environments or files. Retain actual gaps on
    failure. The manifest contains no own hash or references to results/reports that
    reference this state's hash. capture_gaps=[] does not prove a full disk backup,
    recoverability, environment readiness, or scientific acceptance.
    """

    schema_version: Literal["0.3"] = "0.3"
    workspace_id: NonEmptyStr = Field(description="Actually registered shared workflow workspace ID, matching the outer reference.")
    state_id: NonEmptyStr = Field(description="Pinned state ID for the entire workspace in this capture; do not overwrite old manifests.")
    captured_at: AwareDatetime = Field(description="Timezone-aware time when runtime completed this consistent capture; not estimated by the agent.")
    repositories: list[RepositoryStateManifest] = Field(min_length=1, description="State entries for all registered repos; repo_id is unique and fully covers the catalog, retaining gap entries when materials are unavailable.")
    files_manifest_ref: DocumentRef | None = Field(description="Pinned DirectoryManifest of saved extra repo files and shared materials, root_path='.', with paths relative to the entire workspace; null if unavailable.")
    deleted_paths: list[WorkspacePathDeletion] = Field(description="Confirmed deletions of extra materials using full workspace-relative paths; each repo's tracked deletions are expressed by its Git patch, without overwriting old materials.")
    capture_gaps: list[NonEmptyStr] = Field(description="Known restoration-affecting gaps in overall capture boundary, shared materials, and each repo; do not treat uncaptured repos as clean.")


__all__ = [
    "ManifestPath", "PermissionBits", "DirectoryEntry", "DirectoryManifest",
    "GitHistoryRef", "GitIgnoreSource", "GitFileInventory", "GitStateManifest",
    "WorkspacePathDeletion", "RepositoryStateManifest", "WorkspaceStateManifest",
]
