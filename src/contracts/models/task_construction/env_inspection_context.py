"""Complete Stage 5 environment JSONs passed to the Harbor collection agent.

These reports are small: retain every field and nested value without projection,
repo splitting, status filtering or upstream semantic validation. Runtime grants,
path mapping, task instructions and agent output belong to their own layers.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel


class EnvInspectionContext(ContractModel):
    """Agent input; complete records, not proof of a rebuilt Harbor environment."""

    schema_version: Literal["0.1"] = "0.1"
    env_inspection_result: dict[str, Any] = Field(
        description="The complete workflow_env_inspection_result.json or single-repo inspection JSON; do not trim or restructure it.",
    )
    env_build_result: dict[str, Any] | None = Field(
        default=None,
        description="The optional complete workflow/env build JSON; null if not supplied. Do not infer installation status.",
    )


__all__ = ["EnvInspectionContext"]
