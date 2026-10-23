"""Resolve final report sources without comparing regenerated record bodies."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import DocumentReader, json_value
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import require
from .reference_checks import read_nonempty_reference, validate_record_reference


FACT_KEYS = {
    "artifacts": "instance_id",
    "milestone_executions": "execution_id",
    "criterion_evaluations": "evaluation_id",
    "checkers": "checker_artifact_instance_id",
    "changes": "change_id",
}


def record_source_key(value: ReproductionRecordRef | Mapping[str, Any]) -> tuple[str, str, str]:
    reference = ReproductionRecordRef.model_validate(json_value(value))
    return reference.document_ref.ref, reference.document_ref.sha256, reference.pointer


def validate_final_attempt_references(result: BaselineReproductionResult, *, read_document: DocumentReader) -> None:
    """Saved source references need readable, nonempty bytes, not registry equality."""
    for reference in result.source_attempt_refs:
        read_nonempty_reference(reference, read_document)


def validate_finalisation_catalog(
    result: BaselineReproductionResult,
    *,
    record_catalog: Mapping[str, Any],
    read_document: DocumentReader,
) -> None:
    """Require existing nonempty sources, not exact catalog copies/source sets.

    Final records can summarize or merge multiple rounds, reword descriptions
    and keep existing artifacts. Local IDs/references and pass/closure evidence
    are checked by the result/context validators; source text is not an oracle.
    A referenced reproduction result may legitimately have issues=[].
    """
    document = result.model_dump(mode="json")
    provenance = {entry.result_pointer: entry for entry in result.provenance}
    for field in (*FACT_KEYS, "sequences", "issues"):
        if field == "artifacts":
            continue
        for number, _ in enumerate(document[field]):
            pointer = f"/{field}/{number}"
            mapping = provenance.get(pointer)
            require(mapping is not None, pointer, "missing original source mapping")
    for mapping in result.provenance:
        if mapping.result_pointer == "/artifacts" or mapping.result_pointer.startswith("/artifacts/"):
            continue
        for source in mapping.sources:
            validate_record_reference(source, read_document=read_document)
    validate_final_attempt_references(result, read_document=read_document)
    sources = [source for issue in result.issues for source in issue.sources]
    sources.extend(source for item in result.milestone_executions for source in item.reused_from)
    sources.extend(item.reused_from for item in result.criterion_evaluations if item.reused_from is not None)
    for source in sources:
        validate_record_reference(source, read_document=read_document)
    for artifact in result.artifacts:
        read_nonempty_reference(artifact.content_ref, read_document)



__all__ = ["FACT_KEYS", "record_source_key", "validate_final_attempt_references", "validate_finalisation_catalog"]
