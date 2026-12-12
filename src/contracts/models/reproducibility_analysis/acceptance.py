"""Expected outcomes, their provenance, and proposed acceptance rules.

These are acceptance specifications; they do not generate checkers, run tests, or produce pass/fail execution results.
Natural-language and formula fields are data and are not executed through eval or similar mechanisms.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import OracleKind
from ..quality_suitability_triage.suitability_policy import GradingMode
from .common import ContractModel, EvidenceRef, NonEmptyStr


FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
NonNegativeFloat = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class OracleSpec(ContractModel):
    """Basis for expected results and its limitations; reference source code is not automatically independent truth.

    proposed means an oracle remains to be constructed or derived; located means an
    existing basis has been found, not verified correct or executable. Record conflicts
    through issues. Explain independence relative to the implementation and claim being
    checked; a separate file alone does not establish independent status.
    """

    oracle_id: NonEmptyStr = Field(description="Unique within current plan.oracles for acceptance conditions to reference.")
    kind: OracleKind = Field(description="Type of basis for expected results; reference_implementation does not automatically mean independent or correct.")
    description: NonEmptyStr
    availability: Literal["located", "proposed", "unknown"] = Field(
        default="unknown",
        description="located means a basis was found, proposed means construction or derivation remains, and unknown means unknown; none means verification ran.",
    )
    artifact_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference oracle-bearing material in plan.artifacts; [] is allowed for bases such as pure mathematics without specific artifacts.",
    )
    independence: Literal["independent", "shared_source", "unknown"] = Field(
        default="unknown",
        description="Independence relative to the implementation and claim being checked, justified in independence_reason; do not infer independence from artifact ID overlap. unknown means unconfirmed.",
    )
    independence_reason: NonEmptyStr = Field(description="Explain whether implementation, data, or derivation sources are shared; file location alone cannot prove independence.")
    limitations: list[NonEmptyStr] = Field(default_factory=list, description="Known scope and limitations; [] does not guarantee the absence of limitations.")
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference issue_id in plan.issue_resolutions identifying materials, derivations, or confirmations still missing for the oracle.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ExpectedOutcome(ContractModel):
    """State expected relationships, values, or reference artifacts, allowing pending determination.

    description supports matrices, sets, mathematical properties, and other non-scalar expectations.
    reference_artifact_ref may point to a future reference artifact, in which case consumers wait for
    its creation and acceptance. scalar_value=null does not mean zero; use pending when expected
    remains undetermined, recording the determination method in criterion.pending_issue_refs.
    """

    description: NonEmptyStr = Field(description="Expected value, relationship, set, or property, not an actual post-execution observation.")
    determination: Literal["specified", "pending"] = Field(
        description="specified means the expectation is stated; pending means undetermined and the owning criterion's pending_issue_refs records how it will be determined.",
    )
    scalar_value: bool | int | FiniteFloat | str | None = Field(
        default=None,
        description="Optional scalar expectation; null means no scalar was supplied, not zero. Use descriptions or reference artifacts for non-scalar expectations.",
    )
    reference_artifact_ref: NonEmptyStr | None = Field(
        default=None,
        description="When non-null, reference a nonempty artifact_id present in current plan.artifacts; overlap with target_artifact_refs and reuse of a prior-attempt artifact retained in the current plan are allowed. description, comparison, and verification_method specify actual comparison content and version; identical IDs alone do not invalidate comparison. null means unbound; planned artifacts still require production and acceptance.",
    )
    derivation: NonEmptyStr | None = Field(
        default=None,
        description="Derivation of the expected value or property; null means none supplied and does not establish the expectation.",
    )


class ComparisonRule(ContractModel):
    """Declaration of comparison rules. Parameters needed for numeric/range/statistical comparisons require a basis.

    null tolerance means unspecified; the caller must not silently replace it with zero.
    rule explains applicable norms, scales, relative-error denominators, NaN/missing-value
    handling, statistics, and similar details. tolerance_basis distinguishes source requirements,
    theoretical derivation, and later calibration; uncalibrated does not mean stable.
    """

    kind: Literal["exact", "numeric", "range", "property", "statistical", "rubric"] = Field(
        description="Select exact, numerical, range, property, statistical, or rubric comparison; specify the decision method in rule.",
    )
    rule: NonEmptyStr = Field(description="Specify compared objects, norms/scales, bounds, missing-value handling, or statistical decisions; formula text is not executed automatically.")
    unit: NonEmptyStr | None = Field(default=None, description="Unit of the compared quantity; null means unspecified, not automatically dimensionless.")
    normalization: NonEmptyStr | None = Field(
        default=None,
        description="Normalization, ordering, or variable-alignment convention applied before comparison; null means unspecified.",
    )
    absolute_tolerance: NonNegativeFloat | None = Field(
        default=None,
        description="Absolute error tolerance in the compared quantity's units; null means unspecified and cannot automatically be replaced by zero.",
    )
    relative_tolerance: NonNegativeFloat | None = Field(
        default=None,
        description="Relative error proportion; denominator and scale are explained in rule. null means unspecified and cannot automatically be replaced by zero.",
    )
    lower_bound: FiniteFloat | None = Field(default=None, description="Lower bound for range comparison; rule specifies open/closed status and null means unspecified.")
    upper_bound: FiniteFloat | None = Field(default=None, description="Upper bound for range comparison; rule specifies open/closed status and null means unspecified.")
    tolerance_basis: NonEmptyStr | None = Field(
        default=None,
        description="Whether tolerance comes from a source requirement, theoretical derivation, or future calibration; null does not mean the threshold is reliable.",
    )


class AcceptanceCriterion(ContractModel):
    """Acceptance claim for an observable object, defined once in the plan and referenced at each level.

    role distinguishes preconditions, execution/artifact validity, and support for source claims.
    Accurately report results inconsistent with the paper; do not rewrite results to pass
    claim_agreement. The criterion has no execution status; later result contracts record
    observations and conclusions.

    verification_method explains how to obtain the observable, and required_evidence what to
    retain. When grading_mode=hybrid, aggregation_rule explains combining hard checks and judgment.
    pending_issue_refs identifies missing specifications or verification evidence.
    """

    criterion_id: NonEmptyStr = Field(description="Unique within current plan.acceptance_criteria, referenced by acceptance and preconditions at each level.")
    role: Literal["precondition", "artifact_correctness", "protocol_validity", "claim_agreement"] = Field(
        description="Distinguish start preconditions, artifact correctness, protocol validity, and support for source claims; this field is not an execution result.",
    )
    target_artifact_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference checked artifacts in current plan.artifacts; each ID must be nonempty and resolvable, and may overlap expected.reference_artifact_ref or oracle.artifact_refs. [] means no specific artifact binding, not complete acceptance.",
    )
    observable: NonEmptyStr = Field(description="Quantity, state, structure, or behavior to actually obtain and inspect.")
    expected: ExpectedOutcome = Field(description="Declare the expectation and its determination status; do not store post-execution observations.")
    comparison: ComparisonRule = Field(description="How to compare actual observations with expectations, including applicable tolerances and normalization.")
    oracle_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference oracle_id in plan.oracles; [] means no explicitly bound basis and does not establish a reliable judgment.",
    )
    verification_method: NonEmptyStr = Field(description="Explain how to obtain the observable and compare it; this is a verification plan, not an executed checker.")
    grading_mode: GradingMode | None = Field(
        default=None,
        description="hard is a hard check, llm a judgment, and hybrid a combination; null means undecided, not automatically hard.",
    )
    aggregation_rule: NonEmptyStr | None = Field(
        default=None,
        description="Rule combining hard checks and judgment; required for hybrid, null means unspecified.",
    )
    repetitions: int | None = Field(default=None, ge=1, description="Planned number of repetitions; null means unspecified, not automatically one.")
    required_evidence: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Records or materials to retain for acceptance; this is an evidence requirement, not evidence already obtained.",
    )
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference issue_id in plan.issue_resolutions for unresolved expected outcome, rule, or implementation conditions.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["OracleSpec", "ExpectedOutcome", "ComparisonRule", "AcceptanceCriterion"]
