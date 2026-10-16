"""Resolve saved Git request identities without imposing checkpoint equality.

This gate checks reference availability. Actual Git object availability, writable
repo authority and operation execution belong to the stage, not this validator.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ...models.env_building_and_baseline_reproduction.git_operations import (
    GitHistoricalOperationRequest, GitMergeRequest, GitOperationFollowup, GitOperationRequestBase, GitResetRequest,
)
from ...models.reproducibility_analysis.common import DocumentRef
from ...models.workspace import RepositoryStateRef
from .common import DocumentReader, strict_json_loads
from .reference_checks import read_nonempty_reference, require_nonempty_target


@dataclass(frozen=True)
class ResolvedGitState:
    reference: RepositoryStateRef
    head_commit_sha: str
    tree_sha: str | None
    history: Mapping[str, Any] | None

    @property
    def repo_id(self) -> str:
        return self.reference.repo_id


def resolve_git_state(
    reference: RepositoryStateRef, *, read_document: DocumentReader,
) -> ResolvedGitState:
    """Read only the selected saved repo's nonempty Git identity.

    Historical manifests need not be in today's inline history/state map, nor
    have all unrelated environment/files available. Older captures may omit the
    tree SHA; execution resolves the tree from the recorded commit when needed.
    """
    whole = reference.workspace_state_ref
    document = strict_json_loads(read_nonempty_reference(
        DocumentRef(ref=whole.manifest_ref, sha256=whole.manifest_sha256), read_document))
    require_nonempty_target(document, "git_operation.state_ref")
    repositories = document.get("repositories") if isinstance(document, Mapping) else None
    if not isinstance(repositories, list):
        raise ValueError("git_operation.state_ref: saved document has no repository entries")
    selected = next((item for item in repositories
                     if isinstance(item, Mapping) and item.get("repo_id") == reference.repo_id), None)
    if selected is None:
        raise ValueError(f"git_operation.state_ref: referenced repo is missing: {reference.repo_id}")
    git = selected.get("git")
    if not isinstance(git, Mapping) or not git:
        raise ValueError("git_operation.state_ref: referenced Git identity is empty")
    commit = git.get("head_commit_sha")
    if not isinstance(commit, str) or not commit.strip():
        raise ValueError("git_operation.state_ref: referenced commit identity is empty")
    tree = git.get("tree_sha")
    history = git.get("history")
    return ResolvedGitState(
        reference=reference, head_commit_sha=commit,
        tree_sha=tree if isinstance(tree, str) and tree.strip() else None,
        history=history if isinstance(history, Mapping) else None,
    )


def validate_git_operation_request(
    request: GitOperationRequestBase, *, read_document: DocumentReader,
) -> None:
    """Require every cited Git identity to exist and be nonempty.

    No current-state, latest-state, source-set, tree-difference or adjacency
    comparisons are made. Several merge sources may identify the same commit.
    """
    if isinstance(request, GitHistoricalOperationRequest):
        resolve_git_state(request.before_state_ref, read_document=read_document)
    if isinstance(request, GitResetRequest):
        resolve_git_state(request.target_state_ref, read_document=read_document)
    elif isinstance(request, GitMergeRequest):
        # Current HEAD is observed by stage after automatic checkpointing and
        # any preceding requests; it has no agent-supplied historical selector.
        for source in request.source_state_refs:
            resolve_git_state(source, read_document=read_document)


def validate_git_operation_followup(
    followup: GitOperationFollowup, *, known_requests: set[tuple[str, int]],
    read_document: DocumentReader,
) -> None:
    """Check only the original request identity and nonempty evidence.

    This does not certify scientific success or change the Git receipt. Stage
    reports an unusable followup and retains the pending request independently
    of the worker's other results.
    """
    if (followup.attempt_id, followup.request_index) not in known_requests:
        raise ValueError("Git followup must identify an existing historical request.")
    if followup.status == "resolved" and not followup.evidence_refs:
        raise ValueError("A resolved Git followup needs a nonempty evidence reference.")
    for reference in followup.evidence_refs:
        read_nonempty_reference(reference, read_document)


__all__ = ["ResolvedGitState", "resolve_git_state", "validate_git_operation_request",
           "validate_git_operation_followup"]
