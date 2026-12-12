"""Validate a final triage report against its input and evaluator output.

Parameters must first pass Pydantic structure validation; input and both analyses
must first pass their respective validators. See run.py for the unified entry point.
This module does not call those validators again or perform I/O.

expected_input is an independent input retained by the stage before agent calls.
expected_evaluation is an independent evaluator result calculated from this
validated analysis, not extracted, copied, or inferred from the report. All five
decision fields must match; checking only the report could miss removing a blocker
and simultaneously changing the decision to allow. TriageEvaluation is a Python
Protocol, not a new JSON contract.

Report location conventions for the evaluator (object_ids are not global IDs):
- Paper-level CheckResult: [paper_id]; a reason may use [] for the whole paper.
- Workflow-level CheckResult: [scope_id]; a reason may use [] for the whole scope.
- Experiment/evaluation/step/dataset: one ID in its respective namespace.
- experiment_evaluation_alignments: ordered [experiment_id, evaluation_id].
- paper_code_alignment.checks: [component_id] or [component_id, step_id].
- Entire candidate: [sequence_id]; a sequence-level reason may use [] for it.
- Milestone/variant: one ID in its respective namespace.
Each reason locates one target; record multiple targets separately. Deferred items
cannot use empty object_ids. Do not invent dataset_id to defer new unregistered
material; handle it as a material gap.

Relationship and paper-code checks have no separate check_id; one object address can
represent multiple propositions. This module requires at least one compatible source
check and compares complete evaluator output item by item; object_ids alone do not
prove a particular natural-language proposition was located.
Parameterized rules accept only explicitly listed paths below. The evaluator still
computes counts, coverage, budgets, variants, and candidate aggregation; this module
does not implement another admission algorithm. Root decisions aggregate only
root-level blockers; failed alternatives do not directly veto others. Valid deferred
items may belong to failed alternatives.

Return None on success; raise TriageSemanticError on failure; do not mutate inputs.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast

from pydantic import BaseModel

from ...models.quality_suitability_triage.common import (
    CheckResult, CheckRule, DeferredCheck, TriageDecision,
)
from ...models.quality_suitability_triage.quality_policy import QUALITY_CHECK_PATHS
from ...models.quality_suitability_triage.report import (
    DecisionReason, SequenceDecision, TriageReport,
)
from ...models.quality_suitability_triage.suitability_policy import SUITABILITY_CHECK_PATHS
from ...models.quality_suitability_triage.triage import TriageInput
from .common import TriageSemanticError, check_unique, index_unique


class TriageEvaluation(Protocol):
    """Read-only interface required for the evaluator result; a normal dataclass can implement it.

    Records use existing contract models. The evaluator need not generate report_id,
    time, input snapshot, or root-level reason_summary; the stage still handles these.
    """

    @property
    def sequence_decisions(self) -> Sequence[SequenceDecision]: ...

    @property
    def viable_sequence_ids(self) -> Sequence[str]: ...

    @property
    def decision(self) -> TriageDecision: ...

    @property
    def decision_reasons(self) -> Sequence[DecisionReason]: ...

    @property
    def deferred_checks(self) -> Sequence[DeferredCheck]: ...


@dataclass(frozen=True)
class _Target:
    policy_path: str
    paper_id: str | None
    sequence_id: str | None
    object_ids: tuple[str, ...]
    whole_parent: bool
    check: CheckResult
    rule: CheckRule


def _field(root: BaseModel, path: str) -> Any:
    """Read only model field paths declared in code; do not execute user strings."""
    value: object = root
    for name in path.split("."):
        if not isinstance(value, BaseModel) or name not in type(value).model_fields:
            raise TypeError(f"Invalid declared policy/result mapping: {path!r}")
        value = getattr(value, name)
    return value


def _expand(
    root: BaseModel, path: str,
) -> Iterator[tuple[CheckResult, tuple[BaseModel, ...]]]:
    """Expand [*] in the official mapping while retaining list objects to locate their namespaces."""
    states: list[tuple[BaseModel, tuple[BaseModel, ...]]] = [(root, ())]
    for token in path.split("."):
        repeated = token.endswith("[*]")
        field = token[:-3] if repeated else token
        next_states = []
        for value, ancestors in states:
            child = _field(value, field)
            if repeated:
                next_states.extend((item, (*ancestors, item)) for item in child)
            else:
                next_states.append((child, ancestors))
        states = next_states
    for value, ancestors in states:
        if not isinstance(value, CheckResult):
            raise TypeError(f"Declared result mapping is not a CheckResult: {path!r}")
        yield value, ancestors


def _quality_address(
    path: str, ancestors: tuple[BaseModel, ...], paper_id: str,
) -> tuple[tuple[str, ...], bool] | None:
    if not ancestors:
        return (paper_id,), True
    item = ancestors[-1]
    if path.startswith("source_reliability.source_traceability.datasets."):
        dataset_id = getattr(item, "dataset_id", None)
        return ((dataset_id,), False) if dataset_id is not None else None
    if path == "experiment_evaluation_alignments":
        return (getattr(item, "experiment_id"), getattr(item, "evaluation_id")), False
    if path == "paper_code_alignment.checks":
        ids = (getattr(item, "component_id"),)
        return (ids if getattr(item, "step_id") is None else (*ids, getattr(item, "step_id"))), False
    if path.startswith("experiments."):
        id_field = "experiment_step_id" if ".experiment_method." in path else "experiment_id"
    elif path.startswith("evaluations."):
        id_field = "evaluation_step_id" if ".evaluation_method." in path else "evaluation_id"
    else:
        raise TypeError(f"Missing quality target mapping: {path!r}")
    return (getattr(item, id_field),), False


def _collect_targets(report: TriageReport, expected_input: TriageInput) -> list[_Target]:
    targets = []
    for binding in report.quality_analyses:
        for path, result_path in QUALITY_CHECK_PATHS.items():
            rule = _field(expected_input.policy, f"quality.{path}")
            if not isinstance(rule, CheckRule):
                raise TypeError(f"Expected CheckRule at quality.{path}")
            for check, ancestors in _expand(binding.analysis, result_path):
                address = _quality_address(path, ancestors, binding.paper_id)
                if address is not None:
                    ids, whole = address
                    targets.append(_Target(f"quality.{path}", binding.paper_id, None,
                                           ids, whole, check, rule))
    for path, result_path in SUITABILITY_CHECK_PATHS.items():
        rule = _field(expected_input.policy, f"suitability.{path}")
        if not isinstance(rule, CheckRule):
            raise TypeError(f"Expected CheckRule at suitability.{path}")
        for check, ancestors in _expand(report.suitability_analysis, result_path):
            sequence_id = getattr(ancestors[0], "sequence_id") if ancestors else None
            if not ancestors:
                ids, whole = (expected_input.scope.scope_id,), True
            elif path.startswith("task_construction.variants."):
                ids, whole = (getattr(ancestors[-1], "variant_id"),), False
            elif ".milestones." in path:
                ids, whole = (getattr(ancestors[-1], "milestone_id"),), False
            else:
                ids, whole = (cast(str, sequence_id),), True
            targets.append(_Target(f"suitability.{path}", None, sequence_id,
                                   ids, whole, check, rule))
    return targets


def _blocking_action(target: _Target, expected_input: TriageInput) -> str | None:
    """Check status/action of reported reasons only; do not traverse aggregation to generate decisions."""
    rule, status = target.rule, target.check.status
    if not rule.required:
        return None
    if status == "fail":
        return None if rule.on_fail == "none" else rule.on_fail
    if status == "unknown" and rule.on_unknown == "review":
        return "review"
    if status == "not_applicable" and not rule.allow_not_applicable:
        return expected_input.policy.on_incomplete
    return None


_PARAMETER_PATHS = frozenset({
    "on_incomplete",
    "quality.min_experiments",
    "quality.min_evaluations",
    "quality.source_reliability.allowed_implementation_origins",
    "quality.paper_code_alignment.required_aspects.experiment",
    "quality.paper_code_alignment.required_aspects.evaluation",
    "suitability.min_viable_sequences",
    "suitability.task_construction.min_milestones",
    "suitability.task_construction.variants.min_feasible_variants",
    "suitability.task_verification.milestones.allowed_grading_modes",
})


def _parameter_reason(
    reason: DecisionReason, parent: str | None, report: TriageReport,
    expected_input: TriageInput, targets: list[_Target], path: str, issues: list[str],
) -> None:
    """Ownership, address, and action of a parameterized reason; an independent evaluator checks triggering conditions."""
    policy = expected_input.policy
    key, paper_id, ids = reason.policy_path, reason.paper_id, tuple(reason.object_ids)
    action = policy.on_incomplete
    valid = False
    papers = {item.paper_id: item.analysis for item in report.quality_analyses}
    if key == "on_incomplete":
        # A missing analysis may use paper_id to identify an existing input paper; do not invent IDs for missing components.
        if parent is None and (paper_id is None or paper_id in expected_input.scope.paper_ids):
            available = {expected_input.scope.scope_id} if paper_id is None else {paper_id}
            for target in targets:
                if target.paper_id == paper_id:
                    available.update(target.object_ids)
            valid = all(item in available for item in ids)
        elif parent is not None and paper_id is None:
            available = {parent}
            for target in targets:
                if target.sequence_id == parent:
                    available.update(target.object_ids)
            valid = all(item in available for item in ids)
    elif key.startswith("quality."):
        analysis = papers.get(paper_id) if paper_id is not None else None
        valid = parent is None and analysis is not None and ids in ((), (paper_id,))
        if key == "quality.source_reliability.allowed_implementation_origins":
            origin = policy.quality.source_reliability
            action = origin.on_disallowed_origin
            valid = valid and origin.implementation_origin_check.required
        elif key.startswith("quality.paper_code_alignment.required_aspects."):
            kind = key.rsplit(".", 1)[1]
            components = getattr(analysis, f"{kind}s") if analysis is not None else []
            available = {getattr(item, f"{kind}_id") for item in components}
            valid = (parent is None and analysis is not None and len(ids) == 1
                     and ids[0] in available and policy.quality.paper_code_alignment.checks.required)
    elif key == "suitability.min_viable_sequences":
        action = policy.suitability.on_insufficient_viable_sequences
        valid = parent is None and paper_id is None and not ids
    elif key == "suitability.task_verification.milestones.allowed_grading_modes":
        rule = policy.suitability.task_verification.milestones.grading_mode_compatibility
        action = rule.on_fail
        valid = (paper_id is None and parent is not None and rule.required and any(
            target.sequence_id == parent and target.object_ids == ids
            and target.policy_path == "suitability.task_verification.milestones.grading_mode_compatibility"
            for target in targets
        ))
    else:
        valid = parent is not None and paper_id is None and ids in ((), (parent,))
        if key.endswith("min_feasible_variants"):
            valid = valid and policy.suitability.task_construction.variant_potential.required
    if not valid:
        issues.append(f"{path}: parameter reason has invalid parent, paper, objects, or disabled rule")
    if reason.action != action:
        issues.append(f"{path}.action: expected {action!r} for {key!r}")


def _check_decision(
    decision: str, reasons: Sequence[DecisionReason], parent: str | None,
    report: TriageReport, expected_input: TriageInput, targets: list[_Target],
    path: str, issues: list[str],
) -> None:
    actions = {item.action for item in reasons}
    expected = "reject" if "reject" in actions else "review" if "review" in actions else "allow"
    if decision != expected:
        issues.append(f"{path}.decision: must be {expected!r} for this level's decision_reasons")
    known_checks = {f"quality.{key}" for key in QUALITY_CHECK_PATHS}
    known_checks.update(f"suitability.{key}" for key in SUITABILITY_CHECK_PATHS)
    for i, reason in enumerate(reasons):
        location = f"{path}.decision_reasons[{i}]"
        if reason.action == "none":
            issues.append(f"{location}.action: none is non-blocking and must not be a decision reason")
            continue
        if reason.policy_path in _PARAMETER_PATHS:
            _parameter_reason(reason, parent, report, expected_input, targets, location, issues)
            continue
        if reason.policy_path not in known_checks:
            issues.append(f"{location}.policy_path: not an allowed check or parameter path")
            continue
        matches = [target for target in targets
                   if target.policy_path == reason.policy_path
                   and target.paper_id == reason.paper_id and target.sequence_id == parent
                   and (target.object_ids == tuple(reason.object_ids)
                        or (not reason.object_ids and target.whole_parent))]
        if not matches:
            issues.append(f"{location}: cannot resolve check in this parent/paper/object namespace")
        elif not any(_blocking_action(target, expected_input) == reason.action for target in matches):
            issues.append(f"{location}.action: no targeted CheckResult and active CheckRule support it")


def _check_deferrals(
    report: TriageReport, expected_input: TriageInput, targets: list[_Target], issues: list[str],
) -> None:
    seen: set[str] = set()
    for i, record in enumerate(report.deferred_checks):
        path = f"report.deferred_checks[{i}]"
        payload = record.model_dump_json()
        if payload in seen:
            issues.append(f"{path}: duplicate deferred record")
        seen.add(payload)
        if record.scope_id != expected_input.scope.scope_id:
            issues.append(f"{path}.scope_id: differs from expected_input.scope.scope_id")
        matches = [target for target in targets
                   if target.policy_path == record.check_path
                   and target.paper_id == record.paper_id
                   and target.object_ids == tuple(record.object_ids)]
        if not matches:
            issues.append(f"{path}: cannot resolve check_path/paper_id/object_ids")
        elif not any(
            target.check.status == "unknown"
            and target.rule.on_unknown == "defer"
            and target.rule.defer_to == record.responsible_stage
            for target in matches
        ):
            issues.append(f"{path}: no targeted unknown allows deferral to this responsible_stage")


def validate_triage_report_semantics(
    report: TriageReport, *, expected_input: TriageInput,
    expected_evaluation: TriageEvaluation,
) -> None:
    """Check the report wrapper, decision references, and independent evaluator result without rerunning analysis validation.

    For the single-file entry point, the caller must validate input/analyses and then
    invoke the evaluator. The unified entry point is
    run.validate_quality_suitability_triage_semantics. expected_evaluation must come
    from current policy, analyses, and resolved budget, not the agent output or another
    copy of the report. Python cannot verify arbitrary caller-provided object provenance.
    """
    issues: list[str] = []
    actual_input = report.triage_input.model_dump(mode="json")
    reference_input = expected_input.model_dump(mode="json")
    for field in reference_input:
        if actual_input[field] != reference_input[field]:
            issues.append(f"report.triage_input.{field}: differs from independent expected_input")
    papers = check_unique((item.paper_id for item in report.quality_analyses),
                          "report.quality_analyses.paper_id", issues)
    extra = sorted(papers - set(expected_input.scope.paper_ids))
    if extra:
        issues.append(f"report.quality_analyses: paper IDs outside input scope {extra!r}")
    # Missing paper analysis is itself incomplete; comparison with the evaluator determines whether it correctly blocks.
    if report.suitability_analysis.scope_id != expected_input.scope.scope_id:
        issues.append("report.suitability_analysis.scope_id: differs from expected_input")
    candidates = report.suitability_analysis.task_construction.sequential_milestone_candidates
    candidate_ids = [item.sequence_id for item in candidates]
    check_unique(candidate_ids, "report.suitability_analysis.candidate_sequence_ids", issues)
    decisions = index_unique(report.sequence_decisions, lambda item: item.sequence_id,
                             "report.sequence_decisions", issues)
    if [item.sequence_id for item in report.sequence_decisions] != candidate_ids:
        issues.append("report.sequence_decisions: must cover every candidate exactly once in declaration order")
    check_unique(report.viable_sequence_ids, "report.viable_sequence_ids", issues)
    viable = [sid for sid in candidate_ids if sid in decisions and decisions[sid].decision == "allow"]
    if report.viable_sequence_ids != viable:
        issues.append("report.viable_sequence_ids: must equal all sequence-level allow IDs in candidate order")

    targets = _collect_targets(report, expected_input)
    _check_decision(report.decision, report.decision_reasons, None, report,
                    expected_input, targets, "report", issues)
    for i, record in enumerate(report.sequence_decisions):
        _check_decision(record.decision, record.decision_reasons, record.sequence_id, report,
                        expected_input, targets, f"report.sequence_decisions[{i}]", issues)
    _check_deferrals(report, expected_input, targets, issues)

    if expected_evaluation is report:
        issues.append("expected_evaluation: must come independently from evaluator, not report itself")
    if report.decision != expected_evaluation.decision:
        issues.append("report.decision: differs from independent evaluator output")
    if report.viable_sequence_ids != list(expected_evaluation.viable_sequence_ids):
        issues.append("report.viable_sequence_ids: differs from independent evaluator output")
    for field in ("sequence_decisions", "decision_reasons", "deferred_checks"):
        actual = [item.model_dump(mode="json") for item in getattr(report, field)]
        expected = [item.model_dump(mode="json") for item in getattr(expected_evaluation, field)]
        if actual != expected:
            issues.append(f"report.{field}: differs from independent evaluator output (including order)")
    if issues:
        raise TriageSemanticError(issues)


__all__ = ["TriageEvaluation", "validate_triage_report_semantics"]

