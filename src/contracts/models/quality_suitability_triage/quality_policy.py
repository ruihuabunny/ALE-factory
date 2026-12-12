"""Research-quality policies and their explicit result-field mapping.

Each group corresponds to CheckResult fields in research_quality.py; the same
policy applies to each corresponding in-scope object. Rules hold user requirements
and analysis models hold actual results. QUALITY_CHECK_PATHS is a declarative
mapping; it does not execute expressions, traverse, or decide admission.

This module depends only on common.py, not research_quality.py or triage.py.
Semantic validation belongs to src/contracts/validation/quality_suitability_triage/.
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
    """Applies to each in-scope dataset in source_traceability.datasets."""
    paper_dataset_alignment: CheckRule = Field(default_factory=CheckRule)
    repo_dataset_alignment: CheckRule = Field(default_factory=CheckRule)


class TraceableSourcePolicy(ContractModel):
    """Corresponds to TraceableSource; input/results retain identity descriptions, which are not configured again here."""

    paper_repo_alignment: CheckRule = Field(default_factory=CheckRule)
    dataset_coverage: CheckRule = Field(
        default_factory=lambda: CheckRule(
            on_fail="review", allow_not_applicable=True
        ),
        description="Accept not_applicable only when absence of data dependencies is confirmed.",
    )
    datasets: DatasetTraceabilityPolicy = Field(
        default_factory=DatasetTraceabilityPolicy,
        description="Apply to each in-scope dataset; an empty list does not automatically prove there are no data dependencies.",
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
            "Confirmed origins accepted when origin checks participate in admission; third-party implementations are accepted by default. "
            "Handle unknown according to implementation_origin_check.on_unknown."
        ),
    )
    on_disallowed_origin: BlockingAction = "reject"


class ExperimentStepPolicy(ContractModel):
    """Applies to experiments[*].experiment_method[*]."""

    specification_check: CheckRule = Field(default_factory=CheckRule)


class ExperimentPolicy(ContractModel):
    """Applies to each in-scope ExperimentSpec; it does not configure a specific experiment's contents."""

    method_specification: CheckRule = Field(default_factory=CheckRule)
    paper_method_vs_implementation: CheckRule = Field(default_factory=CheckRule)
    paper_method_vs_documentation: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="Paper/documentation deviations default to review and do not directly invalidate the implementation.",
    )
    documentation_vs_implementation: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="Documentation/implementation deviations default to review and do not directly invalidate the paper method.",
    )
    method_rigor: CheckRule = Field(default_factory=CheckRule)
    experiment_method: ExperimentStepPolicy = Field(
        default_factory=ExperimentStepPolicy
    )


class EvaluationStepPolicy(ContractModel):
    """Applies to evaluations[*].evaluation_method[*]."""

    specification_check: CheckRule = Field(default_factory=CheckRule)
    evaluation_step_rigor: CheckRule = Field(default_factory=CheckRule)


class EvaluationPolicy(ContractModel):
    """Applies to each in-scope EvaluationDesign."""

    design_specification: CheckRule = Field(default_factory=CheckRule)
    evaluation_consistency: CheckRule = Field(default_factory=CheckRule)
    design_rigor: CheckRule = Field(default_factory=CheckRule)
    evaluation_method: EvaluationStepPolicy = Field(
        default_factory=EvaluationStepPolicy
    )


class AlignmentRequirements(ContractModel):
    """Specify required paper–code review aspects by component type.

    Every listed aspect must be covered, not merely one. The evaluator checks
    adequate coverage of each relevant aspect for every in-scope component.
    Checking one step does not automatically cover the entire component; check
    counts or coverage.status alone cannot establish completion. Explain
    inapplicable aspects and follow checks.allow_not_applicable.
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
        description="Implementation deviations default to review; when the overall report can be handed off, reproduction analysis assesses repair while original checks and admission decisions remain unchanged.",
    )
    coverage: CheckRule = Field(default_factory=_coverage_rule)
    required_aspects: AlignmentRequirements = Field(
        default_factory=AlignmentRequirements,
        description="When checks.required=True, coverage of these aspects must be checked.",
    )


class QualityPolicy(ContractModel):
    """Research quality rules applied to every QualityAnalysis required by the workflow.

    Fields such as experiments/evaluations are common rules, not object lists.
    TriageInput fixes complete scope; agents cannot remove difficult experiments
    or associated materials to satisfy rules. Check the minimum counts below per
    declared analysis scope; handle unmet counts under on_incomplete. Consistency
    of references, contradiction records, and CheckResult statuses is not a
    policy option that can be disabled.
    """

    source_reliability: SourceReliabilityPolicy = Field(
        default_factory=SourceReliabilityPolicy
    )
    experiments: ExperimentPolicy = Field(default_factory=ExperimentPolicy)
    evaluations: EvaluationPolicy = Field(default_factory=EvaluationPolicy)
    experiment_evaluation_alignments: CheckRule = Field(
        default_factory=CheckRule,
        description=(
            "Apply to each .assessment; when required, also check whether every in-scope experiment has "
            "a corresponding evaluation and relationship check. An empty list cannot count as all passing."
        ),
    )
    paper_code_alignment: PaperCodeAlignmentPolicy = Field(
        default_factory=PaperCodeAlignmentPolicy
    )
    coverage: CheckRule = Field(default_factory=_coverage_rule)
    min_experiments: int = Field(default=1, ge=1)
    min_evaluations: int = Field(default=1, ge=1)


# Left side is relative to TriagePolicy.quality; right side is relative to the corresponding QualityAnalysis.
# [*] means expand each item; the evaluator separately handles parameterized rules and coverage decisions.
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
