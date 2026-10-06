"""Shared workspace identity and immutable state references.

建议放置于 src/contracts/models/workspace.py，供 env-building、
baseline-reproduction 及后续执行阶段共同引用。

WorkspaceRef 标识持续使用的可写工作区；WorkspaceStateRef 标识该工作区
某次已记录的固定状态。前者不会随安装、修复或实验执行而换 ID，后者在
被跟踪内容变化后需要生成新的记录，旧状态及其 manifest 不可覆盖。

所有 ID、来源绑定、路径及哈希由 stage/runtime 提供，agent 原样引用。
本文件仅声明结构，不创建目录、复制源码、读取 manifest 或判断环境可用。
协议版本由使用这些引用的顶层 input/result/report 记录。

独立的 semantic validation 与 workspace 管理模块后续负责：
- 来源 ID、commit、snapshot 与固定上游 manifest 一致。
- 工作区位置与源 snapshot、ALE-factory 开发仓库分离；复制出的可写
  文件不能通过链接等方式修改来源。引用字符串本身不证明隔离已实现。
- 同一 workspace_id 的来源与创建血缘保持一致；位置迁移由 runtime
  显式登记，不按目录名、workflow_id 或 agent 输出重新猜测身份。
- parent_state_ref 指向创建时实际使用的另一工作区状态，不能自指或形成环；
  父状态的原始 source_id/commit 与子工作区的来源一致。
- state manifest 的文件哈希、所属 workspace/state 及其材料引用真实一致；
  哈希只绑定 manifest 字节，不替代被引用文件的存在性和内容校验。

同一工作区连续执行时，在阶段结果中分别保存 input_state_ref 和
output_state_ref；不要把 WorkspaceRef.parent_state_ref 改成上一次状态。
工作区创建失败、未知状态、构建成功与否，均由对应执行结果另行表达。
"""

from __future__ import annotations

from pydantic import Field

from .quality_suitability_triage.common import (
    ContractModel,
    GitCommitSha,
    NonEmptyStr,
    Sha256,
)


class WorkspaceStateRef(ContractModel):
    """绑定一份不可变的工作区状态 manifest；不是进程或容器快照。

    (workspace_id, state_id) 共同定位一条状态记录。manifest 应说明实际
    记录了哪些代码变更、环境信息和产物，以及对应内容或重建材料的引用。
    其具体结构另行定义；本引用不保证整个工作区都已备份或能够完整恢复。
    """

    workspace_id: NonEmptyStr = Field(
        description="该状态所属的工作区 ID；引用父状态时填写父工作区 ID。",
    )
    state_id: NonEmptyStr = Field(
        description="由 runtime 生成、在所属工作区内唯一的状态 ID；已有记录不得覆盖。",
    )
    manifest_ref: NonEmptyStr = Field(
        description="固定状态 manifest 的可解析位置；不能指向不断覆盖的当前状态文件。",
    )
    manifest_sha256: Sha256 = Field(
        description="runtime 对该 manifest 实际文件字节计算的 SHA-256；不是整个工作区的哈希。",
    )


class WorkspaceRef(ContractModel):
    """一个独立可写工作区的身份、原始来源和创建血缘。

    workspace_ref 定位工作区根，例如 workspaces/<workspace_id>/，并非
    其中的 repo/ 子目录。实际命令的 cwd、解释器和环境入口由执行输入或
    构建结果单独提供。相对引用按调用方固定的基准解析，不依赖进程 cwd。

    首次从 source snapshot 创建时，parent_state_ref 显式为 null。
    从已记录状态派生副本时，分配新的 workspace_id 并填写父状态引用；
    source_* 仍追溯最初的仓库来源，而非用父工作区替换来源 snapshot。
    """

    workspace_id: NonEmptyStr = Field(
        description="stage/runtime 为工作区分配的稳定唯一 ID；跨阶段沿用，独立副本使用新 ID。",
    )
    workspace_ref: NonEmptyStr = Field(
        description="工作区根目录的绝对路径或调用方可解析引用；不是源 snapshot 或命令 cwd。",
    )
    source_id: NonEmptyStr = Field(
        description="沿用原始 RepoManifest.repo_identity.source_id，不根据目录名重新生成。",
    )
    source_commit_sha: GitCommitSha = Field(
        description="原始 RepoManifest.commit_sha；工作区内的修复或新提交不改写这个来源版本。",
    )
    source_snapshot_ref: NonEmptyStr = Field(
        description="沿用原始 RepoManifest.snapshot_ref，始终指向作为来源的固定源码快照。",
    )
    parent_state_ref: WorkspaceStateRef | None = Field(
        description=(
            "工作区创建时使用的父状态；直接从源码快照创建时必须显式为 null。"
            "null 不表示父状态未知；有派生关系但尚未解析时应先报告准备缺口。"
        ),
    )


__all__ = ["WorkspaceStateRef", "WorkspaceRef"]
