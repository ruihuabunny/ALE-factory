"""Deterministic Git/state collection, independent of model-call completion.

The stage supplies live-access operations. A worker endpoint may first create
an automatic checkpoint; post-request collection observes the already executed
Git operations without creating another commit. Both publish the same contract.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.git_capture import (
    GitCaptureRequest, GitCaptureResult,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import DocumentReader
from src.contracts.validation.env_building_and_baseline_reproduction.git_capture import validate_git_capture_result
from .stage_records import write_json


@dataclass(frozen=True)
class GitCaptureRun:
    result: GitCaptureResult
    result_ref: DocumentRef
    observed_state_ref: WorkspaceStateRef | None
    error: Exception | None
    failed_step: str | None


def collect_git_state(
    request: GitCaptureRequest, *, output_dir: Path, record_root: Path,
    capture_state: Callable[[], WorkspaceStateRef],
    read_document: DocumentReader,
    checkpoint: Callable[[], Mapping[str, Any] | None] | None = None,
    register: Callable[[WorkspaceStateRef], None] | None = None,
    diagnostics: list[dict[str, str]] | None = None,
) -> GitCaptureRun:
    """Preserve a typed outcome even when observation/publication fails.

    A failed result never exposes a prior or unregistered capture as current.
    The caller decides whether a known Git endpoint permits bounded recovery;
    failures in checkpoint execution and registry publication remain distinct.
    """
    # Reserve the record destination before any checkpoint/registry mutation.
    output_dir.mkdir(parents=True, exist_ok=True)
    errors = diagnostics if diagnostics is not None else []
    checkpoint_ref = None
    observed = state = None
    failure = None
    failed_step = None
    step = "checkpoint"
    try:
        if checkpoint is not None:
            record = checkpoint()
            if record is not None:
                checkpoint_ref = write_json(output_dir / "git_checkpoint.json", record, record_root=record_root)
        step = "capture"
        observed = state = capture_state()
        step = "validation"
        validate_git_capture_result(GitCaptureResult(request=request, status="captured",
            state_ref=state, git_checkpoint_ref=checkpoint_ref, diagnostics=errors), read_document=read_document)
        step = "registry"
        if register is not None:
            register(state)
    except Exception as exc:
        failure, failed_step, state = exc, step, None
        errors.append(dict(step=step, error_type=type(exc).__name__, error=str(exc) or type(exc).__name__))
    result = validate_git_capture_result(GitCaptureResult(request=request,
        status="captured" if state is not None else "failed", state_ref=state,
        git_checkpoint_ref=checkpoint_ref, diagnostics=errors))
    reference = write_json(output_dir / "git_capture.json", result, record_root=record_root)
    return GitCaptureRun(result, reference, observed, failure, failed_step)


__all__ = ["GitCaptureRun", "collect_git_state"]
