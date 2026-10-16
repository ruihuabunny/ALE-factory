"""Final stage result for baseline reproduction.

BaselineReproductionResult 只在本次 stage 结束时形成，汇总其全部尝试的
实际事实与最终采用的参考版本。中间 agent 输出 BaselineReproductionAttemptResult；
后续重试读取 attempt/history，不把本最终结果送回内部 repair 循环。

reproduction_id 标识整个 stage 调用，input_id 绑定固定 stage 输入。
各轮次及未生成合法结果的调用都记录在 attempt_index_ref 中。最终结果
只引用这些来源，不内嵌另一份最终结果或整个历史 context。

最终验收只有 pass / unknown / not_applicable：unknown 在 stage 验收上
等价于 fail，表示本次结束时未达到该范围的验收要求。未执行、预算耗尽、
证据不足或实际差异都不能作为 pass，但须在 reason 与 unmet_requirements
中区分实际原因。open 只用于中间进展；最终结果不含延期状态或下游分配。
上述结论限定于本次输入、预算、实现与环境，不扩大为对论文整体的判断。

供 stage / 独立 validation 实现的约定：
- stage 结束时，无论正常结束、预算/停止条件触发或异常，都尽量保存本结果。
  execution_status 仅说明运行如何结束；completed 不自动表示验收通过。
- sequence.reproduction 评估实际采用的判据范围，completion 评估原整条序列。
  未完成的完整序列可以为 unknown，同时已满足的参考范围为 pass；
  reference_criteria_refs 可随判据修订更新；原 plan 的 all/any 完成语义另行判断。
- 从多轮中采用结果时，核对材料、状态、环境、生效规格与依赖的相容性。
  不能把不同工作区状态中的各自成功当作已经连贯运行的成功序列。
- artifacts 保存实际不可变版本，包括保留的部分产物；所选参考版本由
  sequence 明确指出。结束时的 output_state_ref 不自动等于参考版本。
- 根级 workspace 及 input/output_state_ref 表示整个 workflow 工作区及
  stage 初始/结束整体状态。repository_states 完整保留各 repo 的对应条目、
  独立环境及采集缺口，不再使用 anchor repo 或根级共享环境。
- 跨 attempt 的局部 execution/evaluation/artifact/issue/change ID 若冲突，
  stage 确定性规范化到最终结果命名空间，并同步改写内部引用。原计划对象
  ID 不变；provenance 精确定位原轮次记录，不把规范化解释为重新执行。
- provenance 覆盖汇总进入本结果的实际记录；派生的未执行记录可指向固定
  计划和运行终止记录。全部失败、修复及准备过程仍可从完整日志/索引回查。
- 实际复用保存 source_record_ref/reused_from。旧 pass 不自动沿用到
  修改后的环境或材料；生效判据变化、实测和原始证据均保留。
- issue 的 resolved 要有关闭证据；本 stage 范围内未闭合为 unknown；
  out_of_scope 须有既定范围依据，不能把未解决事项改为不适用来获得通过。
  上游交来的未完成事项按最终关闭条件逐项处理，不重新延期给其他 stage。
- checker 只记录实际版本与已做的检查；声明存在 checker 不代表检查充分。
  完整命令、工具输出、退出码、跳过标记、时间及资源测量由固定日志保留。
  缺失观察不补零，阈值和目标不为获得 pass 而静默改变。
- 本文件只声明类型与基本字段约束；不执行汇总、重试、预算控制或语义校验。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .reproduction_repository import RepositoryExecutionState
from .reproduction_common import (
    BaselineExecutionStatus,
    CheckerProbeResult,
    CriterionEvaluationResult,
    MilestoneExecutionResult,
    MilestoneExecutionStatus,
    ObservedOutcome,
    ReproductionArtifact,
    ReproductionChange,
    ReproductionCheckerResult,
    ReproductionRecordRef,
)


ReproductionAssessmentStatus = Literal["pass", "unknown", "not_applicable"]


class ReproductionAssessment(ContractModel):
    """指定范围的最终验收；unknown 是未通过，不是中间等待状态。"""

    status: ReproductionAssessmentStatus = Field(
        description="pass 已满足固定验收；unknown 本 stage 结束时未满足验收，判定上等价于 fail；not_applicable 仅按既定输入规则使用。",
    )
    scope: NonEmptyStr
    reason: NonEmptyStr = Field(description="最终判断的具体依据；区分实际差异、未执行、证据缺口或预算/运行限制，不声称来源论文错误。")
    evidence: list[EvidenceRef] = Field(description="最终结论所依据的真实证据；运行限制可由终止记录支持，不能虚构实测。")
    unmet_requirements: list[NonEmptyStr] = Field(description="本范围在 stage 结束时未满足的要求及证据缺口；unknown 须说明，不作为延期交接或重试指令。")


class SequenceReproductionResult(ContractModel):
    """一条选中序列在 stage 结束时的最终验收，原义务完整保留。"""

    sequence_id: NonEmptyStr
    selected_execution_ids: list[NonEmptyStr] = Field(description="最终采用的逐 milestone 记录，含明确未执行项；引用本结果规范化后的 ID。")
    reference_artifact_instance_ids: list[NonEmptyStr] = Field(description="本结果中采用的实际参考版本；须与最终评估及状态相容。")
    reference_criteria_refs: list[NonEmptyStr] = Field(description="最终实际采用的判据 ID；可来自修订后的多个 attempt，不要求与初始输入或某轮历史的集合／顺序一致。引用 context 定义或本结果 evaluation.effective_spec_ref 保存的判据；空集不能支持 pass。")
    evaluation_ids: list[NonEmptyStr] = Field(description="最终结论采用的评估版本，引用本结果规范化后的 ID。")
    reproduction: ReproductionAssessment
    completion: ReproductionAssessment = Field(description="原整条 sequence 的最终完成情况；未达到全部必要要求为 unknown。")


class ReproductionIssueResult(ContractModel):
    """一项问题在本 stage 结束时的最终处置，不包含延期或下一阶段指令。"""

    issue_id: NonEmptyStr = Field(description="本最终结果内的处置记录 ID，原问题身份由 sources 保留。")
    sources: list[ReproductionRecordRef] = Field(description="固定上游问题或 attempt/runtime 诊断来源；本 stage 新问题也应保留实际来源。")
    status: Literal["resolved", "unknown", "out_of_scope"] = Field(
        description="resolved 已满足关闭条件；unknown 本 stage 内未满足关闭条件，判定上等价于 fail；out_of_scope 须有既定范围依据。",
    )
    description: NonEmptyStr
    evaluation_ids: list[NonEmptyStr] = Field(description="支持最终处置的本结果评估 ID。")
    disposition: NonEmptyStr = Field(description="实际处置、最终关闭依据或未满足的关闭要求；不包含延期分配。")
    evidence: list[EvidenceRef]


class ReproductionResultProvenance(ContractModel):
    """最终记录到原始事实的映射；局部 ID 规范化不改变原文档。"""

    result_pointer: NonEmptyStr = Field(description="相对于本 BaselineReproductionResult 根的 JSON Pointer，定位一个实际汇总记录。")
    sources: list[ReproductionRecordRef] = Field(min_length=1, description="指向原 attempt、runtime 记录或固定输入的具体对象。")
    transformation: NonEmptyStr = Field(description="说明直接采用、ID 规范化或有依据的聚合；不得捏造执行或覆盖来源状态。")


class BaselineReproductionResult(ContractModel):
    """整个 stage 的最终产物；内部多轮尝试结束后由 stage 汇总并验证。"""

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="固定 BaselineReproductionInput 的 stage 输入 ID，不是某一轮请求 ID。")
    reproduction_id: NonEmptyStr = Field(description="本次 stage 调用的稳定 ID，与各 attempt 的 reproduction_id 一致。")
    context_ref: DocumentRef
    env_build_ref: DocumentRef
    attempt_index_ref: DocumentRef = Field(description="完整 attempt 索引快照，包含所有已启动轮次、无合法结果的轮次及其日志/校验引用；启动前结束时为空索引。")
    source_attempt_refs: list[DocumentRef] = Field(description="本最终结果实际采用的固定 AttemptResult 文档；引用本身不表示原报告已通过校验。")
    workspace: WorkspaceRef | None = Field(description="本 workflow 唯一共用的工作区；未能创建时 null，缺口保留在各 repo 记录中。")
    input_state_ref: WorkspaceStateRef | None = Field(description="本次 stage 最初绑定的整个 workspace 状态。")
    output_state_ref: WorkspaceStateRef | None = Field(description="本次 stage 结束时整个 workspace 的实际状态，包含各 repo、共享材料及未完成修复。")
    repository_states: list[RepositoryExecutionState] = Field(
        min_length=1,
        description="每个固定 repo 的 stage 初始及最终状态条目、独立环境及采集缺口；完整覆盖共用 workspace 的固定目录，不挑选成功 repo，不把旧参考状态写成实际结束状态。",
    )
    execution_status: BaselineExecutionStatus = Field(description="stage 的实际结束方式，failed 仅指运行错误；验收结果单独记录。")
    stop_reason: NonEmptyStr = Field(description="目标达到、预算耗尽、停止条件、运行异常或取消等实际终止原因。")
    execution_log_ref: DocumentRef | None = Field(description="整个 stage 的实际运行记录或索引，覆盖各轮、修复和轮间准备。")
    artifacts: list[ReproductionArtifact]
    milestone_executions: list[MilestoneExecutionResult]
    criterion_evaluations: list[CriterionEvaluationResult]
    sequences: list[SequenceReproductionResult] = Field(description="实际汇总的序列结果，可来自多个 attempt 或仅报告部分序列；未达到要求最终为 unknown，不保留 open 等中间状态。")
    checkers: list[ReproductionCheckerResult]
    changes: list[ReproductionChange]
    issues: list[ReproductionIssueResult]
    provenance: list[ReproductionResultProvenance]
    plan_completion: ReproductionAssessment | None = Field(description="如评估整个原计划，按原 all/any 和计划级条件给最终结论；本次范围未评估整个计划时 null。")
    summary: NonEmptyStr


__all__ = [
    "BaselineExecutionStatus", "MilestoneExecutionStatus",
    "ReproductionAssessmentStatus", "ReproductionAssessment",
    "ReproductionRecordRef", "ReproductionArtifact", "ObservedOutcome",
    "CriterionEvaluationResult", "MilestoneExecutionResult",
    "SequenceReproductionResult", "CheckerProbeResult", "ReproductionCheckerResult",
    "ReproductionChange", "ReproductionIssueResult", "ReproductionResultProvenance",
    "BaselineReproductionResult",
]

