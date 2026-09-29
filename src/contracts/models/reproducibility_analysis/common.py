"""Shared types and references for the reproducibility-analysis contract draft.

沿用现有 contract 的基础配置、证据、组件引用和检查状态。此包只声明
字段、类型、基础约束和语义约定；不执行跨字段校验、准入规则或实验。

计划内 target/protocol/artifact/oracle/criterion/issue/sequence/group ID
分别在各自集合内唯一；milestone ID 在所属 sequence 内唯一。上游 ID
保持原值，通过 report_id / sequence_id 明确命名空间，不按名称猜测关联。
EvidenceRef 沿用项目现有语义，编号规范化仍由 stage 负责。
"""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import ComponentRef
from ..quality_suitability_triage.common import (
    SCHEMA_VERSION,
    CheckResult,
    CheckStatus,
    ContractModel,
    EvidenceRef,
    GitCommitSha,
    NonEmptyStr,
    Sha256,
    TriageDecision,
)


class DocumentRef(ContractModel):
    """由调用方绑定的文件引用及内容摘要；本模型不读取文件。"""

    ref: NonEmptyStr = Field(description="由调用方解析的固定文件位置或文档引用；此字段不触发读取。")
    sha256: Sha256 = Field(description="所引用文件实际内容的 SHA-256，用于绑定本次输入版本。")


class SourceSequenceRef(ContractModel):
    """引用上游候选的来源身份；修订操作和变更理由由 PlanChange 记录。"""

    report_id: NonEmptyStr = Field(description="所属上游 TriageReport.report_id，沿用原始报告身份。")
    sequence_id: NonEmptyStr = Field(description="该上游报告中候选序列的 sequence_id，不是本轮新序列 ID。")


class SourceMilestoneRef(ContractModel):
    """保留上游步骤的来源身份，可有多个来源；不编码拆分/合并操作。"""

    report_id: NonEmptyStr = Field(description="所属上游 TriageReport.report_id。")
    sequence_id: NonEmptyStr = Field(description="上游 milestone 所属候选的 sequence_id。")
    milestone_id: NonEmptyStr = Field(description="在该上游 sequence 内解析的 milestone_id，保留原值。")


class MilestoneRef(ContractModel):
    """当前计划内的里程碑引用；与 SourceMilestoneRef 的命名空间分开。"""

    sequence_id: NonEmptyStr = Field(description="当前最终 plan.sequences 中的 sequence_id。")
    milestone_id: NonEmptyStr = Field(description="在指定最终 sequence 的 milestones 中解析的 milestone_id。")


class SourceCheckRef(ContractModel):
    """精确定位上游检查/原因，保留事实状态与准入动作的区别。

    result_pointer 是相对于该报告根的 JSON Pointer，定位实际结果或原因；
    check_path 是对应的规则路径。二者不互相替代，也不作为代码执行。
    decision_reason 未必对应单一 CheckResult，此时 original_status 为 null，
    不能从 review/reject 自动推导 fail。paper_id 用于跨论文消歧。
    """

    report_id: NonEmptyStr = Field(description="包含该检查或原因的上游 TriageReport.report_id。")
    result_pointer: NonEmptyStr = Field(
        description="相对于完整上游报告根的 JSON Pointer，如 /deferred_checks/0；不是裁剪视图中的位置。",
    )
    check_path: NonEmptyStr | None = Field(
        default=None,
        description="对应的上游规则路径；null 表示未绑定具体规则，不代替 result_pointer。",
    )
    paper_id: NonEmptyStr | None = Field(default=None, description="质量检查所属的上游论文 ID；非论文专属记录可为 null。")
    object_ids: list[NonEmptyStr] = Field(
        default_factory=list,
        description="检查定位的上游对象 ID，按原记录的范围解析；[] 不表示检查已通过。",
    )
    original_status: CheckStatus | None = Field(
        default=None,
        description="保留原 CheckResult 状态；原因记录无单一检查状态时为 null，不能从 review 推断 fail。",
    )


__all__ = [
    "SCHEMA_VERSION", "CheckResult", "CheckStatus", "ComponentRef",
    "ContractModel", "EvidenceRef", "GitCommitSha", "NonEmptyStr", "Sha256",
    "TriageDecision", "DocumentRef", "SourceSequenceRef", "SourceMilestoneRef",
    "MilestoneRef", "SourceCheckRef",
]
