"""Deterministic semantic validation for one paper's QualityAnalysis.

Use with common.py in this directory. Parameters first pass Pydantic structural
validation. expected_input is an independent snapshot retained by the connector
before the agent call; the stage must load the manifest after verifying the input
reference and original-byte hash. This function reads no files, recalculates no
hashes, validates no license gate decision, and cannot prove a snapshot exists from
model objects. The caller's paper_id binds this single-paper object to fixed workflow
scope.

Compare source identities against the fixed manifest. Additional observations belong
in checks and evidence; to change canonical identity, explicitly update upstream
inputs rather than silently replacing paper, repository, or data versions. A
newly discovered unregistered item may use dataset_id=None, but cannot claim completed
data coverage.

Admission behavior follows CheckRule. Valid fail/unknown/not_applicable statuses do
not directly raise; required, on_fail, on_unknown, allow_not_applicable, minimum
counts, required aspects, and allowed_implementation_origins are left to the evaluator.
This function produces no decision or DeferredCheck, does not rewrite unknown as pass,
and does not skip consistency checks for required=False.

Limitations: assessment_scope and CheckResult.scope are natural language; this function
cannot establish actual coverage, method rigor, evidence sufficiency, or omissions not
structured in the input. Checks may express different propositions about the same
component/aspect or experiment–evaluation pair, so do not deduplicate on those
combinations. The evaluator must count actual unique targets for coverage, not entries.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import get_args

from ...models.quality_suitability_triage.research_quality import (
    EvaluationDesign,
    ExperimentConsistencyCheck,
    ExperimentSpec,
    QualityAnalysis,
)
from ...models.quality_suitability_triage.triage import TriageInput
from ...models.repo_discovery.repo_discovery_analysis import RepoManifest
from .common import (
    TriageSemanticError,
    check_unique,
    collect_check_and_evidence_issues,
    index_unique,
)


def _check_input_binding(
    analysis: QualityAnalysis,
    paper_id: str,
    expected_input: TriageInput,
    manifest: RepoManifest,
    issues: list[str],
) -> None:
    """Check source and scope bindings required by this analysis; the triage validator handles complete input preparation."""
    scope = expected_input.scope
    source = analysis.source_reliability.source_traceability
    source_path = "analysis.source_reliability.source_traceability"

    for field, expected in (
        ("source_id", manifest.repo_identity.source_id),
        ("commit_sha", manifest.commit_sha),
        ("snapshot_ref", manifest.snapshot_ref),
    ):
        if getattr(expected_input, field) != expected:
            issues.append(f"expected_input.{field}: differs from manifest")

    selected_papers = check_unique(scope.paper_ids, "expected_input.scope.paper_ids", issues)
    selected_datasets = check_unique(scope.dataset_ids, "expected_input.scope.dataset_ids", issues)
    papers = index_unique(
        manifest.analysis.paper_hints, lambda item: item.paper_id,
        "manifest.analysis.paper_hints", issues,
    )
    datasets = index_unique(
        manifest.analysis.dataset_hints, lambda item: item.dataset_id,
        "manifest.analysis.dataset_hints", issues,
    )
    workflows = index_unique(
        manifest.analysis.candidate_workflows, lambda item: item.workflow_info.workflow_id,
        "manifest.analysis.candidate_workflows", issues,
    )

    for kind, selected, available in (
        ("paper_ids", selected_papers, papers),
        ("dataset_ids", selected_datasets, datasets),
    ):
        missing = sorted(selected - set(available))
        if missing:
            issues.append(f"expected_input.scope.{kind}: IDs absent from manifest {missing!r}")

    workflow = workflows.get(scope.workflow_id)
    if workflow is None:
        issues.append("expected_input.scope.workflow_id: absent from manifest")
    else:
        for kind, selected, refs in (
            ("paper_ids", selected_papers, workflow.workflow_info.paper_refs),
            ("dataset_ids", selected_datasets, workflow.workflow_info.dataset_refs),
        ):
            extra = sorted(selected - set(refs))
            if extra:
                issues.append(
                    f"expected_input.scope.{kind}: not linked to the selected workflow {extra!r}"
                )

    if paper_id not in selected_papers:
        issues.append(f"paper_id: {paper_id!r} is outside expected_input.scope.paper_ids")
    paper = papers.get(paper_id)
    if paper is None:
        issues.append(f"paper_id: {paper_id!r} is absent from manifest")
    elif source.paper.model_dump(mode="json") != paper.paper_identity.model_dump(mode="json"):
        issues.append(f"{source_path}.paper: differs from manifest identity for {paper_id!r}")
    if source.repo.model_dump(mode="json") != manifest.repo_identity.model_dump(mode="json"):
        issues.append(f"{source_path}.repo: differs from manifest.repo_identity")

    identified = [item for item in source.datasets if item.dataset_id is not None]
    reported_ids = check_unique(
        (item.dataset_id for item in identified), f"{source_path}.datasets.dataset_id", issues,
    )
    unregistered = False
    for i, record in enumerate(source.datasets):
        path = f"{source_path}.datasets[{i}]"
        if record.dataset_id is None:
            unregistered = True
            continue
        if record.dataset_id not in selected_datasets:
            issues.append(f"{path}.dataset_id: outside the fixed input scope")
        reference = datasets.get(record.dataset_id)
        if reference is None:
            issues.append(f"{path}.dataset_id: absent from manifest")
        elif record.dataset.model_dump(mode="json") != reference.dataset_identity.model_dump(mode="json"):
            issues.append(f"{path}.dataset: differs from manifest identity for {record.dataset_id!r}")

    # Multi-paper workflows do not require each analysis to repeat all datasets. Here use only datasets
    # explicitly associated with this paper in the manifest and selected by scope to detect mechanical coverage gaps;
    # materials with unknown associations such as empty paper_refs need further whole-scope coverage checks.
    expected_datasets = {
        dataset_id for dataset_id in selected_datasets
        if dataset_id in datasets and paper_id in datasets[dataset_id].paper_refs
    }
    missing_datasets = sorted(expected_datasets - reported_ids)
    coverage = source.dataset_coverage.status
    if (missing_datasets or unregistered) and coverage in ("pass", "not_applicable"):
        issues.append(
            f"{source_path}.dataset_coverage: status={coverage!r} contradicts "
            f"missing selected datasets {missing_datasets!r} or unregistered material"
        )
    if source.datasets and coverage == "not_applicable":
        issues.append(f"{source_path}.dataset_coverage: N/A contradicts listed in-scope datasets")


def _step_owners(
    groups: Iterable[ExperimentSpec | EvaluationDesign],
    *,
    group_path: str,
    group_id_field: str,
    steps_field: str,
    step_id_field: str,
    issues: list[str],
) -> dict[str, str]:
    """Step IDs are unique across all same-kind components for this paper; experiment and evaluation steps have separate namespaces."""
    owners: dict[str, str] = {}
    first_paths: dict[str, str] = {}
    for g, group in enumerate(groups):
        for s, step in enumerate(getattr(group, steps_field)):
            step_id = getattr(step, step_id_field)
            path = f"{group_path}[{g}].{steps_field}[{s}].{step_id_field}"
            if step_id in owners:
                issues.append(f"{path}: duplicate ID {step_id!r}; first at {first_paths[step_id]}")
            else:
                owners[step_id] = getattr(group, group_id_field)
                first_paths[step_id] = path
    return owners


def _check_contradictions(
    records: Iterable,
    *,
    step_ids: set[str],
    status: str,
    path: str,
    check_path: str,
    issues: list[str],
    check_name: ExperimentConsistencyCheck | None = None,
) -> None:
    """Check ownership contradictions only, preserving original list indices; do not judge natural-language truth."""
    has_records = False
    for i, record in enumerate(records):
        if check_name is not None and record.check_name != check_name:
            continue
        has_records = True
        for side in ("left", "right"):
            statement = getattr(record, side)
            if statement.step_id not in step_ids:
                issues.append(f"{path}[{i}].{side}.step_id: not a step of this component")
        if record.left.model_dump(mode="json") == record.right.model_dump(mode="json"):
            issues.append(f"{path}[{i}]: the two contradiction statements are identical")
    if has_records and status in ("pass", "not_applicable"):
        issues.append(f"{check_path}: status={status!r} contradicts recorded inconsistencies")


def _check_components(analysis: QualityAnalysis, issues: list[str]) -> None:
    experiments = index_unique(
        analysis.experiments, lambda item: item.experiment_id, "analysis.experiments", issues,
    )
    evaluations = index_unique(
        analysis.evaluations, lambda item: item.evaluation_id, "analysis.evaluations", issues,
    )
    experiment_steps = _step_owners(
        analysis.experiments, group_path="analysis.experiments",
        group_id_field="experiment_id", steps_field="experiment_method",
        step_id_field="experiment_step_id", issues=issues,
    )
    evaluation_steps = _step_owners(
        analysis.evaluations, group_path="analysis.evaluations",
        group_id_field="evaluation_id", steps_field="evaluation_method",
        step_id_field="evaluation_step_id", issues=issues,
    )

    for i, experiment in enumerate(analysis.experiments):
        path = f"analysis.experiments[{i}]"
        for check_name in get_args(ExperimentConsistencyCheck):
            _check_contradictions(
                experiment.inconsistent_experiment_steps,
                step_ids={step.experiment_step_id for step in experiment.experiment_method},
                status=getattr(experiment, check_name).status,
                path=f"{path}.inconsistent_experiment_steps",
                check_path=f"{path}.{check_name}", issues=issues,
                check_name=check_name,
            )


    for i, evaluation in enumerate(analysis.evaluations):
        path = f"analysis.evaluations[{i}]"
        linked_experiments = check_unique(evaluation.experiment_ids, f"{path}.experiment_ids", issues)
        for experiment_id in sorted(linked_experiments - set(experiments)):
            issues.append(f"{path}.experiment_ids: unknown experiment {experiment_id!r}")
        for s, step in enumerate(evaluation.evaluation_method):
            step_path = f"{path}.evaluation_method[{s}].experiment_step_ids"
            refs = check_unique(step.experiment_step_ids, step_path, issues)
            for step_id in sorted(refs):
                owner = experiment_steps.get(step_id)
                if owner is None:
                    issues.append(f"{step_path}: unknown experiment step {step_id!r}")
                elif owner not in linked_experiments:
                    issues.append(
                        f"{step_path}: step {step_id!r} belongs to undeclared experiment {owner!r}"
                    )
        _check_contradictions(
            evaluation.inconsistent_evaluation_steps,
            step_ids={step.evaluation_step_id for step in evaluation.evaluation_method},
            status=evaluation.evaluation_consistency.status,
            path=f"{path}.inconsistent_evaluation_steps",
            check_path=f"{path}.evaluation_consistency", issues=issues,
        )

    for i, alignment in enumerate(analysis.experiment_evaluation_alignments):
        path = f"analysis.experiment_evaluation_alignments[{i}]"
        if alignment.experiment_id not in experiments:
            issues.append(f"{path}.experiment_id: unknown experiment")
        evaluation = evaluations.get(alignment.evaluation_id)
        if evaluation is None:
            issues.append(f"{path}.evaluation_id: unknown evaluation")
        elif alignment.experiment_id not in evaluation.experiment_ids:
            issues.append(f"{path}.experiment_id: not declared by the referenced evaluation")

    for i, check in enumerate(analysis.paper_code_alignment.checks):
        path = f"analysis.paper_code_alignment.checks[{i}]"
        components = experiments if check.component_kind == "experiment" else evaluations
        steps = experiment_steps if check.component_kind == "experiment" else evaluation_steps
        if check.component_id not in components:
            issues.append(f"{path}.component_id: unknown {check.component_kind}")
        if check.step_id is not None and steps.get(check.step_id) != check.component_id:
            issues.append(f"{path}.step_id: not a step of the referenced component")
        if check.assessment.status in ("pass", "fail"):
            for field in ("paper_statement", "code_observation", "paper_evidence", "code_evidence"):
                if not getattr(check, field):
                    issues.append(f"{path}.{field}: required for a resolved paper-code assessment")


def validate_quality_analysis_semantics(
    analysis: QualityAnalysis,
    *,
    paper_id: str,
    expected_input: TriageInput,
    manifest: RepoManifest,
) -> None:
    """Check bindings, references, and consistency of a single paper's quality analysis.

    analysis is the parsed agent output. The caller retains and supplies paper_id,
    expected_input, and manifest; do not infer them from agent output as trusted
    references. All three model parameters must first pass their respective Pydantic
    validation; the stage must still perform complete input/license preparation.
    Collect all checkable issues and raise TriageSemanticError together; return None
    on success. Inputs remain unchanged; success only establishes this module's
    implemented constraints passed.
    """
    issues: list[str] = []
    _check_input_binding(analysis, paper_id, expected_input, manifest, issues)
    collect_check_and_evidence_issues(analysis, issues)
    source = analysis.source_reliability
    if source.implementation_origin == "unknown" and source.implementation_origin_check.status == "pass":
        issues.append(
            "analysis.source_reliability.implementation_origin_check: "
            "pass cannot confirm implementation_origin='unknown'"
        )
    _check_components(analysis, issues)
    if issues:
        raise TriageSemanticError(issues)


__all__ = ["validate_quality_analysis_semantics"]
