"""Shared deterministic checks for quality_suitability_triage validation.

Validate only objects already parsed by Pydantic. Do not apply admission policy,
modify input, or perform I/O. The caller determines evidence-ID namespaces: one
collect_check_and_evidence_issues call corresponds to one analysis, so local
evidence IDs from different paper agents must not be treated as global IDs.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable, Iterable
from typing import TypeVar

from pydantic import BaseModel

from ...models.quality_suitability_triage.common import CheckResult, EvidenceRef


T = TypeVar("T")
K = TypeVar("K", bound=Hashable)


class TriageSemanticError(ValueError):
    """Collect currently checkable issues, retaining field paths."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("\n".join(self.issues))


def check_unique(values: Iterable[K], path: str, issues: list[str]) -> set[K]:
    """Check duplicates within one explicit namespace."""
    counts = Counter(values)
    repeated = sorted((key for key, count in counts.items() if count > 1), key=repr)
    if repeated:
        issues.append(f"{path}: duplicate values {repeated!r}")
    return set(counts)


def index_unique(
    records: Iterable[T],
    key: Callable[[T], str],
    path: str,
    issues: list[str],
) -> dict[str, T]:
    """Build an ID index, retaining the first duplicate to continue collecting errors."""
    indexed: dict[str, T] = {}
    for i, record in enumerate(records):
        record_id = key(record)
        if record_id in indexed:
            issues.append(f"{path}[{i}]: duplicate ID {record_id!r}")
        else:
            indexed[record_id] = record
    return indexed


def collect_check_and_evidence_issues(
    root: BaseModel,
    issues: list[str],
    *,
    path: str = "analysis",
) -> None:
    """Traverse this analysis's check results and nested evidence to collect deterministic consistency issues.

    pass/fail require evidence; unknown requires pending checks. pass/fail may retain
    out-of-scope future pending_checks; a nonempty list alone does not imply unknown.
    The model requires a not_applicable reason; the evaluator decides whether N/A is
    allowed under CheckRule. Even with required=False, evidence, references, and statuses
    must be consistent. IDs cannot repeat within one evidence list; identical evidence
    records may be reused elsewhere. This does not verify that evidence locations exist,
    original contents are accurate, or arguments are valid.
    """
    evidence_by_id: dict[str, tuple[dict, str]] = {}

    def walk(value: object, location: str) -> None:
        if isinstance(value, CheckResult):
            if value.status in ("pass", "fail") and not value.evidence:
                issues.append(f"{location}.evidence: required for status={value.status!r}")
            if value.status == "unknown" and not value.pending_checks:
                issues.append(f"{location}.pending_checks: required for status='unknown'")



        if isinstance(value, BaseModel):
            for field in type(value).model_fields:
                walk(getattr(value, field), f"{location}.{field}")
        elif isinstance(value, (list, tuple)):
            evidence = [item for item in value if isinstance(item, EvidenceRef)]
            if evidence:
                check_unique((item.evidence_id for item in evidence), location, issues)
            for i, item in enumerate(value):
                walk(item, f"{location}[{i}]")
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{location}[{key!r}]")

    walk(root, path)


__all__ = [
    "TriageSemanticError",
    "check_unique",
    "index_unique",
    "collect_check_and_evidence_issues",
]