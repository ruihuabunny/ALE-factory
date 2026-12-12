"""Shared types and check contracts for quality_suitability_triage.

This file contains base models, shared types and enumerations, CheckResult,
CheckRule, rule factories, and DeferredCheck. It does not import stage policy or
analysis modules, avoiding circular dependencies.

SuitabilityPolicy and ExecutionConstraints are defined in suitability_policy.py;
quality rules are defined in quality_policy.py. Both policy modules reuse these
base types, and triage.py combines a complete TriagePolicy. This module does not
import them back.

This file defines fields, types, and basic constraints only. Cross-field
consistency, evidence conditions, ID references, and coverage checks belong to
src/contracts/validation/quality_suitability_triage/. The stage evaluator
computes admission decisions; models do not add semantic validation decorators.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..repo_discovery.common import EvidenceRef


SCHEMA_VERSION = Literal["0.1"]


NonEmptyStr = Annotated[str, Field(min_length=1)]


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


GitCommitSha = Annotated[str, Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]


CheckStatus = Literal["pass", "fail", "unknown", "not_applicable"]


TriageDecision = Literal["allow", "review", "reject"]


BlockingAction = Literal["none", "review", "reject"]


DeferredStage = Literal["reproducibility_analysis"]


KnownImplementationOrigin = Literal["author", "third_party", "mixed"]


ImplementationOrigin = Literal["author", "third_party", "mixed", "unknown"]


AlignmentAspect = Literal[
    "mathematical_formulation",
    "computational_algorithm",
    "assumption",
    "data_processing",
    "experiment_setup",
    "metric_definition",
    "baseline_definition",
    "ground_truth",
    "output_definition",
    "reported_result_traceability",
]


class ContractModel(BaseModel):
    """Base configuration shared by this stage."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_default=True,
    )


class CheckResult(ContractModel):
    """A scoped check result, not a final admission decision.

    pass/fail require supporting evidence; unknown requires explicit pending
    checks. A pass may retain later execution checks outside its scope; nonempty
    pending_checks do not automatically block admission. Explain applicability
    of not_applicable in reason; policy determines whether it is acceptable.
    Local validation cannot prove evidence authentic or arguments valid, and
    cannot replace full semantic validation.
    """

    status: CheckStatus
    scope: NonEmptyStr = Field(description="Proposition checked, object, and actual scope covered.")
    reason: NonEmptyStr = Field(description="Basis and limitations of the conclusion, or reason for non-applicability.")
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[NonEmptyStr] = Field(default_factory=list)


class CheckRule(ContractModel):
    """How one check participates in admission; not a check result.

    required=False disables only mandatory admission for this check, not
    validation of output structure, ID references, or evidence consistency,
    and does not permit a fabricated pass. A non-required fail/N/A does not
    block admission; unknown still generates a handoff record when
    on_unknown='defer', and retains only the analysis result when set to review.
    With required=True:
    - pass satisfies the rule; fail uses on_fail; unknown uses on_unknown.
    - not_applicable is acceptable only if justified and
      allow_not_applicable=True; otherwise use TriagePolicy.on_incomplete
      without rewriting it as an actual fail.
    - Insufficient check coverage uses on_incomplete; omissions cannot
      automatically become deferrable unknowns.
    defer retains unknown and lets the evaluator generate DeferredCheck; it
    permits further analysis only, not experiment execution or task publication.
    review can likewise enter reproducibility_analysis when the overall report
    permits handoff, but is not defer and does not automatically produce a
    DeferredCheck. Preserve facts and pending_checks of non-required checks.

    Unless explicitly configured, required checks default fail -> reject and
    unknown -> review; optional checks default fail -> none and unknown -> defer.
    defer_to defaults to reproducibility_analysis when deferred and None
    otherwise. Explicit parameters, including defer_to=None, are preserved;
    inconsistent combinations still fail policy semantic validation. none means
    no blocking reason and cannot be written as DecisionReason in the report.
    Default factories depend on preceding fields: required and on_unknown must
    remain before their dependents.
    """

    required: bool = True
    on_fail: BlockingAction = Field(
        default_factory=lambda data: "reject" if data["required"] else "none"
    )
    on_unknown: Literal["review", "defer"] = Field(
        default_factory=lambda data: "review" if data["required"] else "defer"
    )
    allow_not_applicable: bool = False
    defer_to: DeferredStage | None = Field(
        default_factory=lambda data: (
            "reproducibility_analysis" if data["on_unknown"] == "defer" else None
        )
    )


def _coverage_rule() -> CheckRule:
    return CheckRule(on_fail="review")


def _deferred_rule() -> CheckRule:
    return CheckRule(on_unknown="defer", defer_to="reproducibility_analysis")




class DeferredCheck(ContractModel):
    """A handoff record created by the evaluator for an unknown the rule allows to be deferred, saved in TriageReport.

    check_path is a rule path, not natural language and not code for eval to
    execute, such as quality.experiments.method_rigor or
    suitability.execution.resource_feasibility. object_ids are IDs already in
    the result; their namespace follows the check path/result type, while
    scope_id binds them to the input scope. Cross-paper quality checks must also
    specify paper_id. The evaluator must verify that the rule allows defer,
    the responsible stage matches the rule, and the target result is unknown.
    allow/review/reject reports may all hand off relevant common items and
    deferred checks of explicitly selected candidates to reproducibility_analysis;
    reject enters repair planning without rewriting the original decision or
    closing checks. Downstream must still collect relevant original fail/unknown,
    passes with pending checks, and optional checks. This list does not replace
    all outstanding issues; an existing plan does not mean verification is done.
    """

    scope_id: NonEmptyStr
    check_path: Annotated[
        str, Field(pattern=r"^(?:quality|suitability)\.[A-Za-z_][A-Za-z0-9_.]*$")
    ]
    paper_id: NonEmptyStr | None = None
    object_ids: list[NonEmptyStr] = Field(min_length=1)
    responsible_stage: DeferredStage
    reason: NonEmptyStr
    required_evidence: list[NonEmptyStr] = Field(min_length=1)


