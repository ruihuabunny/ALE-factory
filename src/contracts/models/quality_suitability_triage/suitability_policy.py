"""Task-suitability requirements for quality_suitability_triage.

Rules hold user requirements; ALE_suitability.py holds candidates and
CheckResult. This module depends only on common.py, imports no analysis models,
and performs no semantic validation or admission decisions.

triage.py imports SuitabilityPolicy and ExecutionConstraints here; common.py
provides shared base types. execution_constraints and fixed-version
budget_profile_ref are configured once in TriagePolicy; budget values are not
duplicated here.

Admission aggregation conventions (implemented by the stage evaluator):
1. execution, materials, and overall coverage address TriageInput's fixed scope.
2. sequential_milestone_candidates are alternatives for that scope. Apply
   construction rules and corresponding verification separately; failure of
   one alternative does not veto others.
3. Plans must cover fixed scope; do not obtain a pass by removing difficult
   objectives, omitting grading, or expanding materials. New materials and uses
   still require applicable upstream checks.
4. viable means sequence-level decision=allow only, for min_viable_sequences
   counting, not all downstream analyzable candidates. Overall allow/review may
   enter reproduction analysis, with explicit selection including review/reject;
   overall reject enters repair planning. Valid defer retains unknown and the
   evaluator generates DeferredCheck; it does not mean reproduction or release.
5. Empty lists, invalid references, missing checks, and unmet count requirements
   are distinct. Disabling CheckRule cannot bypass structural/reference errors;
   insufficient coverage uses TriagePolicy.on_incomplete.

The model handles basic field constraints; IDs, conditional applicability,
evidence, scope, counts, and mode consistency belong to
src/contracts/validation/quality_suitability_triage/ and the evaluator.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import Field

from .common import (
    BlockingAction,
    CheckRule,
    ContractModel,
    _coverage_rule,
    _deferred_rule,
)


# Used by rules and results; kept here so common.py needs no new types.
# "unknown" is not an allowed value; analysis uses None when grading mode is undetermined.
GradingMode = Literal["hard", "llm", "hybrid"]

VariationAxis = Literal[
    "mathematical_assumptions",
    "problem_formulation",
    "problem_structure",
    "problem_scale",  # Dimensions, sample count, or time span; not automatically increased agent difficulty.
    "numerical_regime",  # Condition number, stiffness, scale differences, near-degeneracy, etc.
    "data_distribution",
    "data_quality",
    "algorithmic_component",
    "implementation_state",  # Completeness or defect state of starting code.
    "resource_budget",
    "accuracy_requirement",
    "interface_contract",
    "evaluation_metric",
    "comparison_baseline",
    "evaluation_protocol",  # Splits, repeated experiments, and validation protocol; avoid broadly meaning the whole setup.
    "boundary_initial_conditions",
]


def _applicable_deferred_rule() -> CheckRule:
    """Allow N/A only when inapplicability is established; insufficient information remains unknown."""

    return CheckRule(
        on_unknown="defer",
        defer_to="reproducibility_analysis",
        allow_not_applicable=True,
    )


class ExecutionConstraints(ContractModel):
    """Experimental and evaluation requirements for the selected workflow, not inference hardware used by the agent model.

    runtime refers to experiment/evaluation execution. Record setup downloads or
    login separately; they do not imply runtime networking, login, or external
    services are allowed.
    """

    require_cpu_only: bool = True
    require_code_only: bool = True
    allow_login_at_runtime: bool = False
    allow_live_service_at_runtime: bool = False


class ExecutionPolicy(ContractModel):
    """Corresponds to SuitabilityAnalysis.execution.

    When CPU/code constraints are disabled, corresponding checks may use
    not_applicable with reasons; unconfirmed hardware or experiment needs are
    not inapplicable. Budget resolution failure is an input preparation error,
    not deferrable unknown resource requirements. Later stages check installation
    and execution results.
    """

    cpu_compatibility: CheckRule = Field(default_factory=_applicable_deferred_rule)
    code_only_compatibility: CheckRule = Field(
        default_factory=_applicable_deferred_rule
    )
    runtime_accessibility: CheckRule = Field(default_factory=_deferred_rule)
    resource_feasibility: CheckRule = Field(default_factory=_deferred_rule)


class MaterialPolicy(ContractModel):
    """Corresponds to SuitabilityAnalysis.materials; availability does not replace licensing judgment."""

    data_availability: CheckRule = Field(
        default_factory=_applicable_deferred_rule,
        description="N/A is allowed only when no data materials are confirmed necessary; an empty list cannot prove no dependency.",
    )
    dependency_feasibility: CheckRule = Field(default_factory=_deferred_rule)


class MilestonePolicy(ContractModel):
    """Apply uniformly to each PotentialMilestone in every candidate sequence."""

    task_boundary_clarity: CheckRule = Field(default_factory=CheckRule)


class VariantPolicy(ContractModel):
    """Apply uniformly to alternative VariantProbes in each candidate sequence.

    feasibility judges whether a probe can support variant_potential, not that
    every alternative must succeed. The minimum count participates in mandatory
    sequence admission only when construction.variant_potential.required=True.
    Countable probes must have real changes, valid target references, applicable
    verification ideas, and feasibility=pass; unknowns, duplicates, and probes
    outside allowed_axes do not count. Disallowed axes may remain in the report.
    required=False does not disable structural, reference, or evidence consistency
    validation for probes.
    """

    allowed_axes: list[VariationAxis] = Field(
        default_factory=lambda: list(get_args(VariationAxis)), min_length=1
    )
    feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review")
    )
    min_feasible_variants: int = Field(default=1, ge=1)


class TaskConstructionPolicy(ContractModel):
    """Uniform rules for every SequentialMilestonesCandidate.

    scope_alignment checks the candidate's coverage of input requirements;
    sequence_boundary_clarity checks the full sequence's start, end, and
    completion criteria; milestones.task_boundary_clarity checks each milestone's
    inputs, editable parts, and outputs. They do not replace one another.
    min_milestones constrains each candidate; two labels do not establish a
    substantive sequential dependency.
    """

    scope_alignment: CheckRule = Field(default_factory=CheckRule)
    sequence_boundary_clarity: CheckRule = Field(default_factory=CheckRule)
    sequential_dependency_clarity: CheckRule = Field(default_factory=CheckRule)
    substantive_work_potential: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="Check meaningful task work; do not claim agent difficulty has been measured.",
    )
    milestones: MilestonePolicy = Field(default_factory=MilestonePolicy)
    min_milestones: int = Field(default=2, ge=1)
    variant_potential: CheckRule = Field(
        default_factory=lambda: CheckRule(
            required=False, on_fail="review", allow_not_applicable=True
        ),
        description="Analytical information by default; when enabled, requires a concrete probe satisfying variants requirements.",
    )
    variants: VariantPolicy = Field(default_factory=VariantPolicy)


class MilestoneVerificationPolicy(ContractModel):
    """Apply per milestone; fields correspond to MilestoneVerificationPotential.

    hard/hybrid are allowed by default. proposed_grading_mode=None means
    undetermined, not automatically hard; mode-dependent checks cannot be N/A.

    Once confirmed:
    - hard: hard-verifier check applies; LLM and hybrid aggregation are N/A.
    - llm: LLM check applies; hard verifier and hybrid aggregation are N/A.
    - hybrid: all three checks apply.

    CheckRule determines admission impact of applicable checks;
    allow_not_applicable cannot skip checks required by the current mode. Mode/N/A
    consistency cannot be disabled. Oracles may be mathematical properties,
    reference implementations, trusted solvers, known answers, or criteria. Not
    every task must use the paper/original repo as reference or rejudge licensing.
    """

    allowed_grading_modes: list[GradingMode] = Field(
        default_factory=lambda: ["hard", "hybrid"], min_length=1
    )
    grading_mode_compatibility: CheckRule = Field(default_factory=CheckRule)
    hard_verifier_feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(allow_not_applicable=True)
    )
    llm_judge_feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(
            on_fail="review", allow_not_applicable=True
        )
    )
    hybrid_aggregation_clarity: CheckRule = Field(
        default_factory=lambda: CheckRule(allow_not_applicable=True)
    )
    oracle_feasibility: CheckRule = Field(default_factory=CheckRule)
    reference_material_sufficiency: CheckRule = Field(
        default_factory=lambda: CheckRule(
            required=False, on_fail="review", allow_not_applicable=True
        ),
        description="Assess only technical sufficiency of reference paper/code; this is not a license gate.",
    )
    hidden_test_feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="Check potential to construct hidden evaluation inputs/conditions and their decision basis.",
    )


class TaskVerificationPolicy(ContractModel):
    """Apply uniformly to each TaskVerificationPotential, linked by sequence_id.

    Each candidate has exactly one verification; each milestone has exactly one
    grading analysis. coverage checks milestones and acceptance-required outputs,
    not whether all checks pass. Artifact existence, runtime stability, and
    effective isolation still require later execution verification.
    """

    milestones: MilestoneVerificationPolicy = Field(
        default_factory=MilestoneVerificationPolicy
    )
    grading_repeatability: CheckRule = Field(default_factory=_deferred_rule)
    answer_isolation_feasibility: CheckRule = Field(default_factory=CheckRule)
    coverage: CheckRule = Field(default_factory=_coverage_rule)


class SuitabilityPolicy(ContractModel):
    """Suitability admission rules for a fixed workflow scope.

    Apply each CheckRule to global checks first. Each candidate's construction
    and corresponding verification jointly yield its local decision. Only
    sequence-level allow counts toward min_viable_sequences; review/reject do
    not, and valid deferral does not rewrite unknown. The count does not choose
    downstream candidates: when the overall report permits handoff, the caller
    may explicitly select review candidates for repair, preserving issues and
    original decisions.

    When candidate coverage is complete but too few sequences are allow, use
    on_insufficient_viable_sequences. Missing checks/verification that should
    have been reported use TriagePolicy.on_incomplete; invalid references remain
    validation errors. This model stores no viable_sequence_ids, final decision,
    or DeferredCheck.
    """

    execution: ExecutionPolicy = Field(default_factory=ExecutionPolicy)
    materials: MaterialPolicy = Field(default_factory=MaterialPolicy)
    task_construction: TaskConstructionPolicy = Field(
        default_factory=TaskConstructionPolicy
    )
    task_verification: TaskVerificationPolicy = Field(
        default_factory=TaskVerificationPolicy
    )
    min_viable_sequences: int = Field(default=1, ge=1)
    on_insufficient_viable_sequences: BlockingAction = "review"
    coverage: CheckRule = Field(default_factory=_coverage_rule)


# Left side is relative to TriagePolicy.suitability; right side to SuitabilityAnalysis.
# [*] means declarative per-item expansion and must not be executed with eval.
# verification must join by sequence_id/milestone_id, not list position.
# This table does not AND all expanded results: aggregate candidates and variants separately as alternatives above.
SUITABILITY_CHECK_PATHS: dict[str, str] = {
    "execution.cpu_compatibility": "execution.cpu_compatibility",
    "execution.code_only_compatibility": "execution.code_only_compatibility",
    "execution.runtime_accessibility": "execution.runtime_accessibility",
    "execution.resource_feasibility": "execution.resource_feasibility",
    "materials.data_availability": "materials.data_availability",
    "materials.dependency_feasibility": "materials.dependency_feasibility",
    "task_construction.scope_alignment":
        "task_construction.sequential_milestone_candidates[*].scope_alignment",
    "task_construction.sequence_boundary_clarity":
        "task_construction.sequential_milestone_candidates[*].sequence_boundary_clarity",
    "task_construction.sequential_dependency_clarity":
        "task_construction.sequential_milestone_candidates[*].sequential_dependency_clarity",
    "task_construction.substantive_work_potential":
        "task_construction.sequential_milestone_candidates[*].substantive_work_potential",
    "task_construction.milestones.task_boundary_clarity":
        "task_construction.sequential_milestone_candidates[*].milestones[*].task_boundary_clarity",
    "task_construction.variant_potential":
        "task_construction.sequential_milestone_candidates[*].variant_potential",
    "task_construction.variants.feasibility":
        "task_construction.sequential_milestone_candidates[*].variant_probes[*].feasibility",
    "task_verification.milestones.grading_mode_compatibility":
        "task_verification[*].milestones[*].grading_mode_compatibility",
    "task_verification.milestones.hard_verifier_feasibility":
        "task_verification[*].milestones[*].hard_verifier_feasibility",
    "task_verification.milestones.llm_judge_feasibility":
        "task_verification[*].milestones[*].llm_judge_feasibility",
    "task_verification.milestones.hybrid_aggregation_clarity":
        "task_verification[*].milestones[*].hybrid_aggregation_clarity",
    "task_verification.milestones.oracle_feasibility":
        "task_verification[*].milestones[*].oracle_feasibility",
    "task_verification.milestones.reference_material_sufficiency":
        "task_verification[*].milestones[*].reference_material_sufficiency",
    "task_verification.milestones.hidden_test_feasibility":
        "task_verification[*].milestones[*].hidden_test_feasibility",
    "task_verification.grading_repeatability":
        "task_verification[*].grading_repeatability",
    "task_verification.answer_isolation_feasibility":
        "task_verification[*].answer_isolation_feasibility",
    "task_verification.coverage": "task_verification[*].coverage",
    "coverage": "coverage",
}


# Keys are relative to TaskVerificationPolicy.milestones. Applies only when mode is determined;
# checks not listed for the current mode need justified N/A; mode=None retains unknown.
GRADING_MODE_CHECK_APPLICABILITY: dict[str, tuple[GradingMode, ...]] = {
    "hard_verifier_feasibility": ("hard", "hybrid"),
    "llm_judge_feasibility": ("llm", "hybrid"),
    "hybrid_aggregation_clarity": ("hybrid",),
}


__all__ = [
    "ExecutionConstraints",
    "ExecutionPolicy",
    "MaterialPolicy",
    "MilestonePolicy",
    "VariantPolicy",
    "TaskConstructionPolicy",
    "MilestoneVerificationPolicy",
    "TaskVerificationPolicy",
    "SuitabilityPolicy",
    "GradingMode",
    "VariationAxis",
    "SUITABILITY_CHECK_PATHS",
    "GRADING_MODE_CHECK_APPLICABILITY",
]

