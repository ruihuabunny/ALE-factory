"""Stage 4 report 的最小字段投影，供任务构造使用。

结构为 schema_version、sequence[]，每条 sequence 保存 sequence_id 和
milestone[]；每个 milestone 仅保存 milestone_id、objective、operation。
objective 与 operation 沿用上游的非空字符串定义。材料选择和字段提取
由 stage 负责，本模块只声明字段、类型和基础约束。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr


class ReproducibilityMilestoneContext(ContractModel):
    """一个选定 milestone 的目标与计划操作。"""

    milestone_id: NonEmptyStr = Field(description="保留上游 milestone_id。")
    objective: NonEmptyStr = Field(description="保留上游 milestone 的 objective 内容。")
    operation: NonEmptyStr = Field(description="保留上游 milestone 的 operation 内容。")


class ReproducibilitySequenceContext(ContractModel):
    """一条选定 sequence 及其 milestone 投影。"""

    sequence_id: NonEmptyStr = Field(description="保留上游 sequence_id。")
    milestone: list[ReproducibilityMilestoneContext] = Field(
        default_factory=list,
        description="按上游列表顺序保存选定 milestones 的字段投影。",
    )


class ReproducibilityReportContext(ContractModel):
    """供 task prompt 等构造 agent 使用的紧凑复现上下文。"""

    schema_version: Literal["0.1"] = "0.1"
    sequence: list[ReproducibilitySequenceContext] = Field(
        default_factory=list,
        description="按上游列表顺序保存选定 sequences 的字段投影。",
    )


__all__ = [
    "ReproducibilityMilestoneContext",
    "ReproducibilitySequenceContext",
    "ReproducibilityReportContext",
]