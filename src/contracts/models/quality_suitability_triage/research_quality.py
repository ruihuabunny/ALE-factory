"""Research-quality contracts for the quality-suitability-triage stage.

This stage records static checks of papers, fixed-version source code, and
data materials. Each judgment addresses only its declared `scope`; `pass`
does not mean experiments have run or paper results have been reproduced.

Define experiments and evaluations once and relate them via IDs. Source
identities reuse repo_discovery models; existing `EvidenceRef` holds locations
such as paths, commits, and paper sections.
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
    """An identified dataset and relationship checks; third-party data does not automatically fail."""
    dataset_id: NonEmptyStr | None = None
    dataset: DatasetIdentity
    paper_dataset_alignment: CheckResult
    repo_dataset_alignment: CheckResult


class TraceableSource(ContractModel):
    """Traceability of paper, repository, and data sources, not certification of scientific conclusions."""

    paper: PaperIdentity
    repo: RepoIdentity
    datasets: list[DatasetTraceability] = Field(default_factory=list)
    paper_repo_alignment: CheckResult
    dataset_coverage: CheckResult = Field(
        description=(
            "State whether data dependencies in the candidate scope have been identified. Empty datasets does not mean no dependencies; "
            "retain unknown when unlocated. If no dataset is involved, not_applicable may be used with a reason."
        )
    )


class SourceReliability(ContractModel):
    """Source identity judgment. A fork is a repository relationship, not an implementer identity category."""

    source_traceability: TraceableSource
    implementation_origin: ImplementationOrigin
    implementation_origin_check: CheckResult = Field(
        description="Check whether implementation is by the paper's authors, third parties, or both; origin is unknown if information is insufficient."
    )


class StateActionPair(ContractModel):
    """A key state and action documented in materials, not the agent's actual execution trajectory."""

    state: NonEmptyStr
    action: NonEmptyStr


class ExperimentStep(ContractModel):
    """A key candidate experiment step locatable in materials; a complete execution plan is not required."""

    experiment_step_id: NonEmptyStr
    description: NonEmptyStr
    experiment_inputs: list[NonEmptyStr] = Field(default_factory=list)
    expected_outputs: list[NonEmptyStr] = Field(
        default_factory=list, description="Expected artifacts described in materials; do not present them as actual execution results."
    )
    experiment_state_action_pairs: list[StateActionPair] = Field(default_factory=list)
    experiment_assumptions: list[NonEmptyStr] = Field(default_factory=list)
    missing_information: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Information missing or unclear in materials; absent documentation does not mean the implementation lacks the action.",
    )
    specification_check: CheckResult = Field(
        description="Check the basis and completeness of the step description; evidence also locates the extracted step material."
    )


class ExperimentStatement(ContractModel):
    """A specific experiment-step statement locating one side of a contradiction."""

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
    """An evidenced pair of contradictory statements assigned to one method-consistency check.

    Statements may be at different locations within one step. check_name points
    to an ExperimentSpec check field; evidence on both sides must match that
    relationship. Documentation deviations do not automatically disprove paper–
    implementation consistency. If an issue affects multiple relationships,
    record statements and evidence separately for each.
    """

    check_name: ExperimentConsistencyCheck = Field(
        description="ExperimentSpec check field corresponding to this contradiction; constrains only that item's status."
    )
    left: ExperimentStatement
    right: ExperimentStatement
    reason: NonEmptyStr


class ExperimentSpec(ContractModel):
    """A candidate experiment and method-quality checks. An empty step list means no steps were extracted."""

    experiment_id: NonEmptyStr
    description: NonEmptyStr
    experiment_method: list[ExperimentStep] = Field(default_factory=list)
    method_specification: CheckResult
    paper_method_vs_implementation: CheckResult
    paper_method_vs_documentation: CheckResult
    documentation_vs_implementation: CheckResult
    method_rigor: CheckResult = Field(
        description=(
            "Review whether methods, assumptions, and reasoning are sound in the declared scope. Clear description does not automatically imply rigor; "
            "list unreviewed derivations, proofs, and execution results as pending."
        )
    )
    inconsistent_experiment_steps: list[InconsistentExperimentSteps] = Field(
        default_factory=list
    )


class EvaluationStep(ContractModel):
    """A key candidate evaluation step, potentially linked to one or more experiment steps."""

    evaluation_step_id: NonEmptyStr
    description: NonEmptyStr
    experiment_step_ids: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Related experiment step IDs; may be empty if no specific step is located, with the limitation explained in the check.",
    )
    evaluation_inputs: list[NonEmptyStr] = Field(default_factory=list)
    expected_outputs: list[NonEmptyStr] = Field(
        default_factory=list, description="Expected metrics or evaluation artifacts; does not mean they have already been computed."
    )
    evaluation_state_action_pairs: list[StateActionPair] = Field(default_factory=list)
    evaluation_assumptions: list[NonEmptyStr] = Field(default_factory=list)
    missing_information: list[NonEmptyStr] = Field(default_factory=list)
    specification_check: CheckResult
    evaluation_step_rigor: CheckResult = Field(
        description="Check whether the evaluation action, metric, or comparison applies to its inputs and stated objective."
    )


class EvaluationStatement(ContractModel):
    """A specific statement in an evaluation step."""

    step_id: NonEmptyStr
    aspect: EvaluationObjects
    statement: NonEmptyStr
    evidence: list[EvidenceRef] = Field(min_length=1)


class InconsistentEvaluationSteps(ContractModel):
    """A pair of contradictory statements in an evaluation design."""

    left: EvaluationStatement
    right: EvaluationStatement
    reason: NonEmptyStr


class EvaluationDesign(ContractModel):
    """An evaluation design; experiment_ids are candidate associations, not automatic confirmation of a match."""

    evaluation_id: NonEmptyStr
    description: NonEmptyStr
    experiment_ids: list[NonEmptyStr] = Field(min_length=1)
    evaluation_method: list[EvaluationStep] = Field(default_factory=list)
    design_specification: CheckResult
    evaluation_consistency: CheckResult
    design_rigor: CheckResult = Field(
        description="Check whether the overall design supports the stated objective, including applicable metrics, controls, and experiment conditions."
    )
    inconsistent_evaluation_steps: list[InconsistentEvaluationSteps] = Field(
        default_factory=list
    )


class ExperimentEvaluationAlignment(ContractModel):
    """Check experiment–evaluation relationships, not a substitute for bilateral paper–code checks.

    For example, whether evaluation inputs match experiment artifacts and
    whether evaluation data and conditions apply.
    """

    experiment_id: NonEmptyStr
    evaluation_id: NonEmptyStr
    assessment: CheckResult


class PaperCodeAlignmentCheck(ContractModel):
    """Paper–code correspondence for an experiment/evaluation component.

    Record propositions and evidence for each side; assessment records the
    combined judgment. pass/fail in the checked scope requires material on both
    sides; retain unknown if one is unlocated. Existing repository result files
    are static materials, not results rerun during this stage.
    """

    component_kind: Literal["experiment", "evaluation"]
    component_id: NonEmptyStr
    step_id: NonEmptyStr | None = Field(
        default=None, description="Optional: further locate a step within the component."
    )
    aspect: AlignmentAspect
    paper_statement: NonEmptyStr | None = None
    code_observation: NonEmptyStr | None = None
    paper_evidence: list[EvidenceRef] = Field(default_factory=list)
    code_evidence: list[EvidenceRef] = Field(default_factory=list)
    assessment: CheckResult



class PaperCodeAlignment(ContractModel):
    """Itemized paper–code checks; do not store all_pairs_matched, which may contradict entries."""

    checks: list[PaperCodeAlignmentCheck] = Field(default_factory=list)
    coverage: CheckResult = Field(
        description=(
            "Describe checked candidate scope and omissions; coverage=pass only means the check scope is covered, "
            "not that every alignment passed or the entire repository was reviewed."
        )
    )



class QualityAnalysis(ContractModel):
    """Research-quality analysis for one paper–repository combination, excluding the final admission decision.

    experiment_id / evaluation_id are each unique within this report;
    experiment_step_id is unique across all experiments, evaluation_step_id
    across all evaluations. Prefixes such as exp_1.step_1 and eval_1.step_1 may
    be used, but no specific string format is required.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    assessment_scope: NonEmptyStr = Field(
        description="Candidate workflow, paper method, or experiment scope selected for this review."
    )
    source_reliability: SourceReliability
    experiments: list[ExperimentSpec] = Field(default_factory=list)
    evaluations: list[EvaluationDesign] = Field(default_factory=list)
    experiment_evaluation_alignments: list[ExperimentEvaluationAlignment] = Field(
        default_factory=list
    )
    paper_code_alignment: PaperCodeAlignment
    coverage: CheckResult = Field(
        description="Record overall material coverage and pending matters; empty experiment/evaluation lists cannot automatically count as passed."
    )
