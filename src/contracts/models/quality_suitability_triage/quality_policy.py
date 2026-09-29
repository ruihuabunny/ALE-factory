"""Research-quality policies and their explicit result-field mapping.

各分组对应 research_quality.py 的 CheckResult 字段；同一份 policy 应用到
当前范围内的每个相应对象。规则保存用户要求，分析模型保存实际结果。
QUALITY_CHECK_PATHS 是声明式对应表，不执行表达式、遍历或准入判断。

本模块仅依赖 common.py，不导入 research_quality.py 或 triage.py。
语义验证由 src/contracts/validation/quality_suitability_triage/ 负责。
"""

from __future__ import annotations

from pydantic import Field

from .common import (
    AlignmentAspect,
    BlockingAction,
    CheckRule,
    ContractModel,
    KnownImplementationOrigin,
    _coverage_rule,
)


class DatasetTraceabilityPolicy(ContractModel):
    """对应 source_traceability.datasets 中每个属于当前范围的数据集。"""
    paper_dataset_alignment: CheckRule = Field(default_factory=CheckRule)
    repo_dataset_alignment: CheckRule = Field(default_factory=CheckRule)


class TraceableSourcePolicy(ContractModel):
    """对应 TraceableSource；身份描述由输入/结果保存，不在此重复配置。"""

    paper_repo_alignment: CheckRule = Field(default_factory=CheckRule)
    dataset_coverage: CheckRule = Field(
        default_factory=lambda: CheckRule(
            on_fail="review", allow_not_applicable=True
        ),
        description="只有确认没有数据依赖时才可接受 not_applicable。",
    )
    datasets: DatasetTraceabilityPolicy = Field(
        default_factory=DatasetTraceabilityPolicy,
        description="应用到当前范围内每个数据集；空列表不自动证明无数据依赖。",
    )


class SourceReliabilityPolicy(ContractModel):
    source_traceability: TraceableSourcePolicy = Field(
        default_factory=TraceableSourcePolicy
    )
    implementation_origin_check: CheckRule = Field(default_factory=CheckRule)
    allowed_implementation_origins: list[KnownImplementationOrigin] = Field(
        default_factory=lambda: ["author", "third_party", "mixed"],
        min_length=1,
        description=(
            "origin 检查参与准入时接受的已确认来源；第三方实现默认可以接收。"
            "unknown 按 implementation_origin_check.on_unknown 处理。"
        ),
    )
    on_disallowed_origin: BlockingAction = "reject"


class ExperimentStepPolicy(ContractModel):
    """应用到 experiments[*].experiment_method[*]。"""

    specification_check: CheckRule = Field(default_factory=CheckRule)


class ExperimentPolicy(ContractModel):
    """应用到每个范围内的 ExperimentSpec；不配置某个具体实验的内容。"""

    method_specification: CheckRule = Field(default_factory=CheckRule)
    paper_method_vs_implementation: CheckRule = Field(default_factory=CheckRule)
    paper_method_vs_documentation: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="论文与文档的偏差默认进入复核，不据此直接否定实现。",
    )
    documentation_vs_implementation: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="文档与实现的偏差默认进入复核，不据此直接否定论文方法。",
    )
    method_rigor: CheckRule = Field(default_factory=CheckRule)
    experiment_method: ExperimentStepPolicy = Field(
        default_factory=ExperimentStepPolicy
    )


class EvaluationStepPolicy(ContractModel):
    """应用到 evaluations[*].evaluation_method[*]。"""

    specification_check: CheckRule = Field(default_factory=CheckRule)
    evaluation_step_rigor: CheckRule = Field(default_factory=CheckRule)


class EvaluationPolicy(ContractModel):
    """应用到每个范围内的 EvaluationDesign。"""

    design_specification: CheckRule = Field(default_factory=CheckRule)
    evaluation_consistency: CheckRule = Field(default_factory=CheckRule)
    design_rigor: CheckRule = Field(default_factory=CheckRule)
    evaluation_method: EvaluationStepPolicy = Field(
        default_factory=EvaluationStepPolicy
    )


class AlignmentRequirements(ContractModel):
    """按组件类型指定必须覆盖的论文—代码核验方面。

    列表内要求逐项覆盖，不是任选一项。evaluator 对输入范围内的每个组件
    检查相应 aspect 是否有充分覆盖。只检查组件的一个 step 不自动覆盖整个
    组件；不能仅靠已有 checks 的数量或 coverage.status 判断完成。
    不适用的 aspect 仍须说明理由，并遵守 checks.allow_not_applicable。
    """

    experiment: list[AlignmentAspect] = Field(
        default_factory=lambda: [
            "mathematical_formulation",
            "computational_algorithm",
            "assumption",
            "experiment_setup",
            "output_definition",
        ],
        min_length=1,
    )
    evaluation: list[AlignmentAspect] = Field(
        default_factory=lambda: [
            "metric_definition",
            "baseline_definition",
            "ground_truth",
            "experiment_setup",
            "output_definition",
            "reported_result_traceability",
        ],
        min_length=1,
    )


class PaperCodeAlignmentPolicy(ContractModel):
    checks: CheckRule = Field(
        default_factory=lambda: CheckRule(
            on_fail="review", allow_not_applicable=True
        ),
        description="实现偏差默认产生 review；整体报告可交接时，由复现分析评估 repair，原检查与准入决定保持不变。",
    )
    coverage: CheckRule = Field(default_factory=_coverage_rule)
    required_aspects: AlignmentRequirements = Field(
        default_factory=AlignmentRequirements,
        description="checks.required=True 时强制检查这些方面的覆盖。",
    )


class QualityPolicy(ContractModel):
    """科研质量规则；应用到当前 workflow 所需的每份 QualityAnalysis。

    experiments/evaluations 等字段是统一规则，不是对象列表。完整范围由
    TriageInput 固定，agent 不能为满足规则自行删去困难的实验或关联材料。
    下方最小数量按每份声明的分析范围核验；不满足按 on_incomplete 处理。
    引用、矛盾记录和 CheckResult 状态之间的一致性不属于可关闭的 policy。
    """

    source_reliability: SourceReliabilityPolicy = Field(
        default_factory=SourceReliabilityPolicy
    )
    experiments: ExperimentPolicy = Field(default_factory=ExperimentPolicy)
    evaluations: EvaluationPolicy = Field(default_factory=EvaluationPolicy)
    experiment_evaluation_alignments: CheckRule = Field(
        default_factory=CheckRule,
        description=(
            "应用到每条 .assessment；必查时还需核对每个范围内实验是否具有"
            "相应评估及关系检查，不能将空列表当作全部通过。"
        ),
    )
    paper_code_alignment: PaperCodeAlignmentPolicy = Field(
        default_factory=PaperCodeAlignmentPolicy
    )
    coverage: CheckRule = Field(default_factory=_coverage_rule)
    min_experiments: int = Field(default=1, ge=1)
    min_evaluations: int = Field(default=1, ge=1)


# 左侧相对 TriagePolicy.quality；右侧相对对应的 QualityAnalysis。
# [*] 表示逐项展开；参数型规则及覆盖判定由 evaluator 单独处理。
QUALITY_CHECK_PATHS: dict[str, str] = {
    "source_reliability.source_traceability.paper_repo_alignment":
        "source_reliability.source_traceability.paper_repo_alignment",
    "source_reliability.source_traceability.dataset_coverage":
        "source_reliability.source_traceability.dataset_coverage",
    "source_reliability.source_traceability.datasets.paper_dataset_alignment":
        "source_reliability.source_traceability.datasets[*].paper_dataset_alignment",
    "source_reliability.source_traceability.datasets.repo_dataset_alignment":
        "source_reliability.source_traceability.datasets[*].repo_dataset_alignment",
    "source_reliability.implementation_origin_check":
        "source_reliability.implementation_origin_check",
    "experiments.method_specification": "experiments[*].method_specification",
    "experiments.paper_method_vs_implementation": "experiments[*].paper_method_vs_implementation",
    "experiments.paper_method_vs_documentation": "experiments[*].paper_method_vs_documentation",
    "experiments.documentation_vs_implementation": "experiments[*].documentation_vs_implementation",
    "experiments.method_rigor": "experiments[*].method_rigor",
    "experiments.experiment_method.specification_check":
        "experiments[*].experiment_method[*].specification_check",
    "evaluations.design_specification": "evaluations[*].design_specification",
    "evaluations.evaluation_consistency": "evaluations[*].evaluation_consistency",
    "evaluations.design_rigor": "evaluations[*].design_rigor",
    "evaluations.evaluation_method.specification_check":
        "evaluations[*].evaluation_method[*].specification_check",
    "evaluations.evaluation_method.evaluation_step_rigor":
        "evaluations[*].evaluation_method[*].evaluation_step_rigor",
    "experiment_evaluation_alignments":
        "experiment_evaluation_alignments[*].assessment",
    "paper_code_alignment.checks": "paper_code_alignment.checks[*].assessment",
    "paper_code_alignment.coverage": "paper_code_alignment.coverage",
    "coverage": "coverage",
}
