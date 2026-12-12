"""Static ALE task-suitability analysis for one fixed workflow scope.

This file stores task candidates, material requirements, grading and variant
ideas, and CheckResult. suitability_policy.py stores CheckRule and parameters;
policy is not duplicated here. Every pass addresses only the static feasibility
proposition declared by CheckResult.scope; it does not mean execution,
reproduction, answer isolation, measured agent difficulty, or grader implementation.

construction defines each candidate once; verification refers to it by ID.
Empty lists may express unextracted materials/candidates, not automatic absence
of dependencies or universal passing. Evidence remains EvidenceRef. This file
produces no final decision, count conclusion, DeferredCheck, or semantic validator.

src/contracts/validation/quality_suitability_triage/ must check:
- scope_id matches input and component references resolve within the corresponding
  paper's QualityAnalysis;
- sequence_id, milestone_id, and variant_id are each unique within this analysis;
  sequence prefixes are recommended for the latter two. artifact_id is unique
  within each milestone; reference namespaces must not be confused;
- milestones are topologically ordered, with no duplicate, self, or forward
  depends_on references. upstream_output must be a real output of a declared
  dependency; unrelated outputs cannot fabricate ordering;
- final_outputs and variant milestone_ids resolve; variants cannot silently
  change the admission scope;
- each candidate has exactly one verification, each milestone one grading
  analysis; target_artifact_ids belong to that milestone and cover outputs
  requiring acceptance;
- grading mode and hard checks/LLM criteria/hybrid method match CheckResult
  applicability;
- counts, duplicates, resource units/bounds, datasets, and evidence consistency.
  coverage does not replace these checks.

Resource and availability descriptions are static observations or estimates.
The evaluator applies policy to execution/grading admission effects, alternative
aggregation, and which unknowns may be deferred.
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


# Keep the draft type import name; enum values use canonical VariationAxis names.
# Original metrics/baseline/experiment_setup values must be explicitly migrated to
# evaluation_metric/comparison_baseline/evaluation_protocol; semantics are not rewritten automatically.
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
    """Reference existing quality-analysis components without duplicating paper, experiment, or evaluation definitions."""

    paper_id: NonEmptyStr
    component_kind: Literal["experiment", "evaluation"]
    component_id: NonEmptyStr
    step_id: NonEmptyStr | None = None


class ExecutionRequirement(ContractModel):
    """A material-supported execution requirement; unknown cannot be treated as optional."""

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
    """An interval estimate supported by static material, not a runtime measurement in this stage.

    cpu_cores uses cores, memory/disk GiB, and wall_time seconds. Both bounds
    None means no numerical values are available, not zero or unlimited budget.
    Semantic validation/evaluator handles units, lower_bound <= upper_bound, and
    budget comparison. Do not simply add peak memory across phases; explain
    benchmark hardware differences in basis.
    """

    phase: ExecutionPhase
    resource: Literal["cpu_cores", "memory", "disk", "wall_time"]
    unit: Literal["cores", "GiB", "seconds"]
    lower_bound: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description=(
            "A supported lower bound on resource needs under the declared scope, target hardware, and allowed execution methods. "
            "For wall_time, when concurrency is allowed, serial cumulative time cannot directly be a lower bound; "
            "one execution plan's duration or one historical measurement is not automatically a lower bound. "
            "Use null when no valid lower bound is supported."))
    upper_bound: float | None = Field(
        default=None,
        ge=0,
        allow_inf_nan=False,
        description=(
            "A supported upper bound under a specific execution plan and applicability conditions. "
            "For wall_time, account for dependencies, concurrency limits, and resource contention. "
            "Use null when unknown; an upper bound over budget does not itself prove inevitable budget excess."
        ))
    basis: NonEmptyStr
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ExecutionAssessment(ContractModel):
    """Fixed-scope requirements and compatibility with current execution constraints/budget.

    Candidates and variants must remain within these constraints; differing
    execution needs must be explained and checked in their feasibility analyses,
    not automatically admitted by inheriting the original workflow's pass.
    """

    requirements: list[ExecutionRequirement] = Field(default_factory=list)
    resource_estimates: list[ResourceEstimate] = Field(default_factory=list)
    cpu_compatibility: CheckResult
    code_only_compatibility: CheckResult
    runtime_accessibility: CheckResult
    resource_feasibility: CheckResult


class MaterialRequirement(ContractModel):
    """Needed data, weights, configuration, or software; availability does not imply authorization.

    dataset_id references only known manifest IDs, never invented upstream
    identities for unidentified datasets. Newly discovered necessary materials
    still need relevant upstream checks. Login to acquire versus to run are
    separate facts, recorded in acquisition_method and ExecutionRequirement.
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
    """Inventory of scope-required materials; an empty inventory does not automatically prove no data or dependencies are needed."""

    requirements: list[MaterialRequirement] = Field(default_factory=list)
    data_availability: CheckResult
    dependency_feasibility: CheckResult


class MilestoneArtifactRef(ContractModel):
    """Output reference within the current sequence; no cross-alternative references."""

    milestone_id: NonEmptyStr
    artifact_id: NonEmptyStr


class MilestoneInput(ContractModel):
    """Candidate input. milestone_output requires upstream_output; other origins leave it empty.

    provided locates supplied materials through component_refs/evidence; unknown
    remains pending. Earlier artifacts may be supplied task context, but hidden
    answers or grader files should not be listed directly as inputs.
    """

    description: NonEmptyStr
    origin: Literal["provided", "milestone_output", "unknown"]
    upstream_output: MilestoneArtifactRef | None = None
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class TaskArtifact(ContractModel):
    """Content the agent must produce, not evidence that the artifact already exists.

    required_for_acceptance=False may describe auxiliary artifacts, not skip
    core objectives requiring acceptance under input scope; scope/coverage
    determines whether an objective is core.
    """

    artifact_id: NonEmptyStr
    kind: ArtifactKind
    description: NonEmptyStr
    required_for_acceptance: bool = True
    component_refs: list[ComponentRef] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class PotentialMilestone(ContractModel):
    """One candidate milestone; no final task instruction or actual execution trajectory has yet been generated.

    milestone_id is unique in this analysis for DeferredCheck references, e.g. seq_1.m1.
    """

    milestone_id: NonEmptyStr
    objective: NonEmptyStr
    component_refs: list[ComponentRef] = Field(default_factory=list)
    depends_on: list[NonEmptyStr] = Field(default_factory=list)
    inputs: list[MilestoneInput] = Field(default_factory=list)
    expected_outputs: list[TaskArtifact] = Field(default_factory=list)
    editable_targets: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Modules or materials proposed as editable/implementable; describe target boundaries if files do not yet exist.",
    )
    task_boundary_clarity: CheckResult


class VariantProbe(ContractModel):
    """One single-axis variant idea; the axis label alone does not prove substantive task change.

    variant_id is unique here, e.g. seq_1.v1; milestone_ids refer to the owning
    sequence. An empty list is permitted while the target is unlocated, but
    feasibility cannot pass on that basis. verification_idea must state how to
    judge correctness after the change; original oracles, thresholds, and
    experimental conclusions cannot be reused without verification.

    validity_requirements records conditions for the new task and scope/execution
    constraints to retain. Recheck applicability after changing assumptions,
    scale, or budget. feasibility.evidence records the idea's basis; a proposal
    is not proof of implementation or increased difficulty.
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
    """One alternative covering the same input scope; do not duplicate other alternatives' milestones.

    Milestone order and depends_on/inputs jointly describe dependencies.
    scope_alignment checks coverage of input requirements;
    sequence_boundary_clarity checks overall start/end;
    sequential_dependency_clarity checks meaningful artifact/state dependencies.
    variant_potential needs a concrete probe, not merely nonempty variant_probes.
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
    """Candidate inventory; an empty list may mean no plan found and cannot mean all candidates passed."""

    sequential_milestone_candidates: list[SequentialMilestonesCandidate] = Field(
        default_factory=list
    )


class OracleCandidate(ContractModel):
    """A possible correctness basis; existence of a source does not automatically make it applicable to the new task.

    A paper value applies only to its corresponding setting; reassess tasks
    with changed data/assumptions. LLM judges still need grounded criteria;
    another model's response alone cannot be ground truth.
    """

    oracle_id: NonEmptyStr
    kind: OracleKind
    description: NonEmptyStr
    limitations: list[NonEmptyStr] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class MilestoneVerificationPotential(ContractModel):
    """One milestone's grading potential, linked to construction by ID.

    target_artifact_ids belong to the milestone and cover every output marked
    required_for_acceptance. CheckResult preserves unknown and pending items;
    claim feasibility only with sufficient static support. hard mode does not
    require an LLM judge; hybrid must identify each part's conditions and
    aggregation without allowing soft scores to offset mandatory correctness.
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
    """Grading analysis for the full sequence, without a duplicate milestone_info copy.

    protected_artifacts describes reference answers, hidden inputs, or grader
    materials needing isolation, not access controls implemented in this stage.
    randomness_controls are proposed controls; a fixed-seed plan is not measured
    grading stability. coverage checks per-milestone grading coverage.
    """

    sequence_id: NonEmptyStr
    milestones: list[MilestoneVerificationPotential] = Field(default_factory=list)
    protected_artifacts: list[NonEmptyStr] = Field(default_factory=list)
    randomness_controls: list[NonEmptyStr] = Field(default_factory=list)
    grading_repeatability: CheckResult
    answer_isolation_feasibility: CheckResult
    coverage: CheckResult


class SuitabilityAnalysis(ContractModel):
    """Static suitability analysis for one workflow scope, excluding final admission decision.

    scope_id binds TriageInput.scope; source, commit, budget, and policy come
    from input and are not duplicated. Each candidate needs one task_verification
    with the same sequence_id. coverage describes material and analysis coverage
    for the whole scope; empty candidates, grading lists, or nonexistent materials
    cannot count as pass. The evaluator records candidate and overall decisions.
    Downstream callers may explicitly choose candidates for overall allow/review/
    reject, including review/reject candidates for repair; do not filter solely
    by viable_sequence_ids. Overall reject enters repair planning; preserve
    original candidates, grading, checks, evidence, and decisions.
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
