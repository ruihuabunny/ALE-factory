"""Reference availability checks, independent of cross-attempt text equality.

The owning stage supplies the reader. A source may be reused, copied or cited
through a different saved document; it need not equal another record or source
set. Workspace capture integrity still uses the separate manifest validators.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import ValidationError

from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from ...models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from ...models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from ...models.env_building_and_baseline_reproduction.reproduction_common import CriterionEvaluationResult
from ...models.reproducibility_analysis.acceptance import AcceptanceCriterion
from ...models.reproducibility_analysis.common import DocumentRef
from .common import DocumentReader, json_value, strict_json_loads


def read_nonempty_reference(reference: DocumentRef, read_document: DocumentReader) -> bytes:
    """Require readable, nonblank bytes; do not compare with another reference.

    This is an availability check, not a claim of immutable-byte integrity or
    scientific validity. Missing/unreadable documents propagate the reader error.
    """
    if not reference.ref.strip():
        raise ValueError("document.ref: reference must be nonempty")
    content = read_document(reference)
    if not isinstance(content, bytes):
        raise TypeError("DocumentReader must return exact bytes.")
    if not content.strip():
        raise ValueError(f"document.empty: referenced file is empty: {reference.ref}")
    return content


def require_nonempty_target(value: Any, label: str) -> None:
    """Zero and False are observations, not missing evidence."""
    if value is None or isinstance(value, (str, bytes)) and not value.strip():
        raise ValueError(f"{label}: reference target is empty")
    if isinstance(value, (Mapping, list, tuple)) and not value:
        raise ValueError(f"{label}: reference target is empty")


def validate_record_reference(
    reference: ReproductionRecordRef | Mapping[str, Any], *, read_document: DocumentReader,
) -> Any:
    """Resolve a real JSON target; reproduction-result issues=[] is legal.

    An empty issues list says that the saved reproduction result has no issues.
    It does not make a missing field, null, empty object or any other empty list
    valid. No traversal of the target's own references is needed for this check.
    """
    from .result_semantics import pointer_tokens, resolve_pointer

    ref = ReproductionRecordRef.model_validate(json_value(reference))
    document = strict_json_loads(read_nonempty_reference(ref.document_ref, read_document))
    value = resolve_pointer(document, ref.pointer, "record_ref.pointer")
    tokens = pointer_tokens(ref.pointer, "record_ref.pointer")
    if isinstance(value, list) and not value and tokens and tokens[-1] == "issues":
        parent_pointer = ref.pointer.rsplit("/", 1)[0]
        parent = resolve_pointer(document, parent_pointer, "record_ref.pointer")
        for model in (BaselineReproductionResult, BaselineReproductionAttemptResult):
            try:
                model.model_validate(parent)
            except ValidationError:
                continue
            return value
    require_nonempty_target(value, "record_ref.pointer")
    return value


def validate_criterion_spec_reference(
    evaluation: CriterionEvaluationResult, *, read_document: DocumentReader,
) -> AcceptanceCriterion | None:
    """Resolve this evaluation's version without comparing it with an old spec."""
    if evaluation.effective_spec_ref is None:
        return None
    from .result_semantics import require

    specification = AcceptanceCriterion.model_validate(strict_json_loads(
        read_nonempty_reference(evaluation.effective_spec_ref, read_document)))
    require(specification.criterion_id == evaluation.criterion_id, "effective_spec_ref",
            "saved specification does not match the evaluation's criterion ID")
    if evaluation.result.status == "pass":
        require(specification.expected.determination != "pending", "effective_spec_ref",
                "a still-pending effective specification cannot pass")
    return specification


__all__ = ["read_nonempty_reference", "require_nonempty_target", "validate_record_reference",
           "validate_criterion_spec_reference"]
