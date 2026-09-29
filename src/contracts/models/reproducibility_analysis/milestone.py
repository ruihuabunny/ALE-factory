"""Planned transitions between declared inputs and expected outputs."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    ComponentRef, ContractModel, EvidenceRef, NonEmptyStr, SourceMilestoneRef,
)


class MilestoneInput(ContractModel):
    """引用一个已有材料或当前 sequence 内前序步骤的产物。

    producer_milestone_id=null 表示外部提供，非 null 则引用同一 sequence
    的真实生产者。depends_on 记录顺序，artifact_ref 与 description 解释
    消费的具体产物及必要性。后续执行消费实际产物，不能重新生成一个同名
    文件冒充前序结果。required_criteria_refs 指定消费前必须通过的条件。
    """

    artifact_ref: NonEmptyStr = Field(description="引用当前 plan.artifacts 的 artifact_id，标明本步骤消费的具体材料状态。")
    producer_milestone_id: NonEmptyStr | None = Field(
        default=None,
        description="同一 sequence 内生成该产物的 milestone_id；null 表示外部提供的输入，不表示生产者未知。",
    )
    description: NonEmptyStr = Field(description="说明使用该输入的方式，以及它对当前步骤的必要性。")
    required_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.acceptance_criteria 的 criterion_id，消费该输入前须满足；[] 表示未另列输入专属条件。",
    )


class MilestonePlan(ContractModel):
    """一个里程碑的计划，不含运行状态、实际命令轨迹或 checkpoint。

    operation 描述应完成的工作和必要方法约束，允许等价实现。kind 表示
    工作性质，purpose 表示用途；reference_preparation 不自动成为最终
    benchmark 的必做项，task_candidate 仍需后续包装确认。

    source_milestone_refs 仅保留来源身份，未修订的步骤也可有来源；当前
    步骤的设计目的写入 rationale。相对上游的新增/修订/拆分/合并及其
    理由由 analysis.plan_changes 集中记录，不在 rationale 重述变更日志。
    全新步骤的来源可以为空。depends_on 引用同一 sequence 的 milestone_id，
    数组位置不承担依赖语义。

    kind='repair' 时，inputs 明确待修复的材料状态，operation 描述修复工作，
    expected_output_refs 引用修复后的新 ArtifactSpec；修改同一路径也保留
    新旧 artifact ID。验收条件或后续 verify milestone 定义如何确认修复。
    这里只声明工作，修复是否成功由后续执行证据确定。
    """

    milestone_id: NonEmptyStr = Field(description="在所属 sequence.milestones 内唯一；跨序列引用时须同时携带 sequence_id。")
    source_milestone_refs: list[SourceMilestoneRef] = Field(
        default_factory=list,
        description="上游来源 lineage；全新步骤可为 []，具体变换由 analysis.plan_changes 记录。",
    )
    objective: NonEmptyStr
    kind: Literal["prepare", "repair", "clarify", "reproduce", "verify", "aggregate"] = Field(
        description="本步工作的性质；repair 安排实际修复，verify 安排核验，均不表示已经完成。",
    )
    purpose: Literal["reference_preparation", "task_candidate", "both"] = Field(
        description="reference_preparation 为参考准备，task_candidate 为候选任务，both 兼有；最终任务归属由后续包装确定。",
    )
    rationale: NonEmptyStr = Field(description="这一步在当前完整计划中的设计目的，不重复变更理由。")
    target_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.targets 的 target_id，说明本步骤推进哪些复现目标。",
    )
    protocol_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.protocols 的 protocol_id；[] 表示未显式绑定协议，不解除输入约束。",
    )
    component_refs: list[ComponentRef] = Field(
        default_factory=list,
        description="引用上游质量分析中的实验/评估组件及可选步骤，保留研究内容对应关系。",
    )
    depends_on: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用同一 sequence 中必须先完成的 milestone_id；[] 表示无显式前序依赖，列表位置不决定执行顺序。",
    )
    inputs: list[MilestoneInput] = Field(default_factory=list, description="本步骤消费的材料及生产者绑定，表达具体数据/状态依赖。")
    precondition_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.acceptance_criteria 的 criterion_id，启动本步前须满足；[] 不免除 inputs 中的验收要求。",
    )
    operation: NonEmptyStr = Field(description="计划完成的工作及必要方法约束；repair 时说明修改对象和内容，不声称已实施。")
    expected_output_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.artifacts 中本步骤将生成的产物；修复前后不同状态使用不同 artifact_id。",
    )
    acceptance_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.acceptance_criteria 的 criterion_id，定义本步骤及其产物的局部验收。",
    )
    editable_targets: list[NonEmptyStr] = Field(
        default_factory=list,
        description="本步骤计划修改的文件、配置或对象范围；[] 表示未声明，不代表可任意修改。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["MilestoneInput", "MilestonePlan"]
