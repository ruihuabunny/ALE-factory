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
    capture_id: NonEmptyStr = Field(description="Capture identifier assigned by the stage for this invocation.")
    phase: Literal["attempt_end", "post_operations", "environment_build", "resume"] = Field(
        description="Capture boundary: after a worker, after Git requests, after environment build, or when resuming an existing run.",
    )
    workspace_id: NonEmptyStr = Field(description="Workflow workspace to which the actual capture belongs.")
    input_state_ref: WorkspaceStateRef | None = Field(
        default=None, description="Existing input state reference; null if unavailable, and need not equal the latest checkpoint.",
    )


class GitCaptureDiagnostic(ContractModel):
    step: NonEmptyStr
    error_type: NonEmptyStr
    error: NonEmptyStr


class GitCaptureResult(ContractModel):
    request: GitCaptureRequest
    status: Literal["captured", "failed"]
    state_ref: WorkspaceStateRef | None = Field(
        default=None, description="Actually saved capture result; must be null on failure and must not be replaced by an old state.",
    )
    git_checkpoint_ref: DocumentRef | None = Field(
        default=None, description="Independent receipt for the automatic checkpoint; may be retained even if subsequent manifest capture fails.",
    )
    diagnostics: list[GitCaptureDiagnostic] = Field(
        default_factory=list, description="Retain specific failures or archival gaps; captured may also have nonfatal diagnostics.",
    )


__all__ = ["GitCaptureRequest", "GitCaptureDiagnostic", "GitCaptureResult"]
