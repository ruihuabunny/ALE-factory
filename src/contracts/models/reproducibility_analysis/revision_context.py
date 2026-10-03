"""Stage-prepared revision history for worker/finalizer prompts.

最新候选是本次修订底稿；其校验诊断是当前待处理清单。更早版本仅作可选择
的合并来源，不自动替换最新候选，也不改变任何版本原有的 accepted/rejected。
router 的请求、动作和输出保持不变；stage 按已选任务组装本 context，agent
适配层随后将其序列化并拼入 worker/finalizer prompt。

本模块仅声明字段、类型、基础约束及语义约定，不读文件、计算 hash、选择
候选、执行 merge 或实施跨字段校验。它是调用方提供的输入，不是 agent
输出；结构通过不表示历史候选已通过语义校验或可以执行。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    ContractModel,
    DocumentRef,
    NonEmptyStr,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from .planning_result import (
    MilestonePlanningResult,
    PlanningObjectRef,
    SequencePlanningResult,
)
from .report import ReproducibilityAnalysis


RevisionResultType = Literal["milestone", "sequence", "analysis"]
RevisionResult = MilestonePlanningResult | SequencePlanningResult | ReproducibilityAnalysis


class PlanningRevisionScope(ContractModel):
    """候选产生时的固定任务范围，不由历史版本授予新的写入权限。

    plan/repair 可属于同一条修订链，故 mode 不作为范围标识。milestone
    填写父 sequence 和步骤选择；sequence 填写序列选择；analysis 的
    sequence_id 为 null，四个 source/base 选择均为 []，完整 workflow
    范围仍由固定 ReproducibilityInput 确定。空选择从不表示全选。

    stage/validation 须把本范围与当前调用核对：同一 input、plan、类型、
    base 版本及目标选择，且继承/合并不扩大当前可写范围。base 变化后不
    改写旧记录的绑定；应重新规划或显式处理版本关系后再形成新 context。
    """

    input_id: NonEmptyStr = Field(description="产生该候选的固定 ReproducibilityInput.input_id。")
    plan_id: NonEmptyStr = Field(description="stage 已分配的目标计划 ID，不使用候选 request_id 代替。")
    result_type: RevisionResultType = Field(description="候选正文类型；analysis 对应 finalizer 的 ReproducibilityAnalysis。")
    base_plan_ref: DocumentRef | None = Field(description="产生候选时实际使用的草稿版本；直接基于上游时显式 null，拒收候选不充当 base_plan。")
    sequence_id: NonEmptyStr | None = Field(default=None, description="仅 milestone 范围填写当前父序列 ID；sequence/analysis 为 null。")
    source_milestone_refs: list[SourceMilestoneRef] = Field(default_factory=list, description="milestone 调用明确选择的固定上游步骤；其他范围为 []。")
    base_milestone_ids: list[NonEmptyStr] = Field(default_factory=list, description="milestone 调用明确获准处理的草稿步骤；其他范围为 []。")
    source_sequence_refs: list[SourceSequenceRef] = Field(default_factory=list, description="sequence 调用明确选择的固定上游序列；其他范围为 []。")
    base_sequence_ids: list[NonEmptyStr] = Field(default_factory=list, description="sequence 调用明确获准处理的草稿序列；其他范围为 []。")
    writable_objects: list[PlanningObjectRef] = Field(default_factory=list, description="该次调用获准修改的已有共享对象；历史权限不是当前调用的额外授权。")


class RevisionValidationIssue(ContractModel):
    """可信 validator 对某一具体版本产生的一条原始诊断。

    沿用 ValidationIssue 的数据形状，避免 models 导入 validation/runtime。
    details 保留 validator、code、path、scope 及对象定位等原始信息；path
    沿用原格式，不假设一定是 JSON Pointer。message 不替代这些定位信息。
    blocks_planning 是原记录的阶段阻塞属性；false 不表示该错误已修复。
    """

    message: NonEmptyStr = Field(description="validator 给出的具体诊断，不由 agent 改写成已解决结论。")
    blocks_planning: bool = Field(description="原 ValidationIssue.blocks_planning，原样保留；与该候选是否被接受分开。")
    details: dict[str, Any] = Field(default_factory=dict, description="原诊断的 JSON-compatible details，包括存在时的 code/path/validator/scope；不静默丢弃定位信息。")


class PlanningRevisionRecord(ContractModel):
    """某一历史候选及其当时校验结论的轻量记录，不嵌入完整调用历史。

    request/result/validation 引用必须指向实际保存、可解析且内容摘要匹配的
    文档。request_ref 保留原调用的完整选择、授权、已选结果和其他输入。
    analysis 正文没有 request_id/base_plan_ref，这些身份由本记录的
    worker_request_id 和 scope 保存；不得由 agent 回填或猜测。

    validation_status 是当时的校验结论，不是 available/absorbed/stale 等
    生命周期状态。后续修订成功或被另一版本引用，都不修改本记录的结论。
    accepted 也只表示当时相应层级的校验通过，不自动获得本轮整合资格。
    validation_issues 保存该版本全部返回诊断，不能替换成另一版的剩余项。

    summary 可沿用候选摘要，不能作为修复已完成的证据。revision_of_request_id
    由 stage 记录修订底稿关系，不是 router 新字段；部分历史省略中间版本时，
    原关系仍保留，不假造连续链。历史读取和有效性检查由调用方完成。
    """

    worker_request_id: NonEmptyStr = Field(description="生成该版本的 worker 逻辑请求 ID；analysis 也由 stage 在此绑定，区别于 router ID。")
    scope: PlanningRevisionScope = Field(description="生成该候选时的固定任务范围与草稿版本。")
    id_namespace: NonEmptyStr = Field(description="原调用分配的新对象命名空间；保留用于继承检查，不等于授权复用该前缀下任意 ID。")
    request_ref: DocumentRef = Field(description="已保存的原 worker 请求及参数，用于追溯来源和原有授权。")
    result_ref: DocumentRef = Field(description="已保存的该版完整候选正文；只提供引用不表示已把正文传入 prompt。")
    validation_ref: DocumentRef = Field(description="针对该版正文产生的完整 ValidationOutcome 文件，保留原始 accepted/complete/issues 等信息。")
    validation_status: Literal["accepted", "rejected"] = Field(description="由 stage 根据原 validator 的 accepted 记录，不能从 coverage、错误数量或后续修订结果推导。")
    validation_issues: list[RevisionValidationIssue] = Field(description="该版本的完整 validator 诊断；rejected 必须有可操作的诊断，跨字段语义由 validation 检查。")
    summary: NonEmptyStr = Field(description="供按需读取历史的版本摘要；属于材料说明，不证明其内容正确或本次应当合并。")
    revision_of_request_id: NonEmptyStr | None = Field(default=None, description="stage 记录的直接修订底稿 worker_request_id；首次候选为 null，不表达所有 merge 来源。")


class PlanningRevisionContext(ContractModel):
    """最新候选全文与本版错误，加可选择的历史合并来源。

    latest 是与本次任务匹配的最新版本，而非整个 workflow 最后一次输出；
    latest_result 必须是该记录指向的完整正文。当前修订应从这个版本出发，
    处理 latest.validation_issues，并保留未受影响的内容。历史诊断只解释
    对应旧版本，不能拼成最新版本的错误清单或自动标记为 resolved。

    history 按旧到新提供兼容的较早版本，可为全部或部分，且不包含 latest。
    默认提供记录和可读正文位置；history_results 可选内联其中任意版本的
    全文，键为 worker_request_id。worker 可以不合并、合并部分或吸收全部
    适用内容，但需检查对象、依赖和引用闭包，不能简单拼接或复活已知错误。
    实际采用的历史内容必须进入本次完整输出，不能仅引用历史文件代替结果。

    stage/validation 后续负责检查（本文件不实现）：
    - 正文类型/input/局部 request/base/plan 绑定与记录、当前调用一致。
    - 记录及内联历史键唯一、引用/正文相符，历史范围与当前授权兼容。
    - status 与原 validation_ref 一致；拒收记录不能变成 available/base。
    - 新请求有独立 request_id；只有已提供记录中合法且获准继承的对象 ID
      可以复用，新对象使用本轮命名空间，不能借历史扩大 scope/写入权限。
    - 合并后的新候选重新经过完整校验；旧版本结论、上游 fail/reject 和
      执行问题状态都不因修订或引用自动改变。

    本 context 不进入 router 请求或决定，不改变 selected_result_request_ids
    对已接受结果的选择语义，也不改变 no_progress/预算/去重规则。stage 后续
    需把实际修订输入纳入去重依据；新 ID 或措辞不能伪装成实质变化。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    latest: PlanningRevisionRecord = Field(description="当前任务的最新候选及其原始校验记录，保持当时的未通过/通过状态。")
    latest_result: RevisionResult = Field(description="latest.result_ref 指向的完整原候选，必须提供正文；不是已经修好的新结果，也不是固定 base_plan。")
    history: list[PlanningRevisionRecord] = Field(default_factory=list, description="供选择性 merge 的兼容旧版本记录，按旧到新排序；不含 latest，可为空或只包含相关版本。")
    history_results: dict[NonEmptyStr, RevisionResult] = Field(default_factory=dict, description="可选内联的历史正文，键必须对应 history 中的 worker_request_id；未内联正文按实际可读引用获取，不靠摘要猜测。")


__all__ = [
    "RevisionResultType", "RevisionResult", "PlanningRevisionScope",
    "RevisionValidationIssue", "PlanningRevisionRecord", "PlanningRevisionContext",
]