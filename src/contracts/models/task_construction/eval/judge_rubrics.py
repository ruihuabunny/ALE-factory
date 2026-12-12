"""Draft input and output contract (0.2) for the Stage 6 judge-rubrics writing agent.

Use the caller-selected and confirmed Stage 5 final reproduction result as the
reference GT, writing private rubrics around the scientific results actually
required by the public task. For example, evaluate Table 5 summary metrics and
conclusions for the OSQP main experiment rather than mechanically establishing
numerical checks for every QP solution. GT is an empirical reference under
these experimental conditions, not a claim of unique mathematical truth in all
environments. Final results default to 90%, qualitative and quantitative
intermediates to 3% and 7%; intermediates total at most 10%. Tolerances explicitly
account for experimental uncertainty; scientific convention differences are
compared separately and their effects explained, not absorbed by widening tolerance.

This module only declares fields, types, basic constraints, and judgment
semantics. It does not read files, score, add cross-field validation, or require
an executable verifier or verifier self-check. Partial drafts and specific
gaps may be saved; the stage decides whether to fix and publish them.
Reference values, tolerances, rubrics, and private sources are not written
directly into the public TASK.md.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr


class JudgeRubricsSourceRef(ContractModel):
    """Location of actual material or artifacts; the agent need not compute hashes."""

    ref: NonEmptyStr
    pointer: str = Field(
        default="", description="Internal location such as a JSON Pointer, section, or table row/column; empty means the whole material.",
    )


class JudgeRubricsReferenceRoot(ContractModel):
    """Stage 5 private reference directory to read as needed, without inlining a complete directory listing."""

    path: NonEmptyStr
    description: NonEmptyStr = Field(description="Owning repository and the purpose of final results or related run records.")


class JudgeRubricsConstructionInput(ContractModel):
    """Stage-fixed input, excluding Stage 8 results to be evaluated."""

    schema_version: Literal["0.2"] = "0.2"
    input_id: NonEmptyStr
    task_prompt_ref: JudgeRubricsSourceRef = Field(description="The public task and completion criteria for this invocation.")
    stage5_result_ref: JudgeRubricsSourceRef = Field(
        description=(
            "Caller-selected Stage 5 final result entry point, or saved private FindReproductionResultsResult file index. "
            "The index only locates files; actual Stage 5 artifacts referenced by result_files are the sources of GT/evidence. "
            "The stage handles later readable mounts and path translation; do not guess the latest attempt."
        ),
    )
    reproducibility_context_ref: JudgeRubricsSourceRef | None = None
    reference_roots: list[JudgeRubricsReferenceRoot] = Field(default_factory=list)
    evaluation_context_ref: JudgeRubricsSourceRef | None = Field(
        default=None,
        description="Known machine, resources, dependency versions, and experiment conditions; explain relevant statistical conventions even on the same machine.",
    )


class JudgeRubricMetric(ContractModel):
    """Stage 5 GT, experimental uncertainty, and allowable deviation for one final or intermediate metric.

    Quantitative curve comparison may use actual values at fixed horizontal-axis
    thresholds, normalized area, and other summaries. Scope states alignment,
    definitions, units, and extraction; GT references actual curve or derived
    statistical artifacts. Inlining all arrays or checking every solver solution
    individually is not required.
    """

    name: NonEmptyStr = Field(description="Metric name, such as solver time ratio or success count at a precision level.")
    scope: NonEmptyStr = Field(
        description="Comparable conditions such as table row/column, instance set, precision, solver, units, and statistical convention.",
    )
    reference_value: float = Field(allow_inf_nan=False, description="Value actually extracted from the selected Stage 5 artifact.")
    reference_ref: JudgeRubricsSourceRef = Field(description="Stage 5 artifact and internal location identifying this GT.")
    absolute_tolerance: float = Field(ge=0, allow_inf_nan=False)
    relative_tolerance: float = Field(
        ge=0, allow_inf_nan=False, description="Expressed as a proportion, e.g. 0.10 means 10%, not the percentage number 10.",
    )
    uncertainty_assessment: NonEmptyStr = Field(
        description=(
            "Experimental uncertainty relevant to this metric and evidence limitations, such as timing, system load, thread scheduling, "
            "random seeds, repeat-run variation, or finite samples. Distinguish observed variation from unmeasured possible sources; "
            "explain how uncertainty enters tolerance design and do not ignore it merely because runs use the same machine."
        ),
    )
    tolerance_basis: NonEmptyStr = Field(
        description=(
            "Use uncertainty_assessment to explain how absolute/relative tolerances cover reasonable experimental variation "
            "while distinguishing substantive result differences. An explicit conservative design choice is allowed; disclose if not empirically calibrated. "
            "Do not present a single Stage 5 result as a measured variation range, adjust based on Stage 8 results, "
            "or hide systematic scientific-convention differences by widening tolerance."
        ),
    )
    candidate_evidence: NonEmptyStr = Field(
        description=(
            "Guide the judge to comparable metrics in the candidate's reproduction/, reports, or relevant artifacts; "
            "describe scientific meaning and identification without adding fixed filenames, formats, or per-instance solution submissions for scoring."
        ),
    )


class JudgeRubricProtocolCondition(ContractModel):
    """Stage 5 scientific convention and how the judge should compare Stage 8's actual convention.

    Construction fixes reference conventions, candidate requirements, and
    evidence methods only. The later judge observes and reports actual Stage 8
    settings, differences, and impacts. Convention checks belong to relevant
    result items, not a separate process scoring group.
    """

    name: NonEmptyStr
    reference_setting: NonEmptyStr = Field(description="Stage 5's actual effective scientific convention and its meaning.")
    reference_refs: list[JudgeRubricsSourceRef] = Field(default_factory=list)
    candidate_requirement: NonEmptyStr = Field(description="Scientific semantics the public task requires Stage 8 to follow.")
    comparison_instructions: NonEmptyStr = Field(
        description=(
            "Guide the judge to read actual Stage 8 settings, compare them with Stage 5, and report differences, evidence, and effects on relevant results. "
            "For example, Stage 5 uses max_iter=10**9 to express an approximately unlimited iteration count while Stage 8 truncates at 4000. "
            "Distinguish scientific-semantic differences from equivalent implementations; do not require literal equality of every implementation detail or parameter. "
            "Explain how violation of a public convention affects this result item, do not treat candidate protocol deviations as judge faults, "
            "and do not apply arbitrary uniform penalties to all unrelated results."
        ),
    )


class JudgeRubricCriterion(ContractModel):
    """A scientific-result judgment item that may contain multiple numerical metrics."""

    criterion_id: NonEmptyStr
    score_group: Literal["final_result", "intermediate_qualitative", "intermediate_quantitative"] = Field(
        description="Final result, qualitative intermediate, or quantitative intermediate; group by what is evaluated, not file type.",
    )
    target_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list, description="Locations of scientific objectives or completion criteria in the public task.",
    )
    objective: NonEmptyStr = Field(description="The specific scientific result to judge; do not mechanically copy reference operations.")
    weight: float = Field(
        default=1.0, gt=0, allow_inf_nan=False,
        description="Relative weight normalized only within the score_group; does not change that group's total score budget.",
    )
    reference_summary: NonEmptyStr = Field(
        description="Corresponding selected Stage 5 result or conclusion; qualitative objectives also require an actual reference basis.",
    )
    reference_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list, description="Locations of Stage 5 artifacts supporting the result, experimental conventions, and interpretation.",
    )
    metrics: list[JudgeRubricMetric] = Field(
        default_factory=list, description="Final or intermediate metrics actually requiring comparison; may be empty for a purely qualitative judgment.",
    )
    protocol_conditions: list[JudgeRubricProtocolCondition] = Field(
        default_factory=list, description="Stage 5/Stage 8 scientific convention comparisons needed to judge comparability of this result.",
    )
    evaluation_instructions: NonEmptyStr = Field(
        description=(
            "Complete pass/fail conditions: how to gather evidence, check relevant experimental conventions, compare metrics, and judge conclusions. "
            "Compare each metric using abs(candidate-reference) <= absolute_tolerance + "
            "relative_tolerance * abs(reference); specify how this item's conditions combine. "
            "Same-machine performance still allows prespecified deviations based on experimental uncertainty; do not require copying reference code or operations. "
            "Evaluate scientific information and quantitative agreement for intermediate results; file existence, format, or layout does not replace reproduction quality. "
            "Do not ignore public experiment-convention deviations affecting results merely because values are close; "
            "do not introduce new scientific tasks, fixed solution routes, or implicit submission interfaces in private rubrics."
        ),
    )


class JudgeRubricsScoreAllocation(ContractModel):
    """Total score budget; the three shares should sum to 1 and intermediate shares to at most 0.10.

    The model keeps basic field constraints only and adds no cross-field
    validation. Fix shares during construction, transfer any intermediate
    budget reduction to final results, set inapplicable intermediate groups
    to 0 in advance, and do not invent artifacts.
    """

    final_result: float = Field(default=0.90, ge=0.90, le=1, allow_inf_nan=False)
    intermediate_qualitative: float = Field(default=0.03, ge=0, le=0.10, allow_inf_nan=False)
    intermediate_quantitative: float = Field(default=0.07, ge=0, le=0.10, allow_inf_nan=False)


class JudgeRubricsSpec(ContractModel):
    """Private scoring specification fixed before rollout, not a runtime judge evaluation result."""

    summary: NonEmptyStr
    criteria: list[JudgeRubricCriterion] = Field(
        default_factory=list, description="Write at the granularity of task results; an empty list is only a draft and cannot automatically pass.",
    )
    score_allocation: JudgeRubricsScoreAllocation = Field(default_factory=JudgeRubricsScoreAllocation)
    scoring_rule: Literal["grouped_weighted_binary"] = Field(
        default="grouped_weighted_binary",
        description=(
            "Each item passes=1 or fails=0 under evaluation_instructions; when every item is assessable, "
            "first compute sum(weight * item_score) / sum(weight) within each score_group, "
            "then sum using score_allocation weights, in [0,1]; save item verdicts and total score separately. "
            "Groups with zero share do not score; nonzero groups must have criteria, and empty groups cannot automatically receive full credit. "
            "Final results default to 90%, intermediate qualitative to 3%, and quantitative to 7%; intermediates total at most 10%. "
            "Adding intermediate items or splitting metrics cannot exceed group budgets, and the same actual metric is not scored twice. "
            "An intermediate failure deducts only its corresponding group share and cannot erase earned final-result credit."
        ),
    )
    missing_evidence_policy: Literal["fail_affected_criterion"] = Field(
        default="fail_affected_criterion",
        description="When the candidate lacks necessary results or evidence required by the public task, the relevant item fails and is not automatically deleted.",
    )
    judge_error_policy: Literal["unassessable_no_overall_score"] = Field(
        default="unassessable_no_overall_score",
        description=(
            "When private references are missing, conditions are incomparable for reasons not caused by the candidate, judge tools fail, or the rubric is ambiguous, "
            "retain unassessable and its reason for the affected item and produce no numerical overall score; do not disguise it as candidate fail/pass "
            "or temporarily widen tolerance or remove the item and renormalize. "
            "When the candidate violates a public scientific convention, judge fail under the relevant criterion's fixed rules; "
            "do not use unassessable to evade scoring."
        ),
    )


class JudgeRubricsConstructionIssue(ContractModel):
    """A specific construction gap; do not invent GT or tolerance to complete a draft."""

    description: NonEmptyStr
    affected_target_refs: list[JudgeRubricsSourceRef] = Field(default_factory=list)
    source_refs: list[JudgeRubricsSourceRef] = Field(default_factory=list)
    needed_information: NonEmptyStr


class JudgeRubricsConstructionResult(ContractModel):
    """Output of a rubrics-writing invocation, not proof of publication or a candidate score."""

    schema_version: Literal["0.2"] = "0.2"
    input_id: NonEmptyStr
    rubrics: JudgeRubricsSpec | None = Field(
        description="May be null or a partial draft with issues saved; the stage coordinates and fixes the final version.",
    )
    issues: list[JudgeRubricsConstructionIssue] = Field(default_factory=list)


__all__ = [
    "JudgeRubricsSourceRef", "JudgeRubricsReferenceRoot",
    "JudgeRubricsConstructionInput", "JudgeRubricMetric", "JudgeRubricProtocolCondition",
    "JudgeRubricCriterion", "JudgeRubricsScoreAllocation", "JudgeRubricsSpec",
    "JudgeRubricsConstructionIssue", "JudgeRubricsConstructionResult",
]
