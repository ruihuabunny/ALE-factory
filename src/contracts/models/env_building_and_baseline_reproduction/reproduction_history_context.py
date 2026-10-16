"""Stage-prepared history for budgeted, multi-round baseline reproduction.

BaselineReproductionHistoryContext 是下一轮 agent 的输入，由 stage/runtime
根据已保存的 attempt、实际工作区和预算账本组装。agent 每轮输出
BaselineReproductionAttemptResult；本模块不导入最终结果 contract，也不
实现 router、循环调度、文件恢复、预算扣减或跨对象语义 validator。

调用层次：同一 stage 可以包含多个 agent 调用，每次调用是一轮，分配
新的 input_id/attempt_id；reproduction_id 在整个 stage 内保持不变。
一轮内部仍可以多次尝试和修复 milestone。MilestoneExecutionResult 的
attempt_index 是轮内步骤尝试序号，与根级 agent 调用轮次分别解析。
首次调用也可提供本 context：latest/latest_result 为 null，history 和
history_results 为空，resume 接续 EnvBuildResult 或 WorkflowEnvBuildResult，attempts_started=0。

后续 stage/validation 的语义约定：
1. 一个 stage 调用固定 context_ref、初始 env_build_ref 及预算约束版本。
   执行范围、原 ID 和验收目标沿用固定输入。裁剪历史不改变任务义务，
   选择历史材料也不扩大当前权限；改变任务范围须另行形成明确的新输入。
2. latest 是该 stage 最近启动且已经结束的一轮，不是“最好的一轮”。
   latest_result 有可解析正文时完整提供，保留原检查和修改记录；未生成
   或格式损坏时为 null，保留 raw_output_ref、日志和可操作诊断。格式
   有效但语义待修订的正文仍可提供，不能因此把其声明当作已验证事实。
3. result 的 contract_status 与执行、科学验收状态分开。valid 仅表示
   已配置的 contract 校验通过，不表示参考复现通过。报告需要修订时，
   已经发生的文件修改、资源消耗和运行记录仍然有效，不能假装未执行。
4. history 是可选的较早轮次；完整轮次索引由 history_index_ref 保存。
   history_results 只内联其中选定正文，键为 attempt_id。不把历史
   成功自动移植到当前状态；原结果、原诊断和 source ID 不因后来修复改写。
   未内联材料必须实际可读；摘要不代替源码、测量、patch 或生效规格。
5. resume 描述准备完毕后实际交给下一轮的共享 workspace、整体状态和逐 repo 环境历史来源。
   通常接续上一轮的结束状态；也可以在同一 workspace 显式恢复旧状态或
   合并适用修改。派生副本属于新的执行实例，来源进入创建血缘与准备记录。
   任何实际准备操作记录在 preparation_log_ref，并计入预算。
   不能仅更换 state_ref 就声称恢复成功；必须核验 manifest 及实际材料。
   同一工作区不允许上一轮遗留写入进程与下一轮并发修改。
6. 每轮每个 repo 的 state_ref 记录一个交接状态。source_state_refs 可保存多个前序准备来源，
   不能把多轮各自通过的状态虚构为共同存在的工作区。缺失状态可以用
   null 如实交接，下一轮先定位/恢复并记录，不能据此采用旧通过结论。
   WorkspaceRef.parent_state_ref 始终表示创建血缘，不改成上一轮状态。
   repository_resumes 按需列出已上报 repo，根级 state_ref 表示它们共同所处
   的整体 workspace 状态。各 repo 可独立引用已有 checkpoint；attempt 输入也
   可引用较早的非空记录，不要求等于本次 resume 的单一状态引用；
   不保留独立 repo workspace、anchor 投影或默认空数组兼容。
   row.environment 仅引用历史记录，不绑定当前 checkpoint 或声明当前可执行环境。
   首轮可为 null；直接文档引用仅允许存在且非空的 env_build/env_inspection 结果。
   后续已上报行可引用前面 attempt 的非空记录。实际环境探测由 stage 独立完成。
7. artifact_bindings 用来源文档及 pointer 限定原 instance_id 的命名空间。
   两轮都叫 artifact_1 不代表同一文件；同一路径的新旧字节也不能混用。
   present/stored 只说明材料可用性，不表示其科学验收通过。manifest 的
   哈希仅绑定 manifest 字节，相关目录/文件仍需逐项核验。
8. agent 可从已提供历史中选择复用、组合或重做，但实际采用的材料须进入
   新 BaselineReproductionAttemptResult.artifacts。新结果内分配不冲突的实例 ID，
   source_record_ref 指向原实例；执行/评估的 reused_from 保留原记录。
   旧 pass 仅在材料、环境、规格及依赖适用性核对后才能复用；受修改影响的
   下游步骤和判据进入 recheck，不按“本轮未编辑该文件”自动沿用。
9. repair_targets 是本轮的工作重点，不替代原 milestone DAG 和全部义务。
   来源必须精确指向当前输入、结果或诊断；具体校验错误及实测差异保留。
   修复报告格式与修复实现分别用 correct_result/repair 表达。目标可以
   覆盖多个相互依赖的 milestone，不要求每轮只修一个步骤。
10. 中间 sequence/issue 延续 pass/resolved、open、unknown 的既定语义：
    待执行/处理/补证据为 open；本轮尝试未满足条件的原 fail 分支为
    unknown，即该范围本轮验收未通过。底层检查的实际 fail 仍用于 repair。
    history 不改变这些状态，也不把修复建议作为已完成的证据。
11. 当前采用的补全规格由 resume.effective_spec_sources 定位，下一轮
    读取对应完整 criterion。不能丢失之前已明确的 pending 设置，也不能
    为获得通过而改变已定目标/阈值；所有适配仍受原结果 contract 约束。
12. budget 是 stage/runtime 在本轮启动前生成的快照，不由 agent 自报。
    next_attempt_index=attempts_started+1；已启动的超时、取消、异常和报告
    格式待修订轮次都计数。换 input_id/attempt_id 不重置 stage 调用
    预算。轮内尝试、状态准备及检查均按固定约束计费/计时。
13. 历史裁剪不影响预算和停滞判断；完整账本覆盖所有已启动轮次及已发生
    操作。wall time 按约束约定的实际经过时间计算，不把并发时长相加。
    每轮限额还受剩余总预算约束，由 runtime 执行硬限制；预算耗尽时保存
    已有结果和未闭合事项，不启动新一轮，也不把未完成范围写成 pass。
14. 一个 context 只描述其生成时的状态；启动前 runtime 再核对预算和
    workspace。若状态/账本已变化，刷新 context；unconfirmed 预算先由
    调用方补齐计量，不能由 agent 猜剩余额度后继续。更换 stage 调用 ID 本身
    不授予新预算；新增预算须由调用方明确分配。
15. loop 记录 stage 对继续/停止/先核对状态的判断。达到最大轮数、总预算、
    连续无进展或重复尝试阈值时，stage 停止循环并汇总最终结果；open 或
    unknown 本身不构成强制重试指令。进展/重复依据实际诊断、修改、材料及
    检查变化，不以新 ID、措辞或文件时间戳作为进展。停止规则由固定约束
    决定，本模型不执行这些规则，也不保证仅靠字段就能消除死循环。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from ..quality_suitability_triage.common import ContractModel, EvidenceRef, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef, MilestoneRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .reproduction_common import (
    BaselineExecutionStatus,
    ReproductionArtifact,
    ReproductionRecordRef,
)
from .reproduction_attempt import BaselineReproductionAttemptResult
from .reproduction_repository import RepositoryExecutionState, RepositoryResumeState


FiniteNonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ReproductionBudgetCounter(ContractModel):
    """一个有明确上限的累计资源计量；attempts 由父模型单独记录。

    例如 metric=wall_time_s/unit=second，或 agent_tokens/token、
    tool_calls/call、cost_usd/USD。只收录实际配置了累计上限的维度；
    内存峰值、单次命令限时等非累计约束仍由 constraints_ref 规定。
    """

    metric: NonEmptyStr = Field(description="固定 execution constraints 中的累计资源名；同一 budget 内唯一，不包含 attempts。")
    unit: NonEmptyStr = Field(description="limit、consumed、remaining 共同使用的明确单位。")
    limit: FiniteNonNegative = Field(description="调用方分配的本 stage 总上限；不得每轮重新获得相同总额度。")
    consumed: FiniteNonNegative | None = Field(description="按固定计量规则累计已消耗量；计量未确认时 null，不能填零。")
    remaining: FiniteNonNegative | None = Field(description="runtime 算得的 max(0, limit-consumed)；consumed 未确认时 null。计数型维度须为整数值。")


class ReproductionBudgetSnapshot(ContractModel):
    """下一轮启动前的完整剩余额度视图；字段本身不执行资源限制。"""

    constraints_ref: DocumentRef = Field(description="本 stage 固定的 execution constraints/预算及停止策略；资源维度、计量范围和每轮限制以此为准。")
    ledger_ref: DocumentRef = Field(description="生成本快照的完整运行预算账本，包含所有轮次和轮间准备消耗。")
    snapshot_at: AwareDatetime = Field(description="runtime 采集预算快照的带时区时间；不由 agent 估计。")
    attempt_limit: int = Field(ge=1, description="本 stage 允许启动的 agent 调用总轮数，含首轮。")
    attempts_started: int = Field(ge=0, description="本快照之前已经启动的总轮数，包括未生成有效结果的轮次；不含即将启动的一轮。")
    attempts_remaining: int = Field(ge=0, description="max(0, attempt_limit-attempts_started)，包含下一轮本身。")
    resources: list[ReproductionBudgetCounter] = Field(description="除轮数以外，所有配置了累计上限的资源；不能因缺失计量而省略已配置的上限。")
    dispatch_status: Literal["available", "exhausted", "unconfirmed"] = Field(
        description="available 仅表示预算已核对且尚有额度；exhausted 表示某项额度耗尽；unconfirmed 表示计量/分配未确认。后两者不启动下一轮执行。",
    )
    reason: NonEmptyStr = Field(description="本次预算判断依据、耗尽维度或需要补齐的计量；不表示 workspace 或复现已就绪。")


class ReproductionLoopState(ContractModel):
    """stage 计算的循环控制事实；history 不反向调用 agent 或最终结果。"""

    consecutive_no_progress: int = Field(ge=0, description="按固定策略计算的连续无实质进展轮数，使用完整历史而非 prompt 中的裁剪子集。")
    no_progress_limit: int | None = Field(ge=1, description="固定策略的连续无进展停止阈值；null 仅表示该规则未配置。")
    consecutive_repeated_attempts: int = Field(ge=0, description="按固定策略计算的连续重复尝试计数；新 ID 或措辞不能绕过计数。")
    repeated_attempt_limit: int | None = Field(ge=1, description="固定策略的重复尝试停止阈值；null 表示未配置。")
    decision: Literal["continue", "stop", "reconcile"] = Field(
        description="continue 为 stage 判定可启动下一轮；stop 为结束并生成最终结果；reconcile 为先由调用方核对状态/预算。预算不允许时不能 continue。",
    )
    reason: NonEmptyStr = Field(description="实际继续、停止或暂缓分发的依据，如目标达到、预算耗尽、无进展或状态未确认。")
    decision_ref: DocumentRef = Field(description="支持该次控制决定的固定 runtime/stage 记录，包含实际使用的策略和计数依据。")


class ReproductionAttemptDiagnostic(ContractModel):
    """上一轮 validator/runtime 的具体反馈，与科学复现结论分开。"""

    category: Literal["structure", "semantics", "execution", "workspace", "budget", "other"]
    source_ref: ReproductionRecordRef = Field(description="精确定位已保存的诊断/运行记录，保留原 code、path 等详细信息所在位置。")
    message: NonEmptyStr = Field(description="原可操作诊断，不把另一版的诊断拼接到此轮，也不改写成已修复。")


class ReproductionAttemptRecord(ContractModel):
    """一轮已结束调用的索引；没有合法结果也必须保留其真实执行记录。

    input_ref 固定该轮完整输入，其中保存其 history context。result_ref
    可以指向结构可解析但语义仍待修订的 BaselineReproductionAttemptResult；
    无可解析结果时为 null，实际输出由 raw_output_ref 和日志保留。
    input/output 状态由 runtime 观察，不从未校验的 agent 声明直接采信。
    """

    attempt_index: int = Field(ge=1, description="在所属 stage 内的启动序号；裁剪历史时不重排编号。")
    reproduction_id: NonEmptyStr = Field(description="本轮所属 stage 的稳定 ID，与 history 根的 reproduction_id 一致。")
    stage_input_id: NonEmptyStr
    attempt_id: NonEmptyStr = Field(description="该轮唯一 ID；新一轮分配新 ID，历史引用保持原值。")
    input_id: NonEmptyStr
    input_ref: DocumentRef
    result_ref: DocumentRef | None
    raw_output_ref: DocumentRef | None = Field(description="已保存的原始返回；格式损坏时保留可获得的原字节，没有时 null。")
    validation_ref: DocumentRef | None = Field(description="针对该轮输出的实际 contract 校验报告；尚未形成时 null。")
    contract_status: Literal["valid", "needs_revision", "unavailable"] = Field(
        description="valid 为已配置的 contract 校验通过；needs_revision 为存在需修订诊断；unavailable 为尚无可判定的结果/校验。均不是科学验收状态。",
    )
    diagnostics: list[ReproductionAttemptDiagnostic] = Field(description="该轮实际返回的校验及运行诊断；原完整记录仍由引用保存。")
    execution_status: BaselineExecutionStatus = Field(description="该轮实际结束方式；failed 仅指运行错误。")
    input_state_ref: WorkspaceStateRef | None = Field(description="runtime 记录的本轮整个 workflow workspace 输入状态。")
    output_state_ref: WorkspaceStateRef | None = Field(description="runtime 记录的本轮整个 workflow workspace 结束状态；无合法 agent 输出也尽量采集。")
    repository_states: list[RepositoryExecutionState] = Field(
        description="runtime 已记录的 repo 状态、环境与缺口；可为固定目录的子集或空列表，未上报不代表删除、环境缺失或状态改变。stage 自己采集的观察独立保留，不因 agent 部分上报而丢失。",
    )
    execution_log_ref: DocumentRef | None
    summary: NonEmptyStr = Field(description="该轮实际工作、采用的修改、已知结果及限制的摘要；不替代原材料和诊断。")


class ReproductionResumeContext(ContractModel):
    """下一轮各 repo 实际接续的工作区状态，独立于上一轮报告能否被接受。

    state_ref 绑定真实记录，不承诺完整 VM/进程可恢复。直接接续时
    source_state_refs 通常含上一轮结束状态或初始 env_build 结束状态；
    恢复/组合历史材料后应记录新的实际状态和准备过程。
    repository_resumes 提供已上报的逐 repo 事实，可为子集或空列表；根级 workspace/state_ref
    绑定唯一共用工作区及其整体状态，根级准备日志覆盖跨 repo 与共享材料操作。
    effective_spec_sources 仍是本轮全局生效的规格来源。
    """

    workspace: WorkspaceRef | None = Field(description="当前 workflow 唯一共用的工作区；尚未绑定时 null，已知恢复/准备待办如实记录。")
    state_ref: WorkspaceStateRef | None = Field(description="本次交接前整个 workspace 的实际状态；各 repo 引用可独立指向已有的非空状态记录。整体状态缺失时 null，不能拿历史状态冒充当前状态。")
    source_state_refs: list[WorkspaceStateRef] = Field(description="当前状态准备采用的一个或多个前序 checkpoint；每个引用目标须存在且非空，不要求等于最新 resume 或最新 attempt 的输出。来源列表不表示已完成合并，实际操作由准备日志记录。")
    preparation_log_ref: DocumentRef | None = Field(description="轮间恢复、复制、合并、环境调整和核验的真实操作记录；没有单独准备操作时 null。")
    effective_spec_sources: list[ReproductionRecordRef] = Field(description="当前采用的新增／修订判据所对应的历史 CriterionEvaluationResult，通过其 effective_spec_ref 读取实际定义；沿用未改变的 context 规格无需列出。")
    pending_checks: list[NonEmptyStr] = Field(description="当前状态、材料或环境仍待确认的事项；存在状态引用不等于工作区已经完整验证。")
    repository_resumes: list[RepositoryResumeState] = Field(
        description="已上报 repo 的实际交接状态、环境与待办；可为固定目录的子集或空列表。未上报不代表删除、环境缺失或状态改变；已上报行的实际准备缺口保留 null 与 pending_checks。",
    )


class ReproductionArtifactBinding(ContractModel):
    """一个历史产物版本在当前交接中的材料绑定，不授予自动复用 pass。"""

    binding_id: NonEmptyStr = Field(description="本 history context 内唯一的材料选择 ID，供 repair_targets 引用。")
    source_record_ref: ReproductionRecordRef = Field(description="指向提供该产物的固定 BaselineReproductionAttemptResult.artifacts 条目，限定原实例 ID 的命名空间。")
    artifact: ReproductionArtifact = Field(description="该来源条目的完整原记录；不改写原 instance_id、hash 或 captured_state_ref。")
    availability: Literal["present", "stored", "unavailable", "unverified"] = Field(
        description="present 为当前工作区内容已核对；stored 为固定存储材料已核对但未声明已放入工作区；unavailable 为目前无法取得；unverified 为尚未核对。",
    )
    repository_ids: list[NonEmptyStr] = Field(description="材料在当前 workspace 的目标 repo_id，可跨多个 repo；共享目录或仅外部存储为 []。这是目标绑定，原来源 repo 仍由 artifact 保留，不按 workspace_id 猜测。")
    workspace_paths: list[NonEmptyStr] = Field(description="相对于整个 workspace 根的实际使用/放置路径，如 repos/repo_a/data/result.json；跨 repo 目录 manifest 可覆盖多条路径，未确认放置时 []。")
    checked_state_ref: WorkspaceStateRef | None = Field(description="核对材料时的整个 workspace 状态；present 须匹配 resume.state_ref，repository_ids 必须属于其固定目录且覆盖 repo 内目标路径；仅外部存储检查可为 null。")
    evidence: list[EvidenceRef] = Field(description="材料存在性、字节/manifest 条目核对或不可取得原因的证据；材料可读不等于科学结果通过。")
    usage_note: NonEmptyStr = Field(description="提供这个版本的用途、局限和仍需重验的前提；agent 可以选择不用它。")


class ReproductionRepairTarget(ContractModel):
    """下一轮工作重点；原 DAG、验收要求及全部未闭合义务仍由输入保留。"""

    work_id: NonEmptyStr = Field(description="本 context 内唯一的待办 ID，不替代原 milestone/criterion/issue ID。")
    action: Literal["execute", "repair", "verify", "inspect", "recover_workspace", "correct_result"]
    status: Literal["open", "unknown"] = Field(description="open 为待执行/处理/补证据；unknown 为此前实际尝试未满足条件。均不表示已闭合。")
    sources: list[ReproductionRecordRef] = Field(min_length=1, description="具体计划、问题、检查、修改或 validator/runtime 诊断的来源；不凭摘要猜测失败原因。")
    milestone_refs: list[MilestoneRef] = Field(description="本轮工作涉及的原 milestone，可跨依赖步骤；报告/工作区准备任务可为 []。")
    artifact_binding_ids: list[NonEmptyStr] = Field(description="本 context 中提供给该项工作的具体历史材料版本；不是计划 artifact ID。")
    requested_work: NonEmptyStr = Field(description="本轮应处理的具体差异、操作或报告问题；建议的修复方式不表示已经实施。")
    recheck_criteria_refs: list[NonEmptyStr] = Field(description="需要重新核验的判据 ID，可来自 context、已保存 attempt 或 effective_spec_sources／本项 sources 引用的评估定义，不要求仍在初始判据集合中。")
    completion_requirement: NonEmptyStr = Field(description="该工作项的关闭依据；引用原验收/诊断要求，不另行放宽科学阈值或把建议写成结果。")


class BaselineReproductionHistoryContext(ContractModel):
    """最新结果、可选旧版本及真实接续状态组成的一轮输入上下文。

    latest_result 与 history_results 保留原完整结果；没有内联的较早
    结果按其固定引用读取。latest/result 的身份、输入、状态及正文一致性
    由 stage/validation 检查；本模型只定义形状与基础约束。

    本 context 随下一轮完整 agent 请求保存并传入，固定 stage 输入另行绑定。
    下一轮输出 BaselineReproductionAttemptResult；stage 追加 AttemptRecord，
    更新预算及实际状态后再生成新的 context。预算允许多轮不意味着必须
    耗尽预算；目标已达到或满足停止条件时结束循环，形成 stage 最终结果。
    """

    schema_version: Literal["0.3"] = "0.3"
    reproduction_id: NonEmptyStr = Field(description="本次 stage 调用的稳定 ID；各轮及最终结果共同沿用，不等于任一轮 attempt_id。")
    stage_input_id: NonEmptyStr
    stage_input_ref: DocumentRef = Field(description="本次 stage 的固定完整输入；本轮请求可附加本 history，但不改写 stage 原始输入。")
    next_attempt_index: int = Field(ge=1, description="拟启动轮次的序号，与 budget.attempts_started+1 相符；不表示已经获准启动。")
    context_ref: DocumentRef = Field(description="本 stage 固定的 ReproductionContext，下一轮仍获得其完整必要正文。")
    env_build_ref: DocumentRef = Field(description="本 stage 初始采用的 EnvBuildResult 或 WorkflowEnvBuildResult；当前各 repo 环境以 resume 的实际状态为准。")
    history_index_ref: DocumentRef = Field(description="本 stage 截至当前的完整 ReproductionAttemptRecord JSON 数组；初始为 []，裁剪 prompt 不裁剪该索引。")
    latest: ReproductionAttemptRecord | None = Field(description="最近结束的一轮记录；仅首次调用为 null。上一轮没有合法结果时仍保留记录。")
    latest_result: BaselineReproductionAttemptResult | None = Field(description="latest.result_ref 指向的完整结构可解析结果；首次调用或没有可解析结果时 null，不伪造空的成功结果。")
    history: list[ReproductionAttemptRecord] = Field(description="供选择性读取/复用的较早轮次，按旧到新排列，不含 latest；可只选择相关轮次。")
    history_results: dict[NonEmptyStr, BaselineReproductionAttemptResult] = Field(description="可选内联历史正文；键为 history 中相应 attempt_id，必须与原 result_ref 对应。")
    resume: ReproductionResumeContext
    artifact_bindings: list[ReproductionArtifactBinding] = Field(description="显式提供的历史材料版本及其当前可用性；未列出的历史材料可按已提供引用检查，不自动获得复用资格。")
    repair_targets: list[ReproductionRepairTarget] = Field(description="本轮明确工作重点；[] 不表示全部任务完成，未闭合原义务仍须保留。")
    budget: ReproductionBudgetSnapshot
    loop: ReproductionLoopState
    summary: NonEmptyStr = Field(description="说明本轮为什么继续、从何状态接续、重点及限制；不替代具体材料、诊断和预算。")


__all__ = [
    "ReproductionBudgetCounter", "ReproductionBudgetSnapshot", "ReproductionLoopState",
    "ReproductionAttemptDiagnostic", "ReproductionAttemptRecord",
    "ReproductionResumeContext", "ReproductionArtifactBinding",
    "ReproductionRepairTarget", "BaselineReproductionHistoryContext",
]

