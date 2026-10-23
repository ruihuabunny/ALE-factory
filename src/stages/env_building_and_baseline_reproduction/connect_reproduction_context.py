"""Project a fixed Stage 4 report into this stage's execution context.

Only report.analysis.plan is executable input. Pending planning candidates remain
in the source report; stopped/failed reports are usable when they contain a plan.
Selection uses final plan sequence IDs and never changes the original report.

This connector reads/projects data and delegates context semantics to validation.
It does not build an environment, save artifacts, choose reference criteria,
dispatch agents, or turn planning coverage into an execution result.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Sequence
from hashlib import sha256
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel

from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import (
    EnvRepositoryRef,
    SequenceRepositoryBinding,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import (
    ReproductionArtifactContext,
    ReproductionContext,
    ReproductionContextSource,
    ReproductionIssueContext,
    ReproductionMilestoneContext,
    ReproductionProtocolContext,
    ReproductionSequenceContext,
    ReproductionTargetContext,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.models.workspace import WorkflowRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import strict_json_loads
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    validate_reproduction_context_projection,
)


ModelT = TypeVar("ModelT", bound=BaseModel)

# Only execution-definition edges are followed. Whole-plan lineage (including
# affected_target_refs, resolving/blocked milestone refs and sequence groups)
# deliberately does not expand the selected execution scope.
_REFERENCE_FIELDS = {
    "target_refs": "targets",
    "protocol_refs": "protocols",
    "input_artifact_refs": "artifacts",
    "initial_input_refs": "artifacts",
    "final_output_refs": "artifacts",
    "expected_output_refs": "artifacts",
    "target_artifact_refs": "artifacts",
    "artifact_refs": "artifacts",
    "artifact_ref": "artifacts",
    "reference_artifact_ref": "artifacts",
    "acceptance_criteria_refs": "acceptance_criteria",
    "completion_criteria_refs": "acceptance_criteria",
    "precondition_refs": "acceptance_criteria",
    "required_criteria_refs": "acceptance_criteria",
    "closure_criteria_refs": "acceptance_criteria",
    "oracle_refs": "oracles",
    "pending_issue_refs": "issues",
}
_DEFINITIONS = {
    "targets": ("targets", "target_id", ReproductionTargetContext),
    "protocols": ("protocols", "protocol_id", ReproductionProtocolContext),
    "artifacts": ("artifacts", "artifact_id", ReproductionArtifactContext),
    "oracles": ("oracles", "oracle_id", None),
    "acceptance_criteria": ("acceptance_criteria", "criterion_id", None),
    "issues": ("issue_resolutions", "issue_id", ReproductionIssueContext),
}

# Every removed field is an explicit policy decision. New/renamed upstream
# fields must be reviewed instead of silently disappearing through model_fields.
_OMITTED_FIELDS = {
    ReproductionTargetContext: frozenset(),
    ReproductionProtocolContext: frozenset(),
    ReproductionArtifactContext: frozenset(),
    ReproductionMilestoneContext: frozenset(),
    ReproductionSequenceContext: frozenset(),
    ReproductionIssueContext: frozenset(),
}


def _index(items: Sequence[ModelT], identity: str) -> dict[str, ModelT]:
    result: dict[str, ModelT] = {}
    for item in items:
        key = getattr(item, identity)
        if key in result:
            raise ValueError(f"Duplicate {identity} in source plan: {key!r}")
        result[key] = item
    return result


def _project(model: type[ModelT], source: BaseModel, **overrides: object) -> ModelT:
    """Apply an audited projection, retaining paper and per-object evidence links."""
    data = source.model_dump(mode="json")
    removed = data.keys() - model.model_fields.keys() - {"evidence"}
    if removed != _OMITTED_FIELDS[model]:
        raise ValueError(f"Unreviewed projection fields for {model.__name__}: {sorted(removed)!r}")
    data["evidence_refs"] = list(dict.fromkeys(item.evidence_id for item in getattr(source, "evidence")))
    data.update(overrides)
    return model.model_validate({name: data[name] for name in model.model_fields})


def _references(value: object) -> Iterator[tuple[str, str]]:
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            child = getattr(value, name)
            if name in _REFERENCE_FIELDS:
                for identity in child if isinstance(child, list) else [child]:
                    if identity is not None:
                        yield _REFERENCE_FIELDS[name], identity
            else:
                yield from _references(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            yield from _references(child)


def project_reproduction_context(
    report: ReproducibilityReport,
    *,
    report_ref: DocumentRef,
    sequence_ids: Sequence[str],
    workflow: WorkflowRef,
    repositories: Sequence[EnvRepositoryRef],
    sequence_repository_bindings: Sequence[SequenceRepositoryBinding],
) -> ReproductionContext:
    """Deterministically project an already bound report, preserving plan order.

    The caller supplies a reference to the actual report bytes. Use
    connect_reproduction_context for a local file plus optional expected hash.
    Selection must be explicit, nonempty and unique. All milestones in each
    selected sequence survive; referenced definitions are closed transitively,
    including pending issues in protocol assumptions. All open issues,
    plan completion conditions and untrimmed all/any groups are retained.
    Referenced resolved issues retain only their source-plan IDs, not bodies or
    their transitive definitions. Projection validation checks the report index.

    The caller supplies the fixed workflow, complete repository catalog and
    bindings for exactly the selected final plan sequences. Preserve their
    source versions, workspace-relative repo paths and paper associations;
    never infer the catalog from the report's single source or trim dependencies.
    The shared workspace and each repo's actual environment are bound by the
    outer input/build result, not created or inferred by this projection.

    The returned model is detached from all inputs. It has no saved context_ref yet:
    stage persistence must save its bytes before constructing the fixed input.
    """
    report = ReproducibilityReport.model_validate(report.model_dump(mode="json"))
    report_ref = DocumentRef.model_validate(report_ref.model_dump(mode="json"))
    if report.analysis is None:
        raise ValueError("The source report has no accepted analysis.plan to project.")
    if report.analysis.input_id != report.input.input_id:
        raise ValueError("The source analysis belongs to a different report input.")
    if isinstance(sequence_ids, (str, bytes)):
        raise TypeError("sequence_ids must be a sequence of final plan IDs, not a string.")
    chosen = tuple(sequence_ids)
    if not chosen or any(not isinstance(key, str) or not key.strip() for key in chosen):
        raise ValueError("Select at least one explicit final plan sequence ID.")
    if len(set(chosen)) != len(chosen):
        raise ValueError("sequence_ids must not contain duplicates.")

    plan = report.analysis.plan
    sequences = _index(plan.sequences, "sequence_id")
    missing = set(chosen) - sequences.keys()
    if missing:
        raise ValueError(f"Unknown final plan sequence IDs: {sorted(missing)!r}")
    selected = [item for item in plan.sequences if item.sequence_id in chosen]
    catalogs = {
        name: _index(getattr(plan, source_field), identity)
        for name, (source_field, identity, _) in _DEFINITIONS.items()
    }
    projected_sequences = [
        _project(
            ReproductionSequenceContext,
            sequence,
            milestones=[_project(ReproductionMilestoneContext, item).model_dump(mode="json")
                        for item in sequence.milestones],
        )
        for sequence in selected
    ]
    pending = deque(_references(projected_sequences))
    pending.extend(("issues", item.issue_id) for item in plan.issue_resolutions
                   if item.disposition == "open")
    pending.extend(("acceptance_criteria", key) for key in plan.completion_criteria_refs)
    included: dict[str, dict[str, BaseModel]] = {name: {} for name in catalogs}
    resolved: set[str] = set()
    evidence_sources: list[BaseModel] = []
    for sequence in selected:
        evidence_sources.extend([sequence, *sequence.milestones])

    while pending:
        category, identity = pending.popleft()
        if identity in included[category] or (category == "issues" and identity in resolved):
            continue
        if identity not in catalogs[category]:
            raise ValueError(f"Missing referenced {category} definition: {identity!r}")
        source = catalogs[category][identity]
        if category == "issues" and source.disposition == "resolved_by_analysis":
            resolved.add(identity)
            continue
        model = _DEFINITIONS[category][2]
        projected = source.model_copy(deep=True) if model is None else _project(model, source)
        included[category][identity] = projected
        pending.extend(_references(projected))
        if model is not None:
            evidence_sources.append(source)

    # Exact duplicates can share one reference; conflicting evidence IDs must
    # reach validate_context unchanged instead of being silently overwritten.
    reference_evidence = []
    for source in evidence_sources:
        for evidence in getattr(source, "evidence"):
            if evidence not in reference_evidence:
                reference_evidence.append(evidence)
    definitions: dict[str, Any] = {
        name: [included[name][key] for key in catalog if key in included[name]]
        for name, catalog in catalogs.items()
    }
    fixed = report.input
    context = ReproductionContext(
        workflow=workflow,
        repositories=list(repositories),
        sequence_repository_bindings=list(sequence_repository_bindings),
        source=ReproductionContextSource(
            report_ref=report_ref,
            report_id=report.report_id,
            upstream_triage=fixed.upstream_triage,
            triage_context_ref=report.context_ref,
            input_id=fixed.input_id,
            plan_id=plan.plan_id,
            source_id=fixed.source_id,
            commit_sha=fixed.commit_sha,
            snapshot_ref=fixed.snapshot_ref,
            scope=fixed.scope,
            report_status=report.status,
            stop_reason=report.stop_reason,
        ),
        objective=plan.objective,
        planning_coverage=report.analysis.coverage.status,
        planning_pending_checks=report.analysis.coverage.pending_checks,
        sequences=projected_sequences,
        **definitions,
        resolved_issue_refs=[key for key in catalogs["issues"] if key in resolved],
        sequence_groups=plan.sequence_groups,
        plan_completion_criteria_refs=plan.completion_criteria_refs,
        deferred_items=report.deferred_items,
        reference_evidence=reference_evidence,
    )
    context = ReproductionContext.model_validate(context.model_dump(mode="json"))
    validate_reproduction_context_projection(
        context, report=report, report_ref=report_ref, sequence_ids=chosen,
    )
    return context


def connect_reproduction_context(
    report_path: str | Path,
    *,
    sequence_ids: Sequence[str],
    workflow: WorkflowRef,
    repositories: Sequence[EnvRepositoryRef],
    sequence_repository_bindings: Sequence[SequenceRepositoryBinding],
    expected_ref: DocumentRef | None = None,
) -> ReproductionContext:
    """Read one fixed local report and project its selected final sequences.

    Paths use the current working directory, as in Stage 4's connect_triage.
    With expected_ref, both the resolved path and exact byte hash must match;
    preserve the original reference spelling. No URLs are fetched or paths
    guessed. Read/parse/binding failures raise rather than creating empty input.
    Workflow/repository bindings are supplied explicitly, as for the projector.
    """
    path = Path(report_path).expanduser().resolve(strict=True)
    expected = (None if expected_ref is None else
                DocumentRef.model_validate(expected_ref.model_dump(mode="json")))
    if expected is not None and Path(expected.ref).expanduser().resolve(strict=True) != path:
        raise ValueError("Report path does not match expected_ref.ref.")
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    if expected is not None and digest != expected.sha256:
        raise ValueError("Report bytes do not match expected_ref.sha256.")
    report = ReproducibilityReport.model_validate(strict_json_loads(raw))
    reference = DocumentRef(ref=str(path), sha256=digest) if expected is None else expected
    return project_reproduction_context(
        report, report_ref=reference, sequence_ids=sequence_ids,
        workflow=workflow, repositories=repositories,
        sequence_repository_bindings=sequence_repository_bindings,
    )


__all__ = ["connect_reproduction_context", "project_reproduction_context"]