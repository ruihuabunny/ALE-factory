"""Final report checks against a stage-owned, immutable record catalog.

The catalog is constructed from verified source documents by stage, never by
the finaliser. These checks add source fidelity and obligation coverage to the
existing finalisation validators. No agent calls, IO publication or scheduling.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import DocumentReader, json_value
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import require
from src.contracts.validation.env_building_and_baseline_reproduction.run import validate_directory_manifest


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


def validate_finalisation_catalog(
    result: BaselineReproductionResult,
    *,
    record_catalog: Mapping[str, Any],
    read_document: DocumentReader,
) -> None:
    """Require exact factual copies, source mappings and all retained obligations.

Final assessments and issue dispositions are judgments, not copied execution
facts. Existing result/context validators check those judgments' necessary
evidence conditions. A resolved issue with explicit closure criteria must use
passing evaluations of every one of those original criteria.
"""
    document = result.model_dump(mode="json")
    provenance = {entry.result_pointer: entry for entry in result.provenance}
    for field, identity in FACT_KEYS.items():
        entries = record_catalog["records"][field]
        allowed = {entry["record"][identity]: entry for entry in entries}
        for number, row in enumerate(document[field]):
            entry = allowed.get(row[identity])
            require(entry is not None, field, "record is outside the verified stage catalog")
            if entry is None:
                raise ValueError(f"{field}: missing catalog entry")
            require(row == entry["record"], field, "finaliser changed an execution fact or local ID")
            pointer = f"/{field}/{number}"
            mapping = provenance.get(pointer)
            require(mapping is not None, pointer, "missing original source mapping")
            if mapping is None:
                raise ValueError(f"{pointer}: missing provenance")
            require({record_source_key(source) for source in mapping.sources}
                    == {record_source_key(source) for source in entry["sources"]},
                    pointer, "source mapping differs from the stage-normalised record")
        # Changes are a factual audit trail, including unsuccessful repairs.
        if field == "changes":
            require({row[identity] for row in document[field]} == set(allowed),
                    field, "dropped a verified change from the final audit trail")

    obligations = {record_source_key(item["source"]): item
                   for item in record_catalog["issue_sources"]}
    covered: set[tuple[str, str, str]] = set()
    evaluations = {item.evaluation_id: item for item in result.criterion_evaluations}
    for issue in result.issues:
        keys = {record_source_key(source) for source in issue.sources}
        require(keys and keys <= set(obligations), "issues.sources", "unknown or empty issue source")
        covered.update(keys)
        if issue.status == "out_of_scope":
            require(all(obligations[key]["out_of_scope"] for key in keys),
                    "issues.status", "out_of_scope lacks fixed source support")
        if issue.status == "resolved":
            required = {criterion for key in keys for criterion in obligations[key]["closure_criteria_refs"]}
            passed = {evaluations[key].criterion_id for key in issue.evaluation_ids
                      if key in evaluations and evaluations[key].result.status == "pass"}
            require(required <= passed, "issues.status", "original issue closure criteria are not satisfied")
    require(covered == set(obligations), "issues", "dropped a retained issue, diagnostic or preparation gap")

    for number, sequence in enumerate(result.sequences):
        source = record_catalog["sequence_sources"][sequence.sequence_id]
        mapping = provenance.get(f"/sequences/{number}")
        require(mapping is not None and record_source_key(source) in
                {record_source_key(item) for item in mapping.sources},
                "sequences.provenance", "missing the original sequence obligation")

    directories = set(record_catalog["directory_artifact_ids"])
    for artifact in result.artifacts:
        if artifact.instance_id in directories:
            validate_directory_manifest(artifact.content_ref, read_document=read_document)


__all__ = ["FACT_KEYS", "record_source_key", "validate_finalisation_catalog"]
