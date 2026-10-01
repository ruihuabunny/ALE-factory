"""Static ALE task-suitability analysis for one fixed workflow scope.

本文件保存候选任务、材料需求、评分与变体设想及 CheckResult；
suitability_policy.py 保存 CheckRule 和参数，不在这里重复保存 policy。
所有 pass 均仅对 CheckResult.scope 声明的静态可行性命题负责，不表示
已经执行、复现、隔离答案、测得 agent 难度或实现了某个评分器。

construction 定义候选一次；verification 通过 ID 引用。空列表允许表达
未提取到材料/候选，不能自动当作无依赖或全部通过。证据继续使用 EvidenceRef。
本文件不生成最终 decision、计数结论或 DeferredCheck，也不加入语义验证器。

src/contracts/validation/quality_suitability_triage/ 需要检查：
- scope_id 与输入一致；组件引用在对应 paper 的 QualityAnalysis 内可解析；
- sequence_id、milestone_id、variant_id 各自在本分析内唯一，建议后两者使用
  序列前缀；artifact_id 在各自 milestone 内唯一，引用命名空间不可混用；
- milestones 是拓扑有序的序列，depends_on 无重复、无自引用、无前向引用；
  upstream_output 必须来自声明依赖中的真实输出，不能用无关输出伪造顺序依赖；
- final_outputs 和 variant milestone_ids 均可解析；变体不得悄悄改变准入范围；
- 每个候选恰有一份 verification，每个 milestone 恰有一份评分分析；
  target_artifact_ids 属于对应 milestone，覆盖要求验收的输出；
- grading mode、硬检查/LLM 准则/混合方式与各 CheckResult 的适用性一致；
- 数量、去重、资源单位/上下界、数据清单和证据自洽性；coverage 不替代这些检查。

资源与可获得性描述是静态观察或估计。执行与评分规则如何影响准入、备选
如何聚合、哪些 unknown 可以延期，由 evaluator 按 policy 处理。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    CheckResult,
    ContractModel,
    EvidenceRef,
    NonEmptyStr,
)
from .suitability_policy import GradingMode, VariationAxis


# 保留草稿中的类型导入名；枚举值已统一为 VariationAxis 的规范命名。
# 原 metrics/baseline/experiment_setup 数据值需显式迁移为
# evaluation_metric/comparison_baseline/evaluation_protocol，不自动改写其语义。
VariationObjectives = VariationAxis

ExecutionPhase = Literal["setup", "experiment", "grading"]

MaterialKind = Literal[
    "dataset", "weights", "configuration", "package", "runtime", "build_tool", "other"
]

ArtifactKind = Literal[
    "code", "dataset", "model", "configuration", "numerical_result", "report", "figure", "other"
]

OracleKind = Literal[
    "reference_implementation",
    "paper_result",
    "mathematical_property",
    "trusted_solver",
    "known_answer",
    "evaluation_rubric",
    "other",
]


class ComponentRef(ContractModel):
    """引用已有质量分析中的组件，不复制论文、实验或评估定义。"""

    paper_id: NonEmptyStr
    component_kind: Literal["experiment", "evaluation"]
    component_id: NonEmptyStr
    step_id: NonEmptyStr | None = None


class ExecutionRequirement(ContractModel):
    """一个有材料依据的执行需求；unknown 不能被当作 optional。"""

    requirement_id: NonEmptyStr
    kind: Literal[
        "hardware", "physical_process", "credential", "network", "external_service", "other"
    ]
    phase: ExecutionPhase
    description: NonEmptyStr
    necessity: Literal["required", "optional", "unknown"] = "unknown"
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ResourceEstimate(ContractModel):
    """静态材料支持的区间估计，不是本阶段实际运行测量。

    cpu_cores 使用 cores，memory/disk 使用 GiB，wall_time 使用 seconds；
    上下界均为 None 表示没有可用数值，不能解释为零或无限预算。单位、
    lower_bound <= upper_bound 和预算比较由语义验证/evaluator 负责。
    多个阶段的峰值内存不可简单相加；基准硬件差异必须在 basis 中说明。
    """

    phase: ExecutionPhase
    resource: Literal["cpu_cores", "memory", "disk", "wall_time"]
    unit: Literal["cores", "GiB", "seconds"]
    lower_bound: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description=(
            "在所声明范围、目标硬件和允许的执行方式下有依据成立的资源需求下界。"
            "对于 wall_time，允许并发时不能把串行累计耗时直接当作下界；"
            "某个执行方案的耗时或一次历史测量也不自动构成下界。"
            "无法支持有效下界时为 null。"))
    upper_bound: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description=(
            "在明确执行方案及其适用条件下有依据成立的资源需求上界。"
            "对于 wall_time，须考虑任务依赖、并发限制和资源竞争。"
            "未知时为 null；上界超过预算本身不能证明必然超预算。"
        ))
    basis: NonEmptyStr
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ExecutionAssessment(ContractModel):
    """固定 scope 的需求及其与当前执行约束/预算的兼容性。

    候选方案和变体必须在这些约束内；若提出不同的执行需求，要在其可行性
    分析中明确说明并核验，不能沿用原始工作流的 pass 自动放行。
    """

    requirements: list[ExecutionRequirement] = Field(default_factory=list)
    resource_estimates: list[ResourceEstimate] = Field(default_factory=list)
    cpu_compatibility: CheckResult
    code_only_compatibility: CheckResult
    runtime_accessibility: CheckResult
    resource_feasibility: CheckResult


class MaterialRequirement(ContractModel):
    """所需数据、权重、配置或软件；不声称可获得就等于获得授权。

    dataset_id 只引用已知 manifest ID，不能为未识别数据集编造上游身份。
    新发现的必要材料仍要进入相应的上游检查。获取需要登录与运行需要登录
    是不同事实，分别记录在 acquisition_method 和 ExecutionRequirement。
    """

    material_id: NonEmptyStr
    kind: MaterialKind
    name: NonEmptyStr
    dataset_id: NonEmptyStr | None = None
    version_requirement: NonEmptyStr | None = None
    required_phases: list[ExecutionPhase] = Field(default_factory=list)
    acquisition_method: NonEmptyStr | None = None
    availability: Literal["available", "unavailable", "unknown"] = "unknown"
    component_refs: list[ComponentRef] = Field(default_factory=list)
    missing_information: list[NonEmptyStr] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class MaterialAssessment(ContractModel):
    """清单覆盖 scope 的必要材料；空清单不自动证明无需数据或依赖。"""

    requirements: list[MaterialRequirement] = Field(default_factory=list)
    data_availability: CheckResult
    dependency_feasibility: CheckResult


class MilestoneArtifactRef(ContractModel):
    """当前 sequence 内的输出引用；不跨备选序列引用。"""

    milestone_id: NonEmptyStr
    artifact_id: NonEmptyStr


class MilestoneInput(ContractModel):
    """候选输入。milestone_output 必须有 upstream_output；其他 origin 不填。

    provided 通过 component_refs/evidence 定位提供材料；unknown 保留待查。
    前序产物属于可提供的任务上下文，不应把隐藏答案或 grader 文件直接列为输入。
    """

    description: NonEmptyStr
    origin: Literal["provided", "milestone_output", "unknown"]
    upstream_output: MilestoneArtifactRef | None = None
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class TaskArtifact(ContractModel):
    """需要 agent 产出的内容，不表示产物已经生成。

    required_for_acceptance=False 可描述辅助产物，但不能据此跳过输入 scope
    要求验收的核心目标；是否属于核心目标由 scope/coverage 核验。
    """

    artifact_id: NonEmptyStr
    kind: ArtifactKind
    description: NonEmptyStr
    required_for_acceptance: bool = True
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class PotentialMilestone(ContractModel):
    """单个候选里程碑；尚未生成最终 task instruction 或实际执行轨迹。

    milestone_id 在本分析内唯一，便于 DeferredCheck 引用；例如 seq_1.m1。
    """

    milestone_id: NonEmptyStr
    objective: NonEmptyStr
    component_refs: list[ComponentRef] = Field(default_factory=list)
    depends_on: list[NonEmptyStr] = Field(default_factory=list)
    inputs: list[MilestoneInput] = Field(default_factory=list)
    expected_outputs: list[TaskArtifact] = Field(default_factory=list)
    editable_targets: list[NonEmptyStr] = Field(
        default_factory=list,
        description="拟允许实现/修改的模块或材料；未生成文件时可以描述目标边界。",
    )
    task_boundary_clarity: CheckResult


class VariantProbe(ContractModel):
    """一项单轴变体设想；轴标签本身不能证明任务发生了实质变化。

    variant_id 在本分析内唯一，例如 seq_1.v1；milestone_ids 引用所属序列。
    暂未定位目标时允许空列表，但 feasibility
    不能因此声称 pass。verification_idea 必须说明变化后如何判断正确；
    原始 oracle、阈值或实验结论不能未经核验直接沿用。

    validity_requirements 记录新任务成立的条件及必须保留的范围/执行约束。
    改变假设、问题规模或预算后，必须重新检查适用性。feasibility.evidence
    同时记录设想依据，不把设想描述当作已经实现或提高难度的证明。
    """

    variant_id: NonEmptyStr
    axis: VariationAxis
    milestone_ids: list[NonEmptyStr] = Field(default_factory=list)
    proposed_change: NonEmptyStr
    expected_agent_work: NonEmptyStr
    validity_requirements: list[NonEmptyStr] = Field(default_factory=list)
    verification_idea: NonEmptyStr | None = None
    feasibility: CheckResult


class SequentialMilestonesCandidate(ContractModel):
    """覆盖同一输入 scope 的一个备选方案；不复制其他备选的里程碑。

    milestone 顺序及其 depends_on/inputs 共同描述依赖关系。scope_alignment
    核验输入要求的覆盖；sequence_boundary_clarity 核验整体起终点；
    sequential_dependency_clarity 核验有意义的产物或状态依赖。
    variant_potential 应由具体 probe 支持，不等于 variant_probes 非空。
    """

    sequence_id: NonEmptyStr
    objective: NonEmptyStr
    component_refs: list[ComponentRef] = Field(default_factory=list)
    milestones: list[PotentialMilestone] = Field(default_factory=list)
    final_outputs: list[MilestoneArtifactRef] = Field(default_factory=list)
    completion_criteria: list[NonEmptyStr] = Field(default_factory=list)
    variant_probes: list[VariantProbe] = Field(default_factory=list)
    scope_alignment: CheckResult
    sequence_boundary_clarity: CheckResult
    sequential_dependency_clarity: CheckResult
    substantive_work_potential: CheckResult
    variant_potential: CheckResult


class TaskConstructionPotential(ContractModel):
    """候选清单；空列表可表达尚未找到方案，不能被当作全部候选通过。"""

    sequential_milestone_candidates: list[SequentialMilestonesCandidate] = Field(
        default_factory=list
    )


class OracleCandidate(ContractModel):
    """一种候选正确性依据；存在来源不自动证明该来源适用于新任务。

    论文中的某个数值只适用于相应设置；改动数据/假设后的任务需重新判断。
    LLM judge 仍需有依据的评价准则，不能仅将另一个模型的回答当作真值。
    """

    oracle_id: NonEmptyStr
    kind: OracleKind
    description: NonEmptyStr
    limitations: list[NonEmptyStr] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class MilestoneVerificationPotential(ContractModel):
    """一个 milestone 的评分潜力；通过 ID 关联 construction。

    target_artifact_ids 位于对应 milestone；须覆盖所有 required_for_acceptance
    的输出。CheckResult 保留未知和待验证项；只有静态依据充分时才声称可行。
    hard mode 不要求额外构造 LLM judge；hybrid mode 须明确各自负责的条件及
    合并方式，不能让软评分抵消必须满足的正确性条件。
    """

    milestone_id: NonEmptyStr
    target_artifact_ids: list[NonEmptyStr] = Field(default_factory=list)
    proposed_grading_mode: GradingMode | None = None
    oracle_candidates: list[OracleCandidate] = Field(default_factory=list)
    hard_verification_ideas: list[NonEmptyStr] = Field(default_factory=list)
    llm_judge_criteria: list[NonEmptyStr] = Field(default_factory=list)
    hybrid_aggregation_idea: NonEmptyStr | None = None
    hidden_test_ideas: list[NonEmptyStr] = Field(default_factory=list)
    grading_mode_compatibility: CheckResult
    hard_verifier_feasibility: CheckResult
    llm_judge_feasibility: CheckResult
    hybrid_aggregation_clarity: CheckResult
    oracle_feasibility: CheckResult
    reference_material_sufficiency: CheckResult
    hidden_test_feasibility: CheckResult


class TaskVerificationPotential(ContractModel):
    """整个序列的评分分析；不再保存 milestone_info 的第二份副本。

    protected_artifacts 描述需要隔离的参考答案、隐藏输入或 grader 材料，
    不是本阶段已经实施的访问控制。randomness_controls 是待执行的控制思路，
    不能把固定 seed 的计划写成实测评分稳定。coverage 核验逐里程碑评分覆盖。
    """

    sequence_id: NonEmptyStr
    milestones: list[MilestoneVerificationPotential] = Field(default_factory=list)
    protected_artifacts: list[NonEmptyStr] = Field(default_factory=list)
    randomness_controls: list[NonEmptyStr] = Field(default_factory=list)
    grading_repeatability: CheckResult
    answer_isolation_feasibility: CheckResult
    coverage: CheckResult


class SuitabilityAnalysis(ContractModel):
    """一个 workflow scope 的静态适用性分析，不包含最终准入决定。

    scope_id 绑定 TriageInput.scope；来源、commit、预算与 policy 从输入获取，
    不在此重复定义。每个候选需要一份同 sequence_id 的 task_verification。
    coverage 说明整个 scope 的材料和分析覆盖，不能将空候选、空评分清单
    或不存在的材料当作通过。evaluator 记录各候选及整体报告的决定；
    下游调用方对整体 allow/review/reject 均可显式选择分析候选，
    包括待修复的 review/reject 候选，不能仅以 viable_sequence_ids 过滤。
    整体 reject 进入 repair 规划；原始候选、评分、检查、证据及决定保留。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    scope_id: NonEmptyStr
    execution: ExecutionAssessment
    materials: MaterialAssessment
    task_construction: TaskConstructionPotential
    task_verification: list[TaskVerificationPotential] = Field(default_factory=list)
    coverage: CheckResult


__all__ = [
    "VariationAxis",
    "VariationObjectives",
    "GradingMode",
    "ExecutionPhase",
    "MaterialKind",
    "ArtifactKind",
    "OracleKind",
    "ComponentRef",
    "ExecutionRequirement",
    "ResourceEstimate",
    "ExecutionAssessment",
    "MaterialRequirement",
    "MaterialAssessment",
    "MilestoneArtifactRef",
    "MilestoneInput",
    "TaskArtifact",
    "PotentialMilestone",
    "VariantProbe",
    "SequentialMilestonesCandidate",
    "TaskConstructionPotential",
    "OracleCandidate",
    "MilestoneVerificationPotential",
    "TaskVerificationPotential",
    "SuitabilityAnalysis",
]
