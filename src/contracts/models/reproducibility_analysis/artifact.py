"""Provided materials and expected artifacts, defined once per plan."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ComponentRef, ContractModel, EvidenceRef, NonEmptyStr, Sha256


class ArtifactSource(ContractModel):
    """Location and known version of existing material; a missing digest does not mean it is frozen or obtained."""

    location: NonEmptyStr = Field(description="Path or locatable source of existing material; recording a location does not prove it was obtained.")
    source_version: NonEmptyStr | None = Field(
        default=None,
        description="Known source version or release; null means no separate version was specified.",
    )
    sha256: Sha256 | None = Field(default=None, description="Known content digest of existing material; null means none supplied and does not mean frozen or verified.")


class ArtifactSpec(ContractModel):
    """Semantic definition of an input material or expected artifact, not a record of execution output.

    provided means the plan references existing material whose actual availability is checked separately;
    milestone_output means planned output and does not claim a file already exists. source records only
    existing material; do not invent hashes for future output. Later execution contracts bind actual output
    locations, content digests, and run records.

    Each milestone_output is declared by one milestone. Even when modifying the same path, use distinct
    artifact_ids for before and after to retain state changes. content_spec specifies format, fields/dimensions,
    units, variable identity, and other necessary conventions, not just a filename.

    intended_exposure expresses future task-packaging intent, not proof of access isolation.
    Whether acceptance is required follows milestone/sequence acceptance references.
    """

    artifact_id: NonEmptyStr = Field(description="Unique within current plan.artifacts; use different IDs for states before and after repairing the same path.")
    kind: Literal[
        "code", "dataset", "model", "configuration", "environment",
        "numerical_result", "diagnostic", "report", "figure", "other",
    ] = Field(
        description="Artifact content category; use diagnostic for diagnostics and execution records, and do not infer the category solely from extension.",
    )
    origin: Literal["provided", "milestone_output"] = Field(
        description="provided denotes existing material referenced by the plan; milestone_output denotes an artifact to be generated later, not one already present.",
    )
    description: NonEmptyStr
    content_spec: NonEmptyStr = Field(description="Describe content format, fields or dimensions, units, and necessary conventions so consumers know what to read.")
    format: NonEmptyStr | None = Field(
        default=None,
        description="Expected file or data format, such as JSON, CSV, or C source; null means not yet specified.",
    )
    source: ArtifactSource | None = Field(
        default=None,
        description="Source record for existing material; may be null for planned outputs. Do not invent paths or hashes for future artifacts.",
    )
    intended_exposure: Literal["agent_visible", "protected", "undecided"] = Field(
        default="undecided",
        description="agent_visible means intended for the task agent, protected means intended to be protected, and undecided means not yet decided; this does not prove isolation.",
    )
    component_refs: list[ComponentRef] = Field(
        default_factory=list,
        description="Reference upstream quality-analysis paper experiment/evaluation components, resolved by paper_id and component ID.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["ArtifactSource", "ArtifactSpec"]
