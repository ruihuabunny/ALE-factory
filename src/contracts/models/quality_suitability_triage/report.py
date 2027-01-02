"""One workflow-scope triage report for one evaluation run.


一份报告绑定一个 TriageInput，即一个固定来源、commit、workflow、选定
scope 和 policy。一个 workflow 可以关联多篇论文；各篇质量分析按 paper_id
绑定，适用性分析统一面向这个 workflow scope。同一 workflow 在不同 scope、
commit 或 policy 下重跑时，应生成新的 report_id。

agent 提供 QualityAnalysis / SuitabilityAnalysis；evaluator 生成决定、
准入原因、序列级 allow 的候选 ID 及 DeferredCheck；stage 组装并保存报告。
allow/review/reject 均是正常分析报告的决定；运行错误与决定导致的停止分别记录。
本文件只定义字段和基础约束，不调用 agent、不读写文件、不执行准入规则。
运行错误、许可筛选跳过、日志和批次计数由 stage 运行记录及 summary 承载。

跨对象语义约定，由 src/contracts/validation/quality_suitability_triage/、
evaluator 及调用方按职责核验：
- triage_input 的上游引用、哈希、许可范围、快照和预算绑定仍然有效；
- paper_id 属于输入 scope、互不重复，并与 analysis 中论文身份一致；
  尚缺某篇分析属于覆盖不完整，按 on_incomplete 处理，不能默默省略；
- suitability_analysis.scope_id 与输入一致，组件引用在相应论文分析中可解析；
- 每个候选 sequence_id 恰有一份 SequenceDecision，不包含未声明的候选；
- 原分析中的结构/引用错误仍是验证错误，不能包装成普通 review/reject；
- DecisionReason 的 policy_path、paper_id 和 object_ids 指向合法规则及对象，
  action 与当前 policy 一致；序列内原因只能定位到该序列涉及的对象；
- viable_sequence_ids 无重复，按候选声明顺序列出所有序列级 allow 的 ID；
- 根级决定由公共检查、范围完整性和可行候选数量等按 policy 聚合，
  不把全部序列的决定直接取 AND；
- DeferredCheck 确实来自规则允许延期的 unknown，范围、对象和负责阶段一致；
  不从任意 pending_checks 文本直接推导延期，也不将 unknown 改写为 pass。

这些条件由独立语义校验及 evaluator 负责，本模块不添加 model_validator。
"""

from __future__ import annotations

from pydantic import AwareDatetime, Field

from .ALE_suitability import SuitabilityAnalysis
from .agent_context import WorkflowContext
from .common import (
    SCHEMA_VERSION,
    BlockingAction,
    ContractModel,
    DeferredCheck,
    NonEmptyStr,
    TriageDecision,
)
from .research_quality import QualityAnalysis
from .triage import TriageInput


class PaperQualityAnalysis(ContractModel):
    """一篇选定论文在当前 workflow scope 下的质量分析。

    paper_id 沿用 manifest 的 ID，不依据标题或列表位置重新生成。
    analysis 中保留既有论文、仓库和数据身份；外层 ID 负责与 TriageScope
    及 SuitabilityAnalysis.ComponentRef 建立明确关联。
    同一论文参与多个 workflow 时，质量分析的实际范围须分别对应各自输入。
    """

    paper_id: NonEmptyStr
    analysis: QualityAnalysis


class DecisionReason(ContractModel):
    """evaluator 产生的一项准入原因；其作用范围由所在父对象确定。

    放在 TriageReport.decision_reasons 中时，作用于整个 workflow scope；
    放在 SequenceDecision.decision_reasons 中时，只作用于该候选序列。
    检查事实、证据及原始状态保留在分析中，此处记录规则应用后的影响。

    policy_path 相对 TriagePolicy，指向 CheckRule 或参与判断的 policy 参数，
    如 quality.experiments.method_rigor、suitability.min_viable_sequences、
    suitability.task_construction.min_milestones 或 on_incomplete。
    参数对应的处理动作仍按 policy 约定解析，不对字符串使用 eval。

    paper_id 用于质量分析中的论文命名空间。object_ids 沿用已有实验、评估、
    步骤、序列、里程碑或变体 ID，具体命名空间按规则路径和父对象解析。
    [] 明确表示父对象的整体范围，例如全局可行候选数量不足；不能用空列表
    代替本应定位到具体组件的原因，也不能为缺失的分析对象编造 ID。

    这里只记录使本层不能判为 allow 的 review/reject 原因；review 不等于
    停止后续分析，也不能从该动作推断事实检查一定为 fail。可延期 unknown
    通过 DeferredCheck 记录；可选检查的普通观察继续保留在原分析中。
    """

    policy_path: NonEmptyStr
    paper_id: NonEmptyStr | None = None
    object_ids: list[NonEmptyStr] = Field(
        description="被该原因定位的已有对象；整体原因显式填写空列表。",
    )
    action: BlockingAction
    reason: NonEmptyStr = Field(
        description="说明观察或缺口如何触发此规则及其阻断动作。",
    )


class SequenceDecision(ContractModel):
    """一个备选里程碑序列的局部准入结果，由 evaluator 生成。

    sequence_id 同时关联 task_construction 中的候选与 task_verification。
    decision 依据该候选的 construction、verification 及适用的数量/覆盖
    要求计算。公共质量、执行、材料检查的阻断原因保留在根级报告中。

    局部 allow 表示此候选满足当前的序列准入规则，包括规则允许的延期，
    因而计入 viable_sequence_ids。局部 review/reject 不计入该列表，也不
    直接否决其他备选。allow 时 decision_reasons 应为空；review/reject
    需要非空原因，且本层 action 按 reject 优先于 review 聚合。

    交给 reproducibility_analysis 时保留报告整体决定：allow/review/reject
    均可继续分析，reject 进入 repair 规划。调用方可显式选择待修复的
    review/reject 候选，保留原始决定、检查和原因；不能仅使用 viable_sequence_ids
    作为候选来源。局部 allow 也不表示计划已经执行或任务可以发布。
    """

    sequence_id: NonEmptyStr
    decision: TriageDecision
    reason_summary: NonEmptyStr
    decision_reasons: list[DecisionReason] = Field(
        description="仅本候选的阻断原因；无阻断时显式填写空列表。",
    )


class TriageReport(ContractModel):
    """一次评估中，一个 workflow 的选定 scope 对应一份最终报告。

    triage_input 是本次实际使用的完整输入快照，内含来源、commit、许可引用、
    scope 及 policy。本层不再复制 workflow_id、paper_ids、policy 或哈希，
    以免同一信息出现两份互相矛盾的值。

    quality_analyses 的目标集合为 triage_input.scope.paper_ids。每个已产生
    的质量分析按 paper_id 保存一次；输入要求的分析缺失时，evaluator 应按
    on_incomplete 产生阻断原因。空列表不会被解释为所有论文都已通过。
    suitability_analysis 保留原始候选及检查结果，包括失败或未知的备选。

    sequence_decisions 覆盖原分析中的全部候选；viable_sequence_ids 仅列
    序列级 allow 的候选。该列表可在整体 review/reject 时非空，表示局部
    分析结论仍有价值。下游交接约定为整体 allow/review/reject 均进入
    复现分析，reject 进入 repair 规划；接收阶段保留原始决定和问题。
    viable 仅表示序列级 allow，不是所有可分析候选的清单，也不证明已复现、
    测得 agent 难度或满足发布条件。调用方须显式选择候选，可包含 review
    或 reject 候选；显式空选择不自动代表全部候选。

    根级 decision_reasons 保存公共阻断项及候选聚合后的阻断原因，例如
    可行候选不足；不重复收集各备选的局部原因。根级 allow 时该列表为空，
    review/reject 时须有与最终决定一致的原因。reason_summary 可概述局部
    结果，但不会替代结构化原因或改变 evaluator 的结果。

    deferred_checks 是本报告中规则允许延期的检查清单，保留其原对象身份。
    清单允许包含最终未获准候选的延期检查，表示该检查的局部处理结果。
    整体 allow/review/reject 报告均交接相关公共延期项及显式选中候选
    对应的延期项；reject 进入 repair 规划。接收方按 scope/paper/object ID 解析归属，
    并保留相关 fail/unknown、带 pending 的 pass、required=False 的观察及
    尚未关闭的许可问题，不能只读取 decision_reasons 或 deferred_checks。

    reproducibility_analysis 的 collection 将所需材料聚合为独立 TriageContext。
    完整原报告仍是来源依据，所有来源 JSON Pointer 保持指向原报告；裁剪
    视图不重新编号来源，也不把缺失 verification 或证据包装成已解决问题。
    不同决定均可保存报告；执行异常或非法结构仍按运行/校验错误处理。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    report_id: NonEmptyStr = Field(
        description="由 stage 为本份评估报告生成的唯一 ID，不直接等同于 workflow_id。",
    )
    created_at: AwareDatetime = Field(
        description="由 stage 提供带时区的报告生成时间，建议使用 UTC。",
    )
    triage_input: TriageInput
    quality_analyses: list[PaperQualityAnalysis] = Field(
        description="当前 scope 中逐篇绑定的质量分析；覆盖缺口须参与准入判断。",
    )
    suitability_analysis: SuitabilityAnalysis
    sequence_decisions: list[SequenceDecision] = Field(
        description="按候选声明顺序保存全部候选的局部决定，包括 review/reject。",
    )
    viable_sequence_ids: list[NonEmptyStr] = Field(
        description="仅列全部序列级 allow 的 ID，供可行候选计数；下游先检查整体 decision，再显式选择候选，可包含 review。",
    )
    decision: TriageDecision
    reason_summary: NonEmptyStr
    decision_reasons: list[DecisionReason] = Field(
        description="作用于整个 workflow scope 的阻断原因及聚合原因。",
    )
    deferred_checks: list[DeferredCheck] = Field(
        description="evaluator 为合法延期的 unknown 生成；整体 allow/review 按范围交接相关项，无延期时显式 []，不替代原始检查。",
    )
    workflow_context: WorkflowContext | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="本次分析采用的 workflow 和数据集索引。旧报告可能缺省。",
    )


__all__ = [
    "PaperQualityAnalysis",
    "DecisionReason",
    "SequenceDecision",
    "TriageReport",
]
