"""Harbor environment file proposal; no image build or readiness assessment."""

from typing import Annotated

from pydantic import Field, StringConstraints

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr


class HarborEnvironmentFile(ContractModel):
    path: NonEmptyStr = Field(description="Relative path under environment/, without the environment/ prefix.")
    content: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1)]
    executable: bool = False


class HarborEnvironmentCopy(ContractModel):
    source: NonEmptyStr
    path: NonEmptyStr


class HarborEnvRequirementResult(ContractModel):
    files: list[HarborEnvironmentFile] = Field(default_factory=list)
    copy_files: list[HarborEnvironmentCopy] = Field(default_factory=list)
    environment_config: Annotated[str, StringConstraints(strip_whitespace=False)] = Field(
        default="[environment]\n",
        description="TOML text containing only the [environment] table and its subtables. Unknown values are omitted; no JSON object or whole task.toml.",
    )
    issues: list[NonEmptyStr] = Field(default_factory=list)
    summary: NonEmptyStr


__all__ = ["HarborEnvironmentFile", "HarborEnvironmentCopy", "HarborEnvRequirementResult"]
