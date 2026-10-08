"""Static environment inspection contracts for env-building and baseline reproduction.

EnvInspectionResult 是 inspect_environment agent 的静态检查结果。它记录
固定源码快照中的环境声明、安装说明及信息缺口，不表示依赖已解析、环境
已安装、命令已执行或 baseline 已复现。字段描述可随 Pydantic schema
传给 agent；本文件不读取仓库、不执行脚本、不生成 ID。

常见发现入口包括 requirements/constraints、pyproject、setup、各类
lockfile、Conda environment、Dockerfile、构建脚本、CI 和安装文档。
文件名只是线索；ecosystem 保持开放，不把研究仓库限定为 Python。
完整依赖文件保留在 snapshot，通过 sources 引用；无需展开整个 lockfile。

环境检查以 repo 为单位：一份 EnvInspectionResult 只检查一个固定 repo
版本。同一 workflow 可依赖多个 repo，分别调用检查 agent；不能把不同
repo 的 requirements、recipe 或 source ID 拼成一个安装目录。
WorkflowEnvInspectionResult 由 stage 汇总逐 repo 的固定结果，并保留每条
sequence 所需的全部 repo。跨 repo 的版本差异不自动构成依赖冲突；如果
它们必须在同一 Python 进程内导入，仍需单独说明真实的兼容性要求。

语义约定（后续由独立 validation 模块检查，不在模型中写 validator）：
- scope 与 input_id 必须匹配调用方冻结的输入，不能由 agent 改写来源。
- 各目录 ID 分别唯一，source/requirement 引用必须可解析。
- 路径相对于固定 snapshot；证据必须支持相应声明、条件与归属。
- 声明、约束、推断分别保留；constraint 本身不要求安装对应软件。
- 多种安装方案分开记录；不能默认合并所有 manifest、extras 或版本要求。
- 缺失材料、未读范围、动态配置和未知适用条件保留在 issues 中。
- complete 仅指约定范围的静态检查完成；允许仍有待构建阶段确认的问题。
  partial/blocked 必须说明未完成范围及后续动作，不能因列表为空声称无依赖。

本草稿复用现有 quality_suitability_triage.common 的基础类型和 EvidenceRef；
输入 context、实际构建结果与 stage report 后续分别定义。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import (
    ContractModel,
    EvidenceRef,
    GitCommitSha,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef


EnvInspectionStatus = Literal["complete", "partial", "blocked"]
EnvSourceKind = Literal[
    "manifest", "lockfile", "constraints", "environment_file",
    "container_file", "build_script", "ci_config", "documentation",
    "source_code", "other",
]
EnvRequirementKind = Literal[
    "runtime", "package", "system_package", "build_tool", "platform",
    "hardware", "environment_variable", "external_service", "other",
]
EnvRequirementRole = Literal["requirement", "constraint"]
EnvRequirementBasis = Literal["declared", "inferred"]
EnvIssueKind = Literal[
    "missing_declaration", "conflicting_declarations", "unresolved_reference",
    "dynamic_configuration", "unreadable_source", "incomplete_inspection",
    "ambiguous_applicability", "other",
]


class EnvRepositoryRef(ContractModel):
    """调用方冻结的一个 repo 版本；三元组共同限定其环境构建身份。

    source_id 沿用 RepoManifest，不用 workflow_id、repo 名称或目录名替代。
    同一 repo 的不同 commit/snapshot 是不同构建目标，不能共享可写环境。
    只记录已经解析并获准使用的真实来源，不由检查 agent 发现后自行注册。
    """

    source_id: NonEmptyStr = Field(description="当前单个 repo 的 RepoManifest 来源 ID；不是整个 workflow 的环境 ID。")
    commit_sha: GitCommitSha = Field(description="该 repo 固定源码版本的 commit；不同 repo 分别绑定，不沿用主 repo 的 commit。")
    snapshot_ref: NonEmptyStr = Field(description="该 repo 对应的只读源码快照或可解析引用；相对文件路径以这个快照为基准。")


class EnvInspectionScope(EnvRepositoryRef):
    """一次单 repo 检查所服务的 workflow/sequence 范围。

    sequence_ids 属于该冻结输入绑定的最终 ReproductionPlan，不与 triage
    候选 ID 混用。只列出本 repo 所服务的选中序列，不代表该 workflow 的
    其他 repo 已被检查。[] 仅表示本 repo 的声明 workflow 范围。
    """

    workflow_id: NonEmptyStr = Field(description="沿用上游选定的 workflow_id；由 input_id 消歧。")
    sequence_ids: list[NonEmptyStr] = Field(
        description="本 repo 服务的最终 plan 序列 ID；不合并其他 repo 的检查范围；[] 不自动表示 workflow 全部环境已覆盖。",
    )
    inspection_scope: NonEmptyStr = Field(
        description="调用方声明的检查范围，如实验入口、子目录与相关构建用途。",
    )


class EnvSource(ContractModel):
    """已定位的环境相关文件，包括存在但无法完整读取的文件。

    同一路径通常登记一次；文件内不同位置由 EvidenceRef.location 定位。
    被引用但缺失的文件写入 issues，不伪造为已读取的 EnvSource。
    """

    env_source_id: NonEmptyStr = Field(description="本结果 sources 内唯一的文件标识。")
    path: NonEmptyStr = Field(description="固定 snapshot 内的文件相对路径。")
    kind: EnvSourceKind = Field(description="文件承担的主要角色，不仅按扩展名判断。")
    ecosystem: NonEmptyStr | None = Field(
        description="所属工具或生态，如 pip、conda、Julia、CMake；混合或未知时 null。",
    )
    read_status: Literal["read", "partially_read", "unreadable"] = Field(
        description="实际读取情况；read 不代表其中声明正确或可安装。",
    )
    inspected_scope: NonEmptyStr = Field(
        description="实际读取的文件范围、章节或字段；未完整读取时说明限制。",
    )
    referenced_paths: list[NonEmptyStr] = Field(
        description=(
            "文件中关联的本地依赖/约束/配置路径，能解析时按 snapshot 根表示；"
            "未能定位或缺失时同时记录 issue。外部依赖地址保留在原始声明中。"
        ),
    )


class EnvRequirement(ContractModel):
    """一项有依据的环境需求或约束；不是已安装软件清单。

    specification 保留声明自身的语法，例如版本范围、extras、markers、
    VCS revision 或本地路径，不强行转换成统一的 name/version 模型。
    不枚举所有传递依赖；从 lockfile 摘录的条目不能冒充直接依赖。
    """

    requirement_id: NonEmptyStr = Field(description="本结果 requirements 内唯一的标识。")
    kind: EnvRequirementKind = Field(description="运行时、软件包、平台等需求类别。")
    role: EnvRequirementRole = Field(
        description="requirement 表示需求；constraint 仅限制已选依赖，不单独要求安装。",
    )
    ecosystem: NonEmptyStr | None = Field(
        description="解释该声明的工具或生态；无法确定或不适用时 null。",
    )
    specification: NonEmptyStr = Field(
        description=(
            "declared 时保留相关原始声明或原文片段；inferred 时明确表达推断出的要求。"
            "保留版本、条件、路径和来源地址；不要用猜测的精确版本替代版本范围。"
        ),
    )
    basis: EnvRequirementBasis = Field(
        description="declared 为来源明确声明；inferred 为从材料推断，须给出推断依据。",
    )
    applicability: NonEmptyStr = Field(
        description=(
            "适用的构建/运行/测试用途、安装方案、依赖组、平台或可选条件；"
            "归属未知需明确说明并记录 issue，不能把全部 extras 默认选中。"
        ),
    )
    source_ids: list[NonEmptyStr] = Field(
        min_length=1, description="对应 sources 中的 env_source_id。",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="可定位到所引用文件的证据；推断项须说明推断过程与限制。",
    )


class EnvSetupInstruction(ContractModel):
    """仓库已有的安装或初始化说明；不是本阶段生成的执行计划。

    同一安装方案使用相同 recipe_id；备选方案使用不同 recipe_id，不能将
    不同方案的步骤直接拼接。只摘录已有说明；新增修复命令由构建阶段规划。
    """

    instruction_id: NonEmptyStr = Field(description="本结果 setup_instructions 内唯一的标识。")
    recipe_id: NonEmptyStr = Field(
        description="本结果内的安装方案分组键，如 readme-pip 或 readme-conda；不表示选定。",
    )
    description: NonEmptyStr = Field(description="原说明要求完成的安装、编译或初始化操作。")
    command: NonEmptyStr | None = Field(
        description="来源已有的命令文本；未给出具体命令时 null，不补造可执行命令。",
    )
    working_directory: NonEmptyStr | None = Field(
        description="可从来源确定的工作目录，相对于 snapshot；根目录为 '.'，未知为 null。",
    )
    order: int | None = Field(
        ge=1, description="来源能确定的同一 recipe 内步骤次序，从 1 开始；无法确定时 null。",
    )
    applicability: NonEmptyStr = Field(description="该方案/步骤适用的环境、组件及前置条件。")
    source_ids: list[NonEmptyStr] = Field(
        min_length=1, description="提供该说明的 env_source_id。",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1, description="支持操作、命令及次序的原始材料位置。",
    )


class EnvInspectionIssue(ContractModel):
    """静态检查留下的未解决问题；不替代完整的上游 issue/handoff。

    版本声明只在适用范围重叠且确实不兼容时构成冲突；多个安装方案本身
    不等于冲突。没有文件或读取失败，不证明环境无法构建。
    """

    issue_id: NonEmptyStr = Field(description="本结果 issues 内唯一的标识。")
    kind: EnvIssueKind = Field(description="信息缺口、冲突或检查限制的类别。")
    description: NonEmptyStr = Field(description="具体缺少什么、哪些声明冲突或什么尚未确定。")
    impact: NonEmptyStr = Field(description="影响哪个范围及后续什么判断；不自行给出 stage 准入决定。")
    source_ids: list[NonEmptyStr] = Field(
        description="涉及的已有 env_source_id；文件缺失等情况可为 []。",
    )
    requirement_ids: list[NonEmptyStr] = Field(
        description="涉及的已有 requirement_id；未形成需求条目时可为 []。",
    )
    required_follow_up: NonEmptyStr = Field(
        description="下一步需要读取、澄清或在构建阶段执行什么，才能确认该事项。",
    )
    evidence: list[EvidenceRef] = Field(
        description="已有材料证据；缺失项可为 []，但 description 须说明实际搜索范围或读取失败。",
    )


class EnvInspectionResult(ContractModel):
    """一次固定输入下，对单个 repo 版本的静态环境检查结果。

    所有列表显式提供；[] 只说明本轮未记录条目，不证明仓库没有依赖、
    没有安装步骤或不存在问题。summary 说明结果及限制，不替代结构字段。
    即使 inspection_status=complete，也仍需实际依赖解析、构建和验证，
    并且不能据此宣称同一 workflow 的其他 repo 或整个 workflow 已就绪。
    """

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(
        description="沿用调用方的固定输入 ID，绑定上游报告/计划版本及执行约束；不重新生成。",
    )
    scope: EnvInspectionScope = Field(description="沿用本次单 repo 调用的来源版本与 workflow/sequence 范围。")
    inspection_status: EnvInspectionStatus = Field(
        description="complete 为约定静态范围完成；partial 为部分完成；blocked 为无法开展实质检查。",
    )
    sources: list[EnvSource] = Field(description="本次定位的环境文件及其实际读取范围。")
    requirements: list[EnvRequirement] = Field(description="仅属于当前 repo 范围的需求和约束，不混入其他 repo 的安装需求，也不是解析后的安装结果。")
    setup_instructions: list[EnvSetupInstruction] = Field(description="当前 repo 按安装方案区分的原始说明；recipe_id/source_ids 仅在本结果内解析。")
    issues: list[EnvInspectionIssue] = Field(description="未解决的缺口、冲突和检查限制；无已知问题时显式 []。")
    summary: NonEmptyStr = Field(description="概括检查发现及未覆盖范围，不宣称环境构建或复现成功。")


class SequenceRepositoryBinding(ContractModel):
    """调用方冻结的一个目标范围所必需的全部 repo 环境。

    不由 agent 减少依赖以取得 ready。同一 repo 可服务多个 sequence，
    在各绑定中引用相同来源三元组，stage 可复用其独立环境。
    workflow 未选具体 sequence 时仅允许一条 sequence_id=null 的绑定。
    """

    sequence_id: NonEmptyStr | None = Field(description="最终 plan 的选中 sequence ID；仅 workflow 的 sequence_ids=[] 时为 null。")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="该范围全部必需的 repo 版本；按三元组去重，不因检查/构建缺失而删除。")


class RepositoryInspectionRecord(ContractModel):
    """一份已保存的单 repo 检查结果及其原文档引用，由 stage 汇总。"""

    inspection_ref: DocumentRef = Field(description="该单 repo EnvInspectionResult 的固定文件及实际字节哈希。")
    result: EnvInspectionResult = Field(description="引用文档的完整结构内容；不能只保留成功结果或重新编排局部 ID。")


class WorkflowEnvInspectionResult(ContractModel):
    """workflow 的 repo 环境目录；由 stage 汇总，不由单 repo agent 输出。

    repositories 与 sequence_repository_bindings 来自固定输入；inspections
    仅保留实际得到的单 repo 结果，遗漏项仍留在固定目录中。相同 source_id
    但不同 commit/snapshot 的目标分别记录。每个 repo 的局部 source、
    requirement、recipe 和 issue ID 只在其自己的结果内解析。
    complete 要求固定目录中的全部 repo 检查 complete；否则如实保留
    partial/blocked 及缺口，不把没有冲突的多个独立环境强行合并。
    """

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="固定 workflow 环境输入的 ID；各单 repo 调用使用独立 input_id。")
    workflow_id: NonEmptyStr = Field(description="固定 workflow ID；与 input_id 一起消歧。")
    sequence_ids: list[NonEmptyStr] = Field(description="本次 workflow 选中的完整最终 plan 序列 ID；[] 表示 workflow 范围。")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="固定的全部必需 repo 版本；检查缺失、失败或被阻塞时仍保留。")
    sequence_repository_bindings: list[SequenceRepositoryBinding] = Field(min_length=1, description="每个选中目标范围对应的完整 repo 环境需求，恰好覆盖 sequence_ids 或唯一 null 范围。")
    inspections: list[RepositoryInspectionRecord] = Field(description="实际可用的逐 repo 固定检查记录；每个来源三元组至多一条，不混入历史重试。")
    inspection_status: EnvInspectionStatus = Field(description="全部必需 repo complete 才为 complete；有可用但未完成范围为 partial，均未取得实质检查为 blocked。")
    summary: NonEmptyStr = Field(description="说明逐 repo 覆盖、未取得记录的来源与原因，以及跨 repo 配合所需的后续确认。")


__all__ = [
    "EnvInspectionStatus", "EnvSourceKind", "EnvRequirementKind",
    "EnvRequirementRole", "EnvRequirementBasis", "EnvIssueKind",
    "EnvRepositoryRef", "EnvInspectionScope", "EnvSource", "EnvRequirement",
    "EnvSetupInstruction", "EnvInspectionIssue", "EnvInspectionResult",
    "SequenceRepositoryBinding", "RepositoryInspectionRecord", "WorkflowEnvInspectionResult",
]