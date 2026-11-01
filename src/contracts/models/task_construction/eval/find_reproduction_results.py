"""Stage 6 find reproduction results agent 的输入与输出草案（0.1）。

在调用方选定的 Stage 5 workspace 只读视图中定位现有结果文件，返回小型
路径索引，供后续 rubrics agent 按需读取。任务范围由公开 task_prompt 提供。
目录挂载、只读权限、稳定参考状态、结果 JSON 落盘和路径转换均由 stage
负责；本 contract 的 path 字段本身不提供挂载或权限控制。

这里只声明字段、类型与基础约束，不读取文件、不复制材料、不运行实验、
不重新验收 Stage 5，也不添加文件存在性、路径映射或其他语义 validation。
找到路径不代表结果已经科学验证；找不到或无法区分时保存具体缺口。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr
from .task_prompt import EvalTaskPrompt


class ReproductionResultsWorkspace(ContractModel):
    """Stage 提供的选定 Stage 5 repo 工作区入口；可包含多个 repo。"""

    repo_id: NonEmptyStr
    path: NonEmptyStr = Field(
        description=(
            "Finder sandbox 内实际可读的 repo 根目录绝对路径，按只读方式挂载。"
            "Stage 负责选择相应 Stage 5 状态；agent 不选择其他 workflow 或 latest attempt。"
        ),
    )


class FindReproductionResultsInput(ContractModel):
    """调用方固定的科学范围及只读目录，不包含 Stage 8 结果。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr
    task_prompt: EvalTaskPrompt = Field(
        description="内联公开任务及 completion criteria，用于确定应找哪些实验结果，不要求额外挂载题目文件。",
    )
    workspace_roots: list[ReproductionResultsWorkspace] = Field(
        default_factory=list,
        description="选定 Stage 5 状态中实际提供的 repo 目录；只在这些可读范围内查找。",
    )


class ReproductionResultFile(ContractModel):
    """一个已实际找到的文件及其科学用途，不内联大型数值内容。"""

    repo_id: NonEmptyStr = Field(description="文件所属的输入 workspace_roots 中的 repo。")
    path: NonEmptyStr = Field(
        description=(
            "Finder sandbox 内该现存文件的可读绝对路径，位于对应 repo 根目录内。"
            "不是仅有目录、猜测路径、生成命令或 sandbox 外的 host 路径。"
        ),
    )
    pointer: str = Field(
        default="",
        description="文件内的 JSON 字段、表格行列、报告章节或曲线位置；空值表示整份文件。",
    )
    role: Literal["final_result", "intermediate_result", "experiment_protocol", "uncertainty_evidence"]
    scope: NonEmptyStr = Field(
        description="对应公开任务的科研目标及实际覆盖范围，例如 Table 5、某 solver／精度档位或性能曲线。",
    )
    description: NonEmptyStr = Field(description="文件实际包含什么，以及 rubrics agent 应从中读取什么。")
    selection_basis: NonEmptyStr = Field(
        description=(
            "实际阅读后选择该文件的定位依据，如报告引用、表头或运行记录对应关系；"
            "区分最终结果与旧运行／示例数据。不是新的数值正确性证明或科学验收结论。"
        ),
    )


class ReproductionResultsIssue(ContractModel):
    """某个科研目标的结果缺失、文件不可读或候选文件歧义。"""

    scope: NonEmptyStr
    description: NonEmptyStr = Field(description="具体找不到什么或无法确定什么，不把猜测路径写成已找到。")
    needed_information: NonEmptyStr = Field(description="所需文件、已有结果的只读入口或需调用方澄清的选择。")


class FindReproductionResultsResult(ContractModel):
    """Finder 返回的私有文件索引；stage 保存后再交给 rubrics agent。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr
    result_files: list[ReproductionResultFile] = Field(
        default_factory=list,
        description="优先列最终结果，再列实际需要的中间结果、协议和 uncertainty 证据，不返回全量目录清单。",
    )
    issues: list[ReproductionResultsIssue] = Field(
        default_factory=list, description="保留局部缺口，同时返回已找到的文件；空 result_files 不代表结果通过或不存在。",
    )


__all__ = [
    "ReproductionResultsWorkspace", "FindReproductionResultsInput",
    "ReproductionResultFile", "ReproductionResultsIssue", "FindReproductionResultsResult",
]
