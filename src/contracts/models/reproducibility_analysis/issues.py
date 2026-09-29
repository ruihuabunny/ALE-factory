"""Traceable plans for defects, evidence gaps, conflicts, and handoffs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    CheckResult, ContractModel, EvidenceRef, MilestoneRef, NonEmptyStr, SourceCheckRef,
)


class IssueResolutionPlan(ContractModel):
    """保留问题事实、处理方式与未来关闭条件；计划不等于解决结果。

    source_checks 可引用多个具有共同根因的上游检查。新发现的问题可以
    没有上游引用，但需提供依据。上游 status 不被本对象改写；analysis_check
    只表达本阶段实际完成的静态核对，并清楚限定 scope。

    repair 面向已确认缺陷；verify 面向待补证据；clarify 面向冲突；handoff
    指明其他责任阶段；out_of_scope 给出不适用当前目标的理由。一个根因
    需要先核验再修复时，可由多个 milestone 实现这份 resolution plan。

    本对象保存问题及其处置/关闭条件，计划怎样改变由 PlanChange 表达。
    PlanChange.issue_refs 单向引用这里的 issue_id，不再保存一份反向列表。
    resolving_milestone_refs 引用最终 plan 中安排的真实修复/核验步骤；
    不能用 change_id 代替 milestone_id。修改计划本身不关闭执行问题。

    disposition=resolved_by_analysis 仅用于静态证据已解决的命题，例如
    已定位缺失说明；不能用来表示尚未执行的修复、资源实测或 grader 稳定性。
    planning 本身不改变 open。blocked_milestone_refs 是尚不能启动的步骤，
    resolving_milestone_refs 是解决问题的步骤，避免把修复步骤自身阻断。
    """

    issue_id: NonEmptyStr = Field(
        description="在当前 plan.issue_resolutions 中唯一，供 PlanChange 和 pending_issue_refs 引用。",
    )
    source_checks: list[SourceCheckRef] = Field(
        default_factory=list,
        description="定位上游原始检查或原因；新发现的问题可为 []，仍需记录其依据。",
    )
    category: Literal["defect", "evidence_gap", "conflict", "access_gap", "other"] = Field(
        description="问题性质：缺陷、证据缺口、冲突、访问缺口或其他；与准入 decision 分开。",
    )
    finding: NonEmptyStr = Field(description="具体问题、影响和已知范围，保留未知或失败事实。")
    affected_target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用当前 plan.targets 的 target_id；[] 表示未绑定具体目标，不自动认定为范围外。",
    )
    action: Literal["repair", "verify", "clarify", "handoff", "out_of_scope"] = Field(
        description="repair 修缺陷，verify 补证据，clarify 解冲突，handoff 移交，out_of_scope 说明不适用；不是完成状态。",
    )
    handling_reason: NonEmptyStr = Field(description="为何采取此问题处置方式；具体计划变更理由写入 PlanChange。")
    owner_stage: NonEmptyStr = Field(description="使用项目实际的责任阶段名，不预设后续命名。")
    disposition: Literal["open", "resolved_by_analysis", "out_of_scope"] = Field(
        default="open",
        description="open 尚未解决；resolved_by_analysis 仅用于静态证据已解决的命题；out_of_scope 为有理由的不适用。写好计划不关闭执行问题。",
    )
    analysis_check: CheckResult | None = Field(
        default=None,
        description="本阶段实际完成的静态核对及证据；null 表示未提供该结果，不表示问题已解决。",
    )
    resolving_milestone_refs: list[MilestoneRef] = Field(
        default_factory=list,
        description="最终 plan 中负责处理问题的 milestone；不是 PlanChange 引用。",
    )
    blocked_milestone_refs: list[MilestoneRef] = Field(
        default_factory=list,
        description="最终 plan 中需等待问题关闭才能启动的 milestone。",
    )
    closure_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用最终 plan.acceptance_criteria，定义关闭该问题需要满足的条件。",
    )
    required_evidence: list[NonEmptyStr] = Field(
        default_factory=list,
        description="未来关闭问题所需的具体证据，handoff 时也应明确；不是已取得材料的清单。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["IssueResolutionPlan"]
