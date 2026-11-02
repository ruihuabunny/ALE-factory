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
        description="完整的 workflow_env_inspection_result.json 或单 repo inspection JSON；不裁剪、不重组。",
    )
    env_build_result: dict[str, Any] | None = Field(
        default=None,
        description="可选的完整 workflow/env build JSON；未提供时为 null，不推断已安装状态。",
    )


__all__ = ["EnvInspectionContext"]
