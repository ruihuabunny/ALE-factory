"""Compute the fixed Stage 6 grouped reward from one judge response."""
from math import isclose

from ...contracts.models.task_construction.eval.agent_judge import JudgeEvaluationResult
from ...contracts.models.task_construction.eval.judge_rubrics import JudgeRubricsSpec


def check_rubric(spec: JudgeRubricsSpec) -> None:
    ids = [c.criterion_id for c in spec.criteria]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Rubric needs nonempty criteria with unique ids.")
    allocation = spec.score_allocation.model_dump()
    if not isclose(sum(allocation.values()), 1.0, rel_tol=0, abs_tol=1e-9):
        raise ValueError("Rubric group allocations must sum to one.")
    for group, share in allocation.items():
        if share and not any(c.score_group == group for c in spec.criteria):
            raise ValueError(f"Positive allocation for empty group {group}.")


def _by_index(items, field, count):
    mapped = {getattr(item, field): item for item in items}
    if len(items) != count or set(mapped) != set(range(count)):
        raise ValueError(f"Incomplete or duplicate {field} in judge response.")
    return mapped


def score(spec: JudgeRubricsSpec, result: JudgeEvaluationResult) -> dict:
    check_rubric(spec)
    answers = {row.criterion_id: row for row in result.criterion_results}
    if len(answers) != len(result.criterion_results) or set(answers) != {c.criterion_id for c in spec.criteria}:
        raise ValueError("Judge criteria do not match frozen rubric.")
    allocation = spec.score_allocation.model_dump()
    earned = dict.fromkeys(allocation, 0.0)
    weights = dict.fromkeys(allocation, 0.0)
    details = []
    assessable = True
    for c in spec.criteria:
        row = answers[c.criterion_id]
        values = _by_index(row.metric_observations, "metric_index", len(c.metrics))
        _by_index(row.protocol_observations, "condition_index", len(c.protocol_conditions))
        comparisons = []
        for i, metric in enumerate(c.metrics):
            x = values[i].candidate_value
            limit = metric.absolute_tolerance + metric.relative_tolerance * abs(metric.reference_value)
            comparisons.append(dict(metric_index=i, candidate_value=x, reference_value=metric.reference_value,
                                    tolerance=limit, within_tolerance=None if x is None else abs(x - metric.reference_value) <= limit))
        # The rubric's evaluation_instructions define the logic combining metrics.
        # Arithmetic comparisons alone do not determine a scientific verdict.
        fraction = row.protocol_penalty_share
        adjusted = None
        if row.verdict == "unassessable":
            assessable = False
        else:
            if c.protocol_conditions and fraction is None:
                raise ValueError(f"Missing protocol_penalty_share for {c.criterion_id}")
            if fraction and not c.protocol_conditions:
                raise ValueError(f"Unexpected protocol penalty for {c.criterion_id}")
            adjusted = float(row.verdict == "pass") * (1 - .20 * (fraction or 0.0))
            earned[c.score_group] += c.weight * adjusted
        weights[c.score_group] += c.weight
        details.append(dict(criterion_id=c.criterion_id, group=c.score_group, weight=c.weight,
                            verdict=row.verdict, comparisons=comparisons, protocol_penalty_share=fraction,
                            adjusted_score=adjusted))
    groups = ({g: earned[g] / weights[g] for g in allocation if weights[g]} if assessable else {})
    return dict(criteria=details, groups=groups, allocation=allocation,
                score=sum(allocation[g] * v for g, v in groups.items()) if assessable else None)
