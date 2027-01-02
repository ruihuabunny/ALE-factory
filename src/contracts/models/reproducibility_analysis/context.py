"""Typed, source-preserving triage context for reproducibility analysis.

本模块定义 collection 生成的完整交接视图；不读取报告、不裁剪材料、
不生成 ID、不重新评判检查、不推断共同根因，也不执行语义验证。
ReproducibilityInput 与现有输出 contracts 保持不变。

组织约定：
- 一个 TriageContext 只绑定一份固定 TriageReport，与 input_id 配对使用。
- papers/components/sequences 保存选定范围的材料；milestone 内嵌 verification。
- checks 保存原始判断；concerns 按范围/类别归组，不能作为 IssueResolutionPlan。
- decision/deferred records 只在根目录定义一次，concerns 通过 ID 引用。
- evidence 使用上下文局部键，保留原 EvidenceRef 和其全部来源位置。
- 所有 result_pointer 均指向完整原报告，筛选、排序后不得重新编号。
- 上游 sequence/milestone/component/artifact/oracle/variant ID 不改名。
  component 由 paper_id + component_kind + component_id 消歧；milestone
  在所属 sequence 内解析；artifact/oracle 在所属 milestone 内解析。
- context 新增的 check/concern/record/evidence ID 由 collection 确定性生成，
  仅在各自目录内唯一；不替换任何上游 ID。

collection / 后续 semantic validation 需要检查：
1. input_id、upstream_triage 的 ref/hash/report_id/decision 与输入完全一致；
   来源不可解析、哈希不符或固定身份冲突属于准备错误。
2. 按显式选定候选及其依赖提取材料；不可仅依赖 viable_sequence_ids。
   selected_source_sequence_ids=[] 不自动代表全选，scope 仍来自 input。
3. 保留相关 fail/unknown、带 pending 的 pass、必要的正面/不适用依据、
   evaluator 独有原因及 deferred checks；required=False 不删除事实。
4. construction / verification 按原 sequence_id、milestone_id 连接；
   缺失或无法匹配时记录 preparation_gaps，不静默删除、不伪造 verification。
5. 全部目录 ID、依赖、产物、组件、check/concern/record/evidence 引用可解析；
   每个对象的来源与原文、状态、限制一致；不靠自然语言猜测 ID 关联。
6. evidence 仅在完整内容相同时去重；不同原 ID/内容不因位置相近而合并。
   同一原 ID 在不同来源下内容不同时，使用不同 context_evidence_id。
7. concerns 无聚合 status、resolved 或 repair 结果；相同类别不证明同一根因。
   范围外/归属不明问题保留原始记录和归组说明，不能悄悄视为已解决。
8. execution 保存需求与估计。实际执行约束在 ReproducibilityInput 中；
   固定 budget_profile 的真实内容仍须由调用方另行解析并提供给 agent。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..repo_discovery.common import PaperIdentity
from ..repo_discovery.repo_discovery_analysis import DatasetIdentity
from ..quality_suitability_triage.ALE_suitability import (
    ArtifactKind,
    ExecutionPhase,
    MaterialKind,
    MilestoneArtifactRef,
    OracleKind,
)
from ..quality_suitability_triage.agent_context import WorkflowContext
from ..quality_suitability_triage.common import (
    AlignmentAspect,
    DeferredCheck,
    ImplementationOrigin,
)
from ..quality_suitability_triage.report import DecisionReason
from ..quality_suitability_triage.research_quality import (
    EvaluationObjects,
    ExperimentConsistencyCheck,
    ExperimentObjects,
    StateActionPair,
)
from ..quality_suitability_triage.suitability_policy import GradingMode, VariationAxis
from .common import (
    SCHEMA_VERSION,
    CheckStatus,
    ComponentRef,
    ContractModel,
    EvidenceRef,
    NonEmptyStr,
    SourceMilestoneRef,
    TriageDecision,
)
from .input import TriageReportRef


JsonPointer = Annotated[str, Field(min_length=1, pattern=r"^(?:/(?:[^~/]|~[01])*)+$")]
ConcernCategory = Literal[
    "source_traceability", "method_alignment", "specification", "coverage",
    "execution", "materials", "resources", "verification", "answer_isolation",
    "variants", "license", "other",
]


class ReportRecordRef(ContractModel):
    """在根级 upstream_triage 绑定的完整报告中定位一个对象或字段。"""

    result_pointer: JsonPointer = Field(
        description="相对于完整原报告的 JSON Pointer；保留原数组下标，不能指向 context。",
    )


class EvidenceContext(ContractModel):
    """只为证据增加本视图的键与来源；不改写原始 EvidenceRef。"""

    context_evidence_id: NonEmptyStr = Field(description="本 context 的证据目录键；所有 evidence_refs 引用此键。")
    source_refs: list[ReportRecordRef] = Field(min_length=1, description="原报告中内容完全相同的证据记录位置。")
    evidence: EvidenceRef = Field(description="原始完整证据，保留其 evidence_id、basis、版本和限定范围。")


class CheckContext(ContractModel):
    """一个真实的原始 CheckResult；不从准入动作或缺失材料制造状态。"""

    check_id: NonEmptyStr = Field(description="由 collection 生成的本地检查键，不替代原始来源。")
    source: ReportRecordRef = Field(description="定位原始 CheckResult 对象；可据此构造 SourceCheckRef。")
    check_path: NonEmptyStr | None = Field(description="对应规则路径；无法可靠绑定时显式为 null。")
    status: CheckStatus = Field(description="原始状态；pass 带 pending 不自动变为 unknown。")
    scope: NonEmptyStr = Field(description="原检查声明的命题与范围，不扩大为整个算法或仓库。")
    reason: NonEmptyStr = Field(description="原始依据及限制；第一版不通过摘要改变措辞或含义。")
    pending_checks: list[NonEmptyStr] = Field(description="原始待查事项，保留顺序；不能自动当作 DeferredCheck。")
    evidence_refs: list[NonEmptyStr] = Field(description="检查引用的 context_evidence_id；保留原证据顺序。")


class DecisionRecordContext(ContractModel):
    """evaluator 的原始原因；规则/对象关联不要求对应单一 CheckResult。"""

    record_id: NonEmptyStr = Field(description="本 context 的 decision_records 目录键。")
    source: ReportRecordRef = Field(description="定位根级或 SequenceDecision 内的一条原始 decision_reason。")
    sequence_id: NonEmptyStr | None = Field(description="原因所在父序列；根级原因显式为 null，不能根据 object_ids 猜。")
    reason: DecisionReason = Field(description="原始规则路径、对象、动作及文字；action 不等于事实 status。")
    check_refs: list[NonEmptyStr] = Field(description="同一规则及完整对象身份下的相关原始检查，可有多条；不声明每条检查都触发此原因，也不改写其状态。evaluator 独有缺口可为 []。")


class DeferredRecordContext(ContractModel):
    """保留 evaluator 已生成的真实交接记录，不由 pending 文本自动产生。"""

    record_id: NonEmptyStr = Field(description="本 context 的 deferred_records 目录键。")
    source: ReportRecordRef = Field(description="定位完整报告 deferred_checks 中的原始记录。")
    deferred: DeferredCheck = Field(description="原始交接内容，包含 responsible_stage、required_evidence 和范围。")
    check_refs: list[NonEmptyStr] = Field(description="可靠对应的原始 unknown 检查；关联不明时 [] 并记录准备缺口。")


class ConcernContext(ContractModel):
    """按范围与类别聚合相关事实；无聚合状态、关闭状态或修复方案。

    一个 check/record 可以被多个 concern 引用，但事实正文仅定义一次。
    evaluator-only concern 可以没有 check_refs；至少须有原始检查或记录依据。
    不能把不同范围下的 pass/fail 合成一个新判断。根因与处置由下游决定。
    """

    concern_id: NonEmptyStr = Field(description="本 context 的 concern 目录键。")
    category: ConcernCategory = Field(description="归组类别，不表示已定位共同根因。")
    title: NonEmptyStr = Field(description="由固定归组规则产生的短标签，不引入新事实。")
    grouping_basis: NonEmptyStr = Field(description="实际使用的对象身份、规则路径或明确来源关系。")
    applicability: Literal["in_scope", "out_of_scope", "undetermined"] = Field(description="相对本次固定分析目标的相关性。")
    applicability_reason: NonEmptyStr = Field(description="相关、不相关或尚无法归属的依据；范围外不表示已解决。")
    component_refs: list[ComponentRef] = Field(description="涉及的上游组件/步骤，保留论文命名空间。")
    sequence_ids: list[NonEmptyStr] = Field(description="涉及的上游序列；[] 不自动表示适用于全部序列。")
    milestone_refs: list[SourceMilestoneRef] = Field(description="涉及的上游里程碑；report_id 必须匹配根级绑定。")
    check_refs: list[NonEmptyStr] = Field(description="相关 checks 目录键，可包含带 pending 的 pass。")
    decision_record_refs: list[NonEmptyStr] = Field(description="相关 decision_records 目录键。")
    deferred_record_refs: list[NonEmptyStr] = Field(description="相关 deferred_records 目录键，不改变负责阶段。")


class PreparationGap(ContractModel):
    """collection 发现的材料/关联缺口，明确区别于上游检查事实。"""

    kind: Literal[
        "missing_verification", "unmatched_verification", "ambiguous_join",
        "missing_component", "unresolved_reference", "other",
    ] = Field(description="准备缺口的类别，不映射为上游 fail/unknown。")
    source_refs: list[ReportRecordRef] = Field(min_length=1, description="已有的相关对象或父容器；不为缺失对象编造 pointer。")
    description: NonEmptyStr = Field(description="缺了什么或哪些已有记录无法关联；是否阻断调用由 stage 决定。")


class DatasetContext(ContractModel):
    """论文材料中登记的数据身份及相关检查。"""

    source: ReportRecordRef = Field(description="原始 DatasetTraceability 对象。")
    dataset_id: NonEmptyStr | None = Field(description="原数据 ID；未识别时保留 null，不编造 ID。")
    dataset: DatasetIdentity = Field(description="沿用原始数据身份描述，不认证谱系或使用授权。")
    check_refs: list[NonEmptyStr] = Field(description="数据与论文/仓库关系的 checks 目录键。")


class PaperContext(ContractModel):
    """保留论文身份与 quality 实际核验范围；组件另在根目录定义。"""

    source: ReportRecordRef = Field(description="完整报告中的 PaperQualityAnalysis 绑定对象。")
    paper_id: NonEmptyStr = Field(description="原始论文 ID，与 input.scope.paper_ids 对齐。")
    paper: PaperIdentity = Field(description="原始论文身份及版本；实际论文访问材料由调用方解析。")
    assessment_scope: NonEmptyStr = Field(description="原始静态核验范围，包含未覆盖范围和执行边界。")
    implementation_origin: ImplementationOrigin = Field(description="原实现来源判断，不由 context 重新推断。")
    datasets: list[DatasetContext] = Field(description="相关数据身份与检查；空列表不证明无需数据。")
    check_refs: list[NonEmptyStr] = Field(description="来源可靠性及论文级覆盖检查。")


class ComponentStepContext(ContractModel):
    """统一实验/评估步骤的字段名，保留步骤材料与真实关联。"""

    source: ReportRecordRef = Field(description="原始 experiment_method 或 evaluation_method 的步骤对象。")
    step_id: NonEmptyStr = Field(description="沿用原 experiment_step_id 或 evaluation_step_id。")
    description: NonEmptyStr = Field(description="原始步骤描述，不补写本轮执行动作。")
    experiment_step_refs: list[ComponentRef] = Field(description="评估步骤关联的实验步骤；实验步骤填写 []，无法解析时记录 gap。")
    inputs: list[NonEmptyStr] = Field(description="原 experiment_inputs 或 evaluation_inputs。")
    expected_outputs: list[NonEmptyStr] = Field(description="原预期输出，不表示已经产生。")
    state_action_pairs: list[StateActionPair] = Field(description="原材料中的状态与动作，不是实际 agent 轨迹。")
    assumptions: list[NonEmptyStr] = Field(description="原 experiment_assumptions 或 evaluation_assumptions。")
    missing_information: list[NonEmptyStr] = Field(description="原材料缺口，不解释为代码缺少该动作。")
    check_refs: list[NonEmptyStr] = Field(description="原步骤的 specification/rigor 等检查。")


class StatementContext(ContractModel):
    """矛盾记录中的一侧；保留原始命题与单独证据。"""

    source: ReportRecordRef = Field(description="原始不一致记录中的 left 或 right 对象。")
    step_id: NonEmptyStr = Field(description="所属组件内的原始步骤 ID。")
    aspect: ExperimentObjects | EvaluationObjects = Field(description="原始陈述方面；不把文档、数学与实现混为一项。")
    statement: NonEmptyStr = Field(description="原始命题文字。")
    evidence_refs: list[NonEmptyStr] = Field(min_length=1, description="该侧命题的证据目录键。")


class InconsistencyContext(ContractModel):
    """保存成对矛盾材料，避免只留下一个 fail 标签。"""

    source: ReportRecordRef = Field(description="原 inconsistent_experiment_steps 或 inconsistent_evaluation_steps 记录。")
    check_name: ExperimentConsistencyCheck | None = Field(description="实验原记录的 check_name；评估记录没有此字段时为 null。")
    left: StatementContext = Field(description="原矛盾左侧。")
    right: StatementContext = Field(description="原矛盾右侧。")
    reason: NonEmptyStr = Field(description="原不一致原因，保留缺陷适用范围。")


class PaperCodeContext(ContractModel):
    """一个组件某方面的论文/代码双侧材料，检查正文在 checks 目录。"""

    source: ReportRecordRef = Field(description="原 paper_code_alignment.checks 中的完整条目。")
    step_id: NonEmptyStr | None = Field(description="原 step_id；null 才表示组件级，不把步骤级检查升级为组件级。")
    aspect: AlignmentAspect = Field(description="原检查方面。")
    paper_statement: NonEmptyStr | None = Field(description="原论文命题；未定位时保留 null。")
    code_observation: NonEmptyStr | None = Field(description="原代码观察；未定位时保留 null。")
    paper_evidence_refs: list[NonEmptyStr] = Field(description="论文侧证据，不与代码侧混合。")
    code_evidence_refs: list[NonEmptyStr] = Field(description="代码侧证据。")
    check_ref: NonEmptyStr = Field(description="原 assessment 对应的 checks 目录键。")


class ComponentContext(ContractModel):
    """一项原始实验或评估的投影；不嵌入第二份 CheckResult。"""

    source: ReportRecordRef = Field(description="原 ExperimentSpec 或 EvaluationDesign 对象。")
    component: ComponentRef = Field(description="组件身份；此处 step_id 必须为 null。")
    description: NonEmptyStr = Field(description="原组件描述及局部目标。")
    experiment_refs: list[ComponentRef] = Field(description="评估关联的原实验组件；实验组件填写 []。")
    steps: list[ComponentStepContext] = Field(description="选中组件所需的原方法步骤及依赖，保留原顺序。")
    paper_code_alignment: list[PaperCodeContext] = Field(description="相关论文/代码双侧材料，不重复保存 assessment。")
    inconsistencies: list[InconsistencyContext] = Field(description="原不一致记录，包括文档与实现的范围限定。")
    check_refs: list[NonEmptyStr] = Field(description="组件级检查及相关 experiment_evaluation_alignments 检查。")
    concern_refs: list[NonEmptyStr] = Field(description="影响本组件的 concerns 目录键。")


class MilestoneInputContext(ContractModel):
    """保留原输入绑定，将内嵌证据改为目录引用。"""

    source: ReportRecordRef = Field(description="原 milestone.inputs 中的条目。")
    description: NonEmptyStr = Field(description="原输入描述。")
    origin: Literal["provided", "milestone_output", "unknown"] = Field(description="原输入来源，不把 unknown 当作 provided。")
    upstream_output: MilestoneArtifactRef | None = Field(description="原前序产物引用；按所属 sequence 解析。")
    component_refs: list[ComponentRef] = Field(description="原相关组件引用。")
    evidence_refs: list[NonEmptyStr] = Field(description="输入材料的证据目录键。")


class TaskArtifactContext(ContractModel):
    """原候选要求产出的内容，不表示文件已经存在。"""

    source: ReportRecordRef = Field(description="原 milestone.expected_outputs 中的条目。")
    artifact_id: NonEmptyStr = Field(description="所属原 milestone 内的 artifact_id。")
    kind: ArtifactKind = Field(description="沿用原产物类型。")
    description: NonEmptyStr = Field(description="原产物内容与边界。")
    required_for_acceptance: bool = Field(description="原验收必要性，不因 context 裁剪而改变。")
    component_refs: list[ComponentRef] = Field(description="原相关组件引用。")
    evidence_refs: list[NonEmptyStr] = Field(description="原产物设想依据的证据目录键。")


class OracleContext(ContractModel):
    """原候选 oracle 的技术依据和限制，未证明可用于实际评分。"""

    source: ReportRecordRef = Field(description="原 verification.oracle_candidates 中的条目。")
    oracle_id: NonEmptyStr = Field(description="所属原 milestone 的 oracle_id。")
    kind: OracleKind = Field(description="原正确性依据类型。")
    description: NonEmptyStr = Field(description="原候选依据及其适用目标。")
    limitations: list[NonEmptyStr] = Field(description="完整保留限制，不能把状态一致性提升为数学最优性证明。")
    evidence_refs: list[NonEmptyStr] = Field(description="原 oracle 的支持证据。")


class VerificationContext(ContractModel):
    """属于一个 MilestoneContext 的评分材料；构造与评分来源分别保留。"""

    source: ReportRecordRef = Field(description="原 task_verification 中对应 milestone 的评分对象。")
    target_artifact_ids: list[NonEmptyStr] = Field(description="所属 milestone 的原目标产物 ID。")
    proposed_grading_mode: GradingMode | None = Field(description="原拟议评分方式；null 不自动变为 hard。")
    oracle_candidates: list[OracleContext] = Field(description="原候选依据及限制。")
    hard_verification_ideas: list[NonEmptyStr] = Field(description="原硬验证思路，尚非已实现 verifier。")
    llm_judge_criteria: list[NonEmptyStr] = Field(description="原 LLM 评分准则；hard 模式可为 []。")
    hybrid_aggregation_idea: NonEmptyStr | None = Field(description="原混合评分组合思路；不适用或未确定时保留 null。")
    hidden_test_ideas: list[NonEmptyStr] = Field(description="原隐藏测试设想及适用条件。")
    check_refs: list[NonEmptyStr] = Field(description="原逐里程碑 verification checks，不遗漏 optional 检查。")


class MilestoneContext(ContractModel):
    """原里程碑计划与其 verification 的连接结果，不改写成最终 MilestonePlan。"""

    source: ReportRecordRef = Field(description="原 construction 候选内的 milestone 对象。")
    milestone_id: NonEmptyStr = Field(description="原始 milestone_id，在父 sequence 内解析。")
    objective: NonEmptyStr = Field(description="原步骤目标。")
    component_refs: list[ComponentRef] = Field(description="原组件/步骤引用。")
    depends_on: list[NonEmptyStr] = Field(description="原依赖，必须在父 sequence 中保留可解析的目标。")
    inputs: list[MilestoneInputContext] = Field(description="原输入及真实产物依赖。")
    expected_outputs: list[TaskArtifactContext] = Field(description="原预期产物定义。")
    editable_targets: list[NonEmptyStr] = Field(description="原拟允许修改的范围，不包括受保护答案。")
    verification: VerificationContext | None = Field(description="按 ID 连接的评分材料；缺失时必须显式为 null 并记录 gap。")
    check_refs: list[NonEmptyStr] = Field(description="本步骤 construction 的检查；评分检查在 verification 内引用。")
    concern_refs: list[NonEmptyStr] = Field(description="与本步骤有关的 concerns 目录键。")


class VariantContext(ContractModel):
    """保留原变体设想及约束；不生成或执行变体。"""

    source: ReportRecordRef = Field(description="原候选 variant_probes 中的条目。")
    variant_id: NonEmptyStr = Field(description="原变体 ID。")
    axis: VariationAxis = Field(description="原变体轴，不自动证明难度提高。")
    milestone_ids: list[NonEmptyStr] = Field(description="所属原 sequence 中被变体影响的 milestone ID。")
    proposed_change: NonEmptyStr = Field(description="原拟议改动。")
    expected_agent_work: NonEmptyStr = Field(description="原预期工作，不表示已测得 agent 难度。")
    validity_requirements: list[NonEmptyStr] = Field(description="原成立条件及必须保留的范围、预算要求。")
    verification_idea: NonEmptyStr | None = Field(description="原验证思路，不沿用未经核验的数值阈值。")
    feasibility_check_ref: NonEmptyStr = Field(description="原 feasibility 对应的 checks 目录键。")


class SequenceContext(ContractModel):
    """一条选中候选的完整计划骨架；共享评分条件放在序列层。

    不另建与 milestones 平行的 VerifySequenceContext。verification_source
    定位原序列级评分；各 milestone.verification 定位其原逐步评分。
    缺少序列级评分或决定时显式为 null，并在 preparation_gaps 记录。
    """

    source: ReportRecordRef = Field(description="原 sequential_milestone_candidates 中的对象。")
    sequence_id: NonEmptyStr = Field(description="保留上游候选 ID，不是最终 plan 的新 ID。")
    objective: NonEmptyStr = Field(description="原序列目标，不因裁剪扩大或缩小。")
    component_refs: list[ComponentRef] = Field(description="原相关组件引用。")
    milestones: list[MilestoneContext] = Field(description="原步骤及已连接评分材料，保留原依赖与顺序。")
    final_outputs: list[MilestoneArtifactRef] = Field(description="原终点产物，在本 sequence 内解析。")
    completion_criteria: list[NonEmptyStr] = Field(description="原整体验收条件，包括局部目标限制。")
    variant_probes: list[VariantContext] = Field(description="本次保留的相关原变体；未保留的义务不能同时丢失。")
    verification_source: ReportRecordRef | None = Field(description="原序列级 TaskVerificationPotential；缺失时 null。")
    protected_artifacts: list[NonEmptyStr] = Field(description="原共享保护材料要求，不声称隔离已实现。")
    randomness_controls: list[NonEmptyStr] = Field(description="原共享随机性控制思路，不声称已测得稳定性。")
    decision_source: ReportRecordRef | None = Field(description="原 SequenceDecision 对象；缺失时 null。")
    upstream_decision: TriageDecision | None = Field(description="原序列决定，与原报告整体决定分开；缺失不填 allow。")
    check_refs: list[NonEmptyStr] = Field(description="序列 construction 及共享 verification 检查。")
    concern_refs: list[NonEmptyStr] = Field(description="影响本候选的 concerns 目录键。")


class ExecutionRequirementContext(ContractModel):
    """ExecutionRequirement 的证据引用化投影；保留原需求语义。"""

    source: ReportRecordRef = Field(description="原 execution.requirements 中的对象。")
    requirement_id: NonEmptyStr = Field(description="原需求 ID。")
    kind: Literal["hardware", "physical_process", "credential", "network", "external_service", "other"] = Field(description="原执行需求种类。")
    phase: ExecutionPhase = Field(description="原适用阶段。")
    description: NonEmptyStr = Field(description="原需求描述。")
    necessity: Literal["required", "optional", "unknown"] = Field(description="原必要性，unknown 不能当作 optional。")
    component_refs: list[ComponentRef] = Field(description="原相关组件引用。")
    evidence_refs: list[NonEmptyStr] = Field(description="原需求依据的证据目录键。")


class MaterialRequirementContext(ContractModel):
    """MaterialRequirement 的投影；技术可获得性不等于许可已解决。"""

    source: ReportRecordRef = Field(description="原 materials.requirements 中的对象。")
    material_id: NonEmptyStr = Field(description="原材料 ID。")
    kind: MaterialKind = Field(description="原材料种类。")
    name: NonEmptyStr = Field(description="原材料名称。")
    dataset_id: NonEmptyStr | None = Field(description="原数据集 ID；未知时不编造。")
    version_requirement: NonEmptyStr | None = Field(description="原版本要求。")
    required_phases: list[ExecutionPhase] = Field(description="原适用阶段。")
    acquisition_method: NonEmptyStr | None = Field(description="原获取方式，不与运行期网络/登录要求混同。")
    availability: Literal["available", "unavailable", "unknown"] = Field(description="原可用性判断。")
    component_refs: list[ComponentRef] = Field(description="原相关组件引用。")
    missing_information: list[NonEmptyStr] = Field(description="原材料缺口与未确认条件。")
    evidence_refs: list[NonEmptyStr] = Field(description="原材料依据的证据目录键。")


class ResourceEstimateContext(ContractModel):
    """原静态估计；不在 context 中跨阶段或跨备选累计 wall time。"""

    source: ReportRecordRef = Field(description="原 execution.resource_estimates 中的对象。")
    phase: ExecutionPhase = Field(description="原适用阶段。")
    resource: Literal["cpu_cores", "memory", "disk", "wall_time"] = Field(description="原资源类型。")
    unit: Literal["cores", "GiB", "seconds"] = Field(description="原资源单位；与 resource 的匹配由语义验证核验。")
    lower_bound: float | None = Field(ge=0, allow_inf_nan=False, description="原有效下界；null 不表示零，串行累计耗时不自动成为并发下界。")
    upper_bound: float | None = Field(ge=0, allow_inf_nan=False, description="原有效上界；null 不表示无限，上界超预算不证明必然超限。")
    basis: NonEmptyStr = Field(description="完整保留原估计依据、调度与硬件条件。")
    component_refs: list[ComponentRef] = Field(description="原相关组件引用。")
    evidence_refs: list[NonEmptyStr] = Field(description="原估计依据的证据目录键。")


class ExecutionContext(ContractModel):
    """需求与估计集中保存；约束和实际预算由 input 及其解析材料提供。"""

    requirements: list[ExecutionRequirementContext] = Field(description="相关原执行需求。")
    materials: list[MaterialRequirementContext] = Field(description="相关原材料需求，保留未知依赖。")
    resource_estimates: list[ResourceEstimateContext] = Field(description="分阶段原估计，不聚合成未经支持的总耗时。")
    check_refs: list[NonEmptyStr] = Field(description="执行、材料可行性及相关全局覆盖检查。")
    concern_refs: list[NonEmptyStr] = Field(description="执行、资源、依赖及许可等相关 concerns。")


class PlanningRequirementsContext(ContractModel):
    """提取上游构造/评分要求，避免拼入整个 TriagePolicy。

    这里只保留计划仍需考虑的具体要求，不携带全部准入路由规则。
    若本阶段明确采用不同要求，由调用方另行提供并说明；agent 不自行解除。
    """

    source: ReportRecordRef = Field(description="原 triage_input.policy.suitability 对象。")
    allowed_grading_modes: list[GradingMode] = Field(min_length=1, description="原 task_verification.milestones.allowed_grading_modes。")
    min_milestones: int = Field(ge=1, description="原 task_construction.min_milestones。")
    allowed_variant_axes: list[VariationAxis] = Field(min_length=1, description="原 task_construction.variants.allowed_axes。")
    variants_required: bool = Field(description="原 variant_potential.required；false 不删除已有变体的事实和待查项。")
    min_feasible_variants: int = Field(ge=1, description="原 variants.min_feasible_variants；仅在 variants_required=true 时构成强制数量要求。")


class TriageContext(ContractModel):
    """collection 生成的完整交接上下文，供归档、校验及按角色裁剪。

    所有目录必须显式提供，包括空列表；模型解析成功不证明材料覆盖完整。
    原报告继续作为引用核验依据；本视图不能重新验证为一个 TriageReport。
    传给模型的规划和路由视图由 prompt_context 模块分别生成。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(description="与本次 ReproducibilityInput.input_id 完全一致。")
    upstream_triage: TriageReportRef = Field(description="与 input 中相同的固定报告绑定，用于独立保存视图时核验来源版本。")
    workflow_context: WorkflowContext | None = Field(
        default=None, exclude_if=lambda value: value is None,
        description="上游报告中的 workflow、仓库身份与数据集索引。旧报告缺省时按原报告规划。",
    )
    papers: list[PaperContext] = Field(description="相关论文的身份、核验范围及来源检查。")
    components: list[ComponentContext] = Field(description="相关实验/评估及其必要步骤，每个组件只定义一次。")
    sequences: list[SequenceContext] = Field(description="显式选中候选的连接结果；[] 不表示自动选择全部候选。")
    checks: list[CheckContext] = Field(description="唯一的原始检查正文目录，不含 evaluator 推导出的伪检查。")
    decision_records: list[DecisionRecordContext] = Field(description="相关原始准入原因目录，包括仅存在于 evaluator 的覆盖缺口。")
    deferred_records: list[DeferredRecordContext] = Field(description="相关原始交接记录目录，保留负责阶段和所需证据。")
    concerns: list[ConcernContext] = Field(description="按范围/类别归组的引用，不产生新的事实判断或修复结论。")
    execution: ExecutionContext = Field(description="相关执行需求、材料、静态资源估计。")
    planning_requirements: PlanningRequirementsContext = Field(description="仍需考虑的上游构造与评分要求。")
    evidence: list[EvidenceContext] = Field(description="证据正文目录及原始位置；所有 evidence_refs 在此解析。")
    preparation_gaps: list[PreparationGap] = Field(description="collection 的缺失/关联问题；无缺口时显式 []。")


__all__ = [
    "JsonPointer", "ConcernCategory", "ReportRecordRef", "EvidenceContext",
    "CheckContext", "DecisionRecordContext", "DeferredRecordContext",
    "ConcernContext", "PreparationGap", "DatasetContext", "PaperContext",
    "ComponentStepContext", "StatementContext", "InconsistencyContext",
    "PaperCodeContext", "ComponentContext", "MilestoneInputContext",
    "TaskArtifactContext", "OracleContext", "VerificationContext",
    "MilestoneContext", "VariantContext", "SequenceContext",
    "ExecutionRequirementContext", "MaterialRequirementContext",
    "ResourceEstimateContext", "ExecutionContext", "PlanningRequirementsContext",
    "TriageContext",
]