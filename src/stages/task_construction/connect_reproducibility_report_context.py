"""Project one Stage 4 report into the compact task-construction context.

Reads report.analysis.plan.sequences, retaining only sequence_id and each
milestone's milestone_id/objective/operation. Output is the INPUT context for
write_eval_task_prompt(), not the agent's EvalTaskPromptResult.

The caller selects the report and any sequence subset. No latest-report search,
Stage 5 success inference, hash checks or upstream semantic validation occurs.
Context persistence and agent dispatch remain stage responsibilities.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ...contracts.models.task_construction.reproducibility_report_context import (
    ReproducibilityMilestoneContext,
    ReproducibilityReportContext,
    ReproducibilitySequenceContext,
)


def _field(value: Mapping[str, Any] | BaseModel, name: str) -> Any:
    """Read a required field without serializing/validating the entire report."""
    return value[name] if isinstance(value, Mapping) else getattr(value, name)


def project_reproducibility_report_context(
    report: Mapping[str, Any] | BaseModel,
    *,
    sequence_ids: Sequence[str] | None = None,
) -> ReproducibilityReportContext:
    """Project an already loaded Stage 4 report, preserving source list order.

    Supports report JSON mappings and the existing ReproducibilityReport model.
    None selects all sequences; an explicit list selects only those final-plan
    IDs. It does not choose alternatives or infer which sequences succeeded in
    Stage 5. The outer stage supplies its chosen IDs when constructing a task.

    Repeated selector IDs do not duplicate results; repeated source entries are
    preserved. [] yields an empty draft context. A requested ID absent from the
    plan raises ValueError rather than silently removing part of the selection.

    Only projected fields are parsed through the context contract. Unrelated
    report metadata/criteria do not participate. Stopped/failed reports with a
    usable analysis.plan can be projected. Missing analysis/plan is an input
    error, not an empty successful result. The source is never modified.
    """
    if isinstance(sequence_ids, (str, bytes)):
        raise TypeError("sequence_ids must be a sequence of IDs, not a string.")
    chosen = None if sequence_ids is None else set(sequence_ids)
    analysis = _field(report, "analysis")
    if analysis is None:
        raise ValueError("The Stage 4 report has no analysis.plan to project.")
    plan = _field(analysis, "plan")
    if plan is None:
        raise ValueError("The Stage 4 report has no analysis.plan to project.")

    sequences: list[ReproducibilitySequenceContext] = []
    found: set[str] = set()
    for source_sequence in _field(plan, "sequences"):
        sequence_id = _field(source_sequence, "sequence_id")
        if chosen is not None and sequence_id not in chosen:
            continue
        sequences.append(ReproducibilitySequenceContext(
            sequence_id=sequence_id,
            milestone=[
                ReproducibilityMilestoneContext(
                    milestone_id=_field(milestone, "milestone_id"),
                    objective=_field(milestone, "objective"),
                    operation=_field(milestone, "operation"),
                )
                for milestone in _field(source_sequence, "milestones")
            ],
        ))
        found.add(sequence_id)

    if chosen is not None:
        missing = chosen - found
        if missing:
            raise ValueError(f"Selected sequence IDs are absent from the report: {sorted(missing)!r}")
    return ReproducibilityReportContext(sequence=sequences)


def connect_reproducibility_report_context(
    report_path: str | Path,
    *,
    sequence_ids: Sequence[str] | None = None,
) -> ReproducibilityReportContext:
    """Read one caller-selected Stage 4 report JSON and return its projection.

    Relative paths use the caller's cwd; ~ is expanded. No directories are
    scanned or source files copied/rewritten. Only the compact context is
    returned; the outer stage may save it in verifier/ and pass it directly to
    write_eval_task_prompt(context, ..., input_id=...).

    File, JSON, missing-field and projected-field validation errors propagate
    to the caller. The connector does not parse the full upstream report model.
    """
    path = Path(report_path).expanduser().resolve(strict=True)
    report = json.loads(path.read_bytes())
    return project_reproducibility_report_context(report, sequence_ids=sequence_ids)


__all__ = [
    "connect_reproducibility_report_context",
    "project_reproducibility_report_context",
]
