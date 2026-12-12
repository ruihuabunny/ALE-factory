"""Load a fixed triage report for reproducibility-analysis input preparation.

Input is an upstream-validated TriageReport file. This module parses the complete report and computes
SHA-256 from the same raw bytes, producing a source reference usable in ReproducibilityInput.
When the caller supplies a fixed reference, also check file location, hash, report_id, and original decision.

The connector does not rerun upstream semantic validators / evaluators, choose candidates, trim
TriageContext, or parse snapshots or budgets. Complete scope, checks, evidence, license references, and
deferred items pass unchanged to collection; collection / validation checks bindings to other materials.
allow / review / reject all go downstream; reject enters repair planning, with actions and
targets determined by router / stage. This module does not filter by or rewrite the decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.reproducibility_analysis.input import TriageReportRef


@dataclass(frozen=True)
class PreparedTriageInput:
    """Stage-internal read result; no new JSON contract.

    upstream_triage can be assigned directly to ReproducibilityInput.upstream_triage; read source_id,
    commit_sha, snapshot_ref, and scope from triage_report.triage_input to avoid
    duplicate potentially conflicting bindings. Retain reject reports completely so downstream can locate repair
    issues, candidates, evidence, and scope; entering repair does not mean the original issue is resolved.

    frozen prevents rebinding container fields only; nested Pydantic models must still be passed as read-only context.
    """

    upstream_triage: TriageReportRef
    triage_report: TriageReport


def connect_triage(
    report_path: str | Path,
    *,
    expected_ref: TriageReportRef | None = None,
) -> PreparedTriageInput:
    """Read a complete report, preserve original judgments, and pin its version for this handoff.

    Omit expected_ref on first read to generate an absolute-path reference. When restoring existing input,
    a fixed reference may be supplied: ref must resolve to the same file and sha256 match the actual bytes,
    and report_id / decision must match the report. After matching, retain the original expected_ref.ref
    to avoid rewriting an existing binding through path normalization; return a new reference object.

    Treat report_path and expected_ref.ref as local file paths; resolve relative paths against
    the current directory, supporting ~. Do not download URLs or guess roots relative to other artifacts.
    A different location with identical content cannot silently replace the bound source; the caller must explicitly bind it.

    Return complete results for allow / review / reject; stage handles reject through repair.
    Do not filter candidates by viable_sequence_ids or discard reports because of unknown, pending checks,
    or empty candidates; do not reinterpret upstream factual judgments as routing decisions.
    Propagate file reading and Pydantic parsing errors unchanged; raise ValueError on binding mismatches.
    Do not present preparation errors as business review / reject or an empty report.
    """

    path = Path(report_path).expanduser().resolve(strict=True)
    if expected_ref is not None:
        if not isinstance(expected_ref, TriageReportRef):
            raise TypeError("expected_ref must be a TriageReportRef.")
        expected_path = Path(expected_ref.ref).expanduser().resolve(strict=True)
        if expected_path != path:
            raise ValueError(
                "Triage report path does not match expected_ref.ref: "
                f"{path} != {expected_path}"
            )

    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    if expected_ref is not None and digest != expected_ref.sha256:
        raise ValueError(
            "Triage report SHA-256 does not match expected_ref.sha256: "
            f"{digest} != {expected_ref.sha256}"
        )

    report = TriageReport.model_validate_json(raw)
    if expected_ref is not None:
        for field_name in ("report_id", "decision"):
            actual = getattr(report, field_name)
            expected = getattr(expected_ref, field_name)
            if actual != expected:
                raise ValueError(
                    f"Triage report {field_name} does not match expected_ref: "
                    f"{actual!r} != {expected!r}"
                )

    return PreparedTriageInput(
        upstream_triage=TriageReportRef(
            ref=str(path) if expected_ref is None else expected_ref.ref,
            sha256=digest,
            report_id=report.report_id,
            decision=report.decision,
        ),
        triage_report=report,
    )


__all__ = ["PreparedTriageInput", "connect_triage"]
