"""Bounded scientific or workflow targets for reproduction planning."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ComponentRef, ContractModel, EvidenceRef, NonEmptyStr


class ClaimRef(ContractModel):
    """定位某个具体来源命题；命题可以来自论文，也可以来自仓库材料。"""

    statement: NonEmptyStr = Field(description="待检验的具体来源命题；记录该命题不表示已认定为真。")
    location: NonEmptyStr = Field(description="命题在论文或仓库材料中的可定位位置，如章节、页码或源码路径。")
    source_version: NonEmptyStr | None = Field(default=None, description="该命题来源的已知版本；null 表示未另行标注。")
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ReproductionTarget(ContractModel):
    """说明要重建的结果或要核验的方法/局部工作流行为。

    paper_result 表示重建指定论文结果；method_property 表示核验方法性质；
    workflow_behavior 表示固定工作流行为。完成后两者不能宣称整篇论文已复现。
    claims 记录要检验的来源命题，不预先认定命题为真。论文结果重建应区分
    实验过程的有效性与结果是否支持来源命题，不能为了复现而强求正结论。

    scope 对应输入的固定 workflow 范围。提出扩大范围时明确记录变更；
    scope_change_reason 本身不构成扩大范围的授权或已完成上游核验。
    acceptance_criteria_refs 只引用所有适用方案共同需要的目标条件；绑定
    某条备选产物的具体比较放在对应 sequence，避免强制执行未选中的备选。
    """

    target_id: NonEmptyStr = Field(description="在当前 plan.targets 中唯一，供 sequence、milestone 和 issue 引用。")
    objective: NonEmptyStr
    target_kind: Literal["paper_result", "method_property", "workflow_behavior"] = Field(
        description="paper_result 重建指定论文结果；method_property 核验方法性质；workflow_behavior 核验局部工作流行为。",
    )
    scope: NonEmptyStr = Field(description="当前目标覆盖的对象、条件与边界，对应输入的固定 workflow scope。")
    scope_change_reason: NonEmptyStr | None = Field(
        default=None,
        description="提出改变上游 scope 的理由；null 表示未提出变更，非空也不代表已获准扩展。",
    )
    component_refs: list[ComponentRef] = Field(
        default_factory=list,
        description="关联上游质量分析中的具体实验或评估组件，不复制组件定义。",
    )
    claims: list[ClaimRef] = Field(
        default_factory=list,
        description="当前目标实际要检验的来源命题；[] 表示未列出，不证明不存在待核验主张。",
    )
    protocol_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.protocols 的 protocol_id；[] 表示未显式绑定协议，不解除输入约束。",
    )
    acceptance_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.acceptance_criteria 的 criterion_id，只列适用方案共有的目标条件；备选专属条件放在 sequence。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["ClaimRef", "ReproductionTarget"]
