"""Agent requests and stage receipts for Git operations between attempts.

Requests identify saved Git states; they do not assert that a historical source
equals the current HEAD. The stage preserves the ended attempt before executing
the requested operations and records their actual outcomes separately.
"""
from __future__ import annotations

from typing import Literal

from pydantic import Field, RootModel

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import RepositoryStateRef


class GitOperationRequestBase(ContractModel):
    """Marker for request-specific reference validation."""


class GitHistoricalOperationRequest(GitOperationRequestBase):
    before_state_ref: RepositoryStateRef = Field(
        description="已保存的操作前来源；repo_id 选择要操作的 repo。可引用较早存在且非空的 Git 身份，不要求等于当前 HEAD、最新 checkpoint 或 attempt 输入。实际操作前状态由 stage 另行记录。",
    )

    @property
    def repo_id(self) -> str:
        return self.before_state_ref.repo_id


class GitCommitRequest(GitHistoricalOperationRequest):
    operation: Literal["commit"]
    message: NonEmptyStr | None = Field(default=None, description="本地 commit 的说明；null 时由 stage 生成。")


class GitResetRequest(GitHistoricalOperationRequest):
    operation: Literal["reset"]
    target_state_ref: RepositoryStateRef = Field(description="请求恢复的已保存 Git 身份；stage 先保存本轮真实终态，再执行 reset。Git 操作不声明恢复未收录文件或整个环境。")


class GitMergeRequest(GitOperationRequestBase):
    """Merge historical sources into the selected repo's execution-time HEAD.

    Stage first checkpoints the ended attempt automatically. If earlier requests
    move HEAD, their actual result is the target of this merge. The agent does
    not supply a current-state reference or request another commit for merging.
    """

    operation: Literal["merge"]
    repo_id: NonEmptyStr = Field(description="执行 merge 的 repo；目标固定为该请求执行时的当前 HEAD。stage 已自动保存 attempt checkpoint；若前序请求改变 HEAD，则使用前序操作后的 HEAD。agent 不填写当前状态 ref，也不必额外提交 commit request。")
    source_state_refs: list[RepositoryStateRef] = Field(
        min_length=1, description="要合入当前 HEAD 的一个或多个已保存历史 Git 身份；只列历史来源，不列尚未生成的本轮终态。不要求最新、相邻、不同 tree 或出现在内联 history 中。",
    )
    message: NonEmptyStr | None = Field(default=None, description="本地 merge commit 的说明；null 时由 stage 生成。")


# A plain union exports nested anyOf, which Codex Structured Outputs supports.
# Field(discriminator="operation") would emit unsupported oneOf/discriminator.
# The required, distinct operation Literals keep these branches mutually exclusive;
# each request still validates against its operation-specific fields.
GitOperationRequest = GitCommitRequest | GitResetRequest | GitMergeRequest


class GitOperationRequestDocument(RootModel[GitOperationRequest]):
    """Standalone schema for the same request union embedded in an attempt."""


class GitOperationResult(ContractModel):
    """Stage-written observation, separate from the agent's requested action."""

    request_index: int = Field(ge=0, description="原 attempt.git_operation_requests 中从 0 开始的位置。")
    request: GitOperationRequest
    status: Literal["completed", "failed"] = Field(description="实际执行结果；合法 no-op 可为 completed，不代表科学验收通过。")
    input_commit_sha: NonEmptyStr | None = None
    output_commit_sha: NonEmptyStr | None = None
    input_tree_sha: NonEmptyStr | None = None
    output_tree_sha: NonEmptyStr | None = None
    parent_commit_shas: list[NonEmptyStr] = Field(default_factory=list, description="输出 commit 的实际 parent 列表；未取得时 []。")
    record_ref: DocumentRef | None = Field(default=None, description="stage 保存的完整命令、输出、冲突、恢复/回滚事实与 checkpoint 记录；未取得时 null。")
    error: NonEmptyStr | None = None


class GitOperationFollowup(ContractModel):
    """Worker disposition of a previous request; never rewrites its receipt."""

    attempt_id: NonEmptyStr = Field(description="原 Git request 所属的历史 attempt_id，取自 pending_operations 或 operation_history。")
    request_index: int = Field(ge=0, description="原 attempt.git_operation_requests 中从 0 开始的位置。")
    status: Literal["pending", "resolved", "withdrawn"] = Field(
        description="pending：保留待办并说明下一步；resolved：已按实际证据处理；withdrawn：说明为何撤回原意图。均不改写原 Git 执行状态，不触发自动重试。",
    )
    note: NonEmptyStr = Field(description="具体处理依据或后续动作。重新提交 request 本身不代表旧问题已解决，须等待实际回执再确认。")
    evidence_refs: list[DocumentRef] = Field(default_factory=list,
        description="处理依据的已有非空记录；resolved 至少引用一项实际回执、检查或修复记录。withdrawn/pending 可为空。")


__all__ = [
    "GitOperationRequestBase", "GitHistoricalOperationRequest", "GitCommitRequest", "GitResetRequest", "GitMergeRequest",
    "GitOperationRequest", "GitOperationRequestDocument", "GitOperationResult", "GitOperationFollowup",
]
