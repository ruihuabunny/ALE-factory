"""One bounded baseline attempt, independent of the stage's final result.

BaselineReproductionAttemptResult 是一次 agent 调用的中间产物。该调用
内部仍可多次执行/修复 milestone；stage 可以在剩余预算和停止条件允许时
启动后续 attempt。reproduction_id 在整个 stage 调用内不变，attempt_id、
input_id 每轮更新，attempt_index 是 stage 内轮次。

本模块只依赖共享执行类型、workspace 与 env contract，不导入最终的
BaselineReproductionResult，也不导入 history/input。history 读取本类型，
stage 最终汇总读取历史事实，不能把最终报告重新作为 repair 输入。

中间 open 表示工作/证据尚待处理；unknown 是本轮验收未达到要求的分支，
在该范围的验收上等价于 fail，并非一般意义的“缺少信息”。底层单项检查
仍使用原 CheckResult 状态。下一轮是否重试由 stage 决定，不能仅因结果
含 open/unknown 就无限重试。本文件不包含 next_stage/defer 处置。

stage/validation 后续负责核验身份、范围、引用闭包、状态与材料连续性：
- 所选每个 milestone 保留实际执行、复用或未执行记录；追加失败和重试，
  不覆盖历史。各局部 ID 在本 attempt 内唯一，原 plan ID 保持不变。
- artifacts 保存真实且不可变的文件/manifest 版本；下游消费实际版本。
  旧检查只有在环境、规格、依赖和产物适用性确认后才能复用。
- context、初始 env 来源和固定验收目标沿用 stage 输入。补全 pending
  规格须固定完整版本和依据，不以修改已定阈值获得原条件通过。
- 输出状态是本轮真实结束状态，可能包含未完成修复；上一轮报告格式有
  问题不会撤销其实际文件修改。完整命令、失败、修复及资源记录保存为日志。
- 根级 workspace 是整个 workflow 共用的唯一工作区，input/output_state_ref
  是其整体状态；repository_states 可按需列出固定 repo 的状态条目与各自
  环境，包括准备失败的 repo。没有根级共享 environment，也不保留 anchor 投影。
- contract 校验通过、运行 completed 与科学验收通过分别判断。
  sequence/issue 的汇总不使用 fail/failed，实际差异仍保留。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .git_operations import GitOperationFollowup, GitOperationRequest
from .reproduction_repository import RepositoryExecutionState
from .reproduction_common import (
    BaselineExecutionStatus,
    CriterionEvaluationResult,
    MilestoneExecutionResult,
    ReproductionArtifact,
    ReproductionChange,
    ReproductionCheckerResult,
    ReproductionRecordRef,
)


class ReproductionAttemptAssessment(ContractModel):
    """本轮范围进展：open 可继续推进，unknown 表示本轮验收未通过。"""

    status: Literal["pass", "open", "unknown", "not_applicable"] = Field(
        description="pass 有充分通过证据；open 工作/检查/证据待补；unknown 本轮验收未达到要求，相当于 fail；not_applicable 须符合固定输入规则。",
    )
    scope: NonEmptyStr
    reason: NonEmptyStr = Field(description="本轮实际完成情况、差异和依据；unknown 不能掩盖已观察到的具体不一致。")
    evidence: list[EvidenceRef]
    pending_checks: list[NonEmptyStr] = Field(description="stage 若继续下一轮，需要处理的工作和核验；这不是启动下一轮的指令。")


class SequenceAttemptResult(ContractModel):
    """一条原序列的进展，可汇总本轮与已引用的历史记录。"""

    sequence_id: NonEmptyStr
    selected_execution_ids: list[NonEmptyStr] = Field(description="本轮逐 milestone 采用的记录，包含明确未执行项；不能任意拼接不相容状态。")
    reference_artifact_instance_ids: list[NonEmptyStr] = Field(description="本轮 artifacts 中选用的参考版本；是否通过另由 reproduction 判断。")
    reference_criteria_refs: list[NonEmptyStr] = Field(description="本条结论实际采用的判据 ID；可重排、增删或替代，不要求等于初始输入或历史集合。引用 context 定义或本结果 evaluation.effective_spec_ref 保存的判据；空集不能支持 pass。")
    evaluation_ids: list[NonEmptyStr] = Field(description="本轮结论选用的评估版本，须匹配所用材料、环境与规格。")
    reproduction: ReproductionAttemptAssessment
    completion: ReproductionAttemptAssessment = Field(description="原整条 sequence 的完成进展，不因指定参考范围通过而自动通过。")


class ReproductionAttemptIssue(ContractModel):
    """本轮实际问题与修复情况；未闭合事项留给 stage 判断是否继续。"""

    issue_id: NonEmptyStr
    sources: list[ReproductionRecordRef] = Field(description="原 context/前轮/本轮诊断的固定来源；本轮新发现且无先前记录时 []。")
    status: Literal["open", "unknown", "resolved", "out_of_scope"] = Field(
        description="open 待处理/补证据；unknown 本轮修复或核验未满足关闭要求；resolved 已有关闭证据；out_of_scope 须有固定范围依据。",
    )
    description: NonEmptyStr
    evaluation_ids: list[NonEmptyStr]
    disposition: NonEmptyStr = Field(description="本轮实际处置与结果，不把下一步建议写成已完成。")
    next_action: NonEmptyStr | None = Field(description="若继续本 stage，建议的下一步工作；resolved/out_of_scope 通常为 null，不指定下游 stage。")
    evidence: list[EvidenceRef]


class BaselineReproductionAttemptResult(ContractModel):
    """一次 agent 调用的中间结果，不是 stage 最终交付。

    input_id 绑定本轮请求，stage_input_id 绑定整个 stage 的固定输入。
    每轮新建本对象；同一轮 milestone 重试通过 milestone_executions
    追加记录。超时/异常仍尽量保存实际产物、状态及可解析的部分结果。
    """

    schema_version: Literal["0.3"] = "0.3"
    stage_input_id: NonEmptyStr
    reproduction_id: NonEmptyStr = Field(description="整个 stage 调用的稳定 ID，所有 attempt 与最终结果共同沿用。")
    input_id: NonEmptyStr = Field(description="产生本 attempt 的固定 agent 请求 ID；不是 stage_input_id。")
    attempt_id: NonEmptyStr = Field(description="stage 为本轮分配的唯一 ID；独立于 milestone execution_id。")
    attempt_index: int = Field(ge=1, description="stage 内从 1 起的实际启动轮次；异常轮次也计数。")
    context_ref: DocumentRef
    env_build_ref: DocumentRef = Field(description="stage 初始环境结果；本轮当前环境由实际状态提供。")
    workspace: WorkspaceRef | None = Field(description="本 workflow 唯一共用的工作区；未创建时 null，已知准备缺口如实记录。")
    input_state_ref: WorkspaceStateRef | None = Field(description="本轮采用的已保存输入 checkpoint；目标须存在且非空，可引用较早历史，不要求等于 resume.state_ref。多个准备来源由 resume.source_state_refs 及逐 repo source_state_refs 记录；各 repo 输入引用可独立选择。")
    output_state_ref: WorkspaceStateRef | None = Field(description="本轮结束时整个 workspace 的实际状态，包含全部 repo 和共享材料；未取得时 null。")
    repository_states: list[RepositoryExecutionState] = Field(
        description="已上报的逐 repo 状态与环境；可为固定目录的子集或空列表，repo_id 唯一。未上报不代表删除、环境缺失或状态改变；已上报行的实际缺口保留 null 与 capture_gaps。",
    )
    execution_status: BaselineExecutionStatus = Field(description="本轮调用的实际结束方式，与各范围的验收状态分开。")
    stop_reason: NonEmptyStr
    execution_log_ref: DocumentRef | None = Field(description="实际执行日志引用；提供时目标须存在且非空，不将声明的 SHA 与日志字节比较。日志可记录失败或未完成，不因可读就表示实验通过。")
    artifacts: list[ReproductionArtifact]
    milestone_executions: list[MilestoneExecutionResult]
    criterion_evaluations: list[CriterionEvaluationResult]
    sequences: list[SequenceAttemptResult] = Field(description="实际报告的序列进展，可为部分结果或包含已引用的历史摘要；不要求与本轮选择集合相等。")
    checkers: list[ReproductionCheckerResult]
    changes: list[ReproductionChange]
    git_operation_requests: list[GitOperationRequest] = Field(
        default_factory=list,
        description="交给 stage 顺序执行的本地 commit/reset/merge 请求；无请求为 []。决定请求时立即结束本 attempt 的执行工作并填写完整返回 JSON，不自行执行 Git 操作或宣称请求已完成。每条选择一个 repo，多 repo 用多条请求；执行结果由 stage 另存并交给后续调用。",
    )
    git_operation_followups: list[GitOperationFollowup] = Field(
        default_factory=list,
        description="对历史 Git request 的处理反馈；按原 attempt_id/request_index 定位。遗漏或 [] 不关闭旧待办；已解决/撤回后才压缩，原失败/未执行回执保持不变。只在本轮结果被 stage 接受且调用 completed 时采用。",
    )
    issues: list[ReproductionAttemptIssue]
    plan_progress: ReproductionAttemptAssessment | None = Field(description="若本轮评估原完整计划，遵守原 all/any 条件；未评估时 null。")
    summary: NonEmptyStr


__all__ = [
    "ReproductionAttemptAssessment", "SequenceAttemptResult",
    "ReproductionAttemptIssue", "BaselineReproductionAttemptResult",
]

