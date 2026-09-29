"""A complete milestone sequence and explicit relations between alternatives."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ContractModel, EvidenceRef, NonEmptyStr, SourceSequenceRef
from .milestone import MilestonePlan


class MilestoneSequence(ContractModel):
    """围绕既定目标、起点与终点组织的一条依赖图。

    milestones 的展示顺序建议采用拓扑顺序，实际依赖由 depends_on 和
    产物引用确定；独立节点可以并发。initial_input_refs 为外部输入，
    final_output_refs 为必需最终产物。completion_criteria_refs 是整体
    验收，检查端到端关系，不能以局部通过的计数替代。

    第一版只允许 sequence 内的产物生产依赖。若两个部分共享必需的
    中间状态，将它们组织为同一个 sequence 的不同分支，避免跨序列
    备选关系与执行依赖混淆。source refs 只记录上游 lineage，未修订的序列
    同样可以有来源。相对上游的修订和理由由 analysis.plan_changes 保存；
    rationale 解释当前序列的目标组织和边界，不重复记录变更日志。
    """

    sequence_id: NonEmptyStr = Field(description="在当前 plan.sequences 中唯一，不依据列表位置生成来源关系。")
    source_sequence_refs: list[SourceSequenceRef] = Field(
        default_factory=list,
        description="上游候选的来源 lineage；新建序列可为 []，变更操作和理由由 analysis.plan_changes 记录。",
    )
    objective: NonEmptyStr
    rationale: NonEmptyStr = Field(description="当前序列的目标组织、起点和终点的设计依据。")
    target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.targets 的 target_id，限定整条序列要完成的目标。",
    )
    protocol_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.protocols 的 protocol_id，说明序列采用的协议；[] 表示未显式绑定。",
    )
    initial_input_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.artifacts 中从序列外部提供的输入，不把内部步骤产物列为起始输入。",
    )
    milestones: list[MilestonePlan] = Field(
        default_factory=list,
        description="序列内的步骤定义；依赖决定执行顺序，独立节点可并发，[] 不表示序列已完成。",
    )
    final_output_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.artifacts 的 artifact_id，列出整条序列必须交付的最终产物。",
    )
    completion_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.acceptance_criteria 的 criterion_id，检查整体目标与端到端产物关系，不由局部通过计数替代。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class SequenceGroup(ContractModel):
    """一个计划内必需完成的序列组，明确 all 与 any 的组合语义。

    all：组内全部序列共同完成该组目标。any：组内序列是可替代方案，
    至少一条完整完成该组目标。计划中的全部 groups 都是必需的。
    target_refs 定义组的共同目标，防止把目标不同的序列误作替代方案。
    第一版每条 sequence 归属一个 group；具体执行选择由后续 stage 记录。
    """

    group_id: NonEmptyStr = Field(description="在当前 plan.sequence_groups 中唯一。")
    target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.targets 的 target_id；any 组中的每个备选都应完整覆盖这些共同目标。",
    )
    sequence_ids: list[NonEmptyStr] = Field(
        min_length=1,
        description="引用当前 plan.sequences 的 sequence_id；组内至少一条，每条序列归属一个组。",
    )
    completion_mode: Literal["all", "any"] = Field(
        description="all 要求组内全部序列完成；any 要求至少一条完整完成。计划中的全部组均需满足。",
    )
    reason: NonEmptyStr


__all__ = ["MilestoneSequence", "SequenceGroup"]
