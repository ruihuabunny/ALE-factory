"""Minimal field projection of the Stage 4 report for task construction.

The structure contains schema_version and sequence[]; each sequence retains
sequence_id and milestone[], and each milestone retains only milestone_id,
objective, and operation. Objective and operation retain the upstream nonempty
string definitions. The stage selects materials and extracts fields; this module
only declares fields, types, and basic constraints.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr


class ReproducibilityMilestoneContext(ContractModel):
    """The objective and planned operation of one selected milestone."""

    milestone_id: NonEmptyStr = Field(description="Retain the upstream milestone_id.")
    objective: NonEmptyStr = Field(description="Retain the upstream milestone's objective content.")
    operation: NonEmptyStr = Field(description="Retain the upstream milestone's operation content.")


class ReproducibilitySequenceContext(ContractModel):
    """One selected sequence and its milestone projection."""

    sequence_id: NonEmptyStr = Field(description="Retain the upstream sequence_id.")
    milestone: list[ReproducibilityMilestoneContext] = Field(
        default_factory=list,
        description="Retain selected milestone field projections in upstream list order.",
    )


class ReproducibilityReportContext(ContractModel):
    """Compact reproduction context for task prompt and other construction agents."""

    schema_version: Literal["0.1"] = "0.1"
    sequence: list[ReproducibilitySequenceContext] = Field(
        default_factory=list,
        description="Retain selected sequence field projections in upstream list order.",
    )


__all__ = [
    "ReproducibilityMilestoneContext",
    "ReproducibilitySequenceContext",
    "ReproducibilityReportContext",
]