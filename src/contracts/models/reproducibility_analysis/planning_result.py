"""Local planning-result contracts for reproducibility analysis (draft).


职责边界：
- MilestonePlanningResult 返回指定 sequence 内一组步骤的局部候选。
- SequencePlanningResult 返回一组完整序列候选，允许一对多拆分、多对一合并。
- definitions 携带新增/修订对象的完整定义；未返回的共享定义不会被删除。
- 本轮已有草稿用 base_plan_ref 固定；基于上游直接规划时显式为 null。
  source_* 始终引用固定 TriageReport；base_* 始终引用该草稿，不能混用。
- change_proposals 说明固定上游到本次候选的净变化，不是可执行 patch。
  最终 PlanChange 仍由完整 plan 汇总后整理，不能直接拼接各轮提案。
- workflow 的整体目标覆盖、共享定义冲突、SequenceGroup 的 all/any 关系
  和计划级验收由全局规划/归并负责；局部 agent 通过 followups 提交需求。
- repair 只设计如何修复；执行问题不会因为返回了计划就自动关闭。

调用方约定：
1. stage 为每次逻辑请求分配 request_id，保存不可变的调用材料：固定
   ReproducibilityInput、TriageContext、预算、源材料、局部选择、可写对象、
   已提供的局部结果和可选草稿。身份字段由 agent 原样返回。
   相同材料的运行重试可沿用 request_id；材料改变必须建立新请求。
2. 非 null 的 base_plan_ref 必须由 stage 从实际保存的草稿计算并提供；
   agent 不生成 hash。需要的共享定义必须实际提供，不能只有文件引用。
3. 输出沿用调用方提供的当前计划 ID；新 ID 使用调用方分配的命名空间。
   并发结果中同 ID、不同内容属于冲突，不能用后到结果静默覆盖先到结果。
4. 完成语义归并前，这些结果只能作为候选材料，不能直接交给执行 stage。
   coverage 仅评价本次局部分析；不是全局准入或可执行性标记。

后续 semantic validation 需要检查（本文件不实现）：
- input_id/request_id/mode/base_plan_ref 和 source/base 选择与实际请求一致。
- source refs 与所有 before_refs 均绑定 input.upstream_triage 的固定报告；
  before 的 pointer 相对于完整报告，不相对于 TriageContext 或当前草稿。
- 返回步骤/序列及 definitions 中的 ID 唯一、引用可解析、修改未越过授权范围；
  引用解析对象为本次候选加已提供的固定草稿目录，不能引用兄弟调用的未决结果。
- base_* 是本次请求明确交给 agent 的草稿对象集合；对象不能因漏写而消失。
  每个被替换的旧 ID 必须在对应 retired_base_* 中显式列出。
- 空输出可表示材料不足；不能据此删除输入对象。删除上游对象须有有依据的
  remove/split/merge 等变更提案；纯草稿对象的撤销保留理由，不伪造上游来源。
- 校验 change_proposals 的基数、同类变换、依据及前后引用；汇总时重新整理
  相对同一上游的净变化，抵消中间修改，并重写所有受 ID 映射影响的引用。
- 检查问题处置、目标覆盖、产物生产者、依赖 DAG、预算和 end-to-end 验收；
  未解决的 followup 不因局部 coverage=pass 而自动消失。

确认初稿后，可在已有 run.py 的 CONTRACT_MODELS 注册：
    "milestone_planning_result": MilestonePlanningResult
    "sequence_planning_result": SequencePlanningResult
并在包 __init__.py 显式导出这两个类。现有最终 plan/report 模型无需在此改写。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .acceptance import AcceptanceCriterion, OracleSpec
from .artifact import ArtifactSpec
from .changes import PlanChangeOperation, SourcePlanObjectRef
from .candidate_disposition import CandidateDisposition
from .common import (
    SCHEMA_VERSION,
    CheckResult,
    ContractModel,
    DocumentRef,
    EvidenceRef,
    NonEmptyStr,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from .issues import IssueResolutionPlan
from .milestone import MilestonePlan
from .protocol import ReproductionProtocol
from .sequence import MilestoneSequence
from .target import ReproductionTarget


PlanningMode = Literal["plan", "repair"]

PlanningObjectKind = Literal[
    "target", "protocol", "artifact", "oracle", "criterion", "sequence", "milestone",
]


class PlanningObjectRef(ContractModel):
    """引用本次候选或已提供草稿中的对象，不是最终 PlanObjectRef。

    非 milestone ID 在对应目录中解析；milestone 使用 sequence_id 消歧。
    change_proposals.after_refs 进一步要求对象必须由本结果完整返回。
    followups 可引用本结果或调用方实际提供的草稿对象。
    """

    object_kind: PlanningObjectKind = Field(
        description="候选对象类型；criterion 对应 acceptance_criteria，不支持 plan 或 sequence_group。",
    )
    object_id: NonEmptyStr = Field(
        description="本次候选或实际提供的固定草稿中已有定义的 ID，不引用兄弟调用的未决产物。",
    )
    sequence_id: NonEmptyStr | None = Field(
        default=None,
        description="仅 milestone 必填所属候选/草稿 sequence_id；其他类型为 null。",
    )


class PlanningDefinitions(ContractModel):
    """局部结果所提出的目录对象；每个对象必须给出完整定义。

    复用现有输出模型，字段中的计划 ID 表示拟进入最终 plan 的候选 ID。
    引用可指向本结果或实际提供的草稿目录；不存在的定义必须作为缺口保留，
    不能仅编造一个 ID。被接受后，归并方统一处理 ID 和所有嵌套引用。

    未返回的旧定义保持不变；这里不是完整 ReproductionPlan，也没有隐式
    删除或 last-write-wins 规则。已有共享对象默认只读，修改需在本次请求
    明确授予的范围内，否则通过 followups 提请全局处理。

    targets 不得擅自改变固定 workflow scope；issue_resolutions 保留事实、
    处置与关闭条件。安排 repair/verify 步骤仍保持执行问题为 open。
    """

    targets: list[ReproductionTarget] = Field(
        description="本次新增/修订的目标候选；不包含未修改的共享目标，无候选时显式 []。",
    )
    protocols: list[ReproductionProtocol] = Field(
        description="本次新增/修订协议的完整定义，不能只返回有变化的字段。",
    )
    artifacts: list[ArtifactSpec] = Field(
        description="本次新增/修订的产物定义；同一路径的修复前后状态使用不同 artifact_id。",
    )
    oracles: list[OracleSpec] = Field(
        description="本次提出的验收依据定义，保留来源、独立性、限制和 pending issues。",
    )
    acceptance_criteria: list[AcceptanceCriterion] = Field(
        description="本次新增/修订的验收规格，不含已执行的通过/失败结果。",
    )
    issue_resolutions: list[IssueResolutionPlan] = Field(
        description="本次新增/修订的问题处置方案；不能以计划已写好为理由标记问题已解决。",
    )


class PlanChangeProposal(ContractModel):
    """固定上游到局部候选的净变更提案，供最终归并使用。

    operation 的含义沿用 PlanChange：
    add 为 0 -> N，revise/relink 为 1 -> 1，split 为 1 -> N，
    merge 为 N -> 1，remove 为 N -> 0；split/merge 中 N 至少为 2。
    除 add/remove 外，前后对象角色相同；split/merge 仅用于步骤或序列。

    before_refs 只引用固定上游报告，不能引用本轮草稿。after_refs 只引用
    本结果明确返回的 milestones/sequences 或 definitions 中的对象。
    在此未返回完整定义的父 sequence，不能仅凭其 ID 声称已完成 relink；
    应用 followup 交给 sequence 规划处理。

    proposal_id 仅在所属结果内唯一，不是最终 change_id。多轮提案不可按
    执行顺序拼成 patch；最终归并重新形成相对固定上游的 PlanChange。
    草稿中新建再撤回的对象可能不产生最终净变化，不伪造其上游 before。
    """

    proposal_id: NonEmptyStr = Field(
        description="在本结果 change_proposals 内唯一；跨结果定位还须携带 request_id。",
    )
    issue_refs: list[NonEmptyStr] = Field(
        description="引用 definitions 或实际提供的草稿目录中的 issue_id；无关联问题时显式 []。",
    )
    operation: PlanChangeOperation = Field(
        description="沿用 add/revise/split/merge/remove/relink 的净变更语义，不是操作执行指令。",
    )
    before_refs: list[SourcePlanObjectRef] = Field(
        description="固定上游报告中的旧对象；本局部模型只处理 PlanningObjectKind 允许的角色，add 时 []。",
    )
    after_refs: list[PlanningObjectRef] = Field(
        description="本结果完整返回的候选对象，不指向中间版本或未输出的占位符；remove 时 []。",
    )
    reason: NonEmptyStr = Field(
        description="说明实质修改、影响范围及依据；普通模型投影或 ID 规范化不单独算变更。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class PlanningFollowup(ContractModel):
    """超出本次局部修改边界、需更大范围处理的规划事项。

    例如修改 m1 的输出后需要重连未授权修改的 m2，或两条 sequence 的
    共享协议存在冲突。此对象不是第二份 IssueResolutionPlan，也不改变
    issue 的 disposition。由后续归并记录其处理，不在此伪造 resolved。
    """

    target_scope: Literal["sequence", "workflow"] = Field(
        description="需要协调的范围；MilestonePlanningResult 可交给 sequence 或 workflow，序列结果交给 workflow。",
    )
    reason: NonEmptyStr = Field(description="为何局部结果不足以独立完成这项调整。")
    required_action: NonEmptyStr = Field(
        description="下一步应核对或修改什么，以及需要满足的条件；不是已经完成的工作。",
    )
    related_issue_refs: list[NonEmptyStr] = Field(
        description="相关问题 ID，在本结果 definitions 或已提供的固定草稿目录中解析。",
    )
    affected_object_refs: list[PlanningObjectRef] = Field(
        description="受影响的候选/草稿对象；[] 表示尚未绑定对象，不能编造 ID。",
    )
    source_object_refs: list[SourcePlanObjectRef] = Field(
        description="需要定位的固定上游对象；新发现的整合事项可以显式 []。",
    )
    blocks_integration: bool = Field(
        description="true 表示该局部候选整合为最终方案前必须处理；false 仍需保留或明确交接。",
    )


class _PlanningResultBase(ContractModel):
    """共同的调用绑定和候选材料；继承后字段保持在结果根级。

    agent 返回调用方给定的身份字段，不自建新的 input/request 或草稿版本。
    运行错误、取消和超时由 stage 记录，不能包装为 coverage=unknown 的
    正常结果。信息不足但完成了分析时，才用局部 coverage 和缺口表达。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(
        description="沿用本轮 ReproducibilityInput.input_id，不使用 workflow_id 或 request_id 代替。",
    )
    request_id: NonEmptyStr = Field(
        description="调用方提供的局部逻辑请求 ID，绑定固定材料、局部选择及可写范围；不是运行 attempt_id。",
    )
    mode: PlanningMode = Field(
        description="原样返回本次 plan/repair 调用模式；repair 仍只输出规划，不执行代码修复。",
    )
    base_plan_ref: DocumentRef | None = Field(
        description="调用方提供的实际草稿文件及 sha256；直接基于上游规划时显式 null，不由 agent 计算或猜测。",
    )
    definitions: PlanningDefinitions = Field(
        description="本局部候选提出的目录定义；与已提供的固定草稿目录共同构成待核验的引用环境。",
    )
    change_proposals: list[PlanChangeProposal] = Field(
        description="相对固定上游到本候选的净变更提案；无实质变化时显式 []，最终归并前不是 PlanChange。",
    )
    followups: list[PlanningFollowup] = Field(
        description="越过当前处理边界的协调需求；不可静默修改未授权对象，无需求时显式 []。",
    )
    candidate_dispositions: list[CandidateDisposition] = Field(
        default_factory=list,
        description="对本轮选中或修订上下文内仍 eligible 的旧候选作明确修订/撤回；原样吸收时 []。不复制历史处置记录，不改写历史原文或关闭未解决 followup。",
    )
    coverage: CheckResult = Field(
        description="仅评价本次局部规划的分析覆盖；不表示全局 coverage、计划可执行、修复成功或完成复现。",
    )
    summary: NonEmptyStr = Field(
        description="概述本候选、保留的缺口和本轮草稿调整；纯草稿对象的撤销也应说明理由。",
    )


class MilestonePlanningResult(_PlanningResultBase):
    """同一 sequence 内一组步骤的局部候选，可供 plan/repair 共用。

    一般请求以一个 milestone 为中心；拆分可返回多个步骤；合并只允许
    涉及调用方明确纳入本次请求的步骤。milestones 返回完整步骤定义，
    未返回且未显式退休的旧步骤由固定草稿保留，不必重复输出；不返回范围外节点。

    sequence_id 是本轮目标计划的父序列 ID。若该序列尚未形成草稿，ID 由
    调用方预先分配，归并方之后必须真正定义它，不能将未落地的父 ID
    当作有效最终引用。改变父序列、修改范围外步骤或重连它们应提交 followup。

    base_milestone_ids 是固定草稿中本次被分配的步骤集合，不要求全部返回。
    未返回且未退休的步骤沿用旧定义；返回的步骤必须提供完整定义。改变 ID、
    拆分或合并后不再保留的旧 ID 必须显式列入 retired_base_milestone_ids。
    该列表不是上游删除日志。空输出不删除旧步骤，也不表示修订完成；
    未完成工作在 coverage/followups 中如实记录，等待修订或归并。

    source_milestone_refs 记录本次选中的上游范围；各输出步骤自己的
    source_milestone_refs 记录实际 lineage，二者不能按数组位置配对。
    新增草稿步骤可没有上游来源，仍由 request_id 和 base 选择明确对象。
    """

    sequence_id: NonEmptyStr = Field(
        description="调用方指定的本轮候选/草稿父序列 ID；不自动等于上游 sequence_id。",
    )
    base_milestone_ids: list[NonEmptyStr] = Field(
        description="原样返回本次获准处理的草稿步骤 ID，均位于 sequence_id；无草稿步骤时显式 []。",
    )
    source_milestone_refs: list[SourceMilestoneRef] = Field(
        description="调用方明确选中的固定上游步骤范围；无上游步骤时 []，不是隐式全选。",
    )
    milestones: list[MilestonePlan] = Field(
        description="本次局部候选的完整步骤定义，可为一个或多个；[] 表示没有返回步骤，不能据此删除旧步骤。",
    )
    retired_base_milestone_ids: list[NonEmptyStr] = Field(
        description="明确提议从当前草稿移除/替换的旧步骤 ID，须是 base_milestone_ids 的子集；无退休对象时 []。",
    )


class SequencePlanningResult(_PlanningResultBase):
    """一组完整的序列候选，可供 sequence plan/repair 共用。

    sequences 中每项包含该候选的全部 milestones，包括保留的步骤；
    不能只返回修改过的步骤。允许拆分一条、合并多条或提出新的序列。
    合并涉及的所有旧序列必须在调用方明确给定的 source/base 范围内。

    base_sequence_ids 不要求全部返回；未返回且未退休的序列沿用固定草稿
    中的旧定义，不必重复输出。返回的序列仍须包含完整定义。未完成的修订
    在 coverage/followups 中如实记录，不因沿用旧定义而宣称修订完成。
    retired_base_sequence_ids 明确记录草稿中不再保留的旧序列 ID，
    不能仅通过未返回某条序列表达删除；没有草稿时两者都必须为 []。
    source_sequence_refs 是上游选择，输出内的 source_sequence_refs
    是实际 lineage；它们不意味着列表按位置一一对应。

    本结果可以吸收多个 milestone 结果，但必须先解决它们之间的冲突、
    局部 followups、输入输出绑定与依赖。未解决事项升级为 workflow
    followup，不得因为复制了所有步骤就宣称端到端规划完整。

    不生成 SequenceGroup，也不决定整个 workflow 的最终 coverage；
    需要调整 all/any 关系、跨序列共享定义或整体目标覆盖时提交 followup。
    当前执行模型只允许 sequence 内产物依赖；跨序列共享必需中间状态
    应提出合并为同一 sequence 的分支结构，不能创建跨序列生产者引用。
    """

    base_sequence_ids: list[NonEmptyStr] = Field(
        description="原样返回本次获准处理的固定草稿序列 ID；无草稿序列时显式 []。",
    )
    source_sequence_refs: list[SourceSequenceRef] = Field(
        description="调用方明确选中的固定上游序列范围；[] 不表示全选，可用于有依据的新计划。",
    )
    sequences: list[MilestoneSequence] = Field(
        description="本次提出的完整序列定义，包括保留与新增步骤；允许多条，[] 不构成删除或完成结论。",
    )
    retired_base_sequence_ids: list[NonEmptyStr] = Field(
        description="明确提议从草稿移除/替换的旧序列 ID，须是 base_sequence_ids 的子集；无退休对象时 []。",
    )


__all__ = [
    "PlanningMode",
    "PlanningObjectKind",
    "PlanningObjectRef",
    "PlanningDefinitions",
    "PlanChangeProposal",
    "PlanningFollowup",
    "MilestonePlanningResult",
    "SequencePlanningResult",
]
