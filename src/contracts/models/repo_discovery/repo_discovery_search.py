"""Search substep contract for repo discovery (initial version 0.1).

DiscoverySpec -> search agent -> RepoDiscoverySearchResult -> caller verifies repository identity,
deduplicates and prepares a fixed snapshot -> analysis agent.

Search reads only repository README and license files and may read paper metadata to verify identity,
venue and year. Deep source/paper verification and dataset/workflow analysis belong to analysis.
Search does not run experiments or decide final admission or commercial licensing.

Each fact has one location: input configuration is DiscoverySpec; repository URL is
RepoSearchCandidate.repo_url; purpose is RepoReadmeSearchInfo.summary; topic match is
RepoSearchCandidate.topic_match; paper metadata and venue/year checks are inside each
RepoPaperSearchHint.paper_identity and associated matches; relation claims belong to
RepoPaperSearchHint.repo_relation_claim; license declarations belong to RepoLicenseSearchInfo.
Each material has its own read_status. Evidence is embedded locally; scan_scope describes actual checks.

Import shared types rather than copying definitions. Integrations/collector/runner save RepoIdentity
stable ID and owner/name, run ID, time, tool traces and configuration. Search outputs repo_url and
the caller resolves RepoIdentity; the model does not generate an ID. Both search and analysis import
shared types from .common. Output schema is independently versioned 0.1; DiscoverySpec remains 0.2.
The separate analysis prompt specifies subsequent fixed-snapshot verification.

Semantic validation is the responsibility of the existing validation module/caller:
1. repo_url is a repository root URL. Normalize through GitHub metadata and deduplicate by stable ID
   or verified root URL if no ID exists; do not automatically merge forks. max_candidates limits
   deduplicated repositories handed to analysis, including retained seeds.
2. PaperIdentity has at least one title, url, doi or arxiv_id clue; merge same-paper same-version hints
   within a repository and separate genuinely different versions. Confirmed identity requires evidence
   and does not confirm repo-paper implementation.
3. venue_match and year_match concern the same paper version; venues is required so venue_match is
   never not_applicable. An unrestricted year makes year_match not_applicable; empty subjects make
   topic_match not_applicable. Keywords broaden search and do not require every term verbatim.
4. ProbeResult pass/fail have evidence; unknown explains gaps and follow-ups. README self-claims are
   declared; unknown metadata is null, not the string "unknown". Missing information does not imply
   fail. Search does not output an aggregate admission decision.
5. read_status covers declared scope only; read does not prove correctness or admission. Explain
   not_found/unavailable/not_checked. Unread README has null summary. If the license file is missing,
   a README license claim may remain, but evidence must originate in README.
6. scan_scope records actual directories, files, metadata pages and reading scope, distinguishing
   searching, finding, partial reading and full reading. Put unread content in pending_checks.
7. Prefer repository file URLs with a full tool-returned commit SHA; do not invent one. Record the
   actual URL and version gap if not pinned; analysis rechecks and search evidence does not
   automatically apply to a different commit.
8. evidence_id is local to a candidate; reused IDs must have identical complete content. Local IDs
   do not cross-reference candidates. Embed evidence directly, without a global table.
9. Merge evidence for repeated same-scope license claims; retain conflicting or differently scoped
   claims separately and explain conflicts in code_license.pending_checks, without inventing a
   combined license expression.
10. Put local gaps in the corresponding object, repository-wide gaps in candidate.pending_checks,
    and search-wide gaps in result.pending_checks; avoid repeated pending items.

Pydantic checks types, required fields and basic constraints, not network facts or the semantics above.
"""

from typing import Literal

from pydantic import Field, HttpUrl

from .common import (
    ContractModel,
    DiscoverySpec,
    EvidenceRef,
    PaperIdentity,
    ProbeResult,
    ResolutionStatus,
)


SearchSchemaVersion = Literal["0.1"]
MaterialReadStatus = Literal[
    "read",          # Finished reading within the scope declared by scan_scope.
    "partial",       # Only part of the content or selected material was read; gaps remain.
    "not_found",     # Searched the declared scope and did not find the material.
    "unavailable",   # The material location is known but its contents could not be read.
    "not_checked",   # Content not checked, including located material not yet read.
]


class RepoReadmeSearchInfo(ContractModel):
    """README reading status and repository overview based on the content read.

    Record actual inspected paths, URLs, and scope in candidate.scan_scope.
    This object's evidence supports summary only; README paper and license claims belong
    in paper_hints and code_license, avoiding duplicate sublists here.
    """

    read_status: MaterialReadStatus
    summary: str | None = Field(
        min_length=1,
        description="Summary of purpose, research problem, and implementation claims in the README read; null if unavailable",
    )
    evidence: list[EvidenceRef] = Field(
        description="README evidence supporting summary; use [] if unread",
    )
    pending_checks: list[str] = Field(
        description="README access, reading, or summary gaps; do not duplicate paper/license pending items",
    )


class RepoLicenseDeclaration(ContractModel):
    """One license declaration supported by material and limited to its actual declared scope.

    A repository may have multiple claims, e.g. different licenses for root code and a subdirectory.
    Record only what the source declares; do not infer commercial_use_allowed or similar conclusions.
    """

    license_expression: str | None = Field(
        min_length=1,
        description="Supported license identifier or expression; null for custom or unidentifiable terms; "
        "describe actual terms in evidence.summary; AND / OR relations require source support",
    )
    applies_to: str | None = Field(
        min_length=1,
        description="Coverage explicitly stated by the source, e.g. root code or a subdirectory; null if unknown; "
        "do not assume coverage of data, model weights, papers, or third-party components",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="License file / README evidence supporting this declaration and scope, identifying source and actual content",
    )


class RepoLicenseSearchInfo(ContractModel):
    """License-file reading status and license declarations found this run.

    read_status refers specifically to searching/reading license files, not merely seeing a README badge.
    Thus not_found and nonempty declarations can coexist when README makes a claim but no license file was found.
    Explain missing, unidentifiable, or conflicting information in pending_checks, not as a final admission decision.
    """

    read_status: MaterialReadStatus
    declarations: list[RepoLicenseDeclaration] = Field(
        description="Actually discovered license declarations; [] if none; do not invent an unknown license",
    )
    pending_checks: list[str] = Field(
        description="License-file reading gaps, identification problems, unknown scope, conflicts, etc.",
    )


class RepoPaperSearchHint(ContractModel):
    """One paper clue for the parent repository; excludes analysis research-quality assessment.

    Do not repeat parent repo_url or require paper_id: search has no objects referencing paper IDs
    for workflows/datasets; analysis can assign local IDs after receiving the clue.
    """

    paper_identity: PaperIdentity = Field(
        description="Sole location for paper metadata; fields may remain unknown under existing types",
    )
    identity_status: ResolutionStatus = Field(
        description="Paper identity unconfirmed / confirmed / conflicting; does not imply implementation relation verified",
    )
    repo_relation_claim: str | None = Field(
        min_length=1,
        description="How README / paper metadata page describes this repository's relation to the paper; "
        "identify claim source, null if unknown; do not claim implementation fidelity or coverage was verified",
    )
    venue_match: ProbeResult = Field(
        description="Compare only this paper's publication_venue with DiscoverySpec.venues",
    )
    year_match: ProbeResult = Field(
        description="Check only this paper's corresponding published-version year; not_applicable if input has no year restriction",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="Actually read sources supporting paper identity clues and repo_relation_claim; "
        "put venue / year evidence in the corresponding ProbeResult",
    )
    pending_checks: list[str] = Field(
        description="Paper identity or relationship gaps; put venue / year gaps in the corresponding ProbeResult",
    )


class RepoSearchCandidate(ContractModel):
    """Search result for one candidate repository, grouped by object without flattened duplicate facts.

    Returning a candidate means only that it was retained this round, not that all scope conditions,
    license availability, or reproduction requirements are met. Partial results are allowed with explicit gaps.
    """

    repo_url: HttpUrl = Field(
        description="Candidate repository root URL, not a file, issue, or personal homepage URL",
    )
    readme: RepoReadmeSearchInfo
    code_license: RepoLicenseSearchInfo
    paper_hints: list[RepoPaperSearchHint] = Field(
        description="Specific paper clues for this repo, possibly multiple; [] means none identified this run, not proof none exist",
    )
    topic_match: ProbeResult = Field(
        description="Preliminary check of topic against subjects using README and other permitted material; "
        "not_applicable when subjects=[]; check venue / year per paper",
    )
    discovery_evidence: list[EvidenceRef] = Field(
        description="How the candidate repository was discovered, e.g. an actually visited paper-page code link; "
        "do not fabricate an input seed as external evidence; this list may be empty when only a seed exists",
    )
    scan_scope: list[str] = Field(
        description="Directories, README, license files, paper metadata pages, and scope actually checked for this repository; "
        "include failed read attempts and distinguish search, directory inspection, partial and full reading",
    )
    pending_checks: list[str] = Field(
        description="Repository-wide pending issues such as unverified URL identity or read version; do not copy child pending items",
    )


class RepoDiscoverySearchResult(ContractModel):
    """Structured output of one search agent call containing zero or more candidate repositories.

    The list may contain fewer than max_candidates; empty does not prove no matching repository exists.
    All output fields in this module must be explicit; use null for unknown scalars and [] for empty lists;
    imported shared models retain their original defaults and are not redefined here.
    """

    schema_version: SearchSchemaVersion = Field(
        description="Independent search output version; explicitly supply 0.1",
    )
    candidates: list[RepoSearchCandidate]
    search_scope: list[str] = Field(
        description="Summary of search route, query scope, and completion actually used this round; "
        "per-repository reading scope is in candidate.scan_scope; runner saves detailed tool traces",
    )
    pending_checks: list[str] = Field(
        description="Overall search pending issues such as inaccessible venue directories or exhausted budget; "
        "do not duplicate each candidate's local pending items",
    )


__all__ = [
    "DiscoverySpec",
    "SearchSchemaVersion",
    "MaterialReadStatus",
    "RepoReadmeSearchInfo",
    "RepoLicenseDeclaration",
    "RepoLicenseSearchInfo",
    "RepoPaperSearchHint",
    "RepoSearchCandidate",
    "RepoDiscoverySearchResult",
]