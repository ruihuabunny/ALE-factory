"""Eval task-prompt writing agent 的输出草案。

task_prompt 与 supporting_documents 是可公开的任务内容；source_mappings、
issues 仅供构造端使用。Stage 注入工作区入口、资源挂载与运行预算，再渲染
TASK.md；不能直接将整个 agent result 暴露给 candidate。

输入由调用方从选定的 Stage 4 sequences、所需引用定义及 Stage 5 生效规格中
准备。公开内容声明科学终点、必要要求和交付接口；repo 中已有的文件用途、
代码对应关系和执行路线留给 candidate 自主发现。允许在预算内自行规划、
调试、重复运行和恢复，不要求遵循参考 milestone 顺序或实现。

本模块只声明类型与基础字段约束，不读取材料、不检查引用唯一性或历史内容
相等，也不生成 workspace、dataset split、eval protocol、reward 或 verifier。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr


class EvalPromptSourceRef(ContractModel):
    """私有来源定位；绑定版本和解析引用由调用方负责。"""

    ref: NonEmptyStr = Field(description="实际输入中的材料引用或文档位置；不要求 agent 重新计算 hash。")
    pointer: str = Field(default="", description="来源文档内的位置，如 JSON Pointer、章节或页码；空字符串表示整份材料。")


class EvalTaskRequirement(ContractModel):
    """一项公开的工作或结果要求，不是参考解法中的操作步骤。"""

    requirement_id: NonEmptyStr = Field(description="本任务内的要求标识，不必沿用上游 milestone ID。")
    description: NonEmptyStr = Field(
        description="科学工作、任务范围或可见成功条件。说明选定目标和必要约束；可在 repo 内自行发现的信息不整理成解题导览。保留必要的科学依赖，但不指定参考路线、错误修复位置或中间答案。",
    )
    specification_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="进一步定义本要求的公开规格或论文位置；仅按需引用，不能包含私有材料或逐文件用途映射。",
    )


class EvalTaskInterface(ContractModel):
    """Candidate 提交实现的公开调用约定；同类 hidden 输入沿用此约定。"""

    interface_id: NonEmptyStr
    description: NonEmptyStr = Field(description="接口承担的工作；不描述 repo 内部实现或要求复刻参考代码结构。")
    entrypoint: NonEmptyStr | None = Field(
        default=None,
        description="必须提交的脚本、函数或命令入口；未限定具体名称时为 null，并在 description 中说明如何发现 candidate 自选入口。不是参考 solver 的调用命令。",
    )
    input_specification: NonEmptyStr = Field(
        description="公开的输入格式、参数范围与输入替换约定。优先沿用已有接口；新增提交约定应足够明确，不增加未声明的科学要求，不暴露 hidden case 身份或答案。",
    )
    output_deliverable_ids: list[NonEmptyStr] = Field(
        default_factory=list,
        description="该接口产生或更新的公开交付物标识。",
    )


class EvalTaskDeliverable(ContractModel):
    """一项要求提交的产物；文件格式与科学结果的要求分开表达。"""

    deliverable_id: NonEmptyStr
    description: NonEmptyStr = Field(description="需要提交的文件、源码、数据、报告或其他产物及其用途。")
    path: NonEmptyStr | None = Field(
        default=None,
        description="明确要求的提交路径，相对于 stage 提供的 candidate 提交根目录；无固定路径时为 null，在 content_requirements 中说明定位方式。不填 host 私有路径，不为统一模板强制创建 results.json 等文件。",
    )
    format: NonEmptyStr | None = Field(default=None, description="明确要求的文件格式；允许 candidate 自选时为 null。")
    content_requirements: list[NonEmptyStr] = Field(
        default_factory=list,
        description="交付物必需的内容、字段、数组形状、单位或定位说明。只列实际要求；有条件的要求明确适用条件，不将可选产物暗中变成必需项。",
    )
    specification_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="已有或本次生成的公开格式规格引用；不重复复制其全文。",
    )


class EvalTaskPrompt(ContractModel):
    """供 stage 渲染的公开正文；不承担资源导览或详细执行计划。"""

    title: NonEmptyStr = Field(description="简短、具体的任务名称。")
    objective: NonEmptyStr = Field(description="说明本次科学对象、选定 workflow 的范围和最终交付目标。")
    requirements: list[EvalTaskRequirement] = Field(
        default_factory=list,
        description="必须完成的工作和公开科学成功条件；覆盖完整任务所需目标，不机械地将全部参考 milestone 转成必做步骤。空列表仅保留草案，不表示任务完整。",
    )
    interfaces: list[EvalTaskInterface] = Field(
        default_factory=list,
        description="执行提交实现所需的公开接口；单纯提交报告、设计文件等无需调用接口的任务可为空。",
    )
    deliverables: list[EvalTaskDeliverable] = Field(
        default_factory=list,
        description="实际要求的交付物及公开格式约定；不要求与参考实现的文件组织一致。空列表不表示任务已具备可评测产物。",
    )
    execution_constraints: list[NonEmptyStr] = Field(
        default_factory=list,
        description="固定输入已经声明或任务本身必需的工具、可修改范围等限制；无附加约束时为空。预算、网络和挂载以 stage 配置为准，不自行发明限制或禁止正常的探索、调试与重复尝试。",
    )


class EvalPromptDocument(ContractModel):
    """按需补充的公开规格；不改写来源 repo 的说明或实现。"""

    path: NonEmptyStr = Field(description="相对于 stage 指定公开文档根目录的新文件路径；不能覆盖来源 repo 文件。")
    description: NonEmptyStr = Field(description="本次新增规格文档的用途。")
    content: NonEmptyStr = Field(
        description="完整公开正文，仅补充定义任务所必需而候选材料中缺失的科学条件或提交规格。已有内容引用即可；不生成 repo 导览、解题教程、参考修复方案、hidden 数据清单或内部评分规则。",
    )


class EvalPromptSourceMapping(ContractModel):
    """公开内容到构造依据的私有映射，允许合并或拆分来源。"""

    output_pointer: NonEmptyStr = Field(description="相对于本 result 根的 JSON Pointer，定位公开字段或文档；用于追踪，不要求与上游对象一一对应。")
    source_refs: list[EvalPromptSourceRef] = Field(default_factory=list, description="实际采用的上游材料；可保留多份相关历史记录。")
    note: str = Field(default="", description="必要的抽象、合并或新增提交接口设计说明，不进入 TASK.md。")


class EvalPromptIssue(ContractModel):
    """具体构造缺口；不是公开题目要求或自动拒绝结论。"""

    description: NonEmptyStr
    affected_output_pointers: list[NonEmptyStr] = Field(default_factory=list, description="受影响的输出位置；尚未形成相应内容时可为空。")
    source_refs: list[EvalPromptSourceRef] = Field(default_factory=list)
    needed_information: NonEmptyStr = Field(description="补齐缺口所需的具体信息；不因无法取得次要元数据而擅自扩大阻塞范围。")


class EvalTaskPromptResult(ContractModel):
    """一次 Eval task-prompt agent 调用的输出；不是 stage 发布结果。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="对应本次实际固定输入；task_id、workflow_id、时间和发布信息由 stage 管理。")
    task_prompt: EvalTaskPrompt | None = Field(
        description="可渲染的公开任务草案；无法形成任务正文时为 null 并保留具体 issues。非 null 不证明任务可解、verifier 正确或评测已通过。",
    )
    supporting_documents: list[EvalPromptDocument] = Field(default_factory=list, description="按需新增的公开规格文件；不要求为每个任务生成 problem_spec.md。")
    source_mappings: list[EvalPromptSourceMapping] = Field(default_factory=list, description="私有构造依据；不要求逐 milestone 全量映射或历史对象逐字相等。")
    issues: list[EvalPromptIssue] = Field(default_factory=list, description="具体缺口或冲突；不填造不存在的接口、科学要求或参考数值来补齐草案。")


__all__ = [
    "EvalPromptSourceRef",
    "EvalTaskRequirement",
    "EvalTaskInterface",
    "EvalTaskDeliverable",
    "EvalTaskPrompt",
    "EvalPromptDocument",
    "EvalPromptSourceMapping",
    "EvalPromptIssue",
    "EvalTaskPromptResult",
]
