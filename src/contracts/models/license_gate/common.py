"""License evidence, policy, and decisions for fixed workflow materials.

LicenseInfo records license facts and coverage gaps; LicenseGatePolicy defines
required uses and actions; the evaluator generates LicenseGateDecision. Factory
license admission admits allow/review equally and skips reject; later analysis,
builds, and reproduction are not reblocked by license review. Admission does not
rewrite original decisions, evidence, pending checks, or obligations.
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ..repo_discovery.common import PaperIdentity
from ..repo_discovery.repo_discovery_analysis import DatasetIdentity, RepoIdentity


SCHEMA_VERSION = Literal["0.2"]
NonEmptyStr = Annotated[str, Field(min_length=1)]
UseScenario = Literal["academic", "commercial"]
UseAction = Literal["execute", "modify", "redistribute"]
MaterialType = Literal["paper", "repo", "dataset"]
PermissionStatus = Literal["allowed", "conditional", "prohibited", "unknown"]
GateOutcome = Literal["allow", "review", "reject"]
ObligationType = Literal[
    "attribution",
    "include_license",
    "include_notices",
    "mark_changes",
    "provide_source",
    "same_license",
    "other",
]


class ContractModel(BaseModel):
    """Shared base configuration; validation/evaluator checks cross-object and business rules."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_default=True,
    )


class EvidenceRef(ContractModel):
    """Evidence locating a specific material version; summary explains it, and quote is an original excerpt."""

    evidence_id: NonEmptyStr
    location: NonEmptyStr = Field(
        description="A snapshot-relative path and line number, external URL and section/page, or location of an obligation-fulfillment artifact."
    )
    summary: NonEmptyStr = Field(description="The evidence content and the specific assessment it supports.")
    quote: NonEmptyStr | None = Field(default=None, description="Optional excerpt from the original.")
    source_version: NonEmptyStr | None = Field(
        default=None,
        description="Version or content hash for external material; repository snapshot evidence uses LicenseInfo.commit_sha.",
    )


class ApplicableScope(ContractModel):
    """Material scope covered by the license; uses and actions are expressed by PermissionAssessment."""

    scope_id: NonEmptyStr = Field(description="Material-scope identifier unique within this LicenseInfo.")
    applicable_scope: NonEmptyStr = Field(
        description="Description of the covered scope, such as repository-owned source, a full paper, or a dataset subset."
    )
    locations: list[NonEmptyStr] = Field(
        min_length=1,
        description="Files, directories, sections, URLs, or dataset subset locations corresponding to the scope; not interpreted as globs.",
    )
    applicable_evidence: list[EvidenceRef] = Field(
        description="Evidence supporting the covered scope; an empty list means the scope claim is not yet substantiated."
    )


class UserObligation(ContractModel):
    """A license obligation confirmed applicable to the parent permission assessment's use and action.

    obligation_trigger retains the triggering condition; the evaluator does not
    parse its natural language. If undetermined, the parent PermissionAssessment
    should be unknown and record pending checks. other denotes an obligation outside
    the enumeration, requiring human or specialized review.
    """

    obligation_id: NonEmptyStr
    obligation_type: ObligationType
    trigger_actions: list[UseAction] = Field(min_length=1)
    obligation_trigger: NonEmptyStr = Field(description="Triggering conditions specified by the license text.")
    obligation_description: NonEmptyStr = Field(description="Specific obligation to fulfill and its scope.")
    evidence: list[EvidenceRef] = Field(min_length=1)


class PermissionAssessment(ContractModel):
    """Assess one use and action under the parent LicenseAssessment's scope and selected license route.

    execute means running code or using data in experiments; it is not general
    authorization for copying, training, redistribution, or other rights. Uses
    outside UseAction require contract extension or review. academic/commercial
    are use labels, not mutually exclusive legal classifications; assess as needed.

    allowed: confirmed permitted with no obligations triggered in context.
    conditional: permitted with obligations; retain both even if fulfilled.
    prohibited: evidence explicitly disallows the action.
    unknown: evidence, interpretation, or conditions are insufficient, including
    when no license is found.
    """

    scenario: UseScenario
    action: UseAction
    status: PermissionStatus
    reason_summary: NonEmptyStr
    evidence: list[EvidenceRef]
    obligations: list[UserObligation] = Field(
        description="Submit the list explicitly; an empty list means no applicable obligations only after the permission assessment is complete."
    )
    pending_checks: list[NonEmptyStr] = Field(description="Record only pending checks affecting this permission assessment.")


class LicenseAssessment(ContractModel):
    """Assessment of one explicit material scope and selected license route.

    license_expression records the source declaration, e.g. MIT OR Apache-2.0.
    selected_expression records the route actually assessed, e.g. MIT; without a
    choice they match. AND requires all cumulative obligations; WITH preserves
    exceptions; custom terms may use LicenseRef. Multiple LicenseAssessment entries
    do not automatically form OR; explain different file scopes separately.
    """

    assessment_id: NonEmptyStr
    license_name: NonEmptyStr | None = Field(default=None, description="License name for display.")
    license_expression: NonEmptyStr | None = Field(
        default=None,
        description="Complete SPDX expression, or null if unknown. Validation checks syntax and term correspondence.",
    )
    selected_expression: NonEmptyStr | None = Field(
        default=None,
        description="License route shared by all permissions; null if not yet selected.",
    )
    license_evidence: list[EvidenceRef] = Field(description="Source evidence supporting the license declaration and expression.")
    applicable_scope: ApplicableScope
    permissions: list[PermissionAssessment] = Field(min_length=1)



class PaperLicenseInfo(ContractModel):
    """A paper used in this invocation and its license assessments."""

    paper_id: NonEmptyStr = Field(
        description="Use the paper_id from the input manifest.analysis.paper_hints."
    )
    paper_identity: PaperIdentity
    paper_licenses: list[LicenseAssessment] = Field(
        description="An empty list means no assessment is available, not that the paper is free to use."
    )


class DatasetLicenseInfo(ContractModel):
    """A dataset used in this invocation and its license assessments."""

    dataset_id: NonEmptyStr = Field(
        description="Use the dataset_id from the input manifest.analysis.dataset_hints."
    )
    dataset_identity: DatasetIdentity
    dataset_licenses: list[LicenseAssessment] = Field(
        description="An empty list means no assessment is available, not that the dataset is free to use."
    )


class LicenseInfo(ContractModel):
    """License information for materials in specified workflows under a fixed manifest.

    Source, commit, workflow, and material identities follow caller bindings. The
    agent supplies assessment facts and the evaluator generates LicenseGateDecision.
    Preserve coverage gaps and unknown permissions; continuing downstream analysis
    does not automatically make these fields complete or allowed.
    """

    schema_version: SCHEMA_VERSION

    manifest_ref: NonEmptyStr = Field(
        description="Resolvable path or URI of the input RepoManifest JSON."
    )
    manifest_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="SHA-256 of the raw input manifest file bytes."
    )

    workflow_ids: list[NonEmptyStr] = Field(
        min_length=1,
        description=(
            "Assessment targets specified by the caller; "
            "use workflow_id values from the manifest without duplicates."
        ),
    )

    repo_identity: RepoIdentity
    commit_sha: str = Field(
        pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$",
        description="Full Git commit ID matching the input manifest.commit_sha.",
    )
    repo_licenses: list[LicenseAssessment]

    papers: list[PaperLicenseInfo] = Field(
        description="List of papers actually used in this invocation; must be submitted explicitly."
    )
    datasets: list[DatasetLicenseInfo] = Field(
        description="List of datasets actually used in this invocation; must be submitted explicitly."
    )

    coverage_status: Literal["complete", "incomplete"] = Field(
        description="Whether material coverage in the planned inspection scope is complete; does not imply authorization."
    )
    checked_scope: list[NonEmptyStr] = Field(
        description="scope_id values with completed evidence checks; may include scopes with still-unknown permissions."
    )
    pending_checks: list[NonEmptyStr] = Field(
        description="Overall pending checks such as missing materials, unknown scope, or unpinned versions."
    )


class LicenseUseRequirement(ContractModel):
    """Required use and actions for a material type; the evaluator expands them to each actually used scope.

    repo, paper, and dataset may specify different actions. Do not judge coverage
    completeness solely from existing assessments; also check the workflow's material
    inventory. datasets=[] satisfies dataset requirements only when no dataset is
    actually used; it is not equivalent to an uncollected inventory.
    """

    material_type: MaterialType
    scenario: UseScenario
    actions: list[UseAction] = Field(min_length=1)


class LicenseGatePolicy(ContractModel):
    """Admission rules, excluding assessment results for a particular repository.

    allow_with_plan permits materials with explicit obligation-handling plans; it
    does not replace actual fulfillment. accepted_obligations lists only obligation
    types the workflow can fulfill, not exemptions. Verify specific requirements;
    do not automatically accept them by type name. By default, unknowns, incomplete
    coverage, and conditional permissions are review. Factory downstream admission
    treats allow/review equally; original review and unresolved facts do not become allow.
    """

    schema_version: SCHEMA_VERSION
    policy_id: NonEmptyStr
    policy_version: NonEmptyStr = Field(description="Version of rule contents, distinct from schema_version.")
    required_uses: list[LicenseUseRequirement] = Field(min_length=1)
    accepted_obligations: list[ObligationType] = Field(default_factory=list)
    on_unknown: Literal["review", "reject"] = "review"
    on_incomplete: Literal["review", "reject"] = "review"
    on_conditional: Literal["review", "allow_with_plan"] = "review"


class ObligationHandling(ContractModel):
    """Fulfillment record or handling plan, linked by obligation_id to an obligation in the selected route."""

    obligation_id: NonEmptyStr
    status: Literal["fulfilled", "planned", "unresolved"]
    handling_description: NonEmptyStr = Field(description="Fulfillment measures, implementation plan, or current obstacle.")
    due_before: UseAction = Field(description="Must be completed before this action first occurs; does not imply an ordering of actions.")
    evidence: list[EvidenceRef] = Field(description="Evidence of fulfillment; may be empty for planned or unresolved status.")


class LicenseGateDecision(ContractModel):
    """License admission decision generated by the evaluator, retaining actual rules and assessment basis.

    allow meets this policy's admission requirements while applicable obligations
    and deadlines still apply; review means facts or obligations remain to be checked;
    reject means current policy is not met. Do not infer legal prohibition of
    commercial use from reject alone; reason_summary must explain the reason.

    Factory admission directly admits allow/review equally and skips reject; later
    stages no longer block analysis, builds, or reproduction on the same review or
    pending checks. This neither changes review to allow nor claims facts verified
    or obligations fulfilled. Downstream preserves the original scope and status of
    policy, license_info, pending_checks, and obligation_handling. Reviews from other
    stages are outside this rule. Structural validation does not replace cross-object
    semantic validation or the evaluator's decision.
    """

    schema_version: SCHEMA_VERSION
    decision: GateOutcome
    reason_summary: NonEmptyStr
    policy: LicenseGatePolicy
    license_info: LicenseInfo
    evaluated_scope: list[NonEmptyStr] = Field(
        description="scope_id values actually covered by this decision; they must cover policy-required materials and cannot be arbitrarily reduced."
    )
    obligation_handling: list[ObligationHandling]
    pending_checks: list[NonEmptyStr] = Field(description="Unresolved checks for this license decision; retain them after allow/review admission without reblocking downstream or treating them as closed.")