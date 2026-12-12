"""Output contract for the judge called by the Stage 7 verifier in a Harbor trial.

The caller binds input_id to this trial and the fixed Stage 6 rubrics. The judge
returns verdicts and candidate evidence per criterion. The verifier checks
coverage, performs numerical comparisons, and scores by group; the runtime
records an error when the judge call does not return a valid result.

All candidate_evidence reuses the Stage 6 {ref, pointer} structure: ref is
relative to the candidate root, and pointer locates rows, columns, fields, or
sections within a file. Cite only locations actually inspected; when evidence
cannot be found, return an empty list and explain it in the relevant field.
"""

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr
from .judge_rubrics import JudgeRubricsSourceRef


class JudgeMetricObservation(ContractModel):
    """Evidence for one quantitative metric of the current criterion."""

    metric_index: int = Field(ge=0, strict=True, description="Zero-based index in Stage 6 criterion.metrics.")
    candidate_value: float | None = Field(
        strict=True, allow_inf_nan=False,
        description="Finite value obtained from candidate artifacts using the rubric's conventions; null if unavailable, with the reason in note.",
    )
    candidate_evidence: list[JudgeRubricsSourceRef] = Field(description="Candidate evidence used to read or calculate the metric.")
    note: str = Field(description="Explanation of extraction, unit conversion, or missing data as needed; directly comparable readings may use an empty string.")


class JudgeProtocolObservation(ContractModel):
    """Record the candidate experiment's actual setting and its effect on the current criterion."""

    condition_index: int = Field(
        ge=0, strict=True, description="Zero-based index in Stage 6 criterion.protocol_conditions.",
    )
    observed_setting: NonEmptyStr | None = Field(description="Effective setting supported by evidence; null if undetermined.")
    candidate_evidence: list[JudgeRubricsSourceRef] = Field(description="Candidate evidence supporting the setting or difference.")
    impact: NonEmptyStr = Field(description="Comparability with the reference convention, effects on this item, or aspects unresolved by existing evidence.")


class JudgeCriterionResult(ContractModel):
    """A conclusion following one Stage 6 criterion's evaluation_instructions."""

    criterion_id: NonEmptyStr = Field(description="The criterion_id in the fixed rubrics.")
    verdict: Literal["pass", "fail", "unassessable"] = Field(
        description="Judge pass/fail under the rubric; fail when necessary candidate evidence is missing; use unassessable when private reference or evaluation-side issues prevent judgment.",
    )
    reason: NonEmptyStr = Field(description="Explain the verdict using this item's conditions and evidence; when evidence is missing, state where it was sought and why it is missing.")
    candidate_evidence: list[JudgeRubricsSourceRef] = Field(
        description="Candidate evidence directly supporting a qualitative conclusion or cross-metric judgment; observation references need not be repeated.",
    )
    metric_observations: list[JudgeMetricObservation] = Field(
        description="Record each rubric metric once; use [] when this item has no metrics.",
    )
    protocol_penalty_share: float | None = Field(
        default=None, ge=0, le=1, allow_inf_nan=False, strict=True,
        description="The share (0–1) of this criterion's base contribution affected by a confirmed 20% protocol deduction; null if undetermined.",
    )
    protocol_observations: list[JudgeProtocolObservation] = Field(
        description="Record each rubric protocol condition once; use [] when this item has no protocol conditions.",
    )


class JudgeEvaluationResult(ContractModel):
    """Structured output of one judge invocation, aggregated by the verifier against fixed rubrics."""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="Return the evaluation input identifier unchanged.")
    criterion_results: list[JudgeCriterionResult] = Field(
        description="Return each criterion from the fixed rubrics exactly once, aligned by criterion_id.",
    )


__all__ = [
    "JudgeMetricObservation",
    "JudgeProtocolObservation",
    "JudgeCriterionResult",
    "JudgeEvaluationResult",
]
