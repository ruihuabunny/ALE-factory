"""Minimal immutable manifests for workspace states and selected directories.

依赖方向：执行结果 -> WorkspaceStateRef -> WorkspaceStateManifest -> 材料。
运行命令、cwd、环境入口、时间、退出码、stdout/stderr、bug report、校验与
修复记录仍由 execution_log_ref、validation_ref、diagnostics、issues 和
changes 承接。执行记录关联 input/output_state_ref；本 manifest 不反向引用
包含自身状态引用的报告、日志索引或环境报告，避免文件哈希的循环依赖。

本模块只声明字段、类型、基础约束和语义约定。Git 操作、文件读取/写入、
哈希采集、恢复、锁及 registry 登记属于 storage / integrations / runtime；
跨字段、路径、来源与材料核验属于独立的 contracts/validation。

后续 validator/runtime 应核验：
1. (workspace_id, state_id) 与 WorkspaceStateRef 一致；manifest_sha256 由
   外层引用绑定本文件的最终字节，本文件不包含自己的哈希或自己的 StateRef。
2. workspace_id 解析到已登记 WorkspaceRef；workflow、完整 repo 目录和创建时 parent_state_ref
   沿用该登记，不因新 HEAD 或连续执行而改写，也不以 fork 替代原始来源。
3. 采集期间暂停该 workspace 的写入者；材料固定后再发布 manifest 与状态引用。
   captured_at 来自 runtime；仅记录时间或 Git HEAD 不证明已完成一致采集。
4. 所有 DocumentRef 绑定实际不可变字节；复核其引用的文件和 Git 对象。
   Git 对象保留方式、patch 基准及额外文件版本须与本次采集相符。
5. 相对路径使用 POSIX 分隔符，不含绝对路径、反斜杠或 '.'/'..' 路径分量；
   仅目录根 root_path='.' 表示 workspace 根。验证重名、祖先冲突、链接越界
   和实际文件类型；路径字符串与 content hash 本身不建立文件系统隔离。
6. null / [] 不自动表示完整、可恢复或环境 ready；应保留已知采集缺口。
   同一 HEAD 可以对应不同环境/产物状态，不能用任一 repo 的 HEAD 代替整体 state_id。

这是一份已捕获材料的记录，不是进程、容器或整台机器的快照。schema 通过
只说明结构可解析；恢复及实验复现是否成功仍需真实执行和独立核验。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StringConstraints

from ..quality_suitability_triage.common import (
    ContractModel,
    GitCommitSha,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceStateRef


# 文件名和符号链接目标可以包含有意义的空白；不沿用基础模型的自动 strip。
# 相对路径/链接可恢复性由独立 validator 核验，contract 不访问文件系统。
ManifestPath = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]
PermissionBits = Annotated[int, Field(strict=True, ge=0, le=0o777)]


class DirectoryEntry(ContractModel):
    """目录 manifest 中一个已实际保存或已记录的条目。

    kind=file：content_ref 指向不可变文件字节；mode 保存普通 rwx 权限位；
    symlink_target=null。空文件也有真实字节哈希，不能用 null 表示。
    kind=directory：content_ref=null，mode 保存目录 rwx 权限位，
    symlink_target=null；可显式保留空目录。文件的祖先目录可隐式创建，
    需要保留祖先权限时必须显式列出该目录。
    kind=symlink：symlink_target 原样保存链接文本，content_ref/mode=null；
    不解引用为目标文件，不自动保存目标内容，恢复时须核验授权与目标范围。

    文件和目录的 mode 未能采集时允许 null，但必须在 capture_gaps 说明。
    未取得文件字节的条目不以 content_ref=null 冒充已保存文件，而是在
    capture_gaps 记录。交叉字段组合由独立 semantic validation 检查。
    此版本不保存 owner、ACL、xattrs、特殊权限位、设备节点或硬链接关系；
    任务依赖这些属性时应保留缺口，不能宣称完整恢复。
    """

    path: ManifestPath = Field(description="相对于 DirectoryManifest.root_path 的唯一 POSIX 路径；不为 '.'，不发生静默规范化。")
    kind: Literal["file", "directory", "symlink"]
    content_ref: DocumentRef | None = Field(description="file 的实际固定字节及 SHA-256；directory/symlink 为 null。")
    mode: PermissionBits | None = Field(description="实际观察的普通权限位整数，如 420=0644、493=0755；symlink 为 null，其他缺失须说明。")
    symlink_target: ManifestPath | None = Field(description="symlink 的原始目标文本，可为相对或绝对；其他类型为 null。保存文本不授权按该链接访问。")


class DirectoryManifest(ContractModel):
    """选定目录材料的固定清单，可供状态和 ReproductionArtifact 共同使用。

    root_path 相对于对应 workspace 根，entries.path 相对于 root_path。
    用作 WorkspaceStateManifest.files_manifest_ref 时 root_path 必须为 '.'，
    因而 entries.path 直接表示 workspace 相对路径，如 repos/repo_a/check_result.py
    或 outputs/metrics.json。用作目录产物时可设 root_path='outputs'。

    entries 精确描述已捕获集合；不承诺列出该目录全部文件。未列出的路径
    不表示不存在或需要删除。这不是相对于上一状态的目录增量：每次列出
    本版本实际保留的全部选中条目，未改变的内容可复用相同 DocumentRef。
    恢复器不能把此清单当作删除其他工作区文件的指令。

    capture_gaps 描述已知缺失、主动排除及其影响；如仅保存输出文件而未
    备份依赖缓存，应明确范围。内容 hash 只证明字节绑定，不证明科学验收。
    """

    schema_version: Literal["0.2"] = "0.2"
    root_path: ManifestPath = Field(description="材料目录相对于 workspace 根的路径；'.' 表示 workspace 根，不依赖进程 cwd。")
    entries: list[DirectoryEntry] = Field(description="本版本实际捕获的条目；路径唯一。[] 表示没有捕获条目，不证明原目录为空。")
    omitted_paths: dict[ManifestPath, NonEmptyStr] = Field(
        description="已观察但未保存的路径/目录及明确原因，路径相对于 root_path；目录项覆盖其子树，与已保存 entries 不重叠。{} 不表示扫描完整。",
    )
    capture_gaps: list[NonEmptyStr] = Field(description="已知缺失、排除范围、未采集属性及恢复限制；无已知缺口时显式 []。")


class GitHistoryRef(ContractModel):
    """保存实际 commit/tree/blob 对象及其可达历史的两种最小方式。

    kind=repository：repository_ref 指向 runtime 登记的持久 Git 对象存储，
    retained_ref 是其中为该状态保留、不可移动/删除的 ref，直接解析到所记录
    head_commit_sha；bundle_ref=null。普通可移动的工作分支、远端 URL 或
    git log 文本本身不能证明历史对象已保留。存储可共享，无需每状态复制仓库。
    kind=bundle：bundle_ref 指向实际保存的自包含 Git bundle，覆盖所记录
    HEAD 及其可达历史；repository_ref/retained_ref=null。此最小版本不使用
    带外部前置对象依赖的增量 bundle，避免增加依赖链 contract。

    不保证包含所有分支/reflog、索引或工作区文件。submodule 的独立对象库、
    LFS 实体和外部数据不因当前 repo 历史存在而自动可用；需另存材料或记录缺口。
    历史引用由 runtime 登记并核验，agent 不生成虚构的仓库、ref 或 bundle。
    """

    kind: Literal["repository", "bundle"]
    repository_ref: NonEmptyStr | None = Field(description="repository 模式的已登记 Git 对象存储；bundle 模式为 null。")
    retained_ref: NonEmptyStr | None = Field(description="repository 模式为此状态保留的固定 Git ref；bundle 模式为 null。")
    bundle_ref: DocumentRef | None = Field(description="bundle 模式的自包含归档及实际字节哈希；repository 模式为 null。")


class GitIgnoreSource(ContractModel):
    """采集当前 repo 文件分类时实际生效的一份忽略规则及其原始字节。

    gitignore 的 location 是 repo 相对路径（含各层 .gitignore）；其他类型
    保存实际配置来源/命令参数位置。content_ref 固定实际规则字节，保留顺序、
    注释、转义与否定模式；不能只保存规则文件名或重新格式化后的模式摘要。
    缺失/不可读来源不伪造条目，inventory 标记 partial/unknown 并保留缺口。
    .gitignore 中的规则不使已跟踪文件自动退出 Git；ignored 也不等于允许丢弃。
    外部规则作为证据保存，不授权修改全局配置或向恢复工作区的 .git 写入文件。
    """

    kind: Literal["gitignore", "info_exclude", "global_excludes", "command_line"]
    location: ManifestPath = Field(description="原始规则来源位置；gitignore 类型使用 repo 相对路径，其他类型可为实际外部路径或参数位置。")
    content_ref: DocumentRef = Field(description="实际生效规则原字节的固定副本；命令行规则保存原参数及顺序的记录。")


class GitFileInventory(ContractModel):
    """runtime 在同一次状态采集中取得的当前 repo 文件分类清单。

    所有 paths 使用 repo 相对路径。采集范围排除 repo 根的 .venv 和 build.env-runtime 整个目录；
    不枚举环境包文件，不以清单相等推断环境未变化。其余范围逐文件记录，
    不用折叠目录冒充完整枚举；实际范围与命令保存在 evidence_ref。
    untracked_paths 专指未被忽略的未跟踪文件；ignored_paths 为被忽略的
    未跟踪文件，两者互斥。扫描要显式考虑 .gitignore、info/exclude、全局
    excludes 及所使用命令的额外规则，并保存实际生效规则版本。
    git status 仅观察 tracked 变化，untracked/ignored 通过上述范围内的清单
    单独记录。区分 staged 与 unstaged；HEAD-relative 净差异仍需
    git diff HEAD，不能把任一位置的 D 标记直接当作最终删除。必要时使用
    带 NUL 分隔的 git ls-files --others --exclude-standard -z 与
    git ls-files --others --ignored --exclude-standard -z 收集两类路径；
    不解析人读输出，不因存在空格/换行而拆错路径，不把命令失败当空列表。

    deleted_tracked_paths 是相对于记录的 HEAD、最终 tracked diff 中的删除
    端点，包含 staged/unstaged 删除，重命名按旧路径删除和新路径增加理解。
    git rm --cached 后原文件可能仍以 untracked/ignored 存在，因此删除列表
    可与这两类路径重叠：Git patch 删除 tracked 版本，额外材料恢复现存版本。
    它不表示对应磁盘路径必定不存在，也不代替额外文件的 WorkspacePathDeletion。

    complete 指上述采集范围的分类与规则来源已完整采集，capture_gaps=[]；
    排除上述环境目录是固定范围，不要求降为 partial，也不证明环境 ready 或依赖未变。
    partial/unknown 必须有缺口，unknown 的路径及规则列表为空。已取得的分类
    使用 evidence_ref 保留原始机器输出、命令/cwd/退出信息；扫描工具的执行
    记录不得反向嵌入当前 state hash。完整分类不等于所有内容已备份。
    """

    status: Literal["complete", "partial", "unknown"]
    untracked_paths: list[ManifestPath]
    ignored_paths: list[ManifestPath]
    deleted_tracked_paths: list[ManifestPath]
    ignore_sources: list[GitIgnoreSource]
    evidence_ref: DocumentRef | None = Field(description="实际文件分类和生效规则采集过程的固定原始记录；未取得时 null 并保留缺口。")
    capture_gaps: list[NonEmptyStr]


class GitStateManifest(ContractModel):
    """当前 repo 在采集时的 HEAD、已跟踪内容差异及真实历史引用。

    head_commit_sha 是当前 HEAD；原始 commit_sha 仍在 WorkspaceRef.repositories 的对应 repo 登记。
    diff_ref 以该 HEAD 为基准保存已跟踪文件最终工作区内容的可应用 patch，
    包含新增到索引的文件、修改、删除、类型/执行位变化及二进制改动；须关闭
    external diff/textconv，不能把人读摘要当恢复 patch。它不保存暂存区与
    工作区的分别状态、冲突索引或中途编辑顺序。

    tracked_changes=clean：已核对该范围与 HEAD 无差异，diff_ref=null。
    tracked_changes=modified：已观察到差异；正常采集应有完整 diff_ref；
    未能保存时允许 null，但 WorkspaceStateManifest.capture_gaps 必须说明。
    tracked_changes=unknown：未完成核对/无法形成一致差异，diff_ref=null，
    保留缺口；不能把 diff 命令失败视为空 patch 或 clean。

    未跟踪/被忽略的新代码与必要输出通过 files_manifest_ref 保存，不能仅
    凭 clean 宣称整个 workspace 无变化。该附加清单不得静默覆盖 HEAD+patch
    已定义的当前 repo 内容；交集与内容一致性由 validator 核验。
    Git filters、submodule、LFS 或其他机制影响恢复时，需额外材料或明确缺口。
    """

    repo_path: ManifestPath = Field(description="当前 Git 仓库相对于 workspace 根的路径，如 repos/repo_a；必须匹配所属 repo_id 的登记路径，不等同于 workspace 根。")
    head_commit_sha: GitCommitSha = Field(description="runtime 实际观察的当前完整 HEAD SHA；不改写原始来源 SHA。")
    tree_sha: GitCommitSha | None = Field(default=None, description="runtime 观察的 HEAD 文件树；只读调用的 checkpoint 可有不同 commit 而文件树相同。旧记录可为 null。")
    history: GitHistoryRef | None = Field(description="已保留的 Git 对象和历史；未形成真实引用时 null，并在状态 capture_gaps 说明。")
    tracked_changes: Literal["clean", "modified", "unknown"] = Field(description="当前 repo 已跟踪工作区内容相对于所记录 HEAD 的采集状态，不包含未跟踪文件/环境。")
    diff_ref: DocumentRef | None = Field(description="以 head_commit_sha 为基准的固定可应用 patch 及字节哈希；null 的含义由 tracked_changes 与 capture_gaps 限定。")
    file_inventory: GitFileInventory | None = Field(description="实际 untracked/ignored/删除项及 ignore 规则清单；未采集时 null，在状态 capture_gaps 说明。")


class WorkspacePathDeletion(ContractModel):
    """相对于一份已保存状态，额外材料路径确实消失的事实记录。

    path 是 workspace 相对路径；previous_state_ref 必须能定位先前实际存在
    的条目，evidence_ref 保存实际删除/前后核验记录。不得仅因清单不再列出、
    被 gitignore 隐藏或选择范围改变就推断删除；引用的旧材料仍保持不可变。
    本列表记录终态缺失，不记录已删除后又重建同路径的中间事件；后者进执行日志。
    不重复记录已由 tracked patch 表达的删除。恢复器须核对基准版本和授权范围，
    不能直接把本字段变成任意 rm/rmtree 指令，更不能清理 snapshot 或 .git。
    """

    path: ManifestPath
    previous_state_ref: WorkspaceStateRef
    evidence_ref: DocumentRef


class RepositoryStateManifest(ContractModel):
    """整体 workspace 状态中的一个登记 repo；即使准备失败也保留条目。

    repo_id 在同一 WorkspaceStateManifest.repositories 中唯一，按外层
    workspace_id 对应 WorkspaceRef 的完整目录解析来源版本和 repo_path。
    git.repo_path 必须匹配该登记，history、patch、ignore 规则不能串 repo。
    环境 manifest 属于当前 repo 的 .venv/运行环境，不是共享安装环境。
    它是保存的环境记录，不是 .venv/build.env-runtime 文件树快照；允许后续加装/升级 package。
    worker 与 stage 的记录可不同，只要求各自引用存在且非空。环境是否可用
    由所需运行检查说明，Git capture 不证明包集合相等或科学验收通过。
    额外文件统一进入外层 files_manifest_ref，以完整 workspace 相对路径消歧。
    """

    repo_id: NonEmptyStr
    git: GitStateManifest | None = Field(description="该 repo 实际 Git 状态；未 clone 或采集失败时 null，并明确 capture_gaps。")
    environment_manifest_ref: DocumentRef | None = Field(description="该 repo 实际保存的环境材料清单及哈希；未取得时 null，不代表 ready；不反向引用包含本状态的结果。")
    capture_gaps: list[NonEmptyStr] = Field(description="该 repo 的 Git、环境或必要材料采集缺口；缺失 repo 仍保留条目和原因。")


class WorkspaceStateManifest(ContractModel):
    """一次整体 workflow workspace 采集，包含全部 repo 和共享材料。

    repositories 必须恰好覆盖 WorkspaceRef.repositories，不因 clone/采集
    失败遗漏 repo。各 repo 的 HEAD、历史、patch、ignore、环境分别保存；
    共享文件和各 repo 额外文件由同一 files_manifest_ref 以 workspace 相对
    路径绑定。未改变 repo 的材料可复用，但整体修改产生新的 state_id。

    runtime 必须在一致采集边界暂停或协调全部相关写入者；不能把不同时间
    的局部观察直接拼成同一时刻完整状态。局部或失败采集如实保留缺口。
    manifest 不含自身 hash，也不引用反向含本状态 hash 的结果/报告。
    capture_gaps=[] 不证明全盘备份、可恢复、环境 ready 或科学验收通过。
    """

    schema_version: Literal["0.3"] = "0.3"
    workspace_id: NonEmptyStr = Field(description="实际登记的共享 workflow workspace ID，与外层引用一致。")
    state_id: NonEmptyStr = Field(description="整个 workspace 的本次固定状态 ID，旧 manifest 不覆盖。")
    captured_at: AwareDatetime = Field(description="runtime 完成本次一致采集的带时区时间；不由 agent 估计。")
    repositories: list[RepositoryStateManifest] = Field(min_length=1, description="所有登记 repo 的状态条目；repo_id 唯一并完整覆盖目录，未取得材料也保留缺口条目。")
    files_manifest_ref: DocumentRef | None = Field(description="已保存的 repo 额外文件及共享材料的固定 DirectoryManifest，root_path='.'，路径相对于整个 workspace；未取得时 null。")
    deleted_paths: list[WorkspacePathDeletion] = Field(description="额外材料的已证实删除，使用完整 workspace 相对路径；各 repo 的 tracked 删除由其 Git patch 表达，旧材料不覆盖。")
    capture_gaps: list[NonEmptyStr] = Field(description="整体采集边界、共享材料及各 repo 中影响恢复的已知缺口；不把未采集 repo 当 clean。")


__all__ = [
    "ManifestPath", "PermissionBits", "DirectoryEntry", "DirectoryManifest",
    "GitHistoryRef", "GitIgnoreSource", "GitFileInventory", "GitStateManifest",
    "WorkspacePathDeletion", "RepositoryStateManifest", "WorkspaceStateManifest",
]
