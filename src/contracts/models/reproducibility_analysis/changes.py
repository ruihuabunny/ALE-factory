"""Net changes from upstream candidate plans to the full revised plan.

PlanChange 表示计划层面的修改，不是代码 patch，也不是修复成功记录。
本轮 before 统一引用 ReproducibilityInput.upstream_triage 固定的报告；
after 统一引用 ReproducibilityAnalysis.plan 中的最终对象。记录之间没有
隐含执行顺序，也不引用本轮尚未输出的中间版本。下游直接消费完整 plan。

此文件只定义 contract，不解析 JSON Pointer、不应用修改、不执行验证。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .common import ContractModel, EvidenceRef, NonEmptyStr


PlanObjectKind = Literal[
    "plan", "target", "protocol", "artifact", "oracle", "criterion",
    "sequence", "milestone", "sequence_group",
]

PlanChangeOperation = Literal["add", "revise", "split", "merge", "remove", "relink"]

ObjectPointer = Annotated[str, Field(min_length=1, pattern=r"^/")]


class SourcePlanObjectRef(ContractModel):
    """精确引用固定上游报告中的计划对象或计划定义片段。

    report_id 必须等于本轮 input.upstream_triage.report_id，其文件版本由
    输入中的 SHA-256 绑定。result_pointer 是相对于完整报告根的 JSON
    Pointer，例如 /suitability_analysis/task_construction/
    sequential_milestone_candidates/0/milestones/1；不相对于裁剪后的视图。

    object_kind 表达该片段的计划角色，不要求上游使用同名模型。上游
    artifact_id 可能仅在 milestone 内唯一，因此完整定位以报告与 pointer
    为准，不能只按 object_id 查找。object_id 沿用已有 ID；自然语言验收
    条件等没有 ID 的片段填 null，不为它们编造上游 ID。
    """

    report_id: NonEmptyStr = Field(description="本轮 input.upstream_triage.report_id。")
    result_pointer: ObjectPointer = Field(description="相对于完整上游报告根的 JSON Pointer。")
    object_kind: PlanObjectKind = Field(description="上游片段在计划中的语义角色，不要求上游模型具有同名类型。")
    object_id: NonEmptyStr | None = Field(
        default=None,
        description="上游对象已有的 ID；无 ID 的片段为 null，定位仍由 result_pointer 完成。",
    )


class PlanObjectRef(ContractModel):
    """引用本轮最终 plan 的对象，不复制对象定义。

    object_kind 决定查询集合：criterion 对应 plan.acceptance_criteria，
    sequence_group 对应 plan.sequence_groups，其余名称按 plan 同名集合
    解析。plan 类型的 object_id 等于 plan.plan_id。

    milestone 类型的 object_id 是 milestone_id，必须同时指定 sequence_id；
    其他类型的 ID 在对应 plan 集合内唯一，sequence_id 填 null。after_refs
    只指向本轮最终 plan 中真实存在的定义，不指向中间草稿或待创建占位符。
    """

    object_kind: PlanObjectKind = Field(
        description="决定在最终 plan 的哪个集合解析 ID；criterion 对应 acceptance_criteria，sequence_group 对应 sequence_groups。",
    )
    object_id: NonEmptyStr = Field(
        description="最终 plan 中该角色的真实 ID；milestone 使用 milestone_id，plan 使用根 plan_id。",
    )
    sequence_id: NonEmptyStr | None = Field(
        default=None,
        description="仅 milestone 使用，指向该 milestone 所属的最终 sequence。",
    )


class PlanChange(ContractModel):
    """一个有界的旧对象到新对象的净变换及其原因。

    operation 约定如下，跨字段关系留待后续 validation 实现：
    - add：before=[]，after 非空；新增计划对象。
    - revise：1 个 before -> 1 个 after，角色相同，修改该对象的计划内容。
    - split：1 个 before -> 多个 after，角色相同，拆分 milestone 或 sequence。
    - merge：多个 before -> 1 个 after，角色相同，合并 milestone 或 sequence。
    - remove：before 非空，after=[]；删除需说明不再适用的依据，不能借此
      丢弃必须完成的目标、验收、问题或约束。
    - relink：1 个 before -> 1 个 after，角色相同，仅调整现有对象的依赖、
      输入绑定、协议/验收引用或序列组关系。新增节点自己的依赖随 add 描述。

    before/after 是同一变更的对象集合，不是按下标配对的批量编辑列表。
    实际字段和边的最终值写在完整 plan 中；reason 解释净修改及其依据。
    同一字段本轮多次修改应归并成相对上游的最终差异，不模拟 patch 执行。
    对象 ID 规范化或换成新模型的普通投影不单独算 substantive change。

    issue_refs 指向同一 analysis.plan.issue_resolutions 的 issue_id；
    无 issue 的合理计划扩展可以用 []，但仍需 reason。关联仅在本侧保存，
    IssueResolutionPlan 不另存反向 change ID 列表。source_*_refs 只提供
    来源 lineage，具体修订方式和变更理由以本对象为准。

    插入 kind='repair' 的 milestone 只表示安排了未来修复。无论新增了
    多少 PlanChange，都不能据此将执行问题的 disposition 从 open 改成已解决。
    """

    change_id: NonEmptyStr = Field(description="在本轮 analysis.plan_changes 内唯一。")
    issue_refs: list[NonEmptyStr] = Field(
        description="引用 analysis.plan.issue_resolutions；无关联问题时显式填写 []。",
    )
    operation: PlanChangeOperation = Field(
        description="add 为新增，revise 为修改，split/merge 为拆分/合并，remove 为删除，relink 为重连引用；记录净变换，不执行 patch。",
    )
    before_refs: list[SourcePlanObjectRef] = Field(
        description="固定上游报告中的旧对象；add 时显式填写 []。",
    )
    after_refs: list[PlanObjectRef] = Field(
        description="analysis.plan 中最终的新对象；remove 时显式填写 []。",
    )
    reason: NonEmptyStr = Field(description="解释修改了什么、为什么修改及其范围。")
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = [
    "PlanObjectKind", "PlanChangeOperation", "SourcePlanObjectRef", "PlanObjectRef",
    "PlanChange",
]
