"""Deterministic policy evaluation for one workflow-scope triage.


Inputs are objects already structurally and semantically validated for analysis, plus the fixed budget resolved by the stage.
This module does not call LLMs, read/write files, rerun upstream screening, modify analyses, or assemble reports.

Admission follows actual CheckRule and policy parameters, consistent with the existing report validator:
At each level reject > review > allow; evaluate alternatives separately, without letting one failed option directly reject others.
The current contract has no borderline/defer decision enum; defer means preserve unknown and
create DeferredCheck. TriagePolicy comments about another top-level aggregation have not yielded
corresponding fields/validators and cannot override explicit CheckRule.on_fail/on_unknown.

Budgets use the pure Python ResolvedBudget / ResourceLimit adapter below, without adding a JSON
contract or specifying budgets.yaml layout. The stage passes
resolved stages, resources, and units from collection.budget_profile after normalization; no default thresholds or unlimited budgets are provided.
Each limit caps the entire selected scope within one phase, not a sum across phases.

The call integrates with the TriageEvaluator Protocol in validation/run.py:
    evaluate = functools.partial(evaluate_triage, budget=resolved_budget)
    evaluation = evaluate(
        triage_input=prepared.triage_input,
        quality_analyses=quality_analyses,
        suitability_analysis=suitability_analysis,
    )
The stage then assembles TriageReport from the five returned fields; report_id, created_at, and
root reason_summary are supplied by the stage. evaluate can be injected into final report validation.

Deterministic-check limits: natural-language scope, hardware comparability, and semantic duplication of variants still require
evidence-backed analysis. Variant counting merges only proposed_change text identically normalized for the same objective;
it cannot identify every paraphrase. Code does not rejudge GPU, physical experiments, or licenses using keywords.
"""

from __future__ import annotations

import math
import unicodedata
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar, cast

from pydantic import BaseModel

from src.contracts.models.quality_suitability_triage.ALE_suitability import (
    ExecutionPhase,
    SequentialMilestonesCandidate,
    SuitabilityAnalysis,
    TaskVerificationPotential,
)
from src.contracts.models.quality_suitability_triage.common import (
    BlockingAction,
    CheckResult,
    CheckRule,
    DeferredCheck,
    TriageDecision,
)
from src.contracts.models.quality_suitability_triage.quality_policy import (
    QUALITY_CHECK_PATHS,
)
from src.contracts.models.quality_suitability_triage.report import (
    DecisionReason,
    PaperQualityAnalysis,
    SequenceDecision,
)
from src.contracts.models.quality_suitability_triage.suitability_policy import (
    SUITABILITY_CHECK_PATHS,
)
from src.contracts.models.quality_suitability_triage.triage import TriageInput
from src.contracts.validation.quality_suitability_triage.common import (
    TriageSemanticError,
)


ResourceName = Literal["cpu_cores", "memory", "disk", "wall_time"]
_RESOURCE_UNITS = {
    "cpu_cores": "cores", "memory": "GiB", "disk": "GiB", "wall_time": "seconds",
}


@dataclass(frozen=True)
class ResourceLimit:
    """Scope total/peak limit for one stage; units must match ResourceEstimate.

    cpu_cores: cores；memory/disk: GiB；wall_time: seconds。
    The stage normalizes configuration units and checks hardware and scope comparability of estimates and budgets.
    Do not sum memory peaks across stages or convert hardware runtimes without evidence here.
    """

    phase: ExecutionPhase
    resource: ResourceName
    unit: str
    maximum: float

    def __post_init__(self) -> None:
        if self.phase not in {"setup", "experiment", "grading"}:
            raise ValueError(f"Unknown budget phase: {self.phase!r}")
        if self.resource not in _RESOURCE_UNITS or self.unit != _RESOURCE_UNITS[self.resource]:
            raise ValueError(f"Invalid budget resource/unit: {self.resource!r}/{self.unit!r}")
        if (isinstance(self.maximum, bool) or not isinstance(self.maximum, (int, float))
                or not math.isfinite(self.maximum) or self.maximum < 0):
            raise ValueError("A budget maximum must be a finite, non-negative number.")


@dataclass(frozen=True)
class ResolvedBudget:
    """Runtime adapter value for the actual pinned budget, not a new model output.

    profile_ref must equal TriageInput.policy.budget_profile_ref.
    limits covers stages/resources the profile declares for evaluation; the stage selects applicable configuration scope.
    Only one limit per phase/resource is allowed; an empty configuration does not imply unlimited budget.
    """

    profile_ref: str
    limits: tuple[ResourceLimit, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.profile_ref, str) or not self.profile_ref.strip():
            raise ValueError("ResolvedBudget.profile_ref must be non-empty.")
        object.__setattr__(self, "limits", tuple(self.limits))
        if not self.limits or not all(isinstance(item, ResourceLimit) for item in self.limits):
            raise ValueError("ResolvedBudget requires non-empty ResourceLimit records.")
        keys = [(item.phase, item.resource) for item in self.limits]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate phase/resource in resolved budget.")


@dataclass(frozen=True)
class TriageEvaluationResult:
    """Implement the five-field validation.report.TriageEvaluation interface."""

    sequence_decisions: tuple[SequenceDecision, ...]
    viable_sequence_ids: tuple[str, ...]
    decision: TriageDecision
    decision_reasons: tuple[DecisionReason, ...]
    deferred_checks: tuple[DeferredCheck, ...]


@dataclass(frozen=True)
class _Target:
    path: str
    rule: CheckRule
    check: CheckResult
    paper_id: str | None
    sequence_id: str | None
    object_ids: tuple[str, ...]


def _field(root: BaseModel, path: str) -> Any:
    value: object = root
    for name in path.split("."):
        if not isinstance(value, BaseModel) or name not in type(value).model_fields:
            raise TypeError(f"Invalid declared contract mapping: {path!r}")
        value = getattr(value, name)
    return value


def _expand(root: BaseModel, path: str) -> Iterator[tuple[CheckResult, tuple[BaseModel, ...]]]:
    """Expand only code-declared mappings; do not execute strings from input."""
    states = [(root, ())]
    for token in path.split("."):
        repeated = token.endswith("[*]")
        name = token[:-3] if repeated else token
        next_states = []
        for value, owners in states:
            child = _field(value, name)
            if repeated:
                next_states.extend((item, (*owners, item)) for item in child)
            else:
                next_states.append((child, owners))
        states = next_states
    for value, owners in states:
        if not isinstance(value, CheckResult):
            raise TypeError(f"Expected CheckResult at {path!r}")
        yield value, owners


def _quality_ids(path: str, owners: tuple[BaseModel, ...], paper_id: str) -> tuple[str, ...]:
    if not owners:
        return (paper_id,)
    item = owners[-1]
    if path.startswith("source_reliability.source_traceability.datasets."):
        return (getattr(item, "dataset_id"),) if getattr(item, "dataset_id") is not None else ()
    if path == "experiment_evaluation_alignments":
        return getattr(item, "experiment_id"), getattr(item, "evaluation_id")
    if path == "paper_code_alignment.checks":
        return ((getattr(item, "component_id"),) if getattr(item, "step_id") is None
                else (getattr(item, "component_id"), getattr(item, "step_id")))
    if path.startswith("experiments."):
        return (getattr(item, "experiment_step_id" if ".experiment_method." in path else "experiment_id"),)
    if path.startswith("evaluations."):
        return (getattr(item, "evaluation_step_id" if ".evaluation_method." in path else "evaluation_id"),)
    raise TypeError(f"Missing quality object-address mapping: {path!r}")


def _targets(
    triage_input: TriageInput,
    quality_analyses: Sequence[PaperQualityAnalysis],
    suitability: SuitabilityAnalysis,
) -> Iterator[_Target]:
    for binding in quality_analyses:
        for path, result_path in QUALITY_CHECK_PATHS.items():
            rule = _field(triage_input.policy.quality, path)
            if not isinstance(rule, CheckRule):
                raise TypeError(f"Expected CheckRule at quality.{path}")
            for check, owners in _expand(binding.analysis, result_path):
                yield _Target(
                    f"quality.{path}", rule, check, binding.paper_id, None,
                    _quality_ids(path, owners, binding.paper_id),
                )
    for path, result_path in SUITABILITY_CHECK_PATHS.items():
        rule = _field(triage_input.policy.suitability, path)
        if not isinstance(rule, CheckRule):
            raise TypeError(f"Expected CheckRule at suitability.{path}")
        for check, owners in _expand(suitability, result_path):
            sequence_id = getattr(owners[0], "sequence_id") if owners else None
            if not owners:
                ids = (triage_input.scope.scope_id,)
            elif path.startswith("task_construction.variants."):
                ids = (getattr(owners[-1], "variant_id"),)
            elif ".milestones." in path:
                ids = (getattr(owners[-1], "milestone_id"),)
            else:
                ids = (cast(str, sequence_id),)
            yield _Target(f"suitability.{path}", rule, check, None, sequence_id, ids)


def _decision(reasons: Sequence[DecisionReason]) -> TriageDecision:
    actions = {item.action for item in reasons}
    return "reject" if "reject" in actions else "review" if "review" in actions else "allow"


@dataclass
class _Evaluation:
    triage_input: TriageInput
    deferred: list[DeferredCheck] = field(default_factory=list)
    _deferred_keys: set[str] = field(default_factory=set)

    def reason(
        self, reasons: list[DecisionReason], path: str, text: str,
        *, ids: tuple[str, ...] = (), paper_id: str | None = None,
        action: BlockingAction | None = None,
    ) -> None:
        effective_action = self.triage_input.policy.on_incomplete if action is None else action
        if effective_action == "none":
            return
        reasons.append(DecisionReason(
            policy_path=path, paper_id=paper_id, object_ids=list(ids),
            action=effective_action,
            reason=text,
        ))

    def apply(self, target: _Target, reasons: list[DecisionReason], *, observations_only: bool = False) -> None:
        rule, check = target.rule, target.check
        if not target.object_ids:
            # Quality scope checks record unregistered data materials; do not invent dataset_id.
            return
        if check.status == "unknown" and rule.on_unknown == "defer":
            # Deferral is a handoff record; retain explicitly configured followup checks for nonmandatory items too.
            if rule.defer_to is None or not check.pending_checks:
                raise TriageSemanticError([f"{target.path}: defer requires a stage and explicit pending checks"])
            record = DeferredCheck(
                scope_id=self.triage_input.scope.scope_id, check_path=target.path,
                paper_id=target.paper_id, object_ids=list(target.object_ids),
                responsible_stage=rule.defer_to,
                reason=f"{check.scope}: {check.reason}",
                required_evidence=list(dict.fromkeys(check.pending_checks)),
            )
            key = record.model_dump_json()
            if key not in self._deferred_keys:
                self._deferred_keys.add(key)
                self.deferred.append(record)
            return
        if not rule.required:
            return
        if observations_only:
            # Variant probes are alternatives; unavailable options do not individually reject already sufficient feasible variants.
            return
        action: BlockingAction | None = None
        if check.status == "fail":
            action = rule.on_fail
        elif check.status == "unknown":
            action = "review"
        elif check.status == "not_applicable" and not rule.allow_not_applicable:
            action = self.triage_input.policy.on_incomplete
        if action is not None:
            self.reason(
                reasons, target.path, f"{check.status}: {check.scope}: {check.reason}",
                ids=target.object_ids, paper_id=target.paper_id, action=action,
            )


T = TypeVar("T")


def _index(items: Sequence[T], id_field: str, label: str) -> dict[str, T]:
    result = {}
    for item in items:
        key = getattr(item, id_field)
        if key in result:
            raise TriageSemanticError([f"{label}: duplicate {id_field}={key!r}"])
        result[key] = item
    return result


def _quality_requirements(
    state: _Evaluation, bindings: dict[str, PaperQualityAnalysis], reasons: list[DecisionReason],
) -> None:
    policy = state.triage_input.policy.quality
    for paper_id in state.triage_input.scope.paper_ids:
        binding = bindings.get(paper_id)
        if binding is None:
            state.reason(reasons, "on_incomplete", "The selected paper has no quality analysis.", paper_id=paper_id)
            continue
        analysis = binding.analysis
        for field_name, minimum in (("experiments", policy.min_experiments), ("evaluations", policy.min_evaluations)):
            found = len(getattr(analysis, field_name))
            if found < minimum:
                state.reason(
                    reasons, f"quality.min_{field_name}", f"Found {found}; at least {minimum} required for this paper.",
                    paper_id=paper_id, ids=(paper_id,),
                )
        source = analysis.source_reliability
        origin_policy = policy.source_reliability
        if (origin_policy.implementation_origin_check.required and source.implementation_origin != "unknown"
                and source.implementation_origin not in origin_policy.allowed_implementation_origins):
            state.reason(
                reasons, "quality.source_reliability.allowed_implementation_origins",
                f"Confirmed implementation origin {source.implementation_origin!r} is not allowed.",
                paper_id=paper_id, ids=(paper_id,), action=origin_policy.on_disallowed_origin,
            )
        if any(item.dataset_id is None for item in source.source_traceability.datasets):
            state.reason(
                reasons, "on_incomplete", "Quality analysis reports dataset material without a registered dataset_id.",
                paper_id=paper_id, ids=(paper_id,),
            )
        for experiment in analysis.experiments:
            if policy.experiments.experiment_method.specification_check.required and not experiment.experiment_method:
                state.reason(reasons, "on_incomplete", "Required experiment-step checks have no reported steps.",
                             paper_id=paper_id, ids=(experiment.experiment_id,))
        step_policy = policy.evaluations.evaluation_method
        for evaluation in analysis.evaluations:
            if (step_policy.specification_check.required or step_policy.evaluation_step_rigor.required) and not evaluation.evaluation_method:
                state.reason(reasons, "on_incomplete", "Required evaluation-step checks have no reported steps.",
                             paper_id=paper_id, ids=(evaluation.evaluation_id,))
        if policy.experiment_evaluation_alignments.required:
            pairs = {(item.experiment_id, item.evaluation_id) for item in analysis.experiment_evaluation_alignments}
            linked_experiments = set()
            for evaluation in analysis.evaluations:
                for experiment_id in evaluation.experiment_ids:
                    linked_experiments.add(experiment_id)
                    if (experiment_id, evaluation.evaluation_id) not in pairs:
                        state.reason(reasons, "on_incomplete", "A declared experiment/evaluation relation has no alignment check.",
                                     paper_id=paper_id, ids=(experiment_id, evaluation.evaluation_id))
            for experiment in analysis.experiments:
                if experiment.experiment_id not in linked_experiments:
                    state.reason(reasons, "on_incomplete", "An in-scope experiment has no associated evaluation.",
                                 paper_id=paper_id, ids=(experiment.experiment_id,))
        if policy.paper_code_alignment.checks.required:
            # Required aspects demand component-level checks; a single step check does not imply whole-component coverage.
            covered = {(item.component_kind, item.component_id, item.aspect)
                       for item in analysis.paper_code_alignment.checks if item.step_id is None}
            for kind, components in (("experiment", analysis.experiments), ("evaluation", analysis.evaluations)):
                aspects = getattr(policy.paper_code_alignment.required_aspects, kind)
                for component in components:
                    component_id = getattr(component, f"{kind}_id")
                    missing = [aspect for aspect in aspects if (kind, component_id, aspect) not in covered]
                    if missing:
                        state.reason(
                            reasons, f"quality.paper_code_alignment.required_aspects.{kind}",
                            f"Missing component-level paper/code checks for aspects: {missing!r}.",
                            paper_id=paper_id, ids=(component_id,),
                        )


def _normalise(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _count_variants(sequence: SequentialMilestonesCandidate, allowed_axes: Sequence[str]) -> int:
    seen = set()
    milestones = {item.milestone_id for item in sequence.milestones}
    for probe in sequence.variant_probes:
        if (probe.axis not in allowed_axes or probe.feasibility.status != "pass"
                or not probe.milestone_ids or not set(probe.milestone_ids) <= milestones
                or not probe.verification_idea or not probe.verification_idea.strip()
                or not probe.proposed_change.strip() or not probe.expected_agent_work.strip()):
            continue
        # Changing an ID, axis label, or validation wording must not count the same change twice.
        seen.add((tuple(sorted(probe.milestone_ids)), _normalise(probe.proposed_change)))
    return len(seen)


def _sequence_requirements(
    state: _Evaluation, sequence: SequentialMilestonesCandidate,
    verification: TaskVerificationPotential | None, reasons: list[DecisionReason],
) -> bool:
    """Apply count and coverage requirements; return whether a definite structural coverage gap exists."""
    construction = state.triage_input.policy.suitability.task_construction
    sid = sequence.sequence_id
    incomplete = False
    if len(sequence.milestones) < construction.min_milestones:
        state.reason(reasons, "suitability.task_construction.min_milestones",
                     f"Found {len(sequence.milestones)} milestones; at least {construction.min_milestones} required.", ids=(sid,))
        incomplete = True
    if construction.sequence_boundary_clarity.required:
        for name in ("final_outputs", "completion_criteria"):
            if not getattr(sequence, name):
                state.reason(reasons, "on_incomplete", f"The candidate has no {name}.", ids=(sid,))
                incomplete = True
    if construction.variant_potential.required:
        count = _count_variants(sequence, construction.variants.allowed_axes)
        minimum = construction.variants.min_feasible_variants
        if count < minimum:
            state.reason(reasons, "suitability.task_construction.variants.min_feasible_variants",
                         f"Found {count} distinct, allowed probes with feasibility=pass; at least {minimum} required.", ids=(sid,))
            incomplete = True
    if verification is None:
        state.reason(reasons, "on_incomplete", "The candidate has no task_verification record.", ids=(sid,))
        return True
    milestone_map = _index(sequence.milestones, "milestone_id", f"sequence[{sid}].milestones")
    grading_map = _index(verification.milestones, "milestone_id", f"verification[{sid}].milestones")
    extra = sorted(set(grading_map) - set(milestone_map))
    if extra:
        raise TriageSemanticError([f"verification[{sid}]: unknown milestone IDs {extra!r}"])
    final_ids: dict[str, set[str]] = defaultdict(set)
    for ref in sequence.final_outputs:
        final_ids[ref.milestone_id].add(ref.artifact_id)
    for milestone in sequence.milestones:
        mid = milestone.milestone_id
        record = grading_map.get(mid)
        if record is None:
            state.reason(reasons, "on_incomplete", "This milestone has no grading analysis.", ids=(mid,))
            incomplete = True
            continue
        outputs = {item.artifact_id for item in milestone.expected_outputs}
        targets = set(record.target_artifact_ids)
        if targets - outputs:
            raise TriageSemanticError([f"verification[{sid}][{mid}]: grading targets refer to unknown outputs"])
        required = {item.artifact_id for item in milestone.expected_outputs if item.required_for_acceptance}
        required.update(final_ids[mid])
        missing = sorted(required - targets)
        if not targets or missing:
            state.reason(reasons, "on_incomplete",
                         f"Grading-output coverage is incomplete; missing required/final outputs {missing!r}; targets={sorted(targets)!r}.", ids=(mid,))
            incomplete = True
        mode_policy = state.triage_input.policy.suitability.task_verification.milestones
        if (mode_policy.grading_mode_compatibility.required and record.proposed_grading_mode is not None
                and record.proposed_grading_mode not in mode_policy.allowed_grading_modes):
            state.reason(reasons, "suitability.task_verification.milestones.allowed_grading_modes",
                         f"Grading mode {record.proposed_grading_mode!r} is not allowed.", ids=(mid,),
                         action=mode_policy.grading_mode_compatibility.on_fail)
    return incomplete


def _budget_guard(
    state: _Evaluation, analysis: SuitabilityAnalysis, budget: ResolvedBudget,
    reasons: list[DecisionReason],
) -> None:
    """Check computable budget information without fabricating CheckResult or unsupported rule paths.

    lower_bound > maximum definitively exceeds the limit; if analysis still claims pass/unknown/N/A,
    require correction and raise a semantic error rather than allowing deferral. fail still follows the original CheckRule.
    An upper_bound above the limit only means the interval has not established feasibility, not inevitable overrun.

    pass requires a whole-phase/scope upper bound for every budget; missing, threshold-crossing, or component-only estimates
    are numerical coverage gaps under on_incomplete. unknown may be deferred under policy; do not fabricate estimates.
    component_refs=[] declares in this adapter that the estimate covers the corresponding phase of the whole scope;
    the stage/agent must state this convention. Component estimates can identify individual overruns, not prove total usage.
    """
    if budget.profile_ref != state.triage_input.policy.budget_profile_ref:
        raise ValueError("Resolved budget does not match policy.budget_profile_ref.")
    rule = state.triage_input.policy.suitability.execution.resource_feasibility
    if not rule.required:
        return
    limits = {(item.phase, item.resource): item for item in budget.limits}
    grouped = defaultdict(list)
    exceeded = []
    uncovered = []
    for estimate in analysis.execution.resource_estimates:
        key = estimate.phase, estimate.resource
        if estimate.unit != _RESOURCE_UNITS[estimate.resource]:
            raise TriageSemanticError([f"execution.resource_estimates: invalid unit for {estimate.resource}"])
        if (estimate.lower_bound is not None and estimate.upper_bound is not None
                and estimate.lower_bound > estimate.upper_bound):
            raise TriageSemanticError(["execution.resource_estimates: lower_bound exceeds upper_bound"])
        grouped[key].append(estimate)
        limit = limits.get(key)
        if limit is None:
            uncovered.append(f"no configured upper limit for {key!r}")
        elif estimate.lower_bound is not None and estimate.lower_bound > limit.maximum:
            exceeded.append(f"{key!r}: lower bound {estimate.lower_bound} > {limit.maximum} {limit.unit}")
    check = analysis.execution.resource_feasibility
    if exceeded and check.status != "fail":
        raise TriageSemanticError([
            "execution.resource_feasibility: numerical lower bounds prove an overrun; "
            f"status={check.status!r} must be corrected instead of deferred: " + "; ".join(exceeded)
        ])
    if check.status != "pass":
        return
    for key, limit in limits.items():
        whole_scope = [item for item in grouped[key] if not item.component_refs]
        if not whole_scope:
            uncovered.append(f"no whole-scope estimate for {key!r}")
        elif any(item.upper_bound is None or item.upper_bound > limit.maximum for item in whole_scope):
            uncovered.append(f"whole-scope upper bound for {key!r} is unknown or exceeds {limit.maximum} {limit.unit}")
    if uncovered:
        state.reason(reasons, "on_incomplete", "Budget feasibility lacks sufficient numerical coverage: "
                     + "; ".join(dict.fromkeys(uncovered)), ids=(state.triage_input.scope.scope_id,))


def evaluate_triage(
    *,
    triage_input: TriageInput,
    quality_analyses: Sequence[PaperQualityAnalysis],
    suitability_analysis: SuitabilityAnalysis,
    budget: ResolvedBudget,
) -> TriageEvaluationResult:
    """Apply this policy and return five decision fields for the report validator.

    quality_analyses binds by paper_id; a paper analysis may be honestly missing and follows on_incomplete.
    task_verification joins by sequence_id/milestone_id, not list position.
    Detected duplicate IDs, out-of-scope identities, and numerical contradictions remain errors, not ordinary review/reject.
    Pre-call validation performs complete structure, evidence, reference, and CheckRule consistency checks.

    Apply parameterized count/coverage limits independently; disabling a CheckRule does not disable scope and core-output
    coverage requirements. Minimum variants count applies only when variant_potential.required.
    Ordinary pending_checks do not automatically trigger deferral; all original inputs remain unchanged.
    """
    if not isinstance(budget, ResolvedBudget):
        raise TypeError("budget must be a ResolvedBudget loaded for this input.")
    if budget.profile_ref != triage_input.policy.budget_profile_ref:
        raise ValueError("Resolved budget does not match policy.budget_profile_ref.")
    scope = triage_input.scope
    if suitability_analysis.scope_id != scope.scope_id:
        raise TriageSemanticError(["suitability_analysis.scope_id differs from the fixed input scope"])
    if len(scope.paper_ids) != len(set(scope.paper_ids)) or len(scope.dataset_ids) != len(set(scope.dataset_ids)):
        raise TriageSemanticError(["Input scope contains duplicate material IDs"])
    bindings = _index(quality_analyses, "paper_id", "quality_analyses")
    extra_papers = sorted(set(bindings) - set(scope.paper_ids))
    if extra_papers:
        raise TriageSemanticError([f"Quality analyses outside input scope: {extra_papers!r}"])
    ordered_quality = [bindings[pid] for pid in scope.paper_ids if pid in bindings]
    candidates = suitability_analysis.task_construction.sequential_milestone_candidates
    candidate_map = _index(candidates, "sequence_id", "candidate_sequences")
    verification_map = _index(suitability_analysis.task_verification, "sequence_id", "task_verification")
    extra_verification = sorted(set(verification_map) - set(candidate_map))
    if extra_verification:
        raise TriageSemanticError([f"Verification records for unknown sequences: {extra_verification!r}"])
    for child_field, id_field in (("milestones", "milestone_id"), ("variant_probes", "variant_id")):
        _index([item for candidate in candidates for item in getattr(candidate, child_field)], id_field, child_field)

    state = _Evaluation(triage_input)
    root_reasons: list[DecisionReason] = []
    grouped_targets: dict[str | None, list[_Target]] = defaultdict(list)
    for target in _targets(triage_input, ordered_quality, suitability_analysis):
        grouped_targets[target.sequence_id].append(target)
    _budget_guard(state, suitability_analysis, budget, root_reasons)
    for target in grouped_targets[None]:
        state.apply(target, root_reasons)
    _quality_requirements(state, bindings, root_reasons)

    materials = suitability_analysis.materials.requirements
    registered = {item.dataset_id for item in materials if item.kind == "dataset" and item.dataset_id is not None}
    missing_datasets = [did for did in scope.dataset_ids if did not in registered]
    if missing_datasets:
        state.reason(root_reasons, "on_incomplete", f"Selected datasets absent from material inventory: {missing_datasets!r}.")
    if any(item.kind == "dataset" and item.dataset_id is None for item in materials):
        state.reason(root_reasons, "on_incomplete", "New dataset material has not been bound to the fixed upstream scope.")

    decisions = []
    incomplete_candidates = []
    construction = triage_input.policy.suitability.task_construction
    for candidate in candidates:
        sid = candidate.sequence_id
        reasons: list[DecisionReason] = []
        variant_axes = {item.variant_id: item.axis for item in candidate.variant_probes}
        verification = verification_map.get(sid)
        mode_policy = triage_input.policy.suitability.task_verification.milestones
        disallowed_modes = {
            item.milestone_id for item in verification.milestones
            if item.proposed_grading_mode is not None and item.proposed_grading_mode not in mode_policy.allowed_grading_modes
        } if verification is not None else set()
        for target in grouped_targets[sid]:
            if target.path == "suitability.task_construction.variants.feasibility":
                if construction.variant_potential.required and variant_axes[target.object_ids[0]] in construction.variants.allowed_axes:
                    state.apply(target, reasons, observations_only=True)
            elif (target.path == "suitability.task_verification.milestones.grading_mode_compatibility"
                  and target.rule.required and target.object_ids[0] in disallowed_modes):
                # For a known mode outside the allowlist, the parameter rule records one reason; do not duplicate it.
                continue
            else:
                state.apply(target, reasons)
        if _sequence_requirements(state, candidate, verification, reasons):
            incomplete_candidates.append(sid)
        decision = _decision(reasons)
        summary = (
            "All active sequence requirements are satisfied or explicitly deferred."
            if not reasons else f"{decision}: " + "; ".join(item.reason for item in reasons)
        )
        decisions.append(SequenceDecision(
            sequence_id=sid, decision=decision, reason_summary=summary, decision_reasons=reasons,
        ))

    viable = tuple(item.sequence_id for item in decisions if item.decision == "allow")
    minimum = triage_input.policy.suitability.min_viable_sequences
    if not candidates:
        state.reason(root_reasons, "on_incomplete", "No candidate sequences have been reported.")
    elif len(viable) < minimum:
        if incomplete_candidates:
            state.reason(root_reasons, "on_incomplete",
                         f"Only {len(viable)} viable sequences for a minimum of {minimum}; incomplete candidates: {incomplete_candidates!r}.")
        else:
            state.reason(root_reasons, "suitability.min_viable_sequences",
                         f"Only {len(viable)} viable sequences; at least {minimum} required.",
                         action=triage_input.policy.suitability.on_insufficient_viable_sequences)
    return TriageEvaluationResult(
        sequence_decisions=tuple(decisions), viable_sequence_ids=viable,
        decision=_decision(root_reasons), decision_reasons=tuple(root_reasons),
        deferred_checks=tuple(state.deferred),
    )


__all__ = [
    "ResourceLimit", "ResolvedBudget", "TriageEvaluationResult", "evaluate_triage",
]

