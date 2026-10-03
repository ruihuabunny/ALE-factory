"""Single-step routing output for reproducibility analysis.

router 选择下一次规划调用，不生成或修改 ReproductionPlan，不执行修复。
一次只返回一个动作；stage 负责校验、材料选择、调用、持久化及停止控制。
本文件沿用项目的声明式 contract 风格，不加入跨字段 semantic validator。

调用约定：
- stage 提供 input_id、router 本次 request_id、base_plan_ref；输出原样回显。
  request_id 绑定不可变的整份路由输入：context、草稿、结果目录、反馈、
  历史、剩余预算及授权边界。同材料重试可复用，任何材料变化须新建请求。
  下一次 worker 调用使用 stage 另行分配的 request_id，不复用 router ID。
- context、草稿和被选局部结果必须有实际正文；DocumentRef 不代替内容。
  stage 为反馈分配 feedback_id，为未落地父序列预分配 ID；router 不造 ID。
- source_* 绑定固定上游；base_* 绑定已提供的固定草稿。尚未整合的局部
  结果通过 selected_result_request_ids 选择，不能伪装成 base 对象。
- writable_objects 是 router 提议的共享对象写入范围，须落在 stage 提供
  的可授权集合内；不授予执行权限。局部对象选择由对应 source/base 字段表达。
- router 不输出 runtime 参数、hash、并发数或预算上限，不改变 workflow scope。

后续 src/contracts/validation/reproducibility_analysis/router.py 应检查：
1. 请求绑定、反馈/结果/对象引用存在且唯一，输入版本未变，动作在允许集合内。
2. milestone 动作：sequence_id 非 null；source_sequence_refs/base_sequence_ids
   为 []。所选 source 步骤属于同一上游序列，base 步骤属于当前 sequence_id。
   父序列 ID 必须已存在或由 stage 预分配；source/base 映射不得按同名猜测。
3. sequence 动作：sequence_id 为 null；source_milestone_refs/base_milestone_ids
   为 []。允许多序列选择以支持有界拆分/合并，空选择不是全选。
4. finalize/stop：所有 source/base 选择为空，sequence_id 为 null。
   finalize 可选择局部结果；stop 的结果选择、写入范围和 instructions 都为空。
5. milestone 动作不得选择局部结果；sequence 动作只吸收 MilestonePlanningResult；
   finalize 可选两种局部结果。结果须已通过相应局部校验、属于同一 input/base、
   非过期或已被吸收版本；被选择不等于通过全局校验。
6. 非 stop 动作的 instructions 非空、expected_progress 非 null、stop_reason 为 null；
   repair 必须有可定位问题及定向修改要求，不能只有整体 review/open 标签。
   stop 必须有 stop_reason，expected_progress 为 null；completed 还须已有针对
   当前材料、通过全局验证的 ReproducibilityAnalysis，且无未处置规划阻塞。
7. writable_objects 只含已提供草稿中的 target/protocol/artifact/oracle/criterion，
   且不超 stage 的可授权范围；finalize 的 workflow 归并权限由 stage 单独给定。
8. stage 独立执行调用/轮数/时间预算、语义请求去重和连续无进展阈值；不能靠
   新 request_id、新 hash 或改写 reason 绕过限制。停止不自动变成准入 reject。

注册时在包 __init__.py 导出 ReproductionRoutingDecision；run.py 注册：
    "reproduction_routing_decision": ReproductionRoutingDecision
对应 schema：schemas/reproducibility_analysis/reproduction_routing_decision.schema.json。
无需修改已有 ReproductionPlan 或将 routing decision 塞入最终 plan contract。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    ContractModel,
    DocumentRef,
    NonEmptyStr,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from .planning_result import PlanningObjectRef


RoutingAction = Literal[
    "plan_milestone",
    "repair_milestone",
    "plan_sequence",
    "repair_sequence",
    "finalize",
    "stop",
]

RoutingStopReason = Literal[
    "completed",
    "budget_exhausted",
    "no_progress",
    "blocked",
]


class ReproductionRoutingDecision(ContractModel):
    """一次受约束的下一步建议；不是计划、运行结果或 stage 准入决定。

    plan 是构建/细化规划；repair 是围绕具体问题做定向规划，既可针对
    上游候选，也可针对已有草稿。二者不由上游 decision 或 milestone.kind
    机械决定。finalize 发起已有第五个 agent 的全局归并，不表示已经完成。

    feedback_ids 仅定位本次关注的反馈，不是全部待办事项的替代清单；未选
    反馈仍由 stage 保留。future repair/verify 的执行问题可以一直 open，
    不能以此反复调用 repair。expected_progress 是预期，须由后续校验核实。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(
        description="原样返回固定 ReproducibilityInput.input_id。",
    )
    request_id: NonEmptyStr = Field(
        description="原样返回本次 router 逻辑请求 ID，绑定整份冻结路由输入；不是下一次 worker 的 ID。",
    )
    base_plan_ref: DocumentRef | None = Field(
        description="原样返回已提供草稿的固定引用；无草稿为 null，不由 router 生成 hash。",
    )
    action: RoutingAction = Field(
        description="只选择下一步：四种局部规划调用、一次全局 finalize，或停止当前编排。",
    )
    sequence_id: NonEmptyStr | None = Field(
        description="仅 milestone 动作填写 stage 已提供的当前父序列 ID；其他动作 null。不能新造或照抄上游 ID。",
    )
    source_milestone_refs: list[SourceMilestoneRef] = Field(
        description="milestone 动作选中的固定上游步骤，须同属一条上游序列；其他动作 []。",
    )
    base_milestone_ids: list[NonEmptyStr] = Field(
        description="milestone 动作在固定草稿 sequence_id 内选中的步骤 ID；无草稿或其他动作 []。",
    )
    source_sequence_refs: list[SourceSequenceRef] = Field(
        description="sequence 动作选中的固定上游序列；可多选，其他动作 []。不改变 input 的准入范围。",
    )
    base_sequence_ids: list[NonEmptyStr] = Field(
        description="sequence 动作选中的固定草稿序列 ID；无草稿或其他动作 []。",
    )
    writable_objects: list[PlanningObjectRef] = Field(
        description="拟修改的已有共享目录对象，须在 stage 可授权集合内；新增对象由后续调用的 ID 命名空间约束；stop 为 []。",
    )
    selected_result_request_ids: list[NonEmptyStr] = Field(
        description="从本轮可选目录中选择的局部结果 request_id；sequence 仅选 milestone 结果，finalize 可选两类；milestone/stop 为 []。",
    )
    feedback_ids: list[NonEmptyStr] = Field(
        description="本次决策所依据的 stage 反馈目录键，定位原检查、followup、validator 反馈或缺口；没有关联时 []，不编造 ID。",
    )
    instructions: list[NonEmptyStr] = Field(
        description="传给所选 worker/finalizer 的具体任务、保留条件及结果取舍；非 stop 必须非空，stop 为 []；不要求执行实验或修改代码。",
    )
    reason: NonEmptyStr = Field(
        description="简述为何现在选择此动作、此范围；停止时说明完成依据或剩余阻塞，不要求长篇推理。",
    )
    expected_progress: NonEmptyStr | None = Field(
        description="非 stop：下一次输出应带来的可核对规划变化，例如补齐某验收或完成共享归并；stop 为 null。不是已完成声明。",
    )
    stop_reason: RoutingStopReason | None = Field(
        description="仅 stop 必填：completed 已有全局验证通过的当前 analysis；budget_exhausted 预算耗尽；no_progress 重复无进展；blocked 缺材料或需外部动作。其他动作 null。",
    )


__all__ = [
    "RoutingAction",
    "RoutingStopReason",
    "ReproductionRoutingDecision",
]
