"""One workflow workspace, explicit repo mounts and immutable states.

One workflow execution instance corresponds to one persistent workspace, which
may contain multiple repos, each with independent Git history and its own
.venv. Papers and repos have a many-to-many relationship.
WorkflowRef -> WorkspaceRef -> WorkspaceRepositoryRef.
WorkspaceStateRef identifies one fixed capture of the entire workspace;
RepositoryStateRef identifies one repo in it by repo_id. Generate a new state_id
after changing a repo or shared material. Materials for unchanged repos may be
reused; do not infer a unique repo from workspace_id.

This module declares contracts only. Independent validation checks workflow,
repo, and paper bindings, path scope and uniqueness, state coverage, provenance,
and actual bytes; runtime captures and persists state. The old single-repo
workspace.source_* structure must not be silently interpreted as a workflow workspace.

The stage/runtime binds all identities, sources, paths, and hashes; agents cite
them unchanged. The workspace is isolated from source snapshots and the
paper2ale-anon control repository; sources must not be modified via hard links,
symlinks, or overlapping directories. Each repo_path is distinct and
non-overlapping, and all are within one root. A workspace_id retains a fixed
workflow, repo directory, and creation lineage; location migrations require
explicit registration. parent_state_ref cannot self-reference or form cycles;
check source identity per repo on derivation. References and hashes bind only
saved manifest bytes and do not replace material existence, actual content, or
restore checks. A state is not a process/container snapshot and does not promise
a complete backup; the manifest retains gaps. One execution instance reuses its
workspace across attempts; an explicitly derived copy is a new execution instance.
Do not assign separate workspaces to individual repos in one execution instance.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from .quality_suitability_triage.common import ContractModel, GitCommitSha, NonEmptyStr, Sha256
from .reproducibility_analysis.common import DocumentRef


class WorkflowRef(ContractModel):
    """Fixed workflow definition and paper scope; local IDs resolve within definition_ref."""

    workflow_id: NonEmptyStr = Field(description="Workflow ID in the fixed definition; do not merge workspaces merely because different reports both name a workflow workflow_1.")
    definition_ref: DocumentRef = Field(description="Fixed input/report/manifest containing this workflow definition and its complete paper scope, with its actual hash; not a result rewritten during execution.")
    paper_ids: list[NonEmptyStr] = Field(description="All paper IDs for this workflow, unique in the definition_ref namespace; multiple papers are supported and [] means none are bound.")


class RepositorySourceRef(ContractModel):
    """A fixed repo source version; workspace repairs do not rewrite the original triple."""

    source_id: NonEmptyStr = Field(description="Original RepoManifest.repo_identity.source_id; not regenerated from the workflow, paper, or directory name.")
    commit_sha: GitCommitSha = Field(description="Original full commit SHA of the fixed source; bind each repo independently rather than borrowing the primary repo's version.")
    snapshot_ref: NonEmptyStr = Field(description="Read-only source snapshot or resolvable reference for this repo version; not an execution write target.")


class WorkspaceRepositoryRef(RepositorySourceRef):
    """Fixed identity, source, and planned location of one repo in a workspace.

    repo_id is unique within the owning workflow/workspace; repo_path is relative
    to the workspace root, with canonical layout repos/<repo_id> and venv at
    <repo_path>/.venv. Entries may be frozen before cloning and do not prove that
    the directory or environment is ready. Each repo/version is registered once
    in a fixed directory and may be used by multiple papers and sequences.
    """

    repo_id: NonEmptyStr = Field(description="Fixed repo instance ID within the workflow; distinct from workspace_id, paper_id, and source_id.")
    repo_path: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)] = Field(description="Unique POSIX repo directory relative to the workspace root, e.g. repos/repo_a; absolute paths, dot paths, ancestor overlap, and silent normalization are forbidden and checked by an independent validator.")
    paper_ids: list[NonEmptyStr] = Field(description="All workflow paper IDs associated with this repo; one repo may serve multiple papers, auxiliary repos may use []; a one-to-one paper/repo mapping is not required.")


class WorkspaceStateRef(ContractModel):
    """Fixed state of the whole workflow workspace, not an individual repo HEAD."""

    workspace_id: NonEmptyStr = Field(description="Workflow workspace ID owning this state; derived provenance retains the original workspace ID.")
    state_id: NonEmptyStr = Field(description="Runtime-assigned capture ID unique and non-overwritable within this workspace; a consistent multi-repo capture shares this ID.")
    manifest_ref: NonEmptyStr = Field(description="Location of the fixed WorkspaceStateManifest listing all registered repos and actual capture gaps.")
    manifest_sha256: Sha256 = Field(description="SHA-256 of the manifest's final actual bytes, not the hash of any repo or the entire filesystem.")


class RepositoryStateRef(ContractModel):
    """A repo entry within an overall state; does not create a separate repo workspace.

    The validator uses (workspace_state_ref, repo_id) to find the unique entry
    in manifest.repositories and checks the fixed repo registration in the
    WorkspaceRef for that state. Repos in one overall state are distinguished by
    repo_id; a reference does not prove material completeness.
    """

    workspace_state_ref: WorkspaceStateRef
    repo_id: NonEmptyStr = Field(description="repo_id actually registered in the referenced overall state.")


class WorkspaceRef(ContractModel):
    """Shared root and complete repo directory of one workflow execution instance.

    Keep workspace_id across rounds; one workspace binds only one fixed workflow.
    Repos share this identity but each uses its registered path, Git, and .venv.
    Do not remove a fixed directory entry because a repo clone fails; retain the
    gap separately in preparation results. parent_state_ref records only the
    overall parent state actually used at creation, not the previous round's state.
    """

    workspace_id: NonEmptyStr = Field(description="Runtime-assigned stable workflow workspace ID; unchanged across rounds, with a new ID for an independently derived copy.")
    workspace_ref: NonEmptyStr = Field(description="Absolute path or resolvable reference for the shared root, e.g. workspaces/<workspace_id>; not any repo directory within it.")
    workflow: WorkflowRef = Field(description="The fixed workflow and paper scope uniquely owning this workspace.")
    repositories: list[WorkspaceRepositoryRef] = Field(min_length=1, description="Complete repo directory required by the workflow, with unique repo_id values; paths are independent but all reside under the same workspace root.")
    parent_state_ref: WorkspaceStateRef | None = Field(description="Overall parent state actually used at creation; explicitly null when created directly from each repo's source snapshot, and null does not mean unknown lineage. Verify derivation per repo, with no self-reference or cycles.")


__all__ = [
    "WorkflowRef", "RepositorySourceRef", "WorkspaceRepositoryRef",
    "WorkspaceRef", "WorkspaceStateRef", "RepositoryStateRef",
]
