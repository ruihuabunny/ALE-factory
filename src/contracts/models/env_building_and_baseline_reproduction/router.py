"""Single-step routing output for budgeted baseline reproduction.

router 只选择下一次 worker/finaliser 调用或停止本次路由，不执行实验、
修改工作区、生成 AttemptResult 或组装 BaselineReproductionResult。
本模块复用已有基础类型，不导入 attempt、history 或最终 result 模型；
仅声明字段、类型、基础约束及语义约定，不包含调度或语义 validator。

调用方提供完整 ReproductionContext、BaselineReproductionHistoryContext、
allowed_actions、可分配对象目录、授权边界及最新 stage 控制事实。
context_ref/history_context_ref 绑定实际保存的文档，引用不代替必要正文。
request_id 绑定整份冻结路由请求，包括上述材料与 finalisation 条件；
任一材料变化须创建新请求。下一轮 input_id/attempt_id/attempt_index
由 stage 在核验并实际分发 worker 时分配，不由 router 提前生成。

独立语义校验与 stage 后续负责：
1. 回显身份和固定引用与请求一致，history 属于同一 stage/context；
   action 属于本次 allowed_actions。输入准备始终保留 stop 动作。
2. sequence_ids、milestone_refs、work_ids 各自唯一且可解析。milestone
   使用 (sequence_id, milestone_id) 定位，不能按同名或上游候选 ID 猜测。
3. milestone 动作：sequence_ids 恰含一个已授权父序列，milestone_refs
   非空且全部属于该序列。sequence 动作：sequence_ids 非空，
   milestone_refs=[]。空选择不表示全部，也不自动调度范围外依赖。
4. work_ids 仅选当前 history.repair_targets 中的 work_id，不替代原
   issue/criterion ID；选择目标须与调用范围相容。[] 不表示义务已完成。
5. 非 stop 动作：instructions 非空、expected_progress 非 null、
   stop_reason=null。repair 必须定位具体差异/诊断并保留关闭与重验要求；
   仅有 open/unknown、上游 reject 或 repair 标签不足以证明需要修代码。
6. finalise/stop：sequence_ids、milestone_refs、work_ids 全部为 []。
   stop 还要求 instructions=[]、expected_progress=null、stop_reason
   非 null；reason 保留停止依据及未闭合事项。reconcile 只暂缓本次分发，
   由 stage 核对后刷新请求，不自动成为最终科学结论。
7. worker 仅在预算 available、loop.decision=continue、接续状态已确认
   且无更新的停止事实时分发。已明确授权给 worker 的状态检查/恢复仍可
   作为任务，但全局状态冲突、旧写入进程未退出或账本不明先由 stage 核对。
8. finalise 必须已进入收尾，有完整可读事实材料、明确收尾授权及可用预算。
   loop.decision=stop 只禁止新 worker；是否还能 finalise 独立核验。
   finalise 不产生新 Attempt，也不作为免费调用或继续 repair 的入口。
9. target_reached、no_progress、repeated_attempts、budget_exhausted、
   cancelled 等停止理由须有当前 stage/runtime 事实；不能由局部 pass、
   contract valid 或运行 completed 推断科学目标已达成。
10. 最新 attempt 的诊断和真实 resume 是本轮修订依据；可选择性参考已提供
    历史，但 router 不恢复状态、不合并 patch、不拼接相互不兼容的旧 pass。
    work_ids 和局部选择不删减固定 DAG、判据、组关系及未闭合义务。
11. stage 执行预算、语义去重和无进展限制，不靠新 ID/改措辞重置计数；
    无论停止原因或 finalise 能否调用，都按已有事实尽可能保存最终结果。

对应 prompt：
    src/agents/prompts/env_building_and_baseline_reproduction/
    baseline_reproduction_router.md
注册名：baseline_reproduction_routing_decision。
语义校验应放在 src/contracts/validation/env_building_and_baseline_reproduction/，
不通过本模型的 model_validate()/run.validate_json() 冒充已经完成这些检查。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import (
    SCHEMA_VERSION,
    ContractModel,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef, MilestoneRef


BaselineReproductionRoutingAction = Literal[
    "reproduce_milestone",
    "reproduce_sequence",
    "repair_milestone",
    "repair_sequence",
    "finalise",
    "stop",
]

BaselineReproductionStopReason = Literal[
    "target_reached",
    "budget_exhausted",
    "no_progress",
    "repeated_attempts",
    "blocked",
    "reconcile",
    "cancelled",
]


class BaselineReproductionRoutingDecision(ContractModel):
    """一次有界路由建议；不代表执行事实、通过结论或新的权限。

    reproduce 推进固定计划，repair 围绕具体问题定向修订；入口不改变
    原 milestone.kind。首轮已有明确问题也可 repair，不强制先运行失败。
    correct_result 任务可以只修报告，不要求重新执行科学实验。

    四个 worker 各输出一个 BaselineReproductionAttemptResult。finalise
    请求汇总整个固定 stage 范围的最终结果；stop 将控制交回 stage。
    字段中的范围、工作项和指令都是下一步建议，不改写 history 或 context。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    stage_input_id: NonEmptyStr = Field(
        description="原样回显整个 stage 的固定输入 ID；不是本次 router request_id 或下一轮 worker input_id。",
    )
    reproduction_id: NonEmptyStr = Field(
        description="原样回显本次 baseline stage 调用的稳定 ID，与 history、各 attempt 和最终结果一致。",
    )
    request_id: NonEmptyStr = Field(
        description="原样回显本次 router 请求 ID，绑定全部冻结材料、授权、预算及控制事实；不充当下一轮 attempt_id。",
    )
    context_ref: DocumentRef = Field(
        description="原样回显固定 ReproductionContext 的文档引用及实际哈希；不由 router 重新生成。",
    )
    history_context_ref: DocumentRef = Field(
        description="原样回显本次完整 BaselineReproductionHistoryContext 的固定引用；首次调用也绑定 latest=null 的真实初始 history。",
    )
    action: BaselineReproductionRoutingAction = Field(
        description="只选 allowed_actions 中的一项：四种 worker、终局 finalise 或 stop；沿用 finalise 拼写。",
    )
    sequence_ids: list[NonEmptyStr] = Field(
        description="当前 context 中已获授权的原 sequence ID，唯一。milestone 动作恰一个父序列；sequence 动作非空；finalise/stop 为 []。空集不表示全选。",
    )
    milestone_refs: list[MilestoneRef] = Field(
        description="仅 milestone 动作非空，按 (sequence_id, milestone_id) 唯一且均属于 sequence_ids 中唯一父序列；其他动作为 []。",
    )
    work_ids: list[NonEmptyStr] = Field(
        description="当前 history.repair_targets 中选定的唯一 work_id，须与调用范围相容；可为 []，finalise/stop 必须为 []。不接受旧 work_id 或 issue/criterion ID 替代。",
    )
    instructions: list[NonEmptyStr] = Field(
        description="非 stop 必须非空：给 worker/finaliser 的具体任务、事实/诊断定位、授权范围、保留条件与必要重验；stop 为 []。不输出新的预算或放宽验收要求。",
    )
    expected_progress: NonEmptyStr | None = Field(
        description="非 stop 必填可核对的预期变化；stop 为 null。不是已完成声明，不以新 ID、措辞变化或生成报告本身冒充实质进展。",
    )
    reason: NonEmptyStr = Field(
        description="简述当前动作与范围的真实依据；停止时说明控制事实、缺口及未闭合事项，不输出长篇推理过程。",
    )
    stop_reason: BaselineReproductionStopReason | None = Field(
        description="仅 stop 必须填写当前事实支持的停止理由；其他动作 null。reconcile 交由 stage 先核对状态/账本；所有理由均不直接判定科学复现失败。",
    )


__all__ = [
    "BaselineReproductionRoutingAction",
    "BaselineReproductionStopReason",
    "BaselineReproductionRoutingDecision",
]
