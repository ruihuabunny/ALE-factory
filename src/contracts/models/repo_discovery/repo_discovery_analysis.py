"""Repo discovery and paper-association contracts (revised design 0.2).

Requirements: Python >= 3.10, Pydantic >= 2.

Data flow:
    DiscoverySpec -> agent -> RepoDiscoveryAnalysis
    collector identity/snapshot + analysis -> stage -> RepoManifest
    manifest + assessment_policy -> RepoAssessment (contract defined; policy integration pending)

Conventions:
    1. AssessmentProbe groups assessments of one object, using ProbeResult per dimension.
    2. Paper identity, repo-paper relation, and workflow-result relation confirmations are separate.
    3. EvidenceRef is embedded directly in the objects using it; dangling evidence_refs are no longer used.
    4. The agent does not output an admission decision; versioned policy handles RepoAssessment.
       The current stage assembles RepoManifest but does not yet generate RepoAssessment.
    5. Discovery reliability judgments are confined to declared materials and checks. Deep research quality,
       formal license admission, and actual reproduction are handled by their respective later stages.

Organization and version:
    Shared inputs, evidence, paper identities, and preliminary screening types come from common.py;
    schema_version remains 0.2. Stable repository ID is in RepoManifest.repo_identity.source_id;
    candidate_workflows contains WorkflowAnalysis. Preliminary search clues may be used, but claims
    about a fixed snapshot must be reverified against that version.

This module declares only fields, types, and basic constraints. The existing validation module checks:
    - paper_id, dataset_id, and workflow_id are each unique within one analysis; references resolve.
    - paper_result_refs paper_id also appears in the workflow's paper_refs.
    - Repeated evidence_id values in an analysis point to the same evidence record.
    - pass/fail have supporting evidence; unknown explains open issues; unchecked does not default to pass.
    - confirmed identities/relationships have supporting sources; paper versions and result refs agree.
    - RepoAssessment source_id/commit_sha agree with the referenced manifest; repo_probe and
      workflow_probe copy agent judgments rather than independently rejudging.
    - blocking_check_ids and decision follow assessment_policy_ref rules. A local fail does not
      automatically reject the entire repo; an unevaluated workflow is not treated as rejected.
"""

from datetime import datetime, timezone
from typing import Literal

from pydantic import Field, HttpUrl

from .common import (
    ContractModel,
    DiscoverySpec,
    EvidenceRef,
    PaperIdentity,
    ProbeResult,
    ProbeStatus,
    ResolutionStatus,
    SchemaVersion,
)


AdmissionDecision = Literal["proceed", "reject", "needs_review"]


def _unassessed_probe() -> ProbeResult:
    """Generate an independent unknown record for an unassessed dimension."""
    return ProbeResult(
        status="unknown", reason="Not assessed in this run; inspect the relevant materials and provide supporting evidence."
    )


class AssessmentProbe(ContractModel):
    """A set of preliminary assessments for one repo/paper/dataset/workflow; the enclosing object identifies it.

    Dimension names are stable; no ambiguous group-wide check_id is used.
    Explicitly use not_applicable for inapplicable dimensions and unknown when applicable but unchecked.
    pass only means support within the declared preliminary scope, not certification of a scientific conclusion.
    """

    topic_relevance: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Whether the topic/use matches DiscoverySpec.subjects; venue/year are checked separately",
    )
    source_reliability: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Whether provenance is traceable and identity/source claims agree; third-party sources do not automatically fail",
    )
    data_reliability: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Preliminary check that data source, version, and processing descriptions are clear and consistent; not an authenticity audit",
    )
    method_rigor: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Preliminary check of methods, assumptions, experiment conditions, and obvious contradictions; deep correctness is deferred to quality assessment",
    )
    result_reliability: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Preliminary check of correspondence among results, methods, and experiments and existing validation records; does not imply reproduction",
    )


class RepoIdentity(ContractModel):
    """Identity of one repository, filled by the collector/stage."""

    source_id: str = Field(min_length=1, description="For example, github:<stable repository ID>")
    repo_url: HttpUrl
    owner: str = Field(min_length=1)
    name: str = Field(min_length=1)


class DatasetIdentity(ContractModel):
    """Identity of one dataset; related papers are linked through paper_refs."""

    name: str | None = None
    url: HttpUrl | None = None
    persistent_id: str | None = Field(default=None, description="For example, a DOI or stable data-source identifier")
    version: str | None = None


class RepoPaperRelation(ContractModel):
    """Relationship between the current fixed repository version and one candidate paper version.

    relation_type describes the relationship and status whether it is verified.
    confirmed + cites_only confirms citation only, not an implementation relationship.
    Author identity and implementation coverage are expressed separately; README self-claims are declared.
    """

    relation_type: Literal[
        "implements",
        "partially_implements",
        "extends",
        "uses_method",
        "cites_only",
        "unknown",
    ] = "unknown"
    implementation_origin: Literal["author", "third_party", "unknown"] = "unknown"
    status: ResolutionStatus = "unconfirmed"
    implementation_scope: str | None = Field(
        default=None, description="Algorithms, modules, or experiments involved and portions not yet covered"
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class CandidatePaper(ContractModel):
    """A potentially relevant paper; verify its identity and repo-paper relationship separately."""

    paper_id: str = Field(min_length=1, description="Unique within this analysis, e.g. paper_1")
    paper_identity: PaperIdentity
    identity_status: ResolutionStatus = "unconfirmed"
    research_problem: str | None = None
    contribution_summary: str | None = None
    repo_relation: RepoPaperRelation = Field(default_factory=RepoPaperRelation)
    paper_probe: AssessmentProbe = Field(default_factory=AssessmentProbe)
    venue_match: ProbeResult = Field(
        default_factory=_unassessed_probe, description="Whether the venue matches this DiscoverySpec"
    )
    year_match: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Whether publication year matches this DiscoverySpec; use not_applicable without a year restriction",
    )
    evidence: list[EvidenceRef] = Field(
        default_factory=list, description="Sources for paper identity, research content, and contribution summary"
    )
    pending_checks: list[str] = Field(default_factory=list)


class CandidateDataset(ContractModel):
    """A candidate dataset; a paper's mention does not imply download or redistribution rights."""

    dataset_id: str = Field(min_length=1, description="Unique within this analysis, e.g. data_1")
    dataset_identity: DatasetIdentity
    identity_status: ResolutionStatus = "unconfirmed"
    usage_summary: str | None = None
    paper_refs: list[str] = Field(
        default_factory=list, description="Related CandidatePaper.paper_id values; clues are supported by evidence"
    )
    access_notes: list[str] = Field(default_factory=list)
    dataset_probe: AssessmentProbe = Field(default_factory=AssessmentProbe)
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class PaperResultRef(ContractModel):
    """A paper result associated with a workflow candidate; this does not imply reproduction."""

    paper_id: str = Field(min_length=1, description="References a paper_id in this analysis")
    location: str = Field(min_length=1, description="For example, Table 2 / Figure 3 / Section 4.1")
    summary: str = Field(min_length=1, description="Meaning of the result and its relationship to this workflow")
    status: ResolutionStatus = "unconfirmed"
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class WorkflowCandidate(ContractModel):
    """Content and requirements of one candidate experiment; excludes the stage admission decision."""

    workflow_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    summary: str = Field(min_length=1, description="Experiment purpose and scientific questions")
    entrypoint: str | None = Field(default=None, description="Candidate entry point within the snapshot; None if unconfirmed")
    paper_refs: list[str] = Field(default_factory=list, description="Related candidate paper_id values")
    dataset_refs: list[str] = Field(default_factory=list, description="Related candidate dataset_id values")
    paper_result_refs: list[PaperResultRef] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list, description="Candidate inputs, configuration, weights, etc.")
    expected_outputs: list[str] = Field(
        default_factory=list, description="Expected files, metrics, or figures; does not mean a verifier has been designed"
    )

    # True/False represent requirements, None is unknown; admission depends on execution policy.
    # These requirements concern experiment execution, not inference hardware for LLM calls.
    requires_gpu: bool | None = None
    requires_physical_experiment: bool | None = None
    requires_login_at_runtime: bool | None = None
    requires_live_service_at_runtime: bool | None = None

    preparation_notes: list[str] = Field(
        default_factory=list, description="One-time data/weight preparation conditions, separate from runtime dependencies"
    )
    evidence: list[EvidenceRef] = Field(
        default_factory=list, description="Evidence for entry points, resources, inputs/outputs, and relationship clues"
    )
    pending_checks: list[str] = Field(default_factory=list)


class WorkflowAnalysis(ContractModel):
    """Agent output for one workflow: candidate information plus grouped assessment."""

    workflow_info: WorkflowCandidate
    workflow_probe: AssessmentProbe = Field(default_factory=AssessmentProbe)


class RepoDiscoveryAnalysis(ContractModel):
    """Agent analysis of the stage-provided fixed repository snapshot; does not refill collector identity."""

    schema_version: SchemaVersion  # Agent explicitly outputs the format version.
    repo_summary: str | None = Field(
        default=None, description="Summary of repository purpose, implementation, and coverage"
    )
    repo_probe: AssessmentProbe
    candidate_workflows: list[WorkflowAnalysis] = Field(
        description="Candidate experiments identified in this run; [] does not prove no usable experiment exists in the repository"
    )
    paper_hints: list[CandidatePaper] = Field(
        description="Includes confirmed and unconfirmed paper candidates; status is expressed in each candidate"
    )
    dataset_hints: list[CandidateDataset]
    evidence: list[EvidenceRef] = Field(
        default_factory=list,
        description="Evidence supporting repo_summary and other repository-wide descriptions, not a registry for other objects",
    )
    scan_scope: list[str] = Field(
        description="Materials and scope actually read, including papers/external sources; directory names do not imply complete reading"
    )
    pending_checks: list[str] = Field(description="Pending issues, reading failures, and follow-up verification actions")


class RepoManifest(ContractModel):
    """Fixed-version repository record assembled by the stage: deterministic identity/snapshot plus agent analysis.

    license_gate currently reads this record and explicitly selected workflow IDs to assemble license input.
    Preliminary screening, pending_checks, and collection_status do not replace license decisions,
    workflow quality/suitability judgments, or subsequent reproduction planning.
    """

    schema_version: SchemaVersion = "0.2"
    repo_identity: RepoIdentity
    commit_sha: str = Field(min_length=1, description="Complete pinned SHA; the stage verifies its existence")
    snapshot_ref: str = Field(
        min_length=1, description="Pinned source snapshot reference; repository-relative paths start at this snapshot root"
    )
    discovered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    readme_files: list[str] = Field(default_factory=list)
    dependency_files: list[str] = Field(default_factory=list)
    license_files: list[str] = Field(default_factory=list)
    collection_scope: list[str] = Field(
        default_factory=list, description="Collector scan scope, distinct from the agent scan_scope"
    )
    collection_status: Literal["partial", "complete"] = Field(
        default="partial", description="complete means only that the declared collection scope was completed"
    )
    collection_pending_checks: list[str] = Field(default_factory=list)

    analysis: RepoDiscoveryAnalysis
    discovery_config: DiscoverySpec
    discovery_policy_ref: str | None = Field(
        default=None, description="Versioned search, collection, and analysis policy reference"
    )
    stage_run_ref: str | None = Field(default=None, min_length=1)


class WorkflowAssessment(ContractModel):
    """Reserved per-workflow policy assessment; detailed candidate information remains in the manifest.

    The discovery stage does not yet generate this model; decision uses discovery's own
    proceed/reject/needs_review values, not interchangeable with license or triage decisions.
    """

    workflow_id: str = Field(
        min_length=1, description="Corresponding workflow_id in manifest.analysis.candidate_workflows"
    )
    workflow_probe: AssessmentProbe = Field(
        description="Copies the corresponding WorkflowAnalysis.workflow_probe; does not generate a separate set of judgments"
    )
    decision: AdmissionDecision = Field(description="Computed by the stage according to assessment_policy")
    decision_reason: str = Field(min_length=1)
    blocking_check_ids: list[str] = Field(
        default_factory=list,
        description="Stable policy check names, such as topic_relevance or cpu_only, not evidence IDs",
    )


class RepoAssessment(ContractModel):
    """Preliminary policy report contract for a fixed manifest; policy generation is not yet wired.

    proceed: required repository checks pass and at least one workflow can continue.
    reject: a confirmed repository-level blocker exists, or sufficient verification found no workflow can continue.
    needs_review: evidence is insufficient or conflicting and neither decision can be made.

    Required dimensions, resource limits, paper relationships, and unknown/not_applicable handling
    are set by assessment_policy_ref; only required items for this run participate in hard admission.
    Incomplete deep scientific review does not automatically invalidate discovery clues; the current
    handoff enters license_gate first, followed by quality/suitability analysis. needs_review here
    does not automatically map to later-stage review or replace the receiving stage's entry rules.
    """

    schema_version: SchemaVersion = "0.2"
    assessment_id: str = Field(min_length=1)
    manifest_ref: str = Field(min_length=1, description="Pinned reference to the input RepoManifest")
    source_id: str = Field(
        min_length=1, description="Same as input manifest.repo_identity.source_id"
    )
    commit_sha: str = Field(min_length=1, description="Same as input manifest.commit_sha")
    assessed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    assessment_policy_ref: str = Field(
        min_length=1, description="Versioned admission rules actually used, including check names, required items, and aggregation"
    )

    repo_probe: AssessmentProbe = Field(
        description="Copies manifest.analysis.repo_probe; paper/dataset assessments are read from the manifest"
    )
    repo_code_license_precheck: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="Optional preliminary commercial-use licensing check for repository code; evidence must specify scope and does not cover data/weights, "
        "does not replace the formal license_gate decision; retain unknown if unchecked",
    )
    workflow_assessments: list[WorkflowAssessment] = Field(default_factory=list)

    decision: AdmissionDecision
    decision_reason: str = Field(min_length=1)
    blocking_check_ids: list[str] = Field(
        default_factory=list,
        description="Repository-level policy check names; workflow-level blockers are recorded in each WorkflowAssessment",
    )
    stage_run_ref: str | None = Field(default=None, min_length=1)
