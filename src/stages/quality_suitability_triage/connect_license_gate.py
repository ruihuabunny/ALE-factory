"""Load a license decision and filter entry into quality-suitability triage.


Factory license admission: allow / review are admitted equally; reject is skipped. Later stages must not
block the same license review, coverage gap, or pending check again; retain original license facts and obligations.

The connector reads and parses; passes_license_filter is a pure Python filter
called by collection or batch entry points. This module does not repeat upstream validator / evaluator calls.
The stage's existing input validation checks manifest, commit, and workflow bindings.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.license_gate.common import LicenseGateDecision


@dataclass(frozen=True)
class PreparedLicenseGateInput:
    """Internal stage read result; no new JSON contract.

    frozen prevents reassignment of container fields only; internal models are passed as read-only context.
    Rejected entries also retain the full decision so the batch entry can record skip reasons and provenance.
    """

    license_decision_ref: str
    license_decision_sha256: str
    license_decision: LicenseGateDecision


def connect_license_gate(
    decision_path: str | Path,
) -> PreparedLicenseGateInput:
    """Read an upstream-validated license decision, parsing the model and computing the hash from the same raw bytes.

    Return the full result for allow / review / reject; the caller performs filtering.
    Propagate missing-file, invalid JSON, or invalid-structure exceptions; do not treat errors as review.
    The path and hash describe the file actually read; do not recompute licensing or alter the original decision.
    """

    path = Path(decision_path).expanduser().resolve(strict=True)
    raw = path.read_bytes()
    decision = LicenseGateDecision.model_validate_json(raw)
    return PreparedLicenseGateInput(
        license_decision_ref=str(path),
        license_decision_sha256=sha256(raw).hexdigest(),
        license_decision=decision,
    )


def passes_license_filter(decision: LicenseGateDecision) -> bool:
    """Current triage admission policy: valid allow / review pass; reject is filtered.

    Equivalent to decision != 'reject' within the existing three-state contract.
    Do not additionally filter on pending_checks, coverage_status, or individual permissions,
    and do not change review into allow. This result also applies to later factory license admission; other stage
    decisions remain independent: license admission does not mean quality, reproduction, or numerical checks passed.
    """

    return decision.decision in {"allow", "review"}


__all__ = [
    "PreparedLicenseGateInput",
    "connect_license_gate",
    "passes_license_filter",
]