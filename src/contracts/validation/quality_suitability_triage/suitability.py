"""Deterministic semantic validation for one workflow's SuitabilityAnalysis.

Reuse common.py in this directory; all model parameters must first pass Pydantic
structural validation. expected_input is the independent input retained by the stage
before agent calls; quality_analyses is a list of report.PaperQualityAnalysis bindings
that must have passed research_quality semantic validation and belong to the same fixed
input. Retain duplicate paper_id entries in the list rather than silently overwriting
them by first converting to a dict. The stage handles upstream manifest, license,
snapshot, and budget resolution.

This file checks references and deterministic consistency only, not admission:
- The evaluator applies CheckRule.required/on_fail/on_unknown/allow_not_applicable/
  defer_to; valid fail/unknown/N/A statuses are not errors merely by status, and
  required=False does not waive consistency.
- Missing candidates, verification, or acceptance artifact coverage is incomplete,
  becoming inconsistent only if coverage=pass/N/A is also claimed. The evaluator must
  independently check coverage, apply on_incomplete, and aggregate alternatives; this
  file does not count viable candidates or generate DeferredCheck.
- Conditional applicability of grading modes does not change with CheckRule switches;
  do not allow incorrect N/A to skip checks required for a chosen mode or report
  compatibility=pass for an unallowed mode.

Limitations: this file cannot prove natural-language scope coverage, meaningful state
requirements, substantive variant duplication, evidence sufficiency, or actual difficulty
increase. Hardware descriptions are free text; do not infer CPU compatibility from GPU
keywords. Network need does not automatically mean external services, and setup login
not runtime login. The evaluator compares resource budgets.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from pydantic import BaseModel

from ...models.quality_suitability_triage.ALE_suitability import (
    ComponentRef,
    MilestoneArtifactRef,
    MilestoneVerificationPotential,
    SequentialMilestonesCandidate,
    SuitabilityAnalysis,
)
from ...models.quality_suitability_triage.common import CheckResult
from ...models.quality_suitability_triage.suitability_policy import (
    GRADING_MODE_CHECK_APPLICABILITY,
)
from .common import (
    TriageSemanticError,
    check_unique,
    collect_check_and_evidence_issues,
    index_unique,
)

if TYPE_CHECKING:
    from ...models.quality_suitability_triage.report import PaperQualityAnalysis
    from ...models.quality_suitability_triage.triage import TriageInput


def _check_coverage_claim(
    check: CheckResult, gaps: list[str], path: str, issues: list[str],
) -> None:
    """Coverage gaps do not directly raise; only conflict with complete/not-applicable claims is a consistency error."""
    if gaps and check.status in ("pass", "not_applicable"):
        issues.append(
            f"{path}: status={check.status!r} contradicts incomplete coverage: "
            + "; ".join(gaps)
        )


def _require_pass_support(
    check: CheckResult, support: object, path: str, support_path: str,
    issues: list[str],
) -> None:
    if check.status == "pass" and not support:
        issues.append(f"{path}: pass requires non-empty {support_path}")


def _check_component_refs(
    analysis: SuitabilityAnalysis,
    quality_analyses: Sequence[PaperQualityAnalysis],
    paper_ids: set[str],
    issues: list[str],
) -> None:
    """Resolve by paper/kind/component/step without mixing the two step namespaces."""
    papers = index_unique(
        quality_analyses, lambda item: item.paper_id, "quality_analyses", issues,
    )
    components: dict[tuple[str, str, str], set[str]] = {}
    for paper_id, binding in papers.items():
        path = f"quality_analyses[{paper_id!r}].analysis"
        if paper_id not in paper_ids:
            issues.append(f"quality_analyses: paper_id={paper_id!r} is outside input scope")
        for kind, field, id_field, steps_field, step_id_field in (
            ("experiment", "experiments", "experiment_id", "experiment_method", "experiment_step_id"),
            ("evaluation", "evaluations", "evaluation_id", "evaluation_method", "evaluation_step_id"),
        ):
            records = index_unique(
                getattr(binding.analysis, field), lambda item: getattr(item, id_field),
                f"{path}.{field}", issues,
            )
            for component_id, record in records.items():
                steps = check_unique(
                    (getattr(step, step_id_field) for step in getattr(record, steps_field)),
                    f"{path}.{field}[{component_id!r}].{steps_field}", issues,
                )
                components[(paper_id, kind, component_id)] = steps

    def check_ref(ref: ComponentRef, path: str) -> None:
        if ref.paper_id not in paper_ids:
            issues.append(f"{path}.paper_id: outside the fixed input scope")
            return
        if ref.paper_id not in papers:
            issues.append(f"{path}.paper_id: cannot resolve without its quality analysis")
            return
        key = (ref.paper_id, ref.component_kind, ref.component_id)
        if key not in components:
            issues.append(f"{path}.component_id: unknown component in this paper/kind")
        elif ref.step_id is not None and ref.step_id not in components[key]:
            issues.append(f"{path}.step_id: not a step of the referenced component")

    def walk(value: object, path: str) -> None:
        if isinstance(value, ComponentRef):
            check_ref(value, path)
        elif isinstance(value, BaseModel):
            for field in type(value).model_fields:
                child = getattr(value, field)
                child_path = f"{path}.{field}"
                if field == "component_refs":
                    check_unique(
                        ((ref.paper_id, ref.component_kind, ref.component_id, ref.step_id)
                         for ref in child), child_path, issues,
                    )
                walk(child, child_path)
        elif isinstance(value, (list, tuple)):
            for i, child in enumerate(value):
                walk(child, f"{path}[{i}]")

    walk(analysis, "analysis")


def _check_execution(
    analysis: SuitabilityAnalysis, expected_input: TriageInput, issues: list[str],
) -> None:
    execution = analysis.execution
    constraints = expected_input.policy.execution_constraints
    index_unique(
        execution.requirements, lambda item: item.requirement_id,
        "analysis.execution.requirements", issues,
    )
    units = {"cpu_cores": "cores", "memory": "GiB", "disk": "GiB", "wall_time": "seconds"}
    for i, estimate in enumerate(execution.resource_estimates):
        path = f"analysis.execution.resource_estimates[{i}]"
        if estimate.unit != units[estimate.resource]:
            issues.append(f"{path}.unit: expected {units[estimate.resource]!r}")
        if (estimate.lower_bound is not None and estimate.upper_bound is not None
                and estimate.lower_bound > estimate.upper_bound):
            issues.append(f"{path}: lower_bound exceeds upper_bound")

    for enabled, field in (
        (constraints.require_cpu_only, "cpu_compatibility"),
        (constraints.require_code_only, "code_only_compatibility"),
    ):
        if enabled and getattr(execution, field).status == "not_applicable":
            issues.append(f"analysis.execution.{field}: N/A contradicts the active constraint")

    for i, requirement in enumerate(execution.requirements):
        if requirement.necessity == "optional":
            continue
        field: str | None = None
        if requirement.kind == "physical_process" and constraints.require_code_only:
            field = "code_only_compatibility"
        elif requirement.phase in ("experiment", "grading"):
            if requirement.kind == "credential" and not constraints.allow_login_at_runtime:
                field = "runtime_accessibility"
            elif (requirement.kind == "external_service"
                  and not constraints.allow_live_service_at_runtime):
                field = "runtime_accessibility"
        if field is not None and getattr(execution, field).status in ("pass", "not_applicable"):
            issues.append(
                f"analysis.execution.{field}: contradicts constrained requirement "
                f"requirements[{i}] with necessity={requirement.necessity!r}; "
                "unknown necessity is not optional"
            )


def _check_materials(
    analysis: SuitabilityAnalysis, dataset_ids: set[str], issues: list[str],
) -> list[str]:
    materials = analysis.materials
    index_unique(
        materials.requirements, lambda item: item.material_id,
        "analysis.materials.requirements", issues,
    )
    datasets = []
    reported_ids: set[str] = set()
    for i, material in enumerate(materials.requirements):
        path = f"analysis.materials.requirements[{i}]"
        check_unique(material.required_phases, f"{path}.required_phases", issues)
        if material.dataset_id is not None:
            if material.kind != "dataset":
                issues.append(f"{path}.dataset_id: only dataset materials may carry this ID")
            if material.dataset_id not in dataset_ids:
                issues.append(f"{path}.dataset_id: outside the fixed input scope")
        if material.kind == "dataset":
            datasets.append(material)
            if material.dataset_id is not None:
                reported_ids.add(material.dataset_id)

    status = materials.data_availability.status
    if (datasets or dataset_ids) and status == "not_applicable":
        issues.append("analysis.materials.data_availability: N/A contradicts in-scope datasets")
    unresolved = [item.material_id for item in datasets if item.availability != "available"]
    if status == "pass" and unresolved:
        issues.append(
            "analysis.materials.data_availability: pass contradicts unavailable/unknown "
            f"required datasets {unresolved!r}"
        )
    # dataset_id=None may record new material; availability does not imply permission or inclusion in fixed inputs.
    # Do not invent upstream IDs here or rewrite unchecked licensing as availability='unavailable'.
    missing = sorted(dataset_ids - reported_ids)
    return [f"selected datasets absent from material inventory: {missing!r}"] if missing else []


def _check_artifact_ref(
    ref: MilestoneArtifactRef, artifacts: dict[str, set[str]], path: str,
    issues: list[str],
) -> None:
    if ref.milestone_id not in artifacts:
        issues.append(f"{path}.milestone_id: not a milestone of this sequence")
    elif ref.artifact_id not in artifacts[ref.milestone_id]:
        issues.append(f"{path}.artifact_id: not an output of the referenced milestone")


def _check_sequence(
    sequence: SequentialMilestonesCandidate, path: str, issues: list[str],
) -> None:
    milestones = index_unique(
        sequence.milestones, lambda item: item.milestone_id, f"{path}.milestones", issues,
    )
    artifacts = {
        item.milestone_id: check_unique(
            (output.artifact_id for output in item.expected_outputs),
            f"{path}.milestones[{i}].expected_outputs.artifact_id", issues,
        )
        for i, item in enumerate(sequence.milestones)
    }
    earlier: set[str] = set()
    has_dependency = False
    for i, milestone in enumerate(sequence.milestones):
        milestone_path = f"{path}.milestones[{i}]"
        dependencies = check_unique(
            milestone.depends_on, f"{milestone_path}.depends_on", issues,
        )
        for dependency in sorted(dependencies):
            if dependency == milestone.milestone_id:
                issues.append(f"{milestone_path}.depends_on: self-reference")
            elif dependency not in milestones:
                issues.append(f"{milestone_path}.depends_on: unknown milestone {dependency!r}")
            elif dependency not in earlier:
                issues.append(f"{milestone_path}.depends_on: forward reference {dependency!r}")
            else:
                has_dependency = True
        for j, item in enumerate(milestone.inputs):
            input_path = f"{milestone_path}.inputs[{j}]"
            if item.origin != "milestone_output":
                if item.upstream_output is not None:
                    issues.append(f"{input_path}.upstream_output: requires origin='milestone_output'")
                continue
            ref = item.upstream_output
            if ref is None:
                issues.append(f"{input_path}.upstream_output: required for origin='milestone_output'")
                continue
            _check_artifact_ref(ref, artifacts, f"{input_path}.upstream_output", issues)
            if ref.milestone_id not in dependencies:
                issues.append(f"{input_path}.upstream_output: producer is absent from depends_on")
            if ref.milestone_id not in earlier:
                issues.append(f"{input_path}.upstream_output: producer must be an earlier milestone")
        _require_pass_support(
            milestone.task_boundary_clarity, milestone.expected_outputs,
            f"{milestone_path}.task_boundary_clarity", "expected_outputs", issues,
        )
        earlier.add(milestone.milestone_id)

    check_unique(
        ((ref.milestone_id, ref.artifact_id) for ref in sequence.final_outputs),
        f"{path}.final_outputs", issues,
    )
    for i, ref in enumerate(sequence.final_outputs):
        _check_artifact_ref(ref, artifacts, f"{path}.final_outputs[{i}]", issues)

    for field in ("scope_alignment", "substantive_work_potential"):
        _require_pass_support(getattr(sequence, field), milestones, f"{path}.{field}", "milestones", issues)
    for field in ("milestones", "final_outputs", "completion_criteria"):
        _require_pass_support(
            sequence.sequence_boundary_clarity, getattr(sequence, field),
            f"{path}.sequence_boundary_clarity", field, issues,
        )
    _require_pass_support(
        sequence.sequential_dependency_clarity, has_dependency,
        f"{path}.sequential_dependency_clarity", "a dependency on an earlier milestone", issues,
    )
    # depends_on may represent state dependencies; not every edge must consume a file artifact.
    for i, probe in enumerate(sequence.variant_probes):
        probe_path = f"{path}.variant_probes[{i}]"
        targets = check_unique(probe.milestone_ids, f"{probe_path}.milestone_ids", issues)
        unknown = sorted(targets - set(milestones))
        if unknown:
            issues.append(f"{probe_path}.milestone_ids: not in this sequence {unknown!r}")
        for field in ("milestone_ids", "verification_idea"):
            _require_pass_support(
                probe.feasibility, getattr(probe, field), f"{probe_path}.feasibility", field, issues,
            )
    _require_pass_support(
        sequence.variant_potential,
        any(probe.feasibility.status == "pass" for probe in sequence.variant_probes),
        f"{path}.variant_potential", "a probe with feasibility='pass'", issues,
    )


def _check_grading(
    verification: MilestoneVerificationPotential,
    allowed_modes: set[str], path: str, issues: list[str],
) -> None:
    mode = verification.proposed_grading_mode
    compatibility = verification.grading_mode_compatibility.status
    if mode is None:
        if compatibility != "unknown":
            issues.append(f"{path}.grading_mode_compatibility: mode=None requires unknown")
    elif compatibility == "not_applicable":
        issues.append(f"{path}.grading_mode_compatibility: applicable to any selected mode")
    elif compatibility == "pass" and mode not in allowed_modes:
        issues.append(f"{path}.grading_mode_compatibility: pass contradicts allowed_grading_modes")

    for field, applicable_modes in GRADING_MODE_CHECK_APPLICABILITY.items():
        status = getattr(verification, field).status
        if mode is None:
            if status != "unknown":
                issues.append(f"{path}.{field}: mode=None requires unknown")
        elif mode in applicable_modes:
            if status == "not_applicable":
                issues.append(f"{path}.{field}: required by mode={mode!r}; N/A is inconsistent")
        elif status != "not_applicable":
            issues.append(f"{path}.{field}: mode={mode!r} requires not_applicable")

    index_unique(
        verification.oracle_candidates, lambda item: item.oracle_id,
        f"{path}.oracle_candidates", issues,
    )
    for field, support_field in (
        ("hard_verifier_feasibility", "hard_verification_ideas"),
        ("llm_judge_feasibility", "llm_judge_criteria"),
        ("hybrid_aggregation_clarity", "hybrid_aggregation_idea"),
        ("oracle_feasibility", "oracle_candidates"),
        ("hidden_test_feasibility", "hidden_test_ideas"),
    ):
        _require_pass_support(
            getattr(verification, field), getattr(verification, support_field),
            f"{path}.{field}", support_field, issues,
        )


def _check_verification(
    analysis: SuitabilityAnalysis,
    candidates: dict[str, SequentialMilestonesCandidate],
    allowed_modes: set[str], issues: list[str],
) -> list[str]:
    verifications = index_unique(
        analysis.task_verification, lambda item: item.sequence_id,
        "analysis.task_verification", issues,
    )
    gaps = [f"sequence {sequence_id!r} has no verification"
            for sequence_id in sorted(set(candidates) - set(verifications))]
    for i, verification in enumerate(analysis.task_verification):
        path = f"analysis.task_verification[{i}]"
        reported = index_unique(
            verification.milestones, lambda item: item.milestone_id,
            f"{path}.milestones", issues,
        )
        for j, record in enumerate(verification.milestones):
            record_path = f"{path}.milestones[{j}]"
            check_unique(record.target_artifact_ids, f"{record_path}.target_artifact_ids", issues)
            _check_grading(record, allowed_modes, record_path, issues)

        sequence = candidates.get(verification.sequence_id)
        if sequence is None:
            issues.append(f"{path}.sequence_id: unknown candidate sequence")
            continue
        milestones = {item.milestone_id: item for item in sequence.milestones}
        local_gaps = [f"missing milestone verification {mid!r}"
                      for mid in sorted(set(milestones) - set(reported))]
        if not milestones:
            local_gaps.append("no milestones have been identified")
        for j, record in enumerate(verification.milestones):
            record_path = f"{path}.milestones[{j}]"
            milestone = milestones.get(record.milestone_id)
            if milestone is None:
                issues.append(f"{record_path}.milestone_id: not a milestone of this sequence")
                continue
            all_outputs = {item.artifact_id for item in milestone.expected_outputs}
            required = {item.artifact_id for item in milestone.expected_outputs
                        if item.required_for_acceptance}
            targets = set(record.target_artifact_ids)
            extra = sorted(targets - all_outputs)
            if extra:
                issues.append(f"{record_path}.target_artifact_ids: unknown outputs {extra!r}")
            missing = sorted(required - targets)
            if missing:
                local_gaps.append(f"milestone {record.milestone_id!r} omits required outputs {missing!r}")
            if not targets:
                local_gaps.append(f"milestone {record.milestone_id!r} has no grading targets")
        _check_coverage_claim(verification.coverage, local_gaps, f"{path}.coverage", issues)
        if milestones and verification.coverage.status == "not_applicable":
            issues.append(f"{path}.coverage: N/A contradicts declared milestones")
        gaps.extend(f"sequence {verification.sequence_id!r}: {gap}" for gap in local_gaps)
        _require_pass_support(
            verification.answer_isolation_feasibility, verification.protected_artifacts,
            f"{path}.answer_isolation_feasibility", "protected_artifacts", issues,
        )
        # randomness_controls=[] may represent deterministic scoring and does not automatically imply instability.
        # coverage=pass only claims no coverage gaps; it does not require every subitem CheckResult to pass.
    return gaps


def validate_suitability_analysis_semantics(
    analysis: SuitabilityAnalysis,
    *,
    expected_input: TriageInput,
    quality_analyses: Sequence[PaperQualityAnalysis],
) -> None:
    """Collect deterministic consistency errors; raise TriageSemanticError on failure and return None on success.

    quality_analyses is a validated list of quality analyses bound by paper_id, not a
    list paired positionally with scope.paper_ids. Missing unreferenced analyses are
    handled by report/evaluator; an unresolvable existing ComponentRef is a reference error.
    This function does not mutate parameters, perform I/O, or call an LLM. Returning None
    means only these consistency checks passed, not that scope is complete, a candidate
    may advance, or the task has been reproduced.
    """
    issues: list[str] = []
    scope = expected_input.scope
    if analysis.scope_id != scope.scope_id:
        issues.append("analysis.scope_id: differs from expected_input.scope.scope_id")
    papers = check_unique(scope.paper_ids, "expected_input.scope.paper_ids", issues)
    datasets = check_unique(scope.dataset_ids, "expected_input.scope.dataset_ids", issues)
    collect_check_and_evidence_issues(analysis, issues)
    _check_component_refs(analysis, quality_analyses, papers, issues)
    _check_execution(analysis, expected_input, issues)
    gaps = _check_materials(analysis, datasets, issues)

    sequences = analysis.task_construction.sequential_milestone_candidates
    candidates = index_unique(
        sequences, lambda item: item.sequence_id,
        "analysis.task_construction.sequential_milestone_candidates", issues,
    )
    # milestone_id / variant_id are each unique throughout the suitability analysis;
    # artifact_id / oracle_id retain their respective milestone-local namespaces.
    for field, id_field in (("milestones", "milestone_id"), ("variant_probes", "variant_id")):
        check_unique(
            (getattr(item, id_field) for sequence in sequences for item in getattr(sequence, field)),
            f"analysis.task_construction.sequential_milestone_candidates[*].{field}.{id_field}",
            issues,
        )
    for i, sequence in enumerate(sequences):
        _check_sequence(
            sequence, f"analysis.task_construction.sequential_milestone_candidates[{i}]", issues,
        )
    if not sequences:
        gaps.append("no candidate sequences have been identified")
    grading_policy = expected_input.policy.suitability.task_verification.milestones
    gaps.extend(_check_verification(analysis, candidates, set(grading_policy.allowed_grading_modes), issues))
    _check_coverage_claim(analysis.coverage, gaps, "analysis.coverage", issues)
    if issues:
        raise TriageSemanticError(issues)


__all__ = ["validate_suitability_analysis_semantics"]