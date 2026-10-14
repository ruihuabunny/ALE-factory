"""Agent analysis and the stage's report envelope; no evaluator decision yet."""

from __future__ import annotations

from pydantic import AwareDatetime, Field

from .changes import PlanChange
from .candidate_disposition import CandidateDisposition
from .common import SCHEMA_VERSION, CheckResult, ContractModel, DocumentRef, NonEmptyStr
from .handoff import DeferredWorkItem, PendingPlanningResult, StageError, StageStatus
from .input import ReproducibilityInput
from .plan import ReproductionPlan


class ReproducibilityAnalysis(ContractModel):
    """agent 的分析输出；coverage 是有范围的静态分析完整性检查。

    input_id 必须关联实际输入。coverage=pass 不表示计划已执行、修复已
    完成或论文结果已复现。无法形成完整计划时保留问题和部分结构，在
    coverage/summary 中说明缺口，不编造 milestone、oracle 或阈值。

    plan 是本轮完整的修订方案；plan_changes 记录从固定上游候选到该
    方案的净变换。它不是按顺序执行的 patch，也不能代替最终 plan。
    无实质变更时显式输出 []；[] 不证明所有对象已正确投影或问题已解决。
    单纯建模、ID 规范化不要求逐项生成 change。所有引用与变更覆盖的
    语义检查留待后续 validation，本模型不实施这些跨对象判断。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(description="必须对应本轮 ReproducibilityInput.input_id。")
    plan: ReproductionPlan = Field(description="本轮最终完整方案，包含保留和新增/修改对象；下游无需先应用 plan_changes 才能读取。")
    plan_changes: list[PlanChange] = Field(
        description="相对固定上游报告的计划净变换；无变更时必须显式填写 []。",
    )
    candidate_dispositions: list[CandidateDisposition] = Field(
        default_factory=list,
        description="本轮候选的修订/撤回及依据；引用已选局部结果或明确提供的 stale-result feedback。与相对固定上游的 plan_changes 分开，不改写历史。",
    )
    coverage: CheckResult = Field(description="限定范围的静态分析完整性检查；pass 不表示计划已执行、问题已修复或结果已复现。")
    summary: NonEmptyStr


class ReproducibilityReport(ContractModel):
    """stage 为一次 workflow 分析组装的报告。

    input 保存轻量的固定输入绑定，原 TriageReport 由引用及摘要追溯，不
    将整个上游报告再次深嵌入。report_id/created_at 由 stage 提供。
    所有已启动且能完成持久化的运行均生成报告，包括提前停止和异常。
    analysis 只保存最后通过全局语义校验的版本，可为 null；旧版 analysis
    不覆盖后续待办。status=completed 仅表示当前材料的规划完成，不表示
    修复或复现成功。运行错误写入 error，不能伪装成 agent 分析结果。
    stage 5 消费报告、安排 open issues；尚未完成的规划仍由 owner_stage
    处理。pending_result_refs 不可直接执行，也不自动 patch analysis.plan。
    未开始的输入准备错误没有本报告；强制杀进程/写盘失败不保证落盘。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    report_id: NonEmptyStr = Field(description="由 stage 为本次报告提供的唯一标识，与输入、计划和 workflow 的 ID 分开。")
    created_at: AwareDatetime = Field(description="由 stage 提供的带时区报告生成时间，建议使用 UTC。")
    input: ReproducibilityInput = Field(description="本次实际采用的固定输入绑定，不嵌入完整上游报告。")
    status: StageStatus = Field(description="本次 stage 的终止状态；与准入 decision 和执行成功分开。")
    stop_reason: NonEmptyStr = Field(description="实际停止原因，包括 completed/no_progress/budget_exhausted/blocked/runtime_error/cancelled。")
    analysis: ReproducibilityAnalysis | None = Field(description="最后通过全局校验的分析，可能仍不完整；无此结果时为 null。")
    context_ref: DocumentRef = Field(description="固定 TriageContext，保留未处理的上游目标、问题和准备缺口。")
    materials_ref: DocumentRef = Field(description="终止时的实际材料与草稿绑定；不声明支持自动 resume。")
    feedback_ref: DocumentRef = Field(description="完整反馈快照，保留未解决项的正文、来源与对象定位。")
    pending_result_refs: list[PendingPlanningResult] = Field(description="全部尚待处置的已接受候选；不包含拒绝、重复或已吸收的结果。")
    deferred_items: list[DeferredWorkItem] = Field(description="未完成规划和未解决反馈的显式交接清单，不把待办标成 resolved。")
    open_issue_refs: list[NonEmptyStr] = Field(description="引用 analysis.plan.issue_resolutions 中全部 disposition=open 的 issue_id；沿用其 owner_stage、动作、阻塞范围和关闭条件。")
    error: StageError | None = Field(description="failed/cancelled 的原始异常摘要；正常完成或停止时为 null。")


__all__ = ["ReproducibilityAnalysis", "ReproducibilityReport"]
