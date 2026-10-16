"""Shared execution records for attempts and the final baseline result.

这里只保存执行、产物、实测、检查和修改的共享类型。不导入 attempt result、
history context 或 stage 最终结果，避免这些 contract 相互依赖。
底层 fail/failed 记录明确对象在当次条件下的检查/运行结果，不判断论文正误。
各结果内的局部 ID 分别解析；跨结果通过固定文档及 JSON Pointer 引用。
最终汇总若规范化局部 ID，须保留来源映射，且不改写上游计划对象的 ID。
所有事实、字节哈希和状态由 runtime 采集；本文件不执行业务语义校验。
所有 WorkspaceStateRef 表示整个 workflow workspace；repository_ids 显式
指出涉及的 repo，可跨 repo，不通过 workspace_id 推断唯一 repo。[] 只用于
不涉及 repo 的共享/外部操作，不表示全部 repo 或未知归属。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..quality_suitability_triage.common import CheckResult, ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef, MilestoneRef
from ..workspace import WorkspaceStateRef


BaselineExecutionStatus = Literal["completed", "failed", "timed_out", "cancelled", "blocked"]
MilestoneExecutionStatus = Literal[
    "completed", "failed", "timed_out", "cancelled", "blocked", "not_run", "reused",
]
FiniteObservation = Annotated[float, Field(allow_inf_nan=False)]


class ReproductionRecordRef(ContractModel):
    """定位一份固定文档中的具体记录，可用于复用和问题来源绑定。"""

    document_ref: DocumentRef
    pointer: str = Field(description="相对于该文档根的 JSON Pointer；空字符串表示完整文档，不是自由文本定位说明。")


class ReproductionArtifact(ContractModel):
    """一个真实材料版本；计划 ID 与实际实例 ID 分开。

    同一 artifact_id 的重试产物使用不同 instance_id。目录、环境或多个
    文件使用 manifest，列明实际位置、内容摘要和材料关系；不把目录路径
    当作文件哈希。记录存在不表示该版本已经通过验收。
    """

    instance_id: NonEmptyStr = Field(description="本结果 artifacts 内唯一的实际版本 ID；不可重新指向另一份内容。")
    artifact_id: NonEmptyStr | None = Field(description="对应 context.artifacts 的计划 ID；额外日志、checker、诊断材料等可为 null。")
    content_kind: Literal["file", "manifest"]
    content_ref: DocumentRef = Field(description="实际不可变文件或 manifest 的位置及字节哈希；记录后不能覆盖该位置的内容。")
    repository_ids: list[NonEmptyStr] = Field(description="实际产生/采集此版本涉及的固定 repo_id，可有多个；共享材料或外部来源为 []。复用时保留原来源归属，当前放置位置由 binding 记录。")
    captured_state_ref: WorkspaceStateRef | None = Field(description="实际采集该版本时整个 workspace 的状态；外部材料或未能记录状态时 null，不能猜测。")
    source_record_ref: ReproductionRecordRef | None = Field(description="复用产物时定位原执行/环境记录；直接取得或本轮新生成且无原记录时 null。")
    description: NonEmptyStr = Field(description="实际材料内容及采集范围，说明部分产物或已知缺失。")


class ObservedOutcome(ContractModel):
    """实际观察；复杂数值、数组、多次运行及资源记录存入固定文件。"""

    description: NonEmptyStr
    scalar_value: bool | int | FiniteObservation | str | None = Field(
        description="实际标量值；非标量为 null。NaN/Infinity 可原样记为字符串并保留原始记录，不替换成零。",
    )
    unit: NonEmptyStr | None = Field(description="实际观察量的单位；null 表示未声明，不能自动当作无量纲。")
    data_ref: DocumentRef | None = Field(description="原始测量/结构化观测记录；没有单独文件时 null。重复结果不能只保留最有利一次。")


class CriterionEvaluationResult(ContractModel):
    """针对固定产物与规格的一次验收；支持未执行和有依据的复用。

    同一 criterion 可以多次评估。effective_spec_ref=null 使用 context
    中原 criterion；非空定位带同一 criterion_id 的完整 AcceptanceCriterion。
    可修正或替代旧判据，也可引入 context 中没有的新 ID；采用的完整定义
    必须实际保存并可读取，说明修订依据。旧评估保留当时的规格和结论。
    """

    evaluation_id: NonEmptyStr
    criterion_id: NonEmptyStr = Field(description="本评估采用的判据 ID，可来自 context 或 effective_spec_ref 指向的新／修订定义。")
    effective_spec_ref: DocumentRef | None = Field(description="实际采用的完整 AcceptanceCriterion 文档；新增或修订判据时提供可读取且非空的引用，文档 criterion_id 与本评估一致；null 仅表示沿用 context 中该 ID 的定义。")
    specification_reason: NonEmptyStr | None = Field(description="采用额外生效规格的依据及与原规格的关系；沿用原规格时 null。")
    artifact_instance_ids: list[NonEmptyStr] = Field(description="实际接受检查的本结果材料实例，包括目标和所用参考材料。")
    repository_ids: list[NonEmptyStr] = Field(description="本次检查涉及的全部 repo_id，包括依赖/参考材料所在 repo；共享或外部检查可为 []，不能只记执行 checker 的 repo。")
    checked_state_ref: WorkspaceStateRef | None = Field(description="实际检查时整个 workspace 的状态；外部决定或未执行时可为 null，不能用当前状态冒充旧检查状态。")
    execution_ids: list[NonEmptyStr] = Field(description="提供执行证据的本结果 milestone_executions ID；独立评估或外部复用可为 []。")
    observation: ObservedOutcome | None = Field(description="实际观察；没有观察时 null，不以 expected 填充。")
    result: CheckResult = Field(description="对该明确对象和规格的实际检查结果；fail 保留实际差异，供 repair 或最终验收汇总使用。未执行/证据不足为 unknown，not_applicable 需要依据。")
    execution_log_ref: DocumentRef | None = Field(description="实际比较、命令或判断记录；未运行时 null，复用可指向原固定记录。")
    reused_from: ReproductionRecordRef | None = Field(description="直接复用的原评估/检查记录；本次新评估时 null。复用须重新确认适用性。")


class MilestoneExecutionResult(ContractModel):
    """一次尝试、一次证据复用或一项明确的未执行记录。

    同一 milestone 的重试追加记录。completed 表示本次工作正常结束，
    科学/产物验收另查 evaluation_ids；reused 保留原证据及当前绑定。
    """

    execution_id: NonEmptyStr = Field(description="本结果内唯一的记录 ID；未执行记录也有 ID，状态明确标识其性质。")
    milestone_ref: MilestoneRef
    attempt_index: int | None = Field(ge=1, description="本次调用内该 milestone 的实际尝试序号；未运行或仅复用时 null。")
    execution_status: MilestoneExecutionStatus
    repository_ids: list[NonEmptyStr] = Field(description="本次执行或计划执行涉及的全部固定 repo_id，支持跨 repo 协作；只涉及共享/外部材料时 []，不隐含全部 repo。")
    input_state_ref: WorkspaceStateRef | None = Field(description="本次执行开始前整个 workspace 的状态。")
    output_state_ref: WorkspaceStateRef | None = Field(description="本次执行结束后整个 workspace 的状态，保留失败后的实际修改。")
    input_artifact_instance_ids: list[NonEmptyStr] = Field(description="实际消费的 artifact instance_id，不是计划 artifact_id 或当前文件名。")
    output_artifact_instance_ids: list[NonEmptyStr] = Field(description="本次实际生成或复用交付的 instance_id，失败后的部分材料也可保留。")
    evaluation_ids: list[NonEmptyStr] = Field(description="相关 CriterionEvaluationResult；包括前置、局部验收及 unknown/失败记录。")
    execution_log_ref: DocumentRef | None = Field(description="本次实际操作的固定记录或索引；not_run/blocked 不伪造日志。")
    reused_from: list[ReproductionRecordRef] = Field(description="reused 时的原记录及证据绑定，例如前轮执行或 EnvBuildResult 的检查；其他情况通常为 []。")
    summary: NonEmptyStr = Field(description="完成的实际工作、失败/未执行原因或复用适用性。")


class CheckerProbeResult(ContractModel):
    """对实际 checker 版本的一项自检；允许尚未执行。"""

    probe_id: NonEmptyStr
    kind: Literal["reference_acceptance", "negative_control", "repeatability", "other"]
    repository_ids: list[NonEmptyStr] = Field(description="此次自检实际涉及的全部 repo_id；共享/外部自检可为 []，不按 checker 文件位置推断完整依赖。")
    checked_state_ref: WorkspaceStateRef | None = Field(description="执行此次自检时整个 workspace 的实际状态；未取得时 null。")
    result: CheckResult = Field(description="说明具体案例、改动/错误类型、观察和范围；未做为 unknown，不扩大为全面可靠。")
    record_ref: DocumentRef | None = Field(description="保存测试输入、checker 版本、实际调用及输出的固定记录；未执行时 null。")


class ReproductionCheckerResult(ContractModel):
    """实际保存的检查程序及其自检记录，供后续 verifier 工作复用。"""

    checker_artifact_instance_id: NonEmptyStr = Field(description="本结果 artifacts 中 checker 程序/目录 manifest 的 instance_id。")
    sequence_ids: list[NonEmptyStr] = Field(min_length=1)
    criterion_ids: list[NonEmptyStr] = Field(description="计划支持的判据 ID，可引用 context 或本结果 evaluation.effective_spec_ref 保存的新／修订定义；声明支持不代表已证明覆盖全部错误。")
    checks: list[CheckerProbeResult] = Field(description="已经做或明确尚未做的检查；[] 表示未记录自检，不阻止保留参考复现材料。")


class ReproductionChange(ContractModel):
    """本轮真实实施的修复或配置/规格调整；完整差异可回查。"""

    change_id: NonEmptyStr
    kind: Literal["implementation", "configuration", "dependency", "protocol", "acceptance_specification", "other"]
    execution_id: NonEmptyStr | None = Field(description="实施变更的本结果执行记录；调用级准备/评估调整可为 null，并由根级日志定位。")
    workspace_id: NonEmptyStr | None = Field(
        description="本变更所属的共用 workflow workspace；纯外部调整为 null，不再用 workspace_id 区分 repo。",
    )
    repo_id: NonEmptyStr | None = Field(description="变更所属的固定 repo_id；workspace 共享材料或纯外部调整显式 null。跨 repo 修改分别记录，不靠路径猜身份。")
    description: NonEmptyStr
    affected_paths: list[NonEmptyStr] = Field(description="整个 workspace 根下的相对路径，如 repos/repo_a/train.py；须属于 repo_id 的登记目录或明确的共享目录，外部调整可为 [] 并说明。")
    patch_ref: DocumentRef | None = Field(description="实际差异或调整清单；无单独 patch 时 null，实际文件版本仍须保存。")
    method_impact: Literal["none_identified", "possible", "confirmed", "unknown"]
    impact_reason: NonEmptyStr = Field(description="对方法、参数、验收和既有检查适用性的影响；none_identified 不构成等价性证明。")
    evidence: list[EvidenceRef] = Field(min_length=1)


__all__ = ['BaselineExecutionStatus', 'MilestoneExecutionStatus', 'ReproductionRecordRef',
           'ReproductionArtifact', 'ObservedOutcome', 'CriterionEvaluationResult', 
           'MilestoneExecutionResult', 'CheckerProbeResult', 'ReproductionCheckerResult', 'ReproductionChange']

