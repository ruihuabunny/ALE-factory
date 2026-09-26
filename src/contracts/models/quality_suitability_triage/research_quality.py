"""Research-quality contracts for the quality-suitability-triage stage.

本阶段记录论文、固定版本源码和数据材料的静态核验结果。每个判断仅对
`scope` 声明的范围负责；`pass` 不表示已经执行实验或复现论文结果。

实验与评估对象各定义一次，关联关系通过 ID 引用。来源身份继续复用
repo_discovery 的模型；文件路径、commit、论文章节等定位信息由既有
`EvidenceRef` 承载。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..repo_discovery.common import EvidenceRef, PaperIdentity
from ..repo_discovery.repo_discovery_analysis import DatasetIdentity, RepoIdentity
from .common import ContractModel, SCHEMA_VERSION, NonEmptyStr,  CheckResult, ImplementationOrigin, AlignmentAspect



ExperimentObjects = Literal[
    "mathematical_formulation",
    "computational_algorithm",
    "assumption",
    "data_processing",
    "experiment_setup",
]
EvaluationObjects = Literal[
    "metrics", "baselines", "ground_truth", "experiment_setup", "benchmarks", "assumption"
]







class DatasetTraceability(ContractModel):
    """单个已识别数据集及其关系核验；第三方数据不自动判为失败。"""
    dataset_id: NonEmptyStr | None = None
    dataset: DatasetIdentity
    paper_dataset_alignment: CheckResult
    repo_dataset_alignment: CheckResult


class TraceableSource(ContractModel):
    """论文、仓库和数据来源的可追溯性，不认证科研结论。"""

    paper: PaperIdentity
    repo: RepoIdentity
    datasets: list[DatasetTraceability] = Field(default_factory=list)
    paper_repo_alignment: CheckResult
    dataset_coverage: CheckResult = Field(
        description=(
            "说明候选范围的数据依赖是否已识别。datasets 为空不代表没有数据依赖；"
            "未定位时保留 unknown。确认不涉及数据集时可用 not_applicable 并说明理由。"
        )
    )


class SourceReliability(ContractModel):
    """来源身份判断。fork 是仓库关系，不作为实现者身份类别。"""

    source_traceability: TraceableSource
    implementation_origin: ImplementationOrigin
    implementation_origin_check: CheckResult = Field(
        description="核验实现由论文作者、第三方或双方提供；信息不足时 origin 为 unknown。"
    )


class StateActionPair(ContractModel):
    """材料中记载的关键状态与动作；不是 agent 的实际执行轨迹。"""

    state: NonEmptyStr
    action: NonEmptyStr


class ExperimentStep(ContractModel):
    """候选实验中能从材料定位的关键步骤，不要求补全执行计划。"""

    experiment_step_id: NonEmptyStr
    description: NonEmptyStr
    experiment_inputs: list[NonEmptyStr] = Field(default_factory=list)
    expected_outputs: list[NonEmptyStr] = Field(
        default_factory=list, description="材料描述的预期产物，不能填写成实际执行结果。"
    )
    experiment_state_action_pairs: list[StateActionPair] = Field(default_factory=list)
    experiment_assumptions: list[NonEmptyStr] = Field(default_factory=list)
    missing_information: list[NonEmptyStr] = Field(
        default_factory=list,
        description="材料中缺失或不明确的信息；材料未说明不等于实现缺少该动作。",
    )
    specification_check: CheckResult = Field(
        description="核验上述步骤描述的依据和完整性；evidence 同时定位所提取的步骤材料。"
    )


class ExperimentStatement(ContractModel):
    """实验步骤中的一个具体陈述，用于定位矛盾的某一侧。"""

    step_id: NonEmptyStr
    aspect: ExperimentObjects
    statement: NonEmptyStr
    evidence: list[EvidenceRef] = Field(min_length=1)


ExperimentConsistencyCheck = Literal[
    "paper_method_vs_implementation",
    "paper_method_vs_documentation",
    "documentation_vs_implementation",
]


class InconsistentExperimentSteps(ContractModel):
    """一对有证据的矛盾陈述，明确归属于一个方法一致性检查。

    允许位于同一步骤的不同位置。check_name 指向 ExperimentSpec 的检查
    字段；两侧证据必须对应该关系，文档偏差不能自动否定论文与实现的一致性。
    同一问题若影响多个关系，应分别记录各关系的陈述与证据。
    """

    check_name: ExperimentConsistencyCheck = Field(
        description="这条矛盾对应的 ExperimentSpec 检查字段；只约束该项状态。"
    )
    left: ExperimentStatement
    right: ExperimentStatement
    reason: NonEmptyStr


class ExperimentSpec(ContractModel):
    """一个候选实验及其方法质量检查。空步骤列表表示未提取到步骤。"""

    experiment_id: NonEmptyStr
    description: NonEmptyStr
    experiment_method: list[ExperimentStep] = Field(default_factory=list)
    method_specification: CheckResult
    paper_method_vs_implementation: CheckResult
    paper_method_vs_documentation: CheckResult
    documentation_vs_implementation: CheckResult
    method_rigor: CheckResult = Field(
        description=(
            "在声明范围内审查方法、假设及论证是否合理。说明清楚不自动代表严谨；"
            "未审查的推导、证明和执行结果应列为未决项。"
        )
    )
    inconsistent_experiment_steps: list[InconsistentExperimentSteps] = Field(
        default_factory=list
    )


class EvaluationStep(ContractModel):
    """候选评估中的关键步骤，可关联一个或多个实验步骤。"""

    evaluation_step_id: NonEmptyStr
    description: NonEmptyStr
    experiment_step_ids: list[NonEmptyStr] = Field(
        default_factory=list,
        description="关联的实验步骤 ID；未定位具体步骤时可为空，并在检查中说明限制。",
    )
    evaluation_inputs: list[NonEmptyStr] = Field(default_factory=list)
    expected_outputs: list[NonEmptyStr] = Field(
        default_factory=list, description="预期指标或评估产物，不表示已经计算得到。"
    )
    evaluation_state_action_pairs: list[StateActionPair] = Field(default_factory=list)
    evaluation_assumptions: list[NonEmptyStr] = Field(default_factory=list)
    missing_information: list[NonEmptyStr] = Field(default_factory=list)
    specification_check: CheckResult
    evaluation_step_rigor: CheckResult = Field(
        description="核验该评估动作、指标或比较是否适用于其输入与声明的目标。"
    )


class EvaluationStatement(ContractModel):
    """评估步骤中的一个具体陈述。"""

    step_id: NonEmptyStr
    aspect: EvaluationObjects
    statement: NonEmptyStr
    evidence: list[EvidenceRef] = Field(min_length=1)


class InconsistentEvaluationSteps(ContractModel):
    """一对评估设计中的矛盾陈述。"""

    left: EvaluationStatement
    right: EvaluationStatement
    reason: NonEmptyStr


class EvaluationDesign(ContractModel):
    """一个评估设计；experiment_ids 是候选关联，不自动声明匹配成功。"""

    evaluation_id: NonEmptyStr
    description: NonEmptyStr
    experiment_ids: list[NonEmptyStr] = Field(min_length=1)
    evaluation_method: list[EvaluationStep] = Field(default_factory=list)
    design_specification: CheckResult
    evaluation_consistency: CheckResult
    design_rigor: CheckResult = Field(
        description="检查整体评估设计是否支持声明目标，包括适用的指标、对照和实验条件。"
    )
    inconsistent_evaluation_steps: list[InconsistentEvaluationSteps] = Field(
        default_factory=list
    )


class ExperimentEvaluationAlignment(ContractModel):
    """核验实验与评估的关系，不代替论文与代码的双边核验。

    例如：评估输入是否对应实验产物，评估所用数据和条件是否适用。
    """

    experiment_id: NonEmptyStr
    evaluation_id: NonEmptyStr
    assessment: CheckResult


class PaperCodeAlignmentCheck(ContractModel):
    """某个实验/评估组件在论文和代码中的对应关系。

    两侧分别记录命题与证据，assessment 记录综合判断。对已检查范围作出
    pass/fail 需要双边材料；若一侧尚未定位，应保留 unknown。repo 中已有
    结果文件可以作为静态材料，不能当作本阶段的重新运行结果。
    """

    component_kind: Literal["experiment", "evaluation"]
    component_id: NonEmptyStr
    step_id: NonEmptyStr | None = Field(
        default=None, description="可选：进一步定位到该组件内部的一个步骤。"
    )
    aspect: AlignmentAspect
    paper_statement: NonEmptyStr | None = None
    code_observation: NonEmptyStr | None = None
    paper_evidence: list[EvidenceRef] = Field(default_factory=list)
    code_evidence: list[EvidenceRef] = Field(default_factory=list)
    assessment: CheckResult



class PaperCodeAlignment(ContractModel):
    """论文与代码的逐项检查；不保存容易与子项矛盾的 all_pairs_matched。"""

    checks: list[PaperCodeAlignmentCheck] = Field(default_factory=list)
    coverage: CheckResult = Field(
        description=(
            "说明已检查的候选范围及遗漏；coverage=pass 仅表示检查范围得到覆盖，"
            "不代表每条 alignment 都通过，也不代表审查了整个仓库。"
        )
    )



class QualityAnalysis(ContractModel):
    """单个论文—仓库组合的研究质量分析，不包含最终准入决定。

    experiment_id / evaluation_id 各自在本报告内唯一；experiment_step_id
    在全部实验中唯一，evaluation_step_id 在全部评估中唯一。可使用
    exp_1.step_1、eval_1.step_1 等前缀命名，但不强制某种字符串格式。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    assessment_scope: NonEmptyStr = Field(
        description="本次选择核验的候选工作流、论文方法或实验范围。"
    )
    source_reliability: SourceReliability
    experiments: list[ExperimentSpec] = Field(default_factory=list)
    evaluations: list[EvaluationDesign] = Field(default_factory=list)
    experiment_evaluation_alignments: list[ExperimentEvaluationAlignment] = Field(
        default_factory=list
    )
    paper_code_alignment: PaperCodeAlignment
    coverage: CheckResult = Field(
        description="记录整体材料覆盖和未决事项；不能把空实验/评估列表自动视为已通过。"
    )
