"""Environment build reports passed directly to baseline reproduction.

一份 EnvBuildResult 对应一次单 repo 构建调用。stage 接收报告后直接交接给
router/worker，不另设 report_validation，不重查 venv、包清单、环境身份、
readiness 覆盖矩阵或历史环境一致性。声明的 ID/文件引用只需存在且非空；
不比较 SHA 或复制元数据。执行日志保留真实运行结果，报告接收不代表科学验收。
环境安装体及过大的生成数据、结果/cache 可被 ignored；复现实验的源码、
脚本、配置、checker 和测试绝对不能写入 ignored 路径。ignored 不参与采集或校验。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import (
    CheckResult,
    ContractModel,
    EvidenceRef,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkflowRef, WorkspaceRef, WorkspaceStateRef, RepositoryStateRef
from .env_inspection import EnvInspectionScope, EnvRepositoryRef, SequenceRepositoryBinding


EnvBuildExecutionStatus = Literal["completed", "failed", "timed_out", "cancelled", "blocked"]
EnvReadinessStatus = Literal["ready", "not_ready", "unknown"]
EnvBuildCheckKind = Literal[
    "runtime", "dependency", "compilation", "data_access", "entrypoint",
    "smoke_test", "rebuild", "other",
]
EnvBuildChangeKind = Literal[
    "dependency_adjustment", "build_configuration", "compatibility_patch",
    "method_or_protocol_change", "other",
]


class EnvRuntimeEntrypoint(ContractModel):
    """已定位的运行入口，使后续执行明确使用实际构建的环境。

    argv_prefix 是实际参数数组，例如 ['/abs/workspace/repos/repo_a/.venv/bin/python']，或
    ['conda', 'run', '--prefix', '/abs/env', 'python']。调用方在数组末尾
    附加脚本与参数；不对数组元素再次进行 shell 展开。需要的环境配置
    由 BuiltEnvironment.manifest_ref 记录，不假设先前 shell 激活仍有效。
    """

    name: NonEmptyStr = Field(description="本环境内唯一的入口名称，如 python、Rscript、julia、solver。")
    argv_prefix: list[NonEmptyStr] = Field(
        min_length=1, description="实际绑定的实验环境执行入口及必要前缀参数；默认 WSL/Linux venv 使用 <workspace绝对路径>/<repo_path>/.venv/bin/python，不依赖 factory 的 Python/pip 或先前 shell 激活。",
    )
    working_directory: NonEmptyStr = Field(
        description="该入口已检查的默认执行目录，相对于共享 workspace 根；使用登记的 repo_path 或其子目录，如 repos/repo_a/examples。与该 repo 的 .venv 目录分开记录，不按 ALE-factory 启动目录解析；实验可另行明确 cwd。",
    )
    version: NonEmptyStr | None = Field(description="实际查询到的版本；未查询或无法取得时 null。")
    evidence: list[EvidenceRef] = Field(description="已取得的入口证据；不要求为补证据重复检查环境。")


class BuiltEnvironment(ContractModel):
    """结束状态中实际观察到的环境；对象存在本身不代表已经 ready。

    manifest 保存实际平台、包/工具版本、来源及启动配置，并明确采集范围
    与缺口。完整依赖清单通过文件引用提供，不把所有包逐项复制进结果。
    多个 runtime 可以共同组成当前 repo 的一个实验环境；其他 repo 的
    环境在其自己的 EnvBuildResult 中保存，不能合成一个共享安装环境。

    每个 Python repo 的 venv 位于 workspace/<repo_path>/.venv，与 factory 控制环境分离。
    repo 根的 .gitignore 可排除 /.venv/；不扫描或核验安装体。
    环境 manifest、锁文件、重建脚本和交接摘要保存在非 ignored 路径。
    """

    environment_id: NonEmptyStr = Field(description="已有环境记录的标识；不与其他报告副本进行一致性校验。")
    workspace_id: NonEmptyStr = Field(description="所属共享 workflow workspace ID；多个 repo 环境可相同。")
    repo_id: NonEmptyStr = Field(description="该环境唯一所属的登记 repo_id；不能用 workspace_id 区分 repo。")
    environment_ref: NonEmptyStr = Field(description="实际实验环境位置或 runtime 可解析引用；本地相对路径按 workspace 根解析，Python venv 为 <repo_path>/.venv，对应 <workspace_ref>/<repo_path>/.venv；不按 repo 根或 factory cwd 解析，不引用 factory 的控制环境。")
    managers: list[NonEmptyStr] = Field(
        description="实际涉及的环境/包管理方式，如 venv、pip、conda、system。",
    )
    platform: NonEmptyStr = Field(description="实际观察到的操作系统、架构及相关平台条件。")
    runtimes: list[EnvRuntimeEntrypoint] = Field(description="已定位的运行入口；[] 表示尚未记录，不证明入口可用。")
    manifest_ref: DocumentRef = Field(description="已有环境记录的引用，目标存在且非空即可；不重新核验安装体、逐包扫描或比较 SHA。")
    rebuild_recipe_ref: DocumentRef | None = Field(
        description="整理出的实际构建步骤及所需输入，明确目标 repo/cwd、独立环境创建位置和解释器入口；未保存时 null。不依赖 factory 环境或先前 shell 激活，也不假定 .venv 可跨路径直接搬运；存在该文件不表示已从干净状态重建验证。",
    )


class EnvBuildCheck(ContractModel):
    """一次针对明确工作区状态的检查，复用项目 CheckResult。

    未执行或证据不足用 result.status=unknown，并在 reason/pending_checks
    说明；结论限定于实际检查命题。required_for_readiness 记录该检查的
    用途，不作为固定覆盖矩阵或输出接收门槛。
    """

    check_id: NonEmptyStr = Field(description="本结果 checks 内唯一的检查 ID。")
    kind: EnvBuildCheckKind = Field(description="检查的环境能力或行为类别。")
    sequence_id: NonEmptyStr | None = Field(
        description="针对的 scope.sequence_ids 成员；null 表示当前 repo 的公共检查，适用于该 repo 本次全部选中序列，不代表其他 repo 已检查。",
    )
    requirement_ids: list[NonEmptyStr] = Field(
        description="对应固定 inspection 中的 requirement_id；检查整体能力时可为 []。",
    )
    required_for_readiness: bool = Field(description="该检查对适用范围的必要性说明；保留实际判断，不触发固定清单覆盖校验。")
    checked_state_ref: RepositoryStateRef | None = Field(
        description="已记录的检查状态引用，repo_id 匹配 scope；尚未捕获时 null，检查事实与证据仍保留，不补造 checkpoint。",
    )
    result: CheckResult = Field(description="实际结论、范围、证据及待查事项；日志证据需定位本轮执行。")


class EnvReadinessAssessment(ContractModel):
    """当前 repo 的交付状态对一个目标范围的就绪判断。

    根据实际安装、构建和执行反馈判断；未确认时为 unknown，已知必要条件
    不满足时为 not_ready。尚未捕获 output_state_ref 不否定已有构建事实；
    不要求先补齐固定检查矩阵，也不以结构校验代替 agent 的实际判断。
    ready 只证明该范围在当前 repo 的环境能力，不能代表其他 repo 或
    整个 workflow 已就绪；workflow 汇总还需全部必需 repo 的实际记录。
    """

    sequence_id: NonEmptyStr | None = Field(
        description="具体目标序列；仅 scope.sequence_ids=[] 时用 null 表示当前 repo 对 workflow 范围的环境就绪，不代替整体判断。",
    )
    status: EnvReadinessStatus = Field(description="该明确范围的 ready、not_ready 或 unknown。")
    check_ids: list[NonEmptyStr] = Field(description="支持判断的已记录 check_id，公共检查可复用；没有单独检查记录时可为 []，在 reason/日志中说明实际构建依据。")
    reason: NonEmptyStr = Field(description="覆盖情况、判断依据、阻塞或尚未确认的条件。")


class EnvBuildChange(ContractModel):
    """本次已实施的配方调整或源码/配置修复；不记录尚未执行的建议。

    常规安装过程和安装后的包清单分别由执行日志及环境 manifest 记录，
    不要求逐包建立 change。方法影响是待后续核验的判断，不是等价性证明。
    """

    change_id: NonEmptyStr = Field(description="本结果 changes 内唯一的改动 ID。")
    kind: EnvBuildChangeKind = Field(description="实际修改的类别。")
    description: NonEmptyStr = Field(description="改了什么、为什么改以及适用范围。")
    affected_paths: list[NonEmptyStr] = Field(
        description="相对于整个 workspace 根且位于 scope.repo_path 内的受影响路径；本记录仅归属 scope.repo_id，不借单 repo 构建修改其他 repo；外部调整可为 [] 并说明。",
    )
    patch_ref: DocumentRef | None = Field(
        description="实际修改的固定 diff/patch；无 patch 时 null，源码/配置变化仍须在状态材料中可恢复。",
    )
    method_impact: Literal["none_identified", "possible", "confirmed", "unknown"] = Field(
        description="对方法/实验协议的影响判断；none_identified 只表示未发现影响，不证明科学结果等价。",
    )
    impact_reason: NonEmptyStr = Field(description="影响判断的依据及需要 baseline 再核验的事项。")
    evidence: list[EvidenceRef] = Field(description="已取得的修改依据；没有独立记录时可为 []。")


class EnvBuildIssue(ContractModel):
    """检查遗留问题或本次新问题的处置记录，保留未完成状态。

    inspection_issue_ids 只须引用已有非空的 inspection 问题；不要求覆盖全部问题。
    未触及事项保留在 inspection_ref 中，不因本列表为空而关闭。
    """

    issue_id: NonEmptyStr = Field(description="本结果 issues 内唯一的处置记录 ID。")
    inspection_issue_ids: list[NonEmptyStr] = Field(description="关联的原 EnvInspectionIssue.issue_id；本次新问题为 []。")
    status: Literal["open", "resolved", "deferred"] = Field(description="仍未解决、已有关闭证据或交后续处理；deferred 仍未解决。")
    description: NonEmptyStr = Field(description="问题内容、实际影响范围和阻塞情况。")
    check_ids: list[NonEmptyStr] = Field(description="关联的本结果检查 ID；无法关联时 [] 并保留其他证据。")
    disposition: NonEmptyStr = Field(description="已实施的处理与关闭依据，或后续需要完成的动作和关闭条件。")
    next_stage: NonEmptyStr | None = Field(
        description="open/deferred 的后续负责阶段；已有记录按实际用途填写；无后续动作时 null。",
    )
    evidence: list[EvidenceRef] = Field(description="已有的处置或诊断证据；不因缺少独立证据而拒收环境报告。")


class EnvBuildResult(ContractModel):
    """一次构建调用的完整结果；所有列表和可空字段均显式填写。

    workspace=null 仅用于工作区尚未成功创建/绑定的准备失败；有工作区
    但构建失败时保留它。input/output_state_ref 缺失时保留 null 并记录
    issue，不能伪造状态或哈希。已保存的失败状态也是有效的交接材料。

    scope 保留 inspection 的源身份；sequence 范围可部分报告，描述无需逐字一致。构建动作
    和验证都在 workspace 中进行，不能把 scope.snapshot_ref 当作写入目标。
    """

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="本次固定构建输入的 ID；与 inspection.input_id 的关联由 input 明确记录。")
    build_id: NonEmptyStr = Field(description="stage/runtime 分配的本次构建调用 ID；外层重试使用新 ID。")
    inspection_ref: DocumentRef = Field(description="本次采用的 inspection 记录引用；目标存在且非空即可，不要求与其他位置的副本逐字段相等。")
    scope: EnvInspectionScope = Field(description="沿用单 repo inspection 的来源身份；inspection_scope 可重新表述，各 sequence ID 须非空且引用已提供的 sequence，可部分报告或重排。")
    workspace: WorkspaceRef | None = Field(description="当前 repo 所属的共享 workflow workspace；scope.repo_id 引用已登记的非空 repo，其他 repo 构建可使用同一 workspace；尚未绑定才为 null。")
    input_state_ref: RepositoryStateRef | None = Field(description="本次修改前整体 workspace 状态中的当前 repo 条目；不是创建时的 parent_state_ref。")
    output_state_ref: RepositoryStateRef | None = Field(description="本次结束时整体 workspace 状态中的当前 repo 条目，包含失败后的状态；不得把局部采集冒充完整 workspace。")
    execution_status: EnvBuildExecutionStatus = Field(
        description="completed 为正常结束；failed 为执行错误；timed_out/cancelled/blocked 保留实际终止原因，与 readiness 分开。",
    )
    execution_log_ref: DocumentRef | None = Field(
        description="包含实际命令、cwd、退出码、时间及工具输出的固定记录或索引；未获得时 null 并说明缺口。",
    )
    selected_recipe_ids: list[NonEmptyStr] = Field(
        description="采用的 inspection.setup_instructions.recipe_id；无现成方案时 []，实际构建方法仍需记录。",
    )
    environment: BuiltEnvironment | None = Field(description="共享 workspace 内当前 repo 的独立环境；位置为 <repo_path>/.venv。未形成可引用记录时 null，不借用其他 repo 的 environment/解释器。")
    checks: list[EnvBuildCheck] = Field(description="已执行及明确未执行的检查记录；保留失败与未知，不只保存 pass。")
    readiness: list[EnvReadinessAssessment] = Field(description="保留已有构建判断，可部分报告或为空；不以覆盖率或状态一致性作为交接门槛。")
    changes: list[EnvBuildChange] = Field(description="本次实际配方调整和修复；没有相关改动时显式 []。")
    issues: list[EnvBuildIssue] = Field(description="inspection 问题的处置与本轮新问题，包含有证据的 resolved 和仍未完成的事项。")
    summary: NonEmptyStr = Field(description="概括执行结果、适用范围与限制；不能代替 readiness、检查或问题记录。")

    @property
    def checks_with_disposition(self) -> set[str]:
        """已有处置记录的检查 ID。交接时按 issue 状态描述待办，原检查留在构建报告中。"""
        return {key for issue in self.issues for key in issue.check_ids}


class RepositoryBuildRecord(ContractModel):
    """一份已保存的单 repo 构建结果；汇总中选择该 repo 当前交付状态。"""

    build_ref: DocumentRef = Field(description="单 repo EnvBuildResult 的固定文件及实际字节哈希；各重试原记录由 stage 另存。")
    result: EnvBuildResult = Field(description="原构建文档的完整内容；保留 workspace、状态、独立环境、检查、失败及未知项。")


class WorkflowEnvReadinessAssessment(ContractModel):
    """已有 repo 构建判断的汇总说明，不作为下游分发门槛。

    不因整体 checkpoint 缺失而降级，不重新安装或探测环境。
    已声明的 sequence/repo/build 引用仅要求在提供的记录中存在且非空。
    """

    sequence_id: NonEmptyStr | None = Field(description="固定选中 sequence ID；仅 workflow 的 sequence_ids=[] 时为 null。")
    status: EnvReadinessStatus = Field(description="保留已有环境判断；不作为报告接收门槛，不要求整体 checkpoint 或重新核验环境。")
    repository_build_ids: list[NonEmptyStr] = Field(description="已有单 repo build_id 引用；只需在本 WorkflowEnvBuildResult.builds 中存在。")
    missing_repositories: list[EnvRepositoryRef] = Field(description="尚未取得构建记录的必需 repo 版本；不以其他 repo 的成功代替。")
    reason: NonEmptyStr = Field(description="已有判断、具体问题及后续运行建议；不要求覆盖矩阵。")


class WorkflowEnvBuildResult(ContractModel):
    """workflow 的 repo 环境汇总；由 stage 组装，不由单 repo agent 输出。

    每个固定 repo_id 至多保留一个当前交付结果；历史重试在原构建记录中
    保存。同一 repo 可服务多个 sequence；不同 repo/版本各自拥有独立
    repo 路径、Git 状态与 venv，并共享同一个 workflow workspace。
    此对象不产生共用的 environment，
    不推断跨 repo 的同进程兼容性或科学复现成功。
    """

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="本次固定 workflow 环境构建输入 ID；各单 repo 调用有独立 input_id/build_id。")
    build_id: NonEmptyStr = Field(description="stage 分配的 workflow 汇总调用 ID；不替换单 repo 的 build_id。")
    inspection_ref: DocumentRef = Field(description="固定 WorkflowEnvInspectionResult 的原文档及实际字节哈希。")
    workflow: WorkflowRef = Field(description="沿用 workflow 检查目录的固定定义和论文范围。")
    workspace: WorkspaceRef | None = Field(description="本次构建涉及的唯一共享 workflow workspace；其 repo 目录与固定 repositories 一致；尚未建立时 null。")
    input_state_ref: WorkspaceStateRef | None = Field(description="本次 workflow 构建开始前的整体 workspace 状态。")
    output_state_ref: WorkspaceStateRef | None = Field(description="本次 workflow 构建结束时的整体 workspace 状态；未取得时保留 null，并通过 builds 中各 repo 的 build_ref 和 output_state_ref 保留存在且非空的记录，不拼造整体 checkpoint。")
    sequence_ids: list[NonEmptyStr] = Field(description="完整选中 sequence ID，沿用固定 workflow 检查目录。")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="固定的全部必需 repo 版本；缺少构建结果时也保留。")
    sequence_repository_bindings: list[SequenceRepositoryBinding] = Field(min_length=1, description="完整 sequence→repo 需求绑定，沿用 workflow 检查目录，不为取得 ready 删除依赖。")
    builds: list[RepositoryBuildRecord] = Field(description="实际取得并选定的逐 repo 交付结果；不同 repo 分开安装，缺失项不伪造成功记录。")
    readiness: list[WorkflowEnvReadinessAssessment] = Field(description="已有构建判断，可部分报告或为空；不重查任何 repo 的环境，不作为分发门槛。")
    execution_status: EnvBuildExecutionStatus = Field(description="workflow 构建/汇总调用的实际结束方式；completed 不等于所有 repo ready。")
    execution_log_ref: DocumentRef | None = Field(description="workflow 调度与各 repo 调用的固定日志或索引；未取得时 null，单 repo 日志仍保留在各结果中。")
    summary: NonEmptyStr = Field(description="逐 repo 的环境、就绪范围、失败/缺失、后续动作及跨 repo 交接限制。")


__all__ = [
    "EnvBuildExecutionStatus", "EnvReadinessStatus", "EnvBuildCheckKind",
    "EnvBuildChangeKind", "EnvRuntimeEntrypoint", "BuiltEnvironment",
    "EnvBuildCheck", "EnvReadinessAssessment", "EnvBuildChange",
    "EnvBuildIssue", "EnvBuildResult",
    "RepositoryBuildRecord", "WorkflowEnvReadinessAssessment", "WorkflowEnvBuildResult",
]


