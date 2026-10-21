"""Stage-owned Git capture requests and observed outcomes.

These records describe deterministic collection after writable work or Git
operations. They do not ask an agent to invent commit/state identities and do
not require the input reference to equal a previous attempt or current HEAD.
"""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceStateRef


class GitCaptureRequest(ContractModel):
    capture_id: NonEmptyStr = Field(description="Stage 分配的本次采集标识。")
    phase: Literal["attempt_end", "post_operations", "environment_build", "resume"] = Field(
        description="本次采集边界：worker 结束、Git requests 执行后、环境构建结束或续接已有 run。",
    )
    workspace_id: NonEmptyStr = Field(description="实际采集所属的 workflow workspace。")
    input_state_ref: WorkspaceStateRef | None = Field(
        default=None, description="已有的输入状态引用；缺失时 null，不要求等于最新 checkpoint。",
    )


class GitCaptureDiagnostic(ContractModel):
    step: NonEmptyStr
    error_type: NonEmptyStr
    error: NonEmptyStr


class GitCaptureResult(ContractModel):
    request: GitCaptureRequest
    status: Literal["captured", "failed"]
    state_ref: WorkspaceStateRef | None = Field(
        default=None, description="实际保存的采集结果；失败时必须 null，不能用旧状态冒充。",
    )
    git_checkpoint_ref: DocumentRef | None = Field(
        default=None, description="自动 checkpoint 的独立回执；后续 manifest 采集失败时仍可保留。",
    )
    diagnostics: list[GitCaptureDiagnostic] = Field(
        default_factory=list, description="保留具体失败或归档缺口；captured 也可带非致命诊断。",
    )


__all__ = ["GitCaptureRequest", "GitCaptureDiagnostic", "GitCaptureResult"]
