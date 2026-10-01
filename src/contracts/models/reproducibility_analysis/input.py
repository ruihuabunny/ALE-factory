"""Stage-assembled input bindings; no upstream loading or admission logic."""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.suitability_policy import ExecutionConstraints
from ..quality_suitability_triage.triage import TriageScope
from .common import (
    SCHEMA_VERSION, ContractModel, DocumentRef, GitCommitSha, NonEmptyStr, TriageDecision,
)


class TriageReportRef(DocumentRef):
    """固定上游报告的引用；report_id 与 decision 由 stage 从该报告提取。"""

    report_id: NonEmptyStr = Field(description="从所引用 TriageReport 提取的原始 report_id，与 ref 和 sha256 对应。")
    decision: TriageDecision = Field(
        description="上游报告的原始决定；allow/review/reject 均可继续分析，reject 进入 repair 规划，由 router/stage 分流，不由 agent 改写。",
    )


class ReproducibilityInput(ContractModel):
    """一个固定来源/commit/workflow scope 的分析输入。

    allow / review / reject 均可继续分析；reject 交由 router/stage 依据
    原始问题进入 repair 规划。保留原始 decision，形成计划不表示已修复。
    unknown 是单项检查状态，不是 TriageReport 的第四种 decision。
    不能仅依赖 viable_sequence_ids 过滤候选，否则待修复候选会被丢失。

    selected_source_sequence_ids 显式列出本次要细化的上游候选；[] 仅表示
    尚无候选被指定，仍可依据固定 scope 形成有证据的新计划。它不表示自动
    选中所有序列。相关 fail/unknown、deferred checks 和未关闭许可问题需
    从完整报告提取，包括 required=False 的检查，不能只收 decision_reasons。

    上游报告、预算文件的真实内容由调用方解析并提供，引用字符串本身不是
    agent 已读过材料的证明。以下绑定字段由 stage 提取，不让 agent 重猜。
    budget_profile 是本次实际选用并冻结的预算文件；没有可解析预算属于
    输入准备缺口，不以空值或无限预算替代。本模块不执行这些准备工作。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(description="由调用方为本次固定分析输入提供的标识，输出 analysis.input_id 沿用它。")
    upstream_triage: TriageReportRef = Field(description="固定上游报告的来源绑定；调用方仍需解析并向 agent 提供实际材料。")
    source_id: NonEmptyStr = Field(description="沿用上游 manifest 的仓库来源 ID，不重新根据名称猜测。")
    commit_sha: GitCommitSha = Field(description="本次分析绑定的仓库 commit，与 source_id 和 snapshot_ref 一致。")
    snapshot_ref: NonEmptyStr = Field(description="该 commit 对应源码快照的可解析位置；引用不代表已执行其中代码。")
    scope: TriageScope = Field(description="沿用上游选定的 workflow、论文、数据集及范围，不默默扩大或缩小。")
    selected_source_sequence_ids: list[NonEmptyStr] = Field(
        description="从上游候选选定的 sequence_id，可包含 review 候选；[] 表示尚未指定，不自动全选。",
    )
    execution_constraints: ExecutionConstraints = Field(description="本次实际适用的执行约束；不因上游总体 allow 而解除。")
    budget_profile: DocumentRef = Field(description="实际采用的固定预算文件及内容摘要；必须可解析，不能把缺失预算当作无限。")
    analysis_instructions: list[NonEmptyStr] = Field(
        default_factory=list,
        description="调用方补充的本次分析要求；[] 表示无补充，不解除既有范围与约束。",
    )


__all__ = ["TriageReportRef", "ReproducibilityInput"]
