"""Agent analysis and the stage's report envelope; no evaluator decision yet."""

from __future__ import annotations

from pydantic import AwareDatetime, Field

from .changes import PlanChange
from .common import SCHEMA_VERSION, CheckResult, ContractModel, NonEmptyStr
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
    coverage: CheckResult = Field(description="限定范围的静态分析完整性检查；pass 不表示计划已执行、问题已修复或结果已复现。")
    summary: NonEmptyStr


class ReproducibilityReport(ContractModel):
    """stage 为一次 workflow 分析组装的报告。

    input 保存轻量的固定输入绑定，原 TriageReport 由引用及摘要追溯，不
    将整个上游报告再次深嵌入。report_id/created_at 由 stage 提供。
    当前草稿不预设新的准入 policy、最终 decision 或执行成功字段；这些
    需要在 contract 审阅后与 validation/evaluator 的职责一起确定。
    stage 运行失败、跳过和批次计数不冒充正常分析结果。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    report_id: NonEmptyStr = Field(description="由 stage 为本次报告提供的唯一标识，与输入、计划和 workflow 的 ID 分开。")
    created_at: AwareDatetime = Field(description="由 stage 提供的带时区报告生成时间，建议使用 UTC。")
    input: ReproducibilityInput = Field(description="本次实际采用的固定输入绑定，不嵌入完整上游报告。")
    analysis: ReproducibilityAnalysis = Field(description="与该输入对应的分析、完整计划和净变更记录。")


__all__ = ["ReproducibilityAnalysis", "ReproducibilityReport"]
