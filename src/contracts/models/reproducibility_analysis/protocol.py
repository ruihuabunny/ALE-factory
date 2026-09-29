"""Experiment conventions and execution requirements, without execution."""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import (
    ExecutionRequirement,
    MaterialRequirement,
    ResourceEstimate,
)
from .common import ContractModel, EvidenceRef, NonEmptyStr


class ProtocolParameter(ContractModel):
    """一项固定参数；value 保留来源文本，不把公式或表达式自动执行。"""

    name: NonEmptyStr
    value: NonEmptyStr = Field(description="参数值的来源文本，包括必要的精度或表达式；作为数据保存，不自动执行。")
    unit: NonEmptyStr | None = Field(default=None, description="适用单位；null 表示未声明单位，不能据此推断为无量纲。")
    basis: NonEmptyStr = Field(description="说明参数取值来自来源要求、推导还是明确的计划选择。")
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ProtocolAssumption(ContractModel):
    """适用性前提与待确认事项；声明前提不代表已经验证成立。"""

    statement: NonEmptyStr = Field(description="协议成立所需的前提，声明它不等于已验证成立。")
    justification: NonEmptyStr = Field(description="前提适用于当前目标的依据及已知限制。")
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.issue_resolutions 的 issue_id，记录仍待确认的前提；[] 不自动证明前提成立。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ReproductionProtocol(ContractModel):
    """同一 target/sequence 所遵循的输入、方法与评估约定。

    方法说明表达科学过程，milestone 再表达执行依赖与产物。评估方法中
    明确指标、基线、数据划分、聚合方式等适用约定；不适用时说明原因。
    尚未确定的参数或环境需求由 pending_issue_refs 指向问题，不编造版本。

    execution_requirements/material_requirements/resource_estimates 直接复用
    上游类型；本阶段只更新静态依据，不填入虚构的实测值。估计的范围为
    本协议，多个备选协议的 wall_time 不相加；并发假设在 schedule_assumptions
    中说明。实际预算与 CPU/code-only 等约束由 ReproducibilityInput 绑定。
    """

    protocol_id: NonEmptyStr = Field(description="在当前 plan.protocols 中唯一。")
    description: NonEmptyStr
    input_artifact_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.artifacts 的 artifact_id，列出该协议所需输入；[] 表示未列出输入材料。",
    )
    parameters: list[ProtocolParameter] = Field(
        default_factory=list,
        description="本协议明确采用的固定参数及取值依据；尚未确定的参数通过 pending_issue_refs 记录。",
    )
    assumptions: list[ProtocolAssumption] = Field(
        default_factory=list,
        description="本协议的适用前提及依据；[] 不证明不存在必要前提。",
    )
    procedure: list[NonEmptyStr] = Field(
        default_factory=list,
        description="科学过程和必要方法约定；执行依赖另由 milestone 的 depends_on 与输入绑定表达。",
    )
    evaluation_method: NonEmptyStr = Field(description="说明适用的指标、基线、划分与聚合方法；不适用的部分注明理由。")
    randomness_controls: list[NonEmptyStr] = Field(
        default_factory=list,
        description="拟采用的种子、重复实验等控制方式；[] 不证明过程具有确定性。",
    )
    execution_requirements: list[ExecutionRequirement] = Field(
        default_factory=list,
        description="本协议的执行需求，复用上游类型；需求存在不表示环境已满足。",
    )
    material_requirements: list[MaterialRequirement] = Field(
        default_factory=list,
        description="本协议所需材料及已知可获得性；[] 不证明没有外部依赖。",
    )
    resource_estimates: list[ResourceEstimate] = Field(
        default_factory=list,
        description="本协议的静态资源区间估计；不是本阶段实测，备选协议的 wall_time 不累计相加。",
    )
    schedule_assumptions: NonEmptyStr | None = Field(
        default=None,
        description="资源估计所依赖的并发、调度和硬件假设；null 表示未声明。",
    )
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.issue_resolutions 的 issue_id，定位协议仍缺的规格、材料或证据。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["ProtocolParameter", "ProtocolAssumption", "ReproductionProtocol"]
