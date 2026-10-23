"""面向 agent judge 的 Eval task-prompt writing agent 输出草案（0.2）。

task_prompt 与 supporting_documents 是可公开的任务内容；source_mappings、
issues 仅供构造端使用。Stage 注入工作区入口、资源挂载与运行预算，再渲染
TASK.md，不能直接将整个 agent result 暴露给 candidate。

调用方从选定的 Stage 4 sequences、必要科学定义及 Stage 5 生效规格中准备
本次输入。公开正文抽象出完整复现任务的科学目标、milestones、完成条件和
必要依赖；参考命令、修复位置、私有中间答案及 repo 用途导览不进入正文。
Candidate 可在预算内自行规划、探索、调试、重复运行和恢复。

评测由 agent judge 围绕公开完成条件取证。Candidate 应保留完成条件实际
需要的实现、结果或说明；不为自动评分统一要求脚本入口、函数签名、文件名、
目录布局或输出格式。任务本身确有接口或格式要求时，在相应完成条件中说明。
公开依赖表达科学上的前置关系，不要求复刻参考实现的步骤或线性执行顺序。

本模块仅声明字段、类型与基础约束，不读取材料、不生成 judge rubric 或
评分结果，也不生成 workspace、hidden tests、hard verifier 或 RL reward。
不添加引用唯一性、历史内容相等、hash 比较、覆盖检查或其他语义验证。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr


class EvalPromptSourceRef(ContractModel):
    """私有来源定位；绑定版本和解析引用由调用方负责。"""

    ref: NonEmptyStr = Field(
        description="实际输入中的材料引用或文档位置；不要求 agent 重新计算 hash。",
    )
    pointer: str = Field(
        default="",
        description="来源文档内的位置，如 JSON Pointer、章节或页码；空字符串表示整份材料。",
    )


class EvalTaskMilestone(ContractModel):
    """一项公开复现目标；允许 candidate 自行选择达到目标的实现路线。"""

    milestone_id: NonEmptyStr = Field(
        description="本任务内的公开目标标识；可重新命名，与上游目标的关系保存在私有 source_mappings 中。",
    )
    objective: NonEmptyStr = Field(
        description="必须完成的科学工作或达到的结果。抽象上游计划中的目标，不照搬参考命令、临时修复、代码位置或工具操作清单。",
    )
    completion_criteria: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "公开、可观察的完成条件，包括必要的实验范围、科学验收标准，以及应保留的实现、"
            "结果或说明。依据实际任务填写，支持 agent judge 读取产物、检查代码或运行工具取证；"
            "不以 candidate 自述完成代替证据，不为统一评分强制脚本名、路径、JSON 格式或函数签名。"
            "任务本身必需的输入输出约定、数值容差、方法或文件格式应在此明确。"
            "有条件的要求写明适用条件；空列表仅保留草案。"
        ),
    )
    depends_on: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "本任务内必要前置目标的公开 milestone_id，可跨 sequence 引用。"
            "仅保留真实的科学或产物依赖；列表位置不表示执行顺序，不为独立目标增加串行关系。"
            "无需前置目标时为空。"
        ),
    )


class EvalTaskMilestoneSequence(ContractModel):
    """选定上游 sequence 的公开科学目标集合，保留必要的依赖分支。"""

    sequence_id: NonEmptyStr = Field(
        description="本任务内的公开序列标识；不必与上游 sequence ID 相同。",
    )
    objective: NonEmptyStr = Field(
        description="该序列覆盖的复现范围与最终科学目标，不包含私有参考答案或完整执行方案。",
    )
    milestones: list[EvalTaskMilestone] = Field(
        default_factory=list,
        description=(
            "完成该序列所需的公开复现目标。可合并或拆分上游 milestones，"
            "保留必要科学工作和依赖；安装、临时修复等参考操作不机械地变成必做步骤。"
            "不要求逐项照搬参考过程，也不将单个完整 workflow 拆成独立小任务。"
            "空列表仅保留草案。"
        ),
    )


class EvalTaskPrompt(ContractModel):
    """供 stage 渲染的公开任务正文。"""

    title: NonEmptyStr = Field(description="简短、具体的复现任务名称。")
    objective: NonEmptyStr = Field(
        description="说明本次科学对象、选定 workflow 的整体范围和最终复现目标。",
    )
    milestone_sequences: list[EvalTaskMilestoneSequence] = Field(
        default_factory=list,
        description=(
            "本任务必须完成的复现序列及其公开目标；完整任务可包含多个相关序列。"
            "以科学终点和必要依赖定义任务范围，执行路线由 candidate 自行规划。"
            "空列表仅保留草案，不表示任务已经完整。"
        ),
    )
    execution_constraints: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "固定输入已经声明或任务本身必需的方法、工具、可修改范围等限制；"
            "无附加约束时为空。预算、网络和挂载以 stage 配置为准，"
            "不自行发明限制或禁止正常的探索、调试、重复运行与恢复。"
        ),
    )


class EvalPromptDocument(ContractModel):
    """按需补充的公开科学规格。"""

    path: NonEmptyStr = Field(
        description="相对于 stage 指定公开文档根目录的新文件路径；不能覆盖来源 repo 文件。",
    )
    description: NonEmptyStr = Field(description="本次新增规格文档的用途。")
    content: NonEmptyStr = Field(
        description=(
            "完整公开正文，仅补充任务所必需而 candidate 材料中缺失的科学定义、"
            "实验条件或实际格式要求。已有内容引用即可，不为统一提交模板额外创建协议文档。"
            "不生成 repo 导览、解题教程、参考修复方案、私有参考结果或内部 judge 评分规则。"
        ),
    )


class EvalPromptSourceMapping(ContractModel):
    """公开内容到构造依据的私有映射，允许合并或拆分来源。"""

    output_pointer: NonEmptyStr = Field(
        description="相对于本 result 根的 JSON Pointer，定位公开字段或文档；用于追踪，不要求与上游对象一一对应。",
    )
    source_refs: list[EvalPromptSourceRef] = Field(
        default_factory=list,
        description="实际采用的上游 sequence、milestone、科学规格或 Stage 5 生效修订等材料；可保留多份相关历史记录。",
    )
    note: str = Field(
        default="",
        description="必要的目标抽象、依赖保留、合并或拆分说明，不进入 TASK.md。",
    )


class EvalPromptIssue(ContractModel):
    """具体构造缺口或冲突；不是公开题目要求或自动拒绝结论。"""

    description: NonEmptyStr
    affected_output_pointers: list[NonEmptyStr] = Field(
        default_factory=list,
        description="受影响的输出位置；尚未形成相应内容时可为空。",
    )
    source_refs: list[EvalPromptSourceRef] = Field(default_factory=list)
    needed_information: NonEmptyStr = Field(
        description="补齐缺口所需的具体信息或需要澄清的科学条件；不因无法取得次要元数据而擅自扩大阻塞范围。",
    )


class EvalTaskPromptResult(ContractModel):
    """一次 Eval task-prompt agent 调用的输出；不是 stage 发布或评测结果。"""

    schema_version: Literal["0.2"] = "0.2"
    input_id: NonEmptyStr = Field(
        description="对应本次实际固定输入；task_id、workflow_id、时间和发布信息由 stage 管理。",
    )
    task_prompt: EvalTaskPrompt | None = Field(
        description="可渲染的公开任务草案；无法形成任务正文时为 null 并保留具体 issues。非 null 不证明任务可解或 judge 验收已通过。",
    )
    supporting_documents: list[EvalPromptDocument] = Field(
        default_factory=list,
        description="按需新增的公开科学规格文件；不要求为每个任务生成单独规格文档。",
    )
    source_mappings: list[EvalPromptSourceMapping] = Field(
        default_factory=list,
        description="私有构造依据；不要求逐 milestone 全量映射或历史对象逐字相等。",
    )
    issues: list[EvalPromptIssue] = Field(
        default_factory=list,
        description="具体缺口或冲突；不填造不存在的科学要求、数值容差或参考结果来补齐草案。",
    )


__all__ = [
    "EvalPromptSourceRef",
    "EvalTaskMilestone",
    "EvalTaskMilestoneSequence",
    "EvalTaskPrompt",
    "EvalPromptDocument",
    "EvalPromptSourceMapping",
    "EvalPromptIssue",
    "EvalTaskPromptResult",
]