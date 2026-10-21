"""Project immutable Git batches and explicit dispositions into bounded detail.

The latest batch stays complete. Older batches retain compact request summaries;
unresolved requests keep their full bodies regardless of age. Nothing here
executes requests, infers resolution from matching operations, or gates dispatch.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.git_operations import GitOperationFollowup
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import DocumentReader, json_value, strict_json_loads
from src.contracts.validation.env_building_and_baseline_reproduction.git_operations import validate_git_operation_followup
from src.contracts.validation.env_building_and_baseline_reproduction.run import read_verified


def _document(reference: DocumentRef, read_document: DocumentReader) -> dict[str, Any]:
    return strict_json_loads(read_verified(reference, read_document))


def _rows(batches: Sequence[tuple[DocumentRef, dict[str, Any]]]) -> list[dict[str, Any]]:
    rows = []
    for reference, batch in batches:
        results = {item["request_index"]: item for item in batch["results"]}
        receipts = {item["request_index"]: ref for item, ref in zip(batch["results"], batch["result_refs"])}
        for index, request in enumerate(batch["requests"]):
            result = results.get(index)
            status = (result["status"] if result is not None else
                      "unconfirmed" if batch["unconfirmed_request_index"] == index else "not_executed")
            next_action = {
                "completed": None,
                "failed": "Inspect the saved error; repair/recheck before deciding whether to submit a new request.",
                "not_executed": "Reassess the original intent and prerequisites; explicitly resubmit or withdraw it when appropriate.",
                "unconfirmed": "Reconcile actual execution/rollback using stage receipts; never blindly retry an unconfirmed operation.",
            }[status]
            rows.append(dict(attempt_id=batch["attempt_id"], request_index=index,
                request=request, execution_status=status,
                handling_status="handled" if status == "completed" else "pending",
                result=result, result_ref=receipts.get(index), batch_ref=json_value(reference),
                attempt_result_ref=batch["attempt_result_ref"],
                batch_error=batch["error"], next_action=next_action, disposition=None))
    return rows


def prepare_git_operation_followups(
    followups: Sequence[GitOperationFollowup], *, attempt_id: str, attempt_result_ref: DocumentRef,
    batch_refs: Sequence[DocumentRef], read_document: DocumentReader,
) -> dict[str, Any]:
    """Save usable dispositions and report bad references without closing them."""
    batches = [(ref, _document(ref, read_document)) for ref in batch_refs]
    known = {(row["attempt_id"], row["request_index"]) for row in _rows(batches)}
    accepted, errors = [], []
    for index, followup in enumerate(followups):
        try:
            validate_git_operation_followup(followup, known_requests=known, read_document=read_document)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            errors.append(dict(followup_index=index, followup=json_value(followup), error=str(exc)))
        else:
            accepted.append(dict(followup_index=index, followup=json_value(followup)))
    return dict(attempt_id=attempt_id, attempt_result_ref=json_value(attempt_result_ref),
                accepted=accepted, errors=errors)


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    request = row["request"]
    repo_id = request.get("repo_id") or request["before_state_ref"]["repo_id"]
    if request["operation"] == "merge":
        targets = request["source_state_refs"]
    elif request["operation"] == "reset":
        targets = [request["target_state_ref"]]
    else:
        targets = [request["before_state_ref"]]
    result = row["result"] or {}
    disposition = row["disposition"]
    return dict(request_index=row["request_index"], operation=request["operation"], repo_id=repo_id,
        referenced_states=[dict(repo_id=ref["repo_id"],
            workspace_id=ref["workspace_state_ref"]["workspace_id"],
            state_id=ref["workspace_state_ref"]["state_id"]) for ref in targets],
        execution_status=row["execution_status"], handling_status=row["handling_status"],
        result_ref=row["result_ref"], output_commit_sha=result.get("output_commit_sha"),
        error=None if result.get("error") is None else result["error"][:300],
        disposition=None if disposition is None else dict(status=disposition["status"],
            note=disposition["note"][:300], source_ref=disposition["source_ref"]))


def git_operation_history_context(
    batch_refs: Sequence[DocumentRef], followup_refs: Sequence[DocumentRef], *,
    read_document: DocumentReader,
) -> dict[str, Any]:
    """Full pending requests survive an unrelated attempt or a newer Git batch.

    Execution status is immutable. A worker's evidenced resolution/withdrawal
    only changes handling status, not whether the historical operation ran.
    Full details remain reachable through batch/result/disposition references.
    """
    batches = [(ref, _document(ref, read_document)) for ref in batch_refs]
    rows = _rows(batches)
    indexed = {(row["attempt_id"], row["request_index"]): row for row in rows}
    feedback = None
    for reference in followup_refs:
        saved = _document(reference, read_document)
        feedback = dict(attempt_id=saved["attempt_id"], source_ref=json_value(reference),
            accepted_count=len(saved["accepted"]), errors=saved["errors"])
        for item in saved["accepted"]:
            disposition = item["followup"]
            row = indexed[(disposition["attempt_id"], disposition["request_index"])]
            row["handling_status"] = disposition["status"]
            row["disposition"] = dict(disposition, source_ref=dict(
                document_ref=saved["attempt_result_ref"],
                pointer=f"/git_operation_followups/{item['followup_index']}"))
            row["next_action"] = disposition["note"] if disposition["status"] == "pending" else None
    history = []
    for reference, batch in batches[:-1]:
        history.append(dict(attempt_id=batch["attempt_id"], batch_ref=json_value(reference),
            attempt_result_ref=batch["attempt_result_ref"],
            operations=[_summary(row) for row in rows if row["attempt_id"] == batch["attempt_id"]]))
    # Dispositions for the latest batch must also be visible once a later worker
    # handles its pending items without submitting any new Git requests.
    latest = [] if not batches else [dict(attempt_id=row["attempt_id"], **_summary(row))
        for row in rows if row["attempt_id"] == batches[-1][1]["attempt_id"]]
    return dict(operation_history=history, operation_dispositions=latest,
        pending_operations=[row for row in rows if row["handling_status"] == "pending"],
        followup_feedback=feedback)


__all__ = ["git_operation_history_context", "prepare_git_operation_followups"]
