"""One workflow workspace, explicit repo mounts and immutable states.

一个 workflow 执行实例对应一个持续使用的 workspace；其中可以有多个 repo，
每个 repo 有独立 Git 历史及自己的 .venv。论文与 repo 为多对多关系。
WorkflowRef -> WorkspaceRef -> WorkspaceRepositoryRef。
WorkspaceStateRef 定位整个 workspace 的一次固定采集；RepositoryStateRef
通过 repo_id 定位其中一个 repo。修改 repo 或共享材料后生成新 state_id；
未改变 repo 的材料可以复用，不能通过 workspace_id 推断唯一 repo。

本模块只声明 contract。workflow/repo/论文绑定、路径范围与唯一性、状态覆盖、
来源血缘及真实字节核验由独立 validation 执行；runtime 负责采集和持久化。
旧 workspace.source_* 单 repo 结构不得静默解释成 workflow workspace。

所有身份、来源、路径和哈希由 stage/runtime 绑定，agent 原样引用。
workspace 与各来源 snapshot、paper2ale-anon 控制仓库隔离；不能通过硬链接、
符号链接或重叠目录修改来源。各 repo_path 互不重叠，且全部位于同一根内。
同一 workspace_id 的 workflow、repo 目录及创建血缘保持固定，位置迁移须
显式登记；parent_state_ref 不能自指或成环，派生时逐 repo 核对来源身份。
引用和哈希只绑定已保存的 manifest 字节，不能替代材料存在性、真实内容或
恢复检查。状态不是进程/容器快照，也不承诺完整备份；缺口由 manifest 保留。
同一执行实例跨 attempt 沿用 workspace；显式派生副本属于新的执行实例，
不能在一个执行实例中为各 repo 分配不同 workspace。
"""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StringConstraints

from .quality_suitability_triage.common import ContractModel, GitCommitSha, NonEmptyStr, Sha256
from .reproducibility_analysis.common import DocumentRef


class WorkflowRef(ContractModel):
    """固定 workflow 定义及论文范围；局部 ID 在 definition_ref 内解析。"""

    workflow_id: NonEmptyStr = Field(description="固定定义中的 workflow ID；不能凭不同报告中同名 workflow_1 合并工作区。")
    definition_ref: DocumentRef = Field(description="包含该 workflow 定义及完整论文范围的固定输入/报告/清单及实际哈希；不指向运行中改写的结果。")
    paper_ids: list[NonEmptyStr] = Field(description="该 workflow 的全部论文 ID，在 definition_ref 命名空间内唯一；支持多篇，[] 表示未绑定论文。")


class RepositorySourceRef(ContractModel):
    """一个固定 repo 来源版本；工作区修复不改写原始三元组。"""

    source_id: NonEmptyStr = Field(description="原 RepoManifest.repo_identity.source_id，不由 workflow、论文或目录名重新生成。")
    commit_sha: GitCommitSha = Field(description="固定来源的原始完整 commit SHA；各 repo 分别绑定，不借用主 repo 版本。")
    snapshot_ref: NonEmptyStr = Field(description="该 repo 版本的只读源码快照或可解析引用，不能作为执行写入目标。")


class WorkspaceRepositoryRef(RepositorySourceRef):
    """workspace 内一个 repo 的固定身份、来源和计划位置。

    repo_id 在所属 workflow/workspace 内唯一；repo_path 相对于 workspace
    根，规范布局为 repos/<repo_id>，其 venv 为 <repo_path>/.venv。
    条目可以在 clone 前冻结，不证明目录或环境已准备完成。每个 repo/版本
    在固定目录中登记一次，可被多篇论文、多条 sequence 共同使用。
    """

    repo_id: NonEmptyStr = Field(description="workflow 内固定 repo 实例 ID；与 workspace_id、paper_id、source_id 分开。")
    repo_path: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)] = Field(description="相对于 workspace 根的唯一 POSIX repo 目录，如 repos/repo_a；禁止绝对路径、点路径、祖先重叠和静默规范化，由独立 validator 核验。")
    paper_ids: list[NonEmptyStr] = Field(description="该 repo 关联的全部 workflow 论文 ID；可一 repo 对多 paper，辅助 repo 可为 []；不强制论文与 repo 一一对应。")


class WorkspaceStateRef(ContractModel):
    """整个 workflow workspace 的固定状态，不等同于单个 repo HEAD。"""

    workspace_id: NonEmptyStr = Field(description="状态所属的 workflow workspace ID；派生来源保留原 workspace ID。")
    state_id: NonEmptyStr = Field(description="runtime 分配、在该 workspace 内唯一且不可覆盖的采集 ID；多 repo 一致采集共享此 ID。")
    manifest_ref: NonEmptyStr = Field(description="固定 WorkspaceStateManifest 的位置；其中列出全部登记 repo 及实际采集缺口。")
    manifest_sha256: Sha256 = Field(description="整体 manifest 最终实际字节的 SHA-256；不是任一 repo 或整个文件系统的 hash。")


class RepositoryStateRef(ContractModel):
    """一个整体状态中的 repo 条目，不创建独立 repo workspace。

    validator 按 (workspace_state_ref, repo_id) 定位 manifest.repositories
    中唯一条目，并核对该状态对应 WorkspaceRef 的固定 repo 登记。
    同一整体状态下各 repo 通过 repo_id 区分；引用存在不代表材料完整。
    """

    workspace_state_ref: WorkspaceStateRef
    repo_id: NonEmptyStr = Field(description="所引用整体状态中实际登记的 repo_id。")


class WorkspaceRef(ContractModel):
    """一个 workflow 执行实例的共享根及完整 repo 目录。

    跨轮保持 workspace_id；一个 workspace 只能绑定一个固定 workflow。
    内部各 repo 共享此身份，各自使用登记路径、Git 和 .venv。不能因某个
    repo clone 失败删除其固定目录条目，准备结果另行保留缺口。
    parent_state_ref 只记录创建时实际使用的整体父状态，不改成上轮状态。
    """

    workspace_id: NonEmptyStr = Field(description="runtime 分配的 workflow workspace 稳定 ID；跨轮不变，独立派生副本使用新 ID。")
    workspace_ref: NonEmptyStr = Field(description="共享根目录绝对路径或可解析引用，如 workspaces/<workspace_id>；不是其中任一 repo 目录。")
    workflow: WorkflowRef = Field(description="此 workspace 唯一所属的固定 workflow 及论文范围。")
    repositories: list[WorkspaceRepositoryRef] = Field(min_length=1, description="workflow 必需的完整 repo 目录，repo_id 唯一；各自路径独立但全部位于同一 workspace 根。")
    parent_state_ref: WorkspaceStateRef | None = Field(description="创建时实际采用的整体父状态；直接从各 repo 源码快照创建时显式 null，null 不表示血缘未知；派生关系逐 repo 核验，不自指或成环。")


__all__ = [
    "WorkflowRef", "RepositorySourceRef", "WorkspaceRepositoryRef",
    "WorkspaceRef", "WorkspaceStateRef", "RepositoryStateRef",
]

