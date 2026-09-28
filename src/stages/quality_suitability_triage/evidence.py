"""Assign deterministic IDs to complete, inline evidence records.

Run on one parsed QualityAnalysis or SuitabilityAnalysis after saving the raw
agent output and before semantic validation. This is not an evidence cache or
a semantic repair: only EvidenceRef.evidence_id and exact duplicates within an
evidence list can change. Callers own the namespace and audit-file I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any, TypeVar

from pydantic import BaseModel

from src.contracts.models.repo_discovery.common import EvidenceRef


T = TypeVar("T", bound=BaseModel)


@dataclass(frozen=True)
class EvidenceRewrite:
    """One original occurrence; paths address the saved raw analysis.

    duplicate_of points to the first occurrence retained in the same list.
    A reused old ID may have several entries with different new IDs.
    """

    path: str
    old_id: str
    new_id: str
    duplicate_of: str | None = None


def normalize_evidence_ids(
    analysis: T, *, namespace: str,
) -> tuple[T, list[EvidenceRewrite]]:
    """Return an independent analysis and an audit entry for each occurrence.

    Identity includes the namespace and every EvidenceRef field except its old
    ID. In particular, distinct summaries or bases at the same location remain
    distinct records. IDs do not depend on traversal order or agent numbering.
    The namespace must bind the source/commit, scope, analysis kind and paper
    where applicable. Draft and final suitability use the same namespace.

    Complete inline records are required. This function must not be applied to
    a future contract with bare evidence-ID references without also resolving
    those references. Other entity IDs and all scientific judgments are kept.
    """
    if not isinstance(analysis, BaseModel):
        raise TypeError("analysis must be a parsed Pydantic model.")
    if not isinstance(namespace, str) or not namespace.strip():
        raise ValueError("namespace must be a non-empty string.")

    audit: list[EvidenceRewrite] = []
    payload_by_id: dict[str, str] = {}

    def evidence(
        value: EvidenceRef, path: str, siblings: dict[str, str] | None = None,
    ) -> EvidenceRef | None:
        payload = json.dumps(
            {
                "version": "triage-evidence-v1",
                "namespace": namespace,
                "evidence": value.model_dump(mode="json", exclude={"evidence_id"}),
            },
            ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        )
        new_id = "ev_" + sha256(payload.encode("utf-8")).hexdigest()[:24]
        previous = payload_by_id.setdefault(new_id, payload)
        if previous != payload:
            raise ValueError(f"Evidence hash collision for {new_id}; no records were merged.")
        duplicate_of = None if siblings is None else siblings.get(new_id)
        audit.append(EvidenceRewrite(path, value.evidence_id, new_id, duplicate_of))
        if duplicate_of is not None:
            return None
        if siblings is not None:
            siblings[new_id] = path
        return value.model_copy(update={"evidence_id": new_id})

    def visit(value: Any, path: str) -> Any:
        if isinstance(value, EvidenceRef):
            return evidence(value, path)
        if isinstance(value, BaseModel):
            return value.model_copy(update={
                name: visit(getattr(value, name), f"{path}.{name}")
                for name in type(value).model_fields
            })
        if isinstance(value, list):
            result = []
            siblings: dict[str, str] = {}
            for index, child in enumerate(value):
                child_path = f"{path}[{index}]"
                if isinstance(child, EvidenceRef):
                    normalized = evidence(child, child_path, siblings)
                    if normalized is not None:
                        result.append(normalized)
                else:
                    result.append(visit(child, child_path))
            return result
        if isinstance(value, tuple):
            return tuple(visit(child, f"{path}[{index}]") for index, child in enumerate(value))
        if isinstance(value, dict):
            return {key: visit(child, f"{path}[{key!r}]") for key, child in value.items()}
        return value

    return visit(analysis, "analysis"), audit


__all__ = ["EvidenceRewrite", "normalize_evidence_ids"]
