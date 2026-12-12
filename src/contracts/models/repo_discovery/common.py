"""Shared repo-discovery inputs, evidence, paper identities, and preliminary screening types.

Search and analysis import this module directly; it does not depend on those modules or execute stage workflows.
Fields, defaults, and versions follow existing contracts; validation or the caller checks cross-object semantics.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


SchemaVersion = Literal["0.2"]
ProbeStatus = Literal["pass", "fail", "unknown", "not_applicable"]
ResolutionStatus = Literal["unconfirmed", "confirmed", "conflicting"]


class ContractModel(BaseModel):
    """Shared base configuration; the validation module checks cross-object rules."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DiscoverySpec(ContractModel):
    """Input to one search, corresponding to search settings in repo_discovery.yaml."""

    schema_version: SchemaVersion = "0.2"
    # Items within each list are combined by union; venue/year/subject dimensions are combined under the search policy.
    venues: list[str] = Field(min_length=1, description="Target journals, conferences, etc.")
    publication_years: list[int] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list, description="Target research topics")
    keywords: list[str] = Field(default_factory=list, description="Search expansion terms")
    seed_repositories: list[HttpUrl] = Field(default_factory=list)
    max_candidates: int = Field(
        default=20, ge=1, description="Maximum number of deduplicated repositories to process, including seeds"
    )


class EvidenceRef(ContractModel):
    """Locatable evidence from a repository, paper, dataset, or external material."""

    evidence_id: str = Field(
        min_length=1,
        description=(
            "Evidence record identifier within the analysis, not a global material ID. Stages that normalize numbering "
            "generate final IDs from the namespace and complete evidence content after saving raw output; "
            "in that case, the agent only needs a nonempty temporary label."
        ),
    )
    location: str = Field(
        min_length=1,
        description="Relative path and location in the source snapshot, or an external source URL with section/page location",
    )
    summary: str = Field(min_length=1, description="Evidence content and the specific judgment it supports")
    basis: Literal["observed", "declared", "inferred"] = Field(
        description="Direct observation, source declaration, or inference from materials; none automatically proves experimental success"
    )
    source_version: str | None = Field(
        default=None,
        description="External material version, such as arXiv v2 or a dataset release; repository evidence is bound by commit",
    )


class ProbeResult(ContractModel):
    """Result for one dimension, with explicit status and reason; not a final admission decision."""

    status: ProbeStatus
    reason: str = Field(
        min_length=1,
        description="Explain the conclusion, actual inspection scope, and limitations; missing information does not automatically mean fail",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class PaperIdentity(ContractModel):
    """Identity clues for one paper; fields may remain undetermined and CandidatePaper records confirmation."""

    title: str | None = None
    url: HttpUrl | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    version: str | None = Field(default=None, description="For example, arXiv v2 or the published version")
    authors: list[str] = Field(default_factory=list)
    publication_venue: str | None = None
    publication_year: int | None = Field(default=None, ge=1)
