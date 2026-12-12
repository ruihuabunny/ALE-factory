"""Typed, source-preserving triage context for reproducibility analysis.

This module defines the collection-to-agent input view only; it does not read reports,
trim materials, generate IDs, reassess checks, infer shared root causes, or perform
semantic validation. ReproducibilityInput and existing output contracts remain unchanged.

Organization:
- One TriageContext binds one fixed TriageReport and is paired with input_id.
- papers/components/sequences retain selected materials; milestones embed verification.
- checks retain original judgments; concerns group by scope/category and are not IssueResolutionPlans.
- decision/deferred records are defined once at root and referenced by ID from concerns.
- evidence uses context-local keys, retaining original EvidenceRef and all source locations.
- Every result_pointer points to the complete original report; never renumber after filtering or sorting.
- Do not rename upstream sequence/milestone/component/artifact/oracle/variant IDs.
  Disambiguate components by paper_id + component_kind + component_id; resolve milestones
  within their sequence and artifacts/oracles within their milestone.
- collection deterministically generates context check/concern/record/evidence IDs,
  unique only in their own catalogs and never replacing upstream IDs.

collection / later semantic validation must check:
1. input_id and upstream_triage ref/hash/report_id/decision match input exactly;
   unresolvable sources, hash mismatch, or fixed identity conflicts are preparation errors.
2. Extract materials by explicitly selected candidates and dependencies, not only
   viable_sequence_ids. selected_source_sequence_ids=[] does not automatically mean all;
   scope still comes from input.
3. Preserve relevant fail/unknown, pass with pending, necessary positive/not-applicable
   evidence, evaluator-only reasons, and deferred checks; required=False does not erase facts.
4. Join construction / verification using original sequence_id and milestone_id; record
   missing or unmatched cases in preparation_gaps without silently dropping or fabricating verification.
5. Resolve all catalog IDs and dependency, artifact, component, check/concern/record/evidence
   references; each object's provenance matches original text, status, and limitations.
   Do not guess ID links from natural language.
6. Deduplicate evidence only when complete content matches; do not merge different original
   IDs/content due to proximity. Use different context_evidence_id values when the same
   original ID has different content across sources.
7. concerns have no aggregate status, resolved status, or repair result; same category does
   not establish a common root cause. Preserve original records and grouping explanations
   for out-of-scope/ambiguous issues without silently treating them as resolved.
8. execution stores requirements and estimates. Actual execution constraints remain in
   ReproducibilityInput; the caller separately resolves the fixed budget_profile and supplies
   its actual content to the agent.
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
    """Locate an object or field in the full report bound by root-level upstream_triage."""

    result_pointer: JsonPointer = Field(
        description="JSON Pointer relative to the complete original report; preserve original array indices and do not point to context.",
    )


class EvidenceContext(ContractModel):
    """Add only view-local evidence keys and sources; do not rewrite original EvidenceRef."""

    context_evidence_id: NonEmptyStr = Field(description="Evidence catalog key in this context; all evidence_refs reference it.")
    source_refs: list[ReportRecordRef] = Field(min_length=1, description="Locations of evidence records with identical content in the original report.")
    evidence: EvidenceRef = Field(description="Complete original evidence, preserving evidence_id, basis, version, and scope limitations.")


class CheckContext(ContractModel):
    """An actual original CheckResult; do not manufacture status from admission actions or missing materials."""

    check_id: NonEmptyStr = Field(description="Local check key generated by collection, not a replacement for the original source.")
    source: ReportRecordRef = Field(description="Locate the original CheckResult object; may be used to construct SourceCheckRef.")
    check_path: NonEmptyStr | None = Field(description="Corresponding rule path; explicitly null if it cannot be reliably bound.")
    status: CheckStatus = Field(description="Original status; pass with pending does not automatically become unknown.")
    scope: NonEmptyStr = Field(description="Proposition and scope of the original check, not expanded to the entire algorithm or repository.")
    reason: NonEmptyStr = Field(description="Original basis and limitations; this initial version does not alter wording or meaning through summaries.")
    pending_checks: list[NonEmptyStr] = Field(description="Original pending checks in order; they do not automatically become DeferredCheck.")
    evidence_refs: list[NonEmptyStr] = Field(description="context_evidence_id values referenced by the check, preserving original evidence order.")


class DecisionRecordContext(ContractModel):
    """Original evaluator reason; rule/object association need not correspond to one CheckResult."""

    record_id: NonEmptyStr = Field(description="decision_records catalog key in this context.")
    source: ReportRecordRef = Field(description="Locate one original decision_reason at root or in SequenceDecision.")
    sequence_id: NonEmptyStr | None = Field(description="Parent sequence of the reason; explicitly null for root-level reasons, not guessed from object_ids.")
    reason: DecisionReason = Field(description="Original rule path, object, action, and text; action is not factual status.")
    check_refs: list[NonEmptyStr] = Field(description="Related original checks under the same rule and complete object identity, possibly multiple; do not claim each triggered the reason or rewrite statuses. Evaluator-only gaps may be [].")


class DeferredRecordContext(ContractModel):
    """Preserve actual evaluator-generated handoff records; do not create them automatically from pending text."""

    record_id: NonEmptyStr = Field(description="deferred_records catalog key in this context.")
    source: ReportRecordRef = Field(description="Locate the original record in the full report's deferred_checks.")
    deferred: DeferredCheck = Field(description="Original handoff, including responsible_stage, required_evidence, and scope.")
    check_refs: list[NonEmptyStr] = Field(description="Reliably corresponding original unknown checks; [] and a preparation gap when association is unclear.")


class ConcernContext(ContractModel):
    """Group related facts by scope and category without aggregate status, closure, or repair plan.

    Multiple concerns may reference one check/record, but its factual body is defined once.
    Evaluator-only concerns may lack check_refs; each needs original check or record support.
    Do not merge pass/fail from different scopes into a new judgment. Downstream decides
    root causes and disposition.
    """

    concern_id: NonEmptyStr = Field(description="concern catalog key in this context.")
    category: ConcernCategory = Field(description="Grouping category; does not imply a common root cause has been found.")
    title: NonEmptyStr = Field(description="Short label produced by fixed grouping rules, introducing no new facts.")
    grouping_basis: NonEmptyStr = Field(description="Object identity, rule path, or explicit source relationship actually used.")
    applicability: Literal["in_scope", "out_of_scope", "undetermined"] = Field(description="Relevance to this fixed analysis target.")
    applicability_reason: NonEmptyStr = Field(description="Basis for relevance, irrelevance, or undetermined attribution; out of scope does not mean resolved.")
    component_refs: list[ComponentRef] = Field(description="Involved upstream components/steps, retaining paper namespaces.")
    sequence_ids: list[NonEmptyStr] = Field(description="Involved upstream sequences; [] does not automatically mean all sequences.")
    milestone_refs: list[SourceMilestoneRef] = Field(description="Involved upstream milestones; report_id must match the root binding.")
    check_refs: list[NonEmptyStr] = Field(description="Related checks catalog keys, possibly including pass with pending.")
    decision_record_refs: list[NonEmptyStr] = Field(description="Related decision_records catalog keys.")
    deferred_record_refs: list[NonEmptyStr] = Field(description="Related deferred_records catalog keys, without changing responsible stages.")


class PreparationGap(ContractModel):
    """Material/association gaps found by collection, explicitly distinct from upstream check facts."""

    kind: Literal[
        "missing_verification", "unmatched_verification", "ambiguous_join",
        "missing_component", "unresolved_reference", "other",
    ] = Field(description="Preparation-gap category, not mapped to upstream fail/unknown.")
    source_refs: list[ReportRecordRef] = Field(min_length=1, description="Existing related objects or parent containers; do not invent pointers for missing objects.")
    description: NonEmptyStr = Field(description="What is missing or which records cannot be joined; the stage decides whether to block the call.")


class DatasetContext(ContractModel):
    """Data identity and related checks registered in paper materials."""

    source: ReportRecordRef = Field(description="Original DatasetTraceability object.")
    dataset_id: NonEmptyStr | None = Field(description="Original dataset ID; retain null if unidentified rather than inventing one.")
    dataset: DatasetIdentity = Field(description="Retain original data identity description, without certifying provenance or permission.")
    check_refs: list[NonEmptyStr] = Field(description="checks catalog keys for data-to-paper/repository relationships.")


class PaperContext(ContractModel):
    """Retain paper identity and actual quality-inspection scope; components are defined separately at root."""

    source: ReportRecordRef = Field(description="PaperQualityAnalysis binding object in the full report.")
    paper_id: NonEmptyStr = Field(description="Original paper ID, aligned with input.scope.paper_ids.")
    paper: PaperIdentity = Field(description="Original paper identity and version; the caller resolves actual paper access materials.")
    assessment_scope: NonEmptyStr = Field(description="Original static verification scope, including uncovered scope and execution boundaries.")
    implementation_origin: ImplementationOrigin = Field(description="Original implementation-origin judgment, not reinferred by context.")
    datasets: list[DatasetContext] = Field(description="Related data identities and checks; an empty list does not prove data is unnecessary.")
    check_refs: list[NonEmptyStr] = Field(description="Source reliability and paper-level coverage checks.")


class ComponentStepContext(ContractModel):
    """Unify experiment/evaluation step field names while preserving materials and actual associations."""

    source: ReportRecordRef = Field(description="Original experiment_method or evaluation_method step object.")
    step_id: NonEmptyStr = Field(description="Retain original experiment_step_id or evaluation_step_id.")
    description: NonEmptyStr = Field(description="Original step description, without adding execution actions for this round.")
    experiment_step_refs: list[ComponentRef] = Field(description="Experiment steps linked from an evaluation step; [] for experiment steps, and record a gap when unresolvable.")
    inputs: list[NonEmptyStr] = Field(description="Original experiment_inputs or evaluation_inputs.")
    expected_outputs: list[NonEmptyStr] = Field(description="Original expected outputs, not proof they exist.")
    state_action_pairs: list[StateActionPair] = Field(description="States and actions from source materials, not actual agent trajectory.")
    assumptions: list[NonEmptyStr] = Field(description="Original experiment_assumptions or evaluation_assumptions.")
    missing_information: list[NonEmptyStr] = Field(description="Original material gaps, not interpreted as missing code actions.")
    check_refs: list[NonEmptyStr] = Field(description="Original step checks such as specification/rigor.")


class StatementContext(ContractModel):
    """One side of an inconsistency, preserving the original proposition and separate evidence."""

    source: ReportRecordRef = Field(description="Original left or right object in an inconsistency record.")
    step_id: NonEmptyStr = Field(description="Original step ID within its component.")
    aspect: ExperimentObjects | EvaluationObjects = Field(description="Original statement aspect; do not conflate documentation, mathematics, and implementation.")
    statement: NonEmptyStr = Field(description="Original proposition text.")
    evidence_refs: list[NonEmptyStr] = Field(min_length=1, description="Evidence catalog keys for this side's proposition.")


class InconsistencyContext(ContractModel):
    """Preserve paired conflicting materials instead of only a fail label."""

    source: ReportRecordRef = Field(description="Original inconsistent_experiment_steps or inconsistent_evaluation_steps record.")
    check_name: ExperimentConsistencyCheck | None = Field(description="check_name from the original experiment record; null when absent from evaluation records.")
    left: StatementContext = Field(description="Original left side of the inconsistency.")
    right: StatementContext = Field(description="Original right side of the inconsistency.")
    reason: NonEmptyStr = Field(description="Original inconsistency reason, preserving defect scope.")


class PaperCodeContext(ContractModel):
    """Paper/code materials for one component aspect; check bodies are in the checks catalog."""

    source: ReportRecordRef = Field(description="Complete original entry in paper_code_alignment.checks.")
    step_id: NonEmptyStr | None = Field(description="Original step_id; only null denotes component level, without promoting step checks to component level.")
    aspect: AlignmentAspect = Field(description="Original check aspect.")
    paper_statement: NonEmptyStr | None = Field(description="Original paper proposition; retain null if unlocated.")
    code_observation: NonEmptyStr | None = Field(description="Original code observation; retain null if unlocated.")
    paper_evidence_refs: list[NonEmptyStr] = Field(description="Paper-side evidence, kept separate from code-side evidence.")
    code_evidence_refs: list[NonEmptyStr] = Field(description="Code-side evidence.")
    check_ref: NonEmptyStr = Field(description="checks catalog key corresponding to the original assessment.")


class ComponentContext(ContractModel):
    """Projection of an original experiment or evaluation; do not embed a second CheckResult."""

    source: ReportRecordRef = Field(description="Original ExperimentSpec or EvaluationDesign object.")
    component: ComponentRef = Field(description="Component identity; step_id must be null here.")
    description: NonEmptyStr = Field(description="Original component description and local objective.")
    experiment_refs: list[ComponentRef] = Field(description="Original experimental components linked by an evaluation; [] for experimental components.")
    steps: list[ComponentStepContext] = Field(description="Original method steps and dependencies required by selected components, in original order.")
    paper_code_alignment: list[PaperCodeContext] = Field(description="Related paper/code materials from both sides without duplicating assessment.")
    inconsistencies: list[InconsistencyContext] = Field(description="Original inconsistency records, including documentation and implementation scope limitations.")
    check_refs: list[NonEmptyStr] = Field(description="Component-level checks and related experiment_evaluation_alignments checks.")
    concern_refs: list[NonEmptyStr] = Field(description="concerns catalog keys affecting this component.")


class MilestoneInputContext(ContractModel):
    """Preserve original input bindings, replacing inline evidence with catalog references."""

    source: ReportRecordRef = Field(description="Original milestone.inputs entry.")
    description: NonEmptyStr = Field(description="Original input description.")
    origin: Literal["provided", "milestone_output", "unknown"] = Field(description="Original input origin; do not treat unknown as provided.")
    upstream_output: MilestoneArtifactRef | None = Field(description="Original upstream artifact reference, resolved within its sequence.")
    component_refs: list[ComponentRef] = Field(description="Original related component references.")
    evidence_refs: list[NonEmptyStr] = Field(description="Evidence catalog keys for input materials.")


class TaskArtifactContext(ContractModel):
    """Output required by the original candidate; does not imply an existing file."""

    source: ReportRecordRef = Field(description="Original milestone.expected_outputs entry.")
    artifact_id: NonEmptyStr = Field(description="artifact_id within the owning original milestone.")
    kind: ArtifactKind = Field(description="Retain original artifact kind.")
    description: NonEmptyStr = Field(description="Original artifact contents and boundaries.")
    required_for_acceptance: bool = Field(description="Original acceptance necessity, unchanged by context trimming.")
    component_refs: list[ComponentRef] = Field(description="Original related component references.")
    evidence_refs: list[NonEmptyStr] = Field(description="Evidence catalog keys supporting the original artifact idea.")


class OracleContext(ContractModel):
    """Original candidate oracle's technical basis and limitations, not proven suitable for actual grading."""

    source: ReportRecordRef = Field(description="Original verification.oracle_candidates entry.")
    oracle_id: NonEmptyStr = Field(description="oracle_id in the owning original milestone.")
    kind: OracleKind = Field(description="Original correctness-basis kind.")
    description: NonEmptyStr = Field(description="Original candidate basis and applicable targets.")
    limitations: list[NonEmptyStr] = Field(description="Preserve complete limitations; do not elevate state consistency into proof of mathematical optimality.")
    evidence_refs: list[NonEmptyStr] = Field(description="Original oracle supporting evidence.")


class VerificationContext(ContractModel):
    """Grading materials for one MilestoneContext; construction and grading sources remain separate."""

    source: ReportRecordRef = Field(description="Original scoring object for the corresponding milestone in task_verification.")
    target_artifact_ids: list[NonEmptyStr] = Field(description="Original target artifact IDs of the milestone.")
    proposed_grading_mode: GradingMode | None = Field(description="Original proposed grading mode; null does not automatically become hard.")
    oracle_candidates: list[OracleContext] = Field(description="Original candidate bases and limitations.")
    hard_verification_ideas: list[NonEmptyStr] = Field(description="Original hard-verification ideas, not an implemented verifier.")
    llm_judge_criteria: list[NonEmptyStr] = Field(description="Original LLM judge criteria; [] is allowed for hard mode.")
    hybrid_aggregation_idea: NonEmptyStr | None = Field(description="Original hybrid aggregation idea; retain null if inapplicable or undetermined.")
    hidden_test_ideas: list[NonEmptyStr] = Field(description="Original hidden-test ideas and applicable conditions.")
    check_refs: list[NonEmptyStr] = Field(description="Original per-milestone verification checks, including optional checks.")


class MilestoneContext(ContractModel):
    """Join of original milestone plan and verification, not rewritten as a final MilestonePlan."""

    source: ReportRecordRef = Field(description="Original milestone object in the construction candidate.")
    milestone_id: NonEmptyStr = Field(description="Original milestone_id, resolved within the parent sequence.")
    objective: NonEmptyStr = Field(description="Original step objective.")
    component_refs: list[ComponentRef] = Field(description="Original component/step references.")
    depends_on: list[NonEmptyStr] = Field(description="Original dependencies, which must retain resolvable targets in the parent sequence.")
    inputs: list[MilestoneInputContext] = Field(description="Original inputs and actual artifact dependencies.")
    expected_outputs: list[TaskArtifactContext] = Field(description="Original expected artifact definitions.")
    editable_targets: list[NonEmptyStr] = Field(description="Original proposed editable scope, excluding protected answers.")
    verification: VerificationContext | None = Field(description="Grading materials joined by ID; if missing, explicitly use null and record a gap.")
    check_refs: list[NonEmptyStr] = Field(description="Construction checks for this step; grading checks are referenced in verification.")
    concern_refs: list[NonEmptyStr] = Field(description="concerns catalog keys related to this step.")


class VariantContext(ContractModel):
    """Preserve original variant ideas and constraints without generating or executing variants."""

    source: ReportRecordRef = Field(description="Original candidate variant_probes entry.")
    variant_id: NonEmptyStr = Field(description="Original variant ID.")
    axis: VariationAxis = Field(description="Original variant axis; it does not automatically prove increased difficulty.")
    milestone_ids: list[NonEmptyStr] = Field(description="Milestone IDs affected by the variant in the owning original sequence.")
    proposed_change: NonEmptyStr = Field(description="Original proposed change.")
    expected_agent_work: NonEmptyStr = Field(description="Original expected work, not a measured agent difficulty.")
    validity_requirements: list[NonEmptyStr] = Field(description="Original validity conditions and scope/budget requirements to preserve.")
    verification_idea: NonEmptyStr | None = Field(description="Original verification idea, without adopting unverified numerical thresholds.")
    feasibility_check_ref: NonEmptyStr = Field(description="checks catalog key corresponding to original feasibility.")


class SequenceContext(ContractModel):
    """Complete planning skeleton for one selected candidate; shared grading conditions are at sequence level.

    Do not create a separate VerifySequenceContext parallel to milestones. verification_source
    locates original sequence-level grading; each milestone.verification locates its original
    per-step grading. Missing sequence-level grading or decision must be null and recorded
    in preparation_gaps.
    """

    source: ReportRecordRef = Field(description="Original object in sequential_milestone_candidates.")
    sequence_id: NonEmptyStr = Field(description="Retain the upstream candidate ID, not a new final-plan ID.")
    objective: NonEmptyStr = Field(description="Original sequence objective, not expanded or narrowed by trimming.")
    component_refs: list[ComponentRef] = Field(description="Original related component references.")
    milestones: list[MilestoneContext] = Field(description="Original steps and joined grading materials, preserving dependencies and order.")
    final_outputs: list[MilestoneArtifactRef] = Field(description="Original final artifacts, resolved within this sequence.")
    completion_criteria: list[NonEmptyStr] = Field(description="Original overall acceptance criteria, including local objective restrictions.")
    variant_probes: list[VariantContext] = Field(description="Relevant original variants retained here; obligations of omitted variants must not also be lost.")
    verification_source: ReportRecordRef | None = Field(description="Original sequence-level TaskVerificationPotential; null if missing.")
    protected_artifacts: list[NonEmptyStr] = Field(description="Original shared protected-material requirements, without claiming isolation is implemented.")
    randomness_controls: list[NonEmptyStr] = Field(description="Original shared randomness-control ideas, without claiming measured stability.")
    decision_source: ReportRecordRef | None = Field(description="Original SequenceDecision object; null if missing.")
    upstream_decision: TriageDecision | None = Field(description="Original sequence decision, separate from the overall report decision; do not fill missing values with allow.")
    check_refs: list[NonEmptyStr] = Field(description="Sequence construction and shared verification checks.")
    concern_refs: list[NonEmptyStr] = Field(description="concerns catalog keys affecting this candidate.")


class ExecutionRequirementContext(ContractModel):
    """Evidence-referenced projection of ExecutionRequirement, preserving requirement semantics."""

    source: ReportRecordRef = Field(description="Original object in execution.requirements.")
    requirement_id: NonEmptyStr = Field(description="Original requirement ID.")
    kind: Literal["hardware", "physical_process", "credential", "network", "external_service", "other"] = Field(description="Original execution requirement kind.")
    phase: ExecutionPhase = Field(description="Original applicable phase.")
    description: NonEmptyStr = Field(description="Original requirement description.")
    necessity: Literal["required", "optional", "unknown"] = Field(description="Original necessity; unknown must not be treated as optional.")
    component_refs: list[ComponentRef] = Field(description="Original related component references.")
    evidence_refs: list[NonEmptyStr] = Field(description="Evidence catalog keys supporting the original requirement.")


class MaterialRequirementContext(ContractModel):
    """MaterialRequirement projection; technical availability does not mean licensing is resolved."""

    source: ReportRecordRef = Field(description="Original object in materials.requirements.")
    material_id: NonEmptyStr = Field(description="Original material ID.")
    kind: MaterialKind = Field(description="Original material kind.")
    name: NonEmptyStr = Field(description="Original material name.")
    dataset_id: NonEmptyStr | None = Field(description="Original dataset ID; do not invent if unknown.")
    version_requirement: NonEmptyStr | None = Field(description="Original version requirement.")
    required_phases: list[ExecutionPhase] = Field(description="Original applicable phase.")
    acquisition_method: NonEmptyStr | None = Field(description="Original acquisition method, not conflated with runtime network/login requirements.")
    availability: Literal["available", "unavailable", "unknown"] = Field(description="Original availability judgment.")
    component_refs: list[ComponentRef] = Field(description="Original related component references.")
    missing_information: list[NonEmptyStr] = Field(description="Original material gaps and unconfirmed conditions.")
    evidence_refs: list[NonEmptyStr] = Field(description="Evidence catalog keys supporting the original material.")


class ResourceEstimateContext(ContractModel):
    """Original static estimate; context does not accumulate wall time across stages or alternatives."""

    source: ReportRecordRef = Field(description="Original object in execution.resource_estimates.")
    phase: ExecutionPhase = Field(description="Original applicable phase.")
    resource: Literal["cpu_cores", "memory", "disk", "wall_time"] = Field(description="Original resource kind.")
    unit: Literal["cores", "GiB", "seconds"] = Field(description="Original resource unit; semantic validation checks its match with resource.")
    lower_bound: float | None = Field(ge=0, allow_inf_nan=False, description="Original valid lower bound; null is not zero, and serial total time does not automatically become a concurrency lower bound.")
    upper_bound: float | None = Field(ge=0, allow_inf_nan=False, description="Original valid upper bound; null is not infinity, and an upper bound above budget does not prove a necessary overrun.")
    basis: NonEmptyStr = Field(description="Fully preserve original estimation basis, scheduling, and hardware conditions.")
    component_refs: list[ComponentRef] = Field(description="Original related component references.")
    evidence_refs: list[NonEmptyStr] = Field(description="Evidence catalog keys supporting the original estimate.")


class ExecutionContext(ContractModel):
    """Requirements and estimates are centralized; constraints and actual budget come from input and resolved materials."""

    requirements: list[ExecutionRequirementContext] = Field(description="Relevant original execution requirements.")
    materials: list[MaterialRequirementContext] = Field(description="Relevant original material requirements, preserving unknown dependencies.")
    resource_estimates: list[ResourceEstimateContext] = Field(description="Original per-stage estimates, not aggregated into an unsupported total duration.")
    check_refs: list[NonEmptyStr] = Field(description="Execution, material feasibility, and related global coverage checks.")
    concern_refs: list[NonEmptyStr] = Field(description="Related execution, resource, dependency, licensing, and other concerns.")


class PlanningRequirementsContext(ContractModel):
    """Extract upstream construction/grading requirements without embedding the entire TriagePolicy.

    Retain only specific requirements planning must still consider, not all admission
    routing rules. If this stage explicitly uses different requirements, the caller supplies
    and explains them; the agent does not remove requirements on its own.
    """

    source: ReportRecordRef = Field(description="Original triage_input.policy.suitability object.")
    allowed_grading_modes: list[GradingMode] = Field(min_length=1, description="Original task_verification.milestones.allowed_grading_modes.")
    min_milestones: int = Field(ge=1, description="Original task_construction.min_milestones.")
    allowed_variant_axes: list[VariationAxis] = Field(min_length=1, description="Original task_construction.variants.allowed_axes.")
    variants_required: bool = Field(description="Original variant_potential.required; false does not delete facts or pending checks about existing variants.")
    min_feasible_variants: int = Field(ge=1, description="Original variants.min_feasible_variants; a mandatory count only when variants_required=true.")


class TriageContext(ContractModel):
    """Context produced by collection and supplied to the agent independently of ReproducibilityInput.

    All catalogs must be explicit, including empty lists; model parsing does not prove
    material coverage complete. The original report remains the basis for reference
    validation; this view cannot itself be revalidated as a TriageReport. This initial
    version preserves selected original text and includes no trimming algorithm or
    cross-field validators.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    input_id: NonEmptyStr = Field(description="Exactly matches this ReproducibilityInput.input_id.")
    upstream_triage: TriageReportRef = Field(description="Same fixed report binding as input, for source-version verification when saving this view independently.")
    papers: list[PaperContext] = Field(description="Related paper identities, verification scope, and source checks.")
    components: list[ComponentContext] = Field(description="Related experiments/evaluations and necessary steps; each component is defined once.")
    sequences: list[SequenceContext] = Field(description="Joined results for explicitly selected candidates; [] does not mean automatically select all.")
    checks: list[CheckContext] = Field(description="Unique original check-body catalog, excluding pseudo-checks inferred by the evaluator.")
    decision_records: list[DecisionRecordContext] = Field(description="Catalog of related original admission reasons, including evaluator-only coverage gaps.")
    deferred_records: list[DeferredRecordContext] = Field(description="Catalog of related original handoff records, preserving responsible stages and required evidence.")
    concerns: list[ConcernContext] = Field(description="References grouped by scope/category without creating new factual judgments or repair conclusions.")
    execution: ExecutionContext = Field(description="Related execution requirements, materials, and static resource estimates.")
    planning_requirements: PlanningRequirementsContext = Field(description="Upstream construction and grading requirements still needing consideration.")
    evidence: list[EvidenceContext] = Field(description="Evidence-body catalog and original locations; all evidence_refs resolve here.")
    preparation_gaps: list[PreparationGap] = Field(description="Collection missing-material/association issues; explicitly [] when no gaps.")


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