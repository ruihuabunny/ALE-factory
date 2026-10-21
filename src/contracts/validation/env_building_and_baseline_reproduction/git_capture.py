"""Validate capture outcomes without imposing cross-attempt state equality."""
from __future__ import annotations

from typing import Any

from ...models.env_building_and_baseline_reproduction.git_capture import GitCaptureResult
from .common import DocumentReader, json_value
from .reference_checks import read_nonempty_reference, validate_checkpoint_documents
from .result_semantics import require


def validate_git_capture_result(
    value: Any, *, read_document: DocumentReader | None = None,
) -> GitCaptureResult:
    """Check outcome consistency and availability of any supplied references.

    Workspace manifest integrity remains the collector's responsibility. This
    gate accepts saved nonempty historical records without current-state,
    predecessor-equality or transitive material checks.
    """
    result = (GitCaptureResult.model_validate_json(value)
              if isinstance(value, (str, bytes, bytearray))
              else GitCaptureResult.model_validate(json_value(value)))
    workspace_id = result.request.workspace_id
    for label, state in (("request.input_state_ref", result.request.input_state_ref),
                         ("state_ref", result.state_ref)):
        if state is not None:
            require(state.workspace_id == workspace_id, label,
                    "capture reference belongs to another workspace")
    if result.status == "captured":
        require(result.state_ref is not None, "state_ref", "captured result requires a saved state")
    else:
        require(result.state_ref is None, "state_ref", "failed capture cannot claim a current state")
        require(bool(result.diagnostics), "diagnostics", "failed capture requires a concrete diagnostic")
    if read_document is not None:
        validate_checkpoint_documents(result, read_document=read_document)
        if result.git_checkpoint_ref is not None:
            read_nonempty_reference(result.git_checkpoint_ref, read_document)
    return result


def can_recover_git_capture(result: GitCaptureResult, *, failed_step: str | None) -> bool:
    """A confirmed Git checkpoint can hand off a missing manifest for recovery."""
    return (result.status == "failed" and failed_step == "capture"
            and result.git_checkpoint_ref is not None)


__all__ = ["validate_git_capture_result", "can_recover_git_capture"]
