"""Stage-owned candidate history: selection, document IO and retry identity.

This module never merges candidates, grants acceptance or resolves feedback.
The contract validators check the original bytes and inherited object IDs.
"""
from __future__ import annotations

from collections.abc import Sequence
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis
from src.contracts.models.reproducibility_analysis.revision_context import (
    PlanningRevisionContext, PlanningRevisionRecord, PlanningRevisionScope,
)

_MODELS = {"milestone": MilestonePlanningResult, "sequence": SequencePlanningResult,
           "analysis": ReproducibilityAnalysis}
_SELECTIONS = ("source_milestone_refs", "base_milestone_ids",
               "source_sequence_refs", "base_sequence_ids")
_CATALOGS = {"targets": "target_id", "protocols": "protocol_id", "artifacts": "artifact_id",
             "oracles": "oracle_id", "acceptance_criteria": "criterion_id",
             "issue_resolutions": "issue_id", "sequence_groups": "group_id"}


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _set(values: list[Any]) -> set[str]:
    return {_json(value.model_dump(mode="json") if hasattr(value, "model_dump") else value)
            for value in values}


def revision_scope(input_id, plan_id, base_plan_ref, decision) -> PlanningRevisionScope:
    """Capture the routed task, not the candidate's claims about its scope."""
    level = "analysis" if decision.action == "finalize" else decision.action.split("_", 1)[1]
    return PlanningRevisionScope(
        input_id=input_id, plan_id=plan_id, base_plan_ref=base_plan_ref, result_type=level,
        sequence_id=decision.sequence_id,
        **{name: list(getattr(decision, name)) for name in _SELECTIONS},
        writable_objects=list(decision.writable_objects),
    )


def _compatible(old: PlanningRevisionScope, current: PlanningRevisionScope) -> bool:
    return (all(getattr(old, name) == getattr(current, name) for name in
                ("input_id", "plan_id", "result_type", "base_plan_ref", "sequence_id"))
            and all(_set(getattr(old, name)) == _set(getattr(current, name)) for name in _SELECTIONS)
            and _set(old.writable_objects) <= _set(current.writable_objects))


def _candidate_key(record: PlanningRevisionRecord, body: dict[str, Any]) -> str:
    """Conservative retry identity, never a semantic validator or progress claim.

    Keep graph edges, quantities and operations. Ignore fresh worker/object names,
    explanatory wording and file hashes. Preserve list order: a changed ordering
    may change a diagnostic's path and deserves a bounded retry, not progress.
    """
    aliases: dict[str, str] = {}

    def declare(identity: str) -> None:
        if identity not in aliases:
            aliases[identity] = f"@object-{len(aliases)}"

    container = body.get("plan", body.get("definitions", {}))
    for collection, identity_field in _CATALOGS.items():
        for item in container.get(collection, []):
            declare(item[identity_field])
    sequences = container.get("sequences", body.get("sequences", []))
    for sequence in sequences:
        declare(sequence["sequence_id"])
        for milestone in sequence["milestones"]:
            declare(milestone["milestone_id"])
    for milestone in body.get("milestones", []):
        declare(milestone["milestone_id"])
    aliases[record.worker_request_id] = "@worker"
    aliases[record.id_namespace] = "@namespace"
    # Also normalize IDs embedded in validator messages, without replacing an
    # identity inside another identifier, a filename or a longer word.
    names = sorted(aliases, key=len, reverse=True)
    pattern = re.compile(r"(?<![\w:/.-])(?:" + "|".join(map(re.escape, names)) + r")(?![\w:/.-])")

    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: normalize(item) for key, item in value.items()
                    if key not in {"summary", "reason", "rationale", "schema_version"}}
        if isinstance(value, list):
            return [normalize(item) for item in value]
        if isinstance(value, str):
            if value in aliases:
                return aliases[value]
            if value.startswith(record.id_namespace + ":"):
                return "@namespace" + value[len(record.id_namespace):]
            return pattern.sub(lambda match: aliases[match.group()], value)
        return value

    candidate = {key: value for key, value in body.items()
                 if key not in {"request_id", "mode", "base_plan_ref"}}
    payload = {"candidate": normalize(candidate), "status": record.validation_status,
               "issues": normalize([issue.model_dump(mode="json") for issue in record.validation_issues])}
    return sha256(_json(payload).encode("utf-8")).hexdigest()


class RevisionHistory:
    """Chronological snapshots for one workflow/run; no cross-run resume."""

    def __init__(self) -> None:
        self.records: dict[str, PlanningRevisionRecord] = {}

    def add(self, record: PlanningRevisionRecord) -> None:
        if record.worker_request_id in self.records:
            raise ValueError("A worker revision record is immutable and cannot be replaced.")
        self.records[record.worker_request_id] = record.model_copy(deep=True)

    def documents(self, records: Sequence[PlanningRevisionRecord]) -> dict[str, bytes]:
        """Read exact bytes, including omitted ancestors needed for ID provenance."""
        documents: dict[str, bytes] = {}
        pending, seen = list(records), set()
        while pending:
            record = pending.pop()
            if self.records.get(record.worker_request_id) != record:
                raise ValueError("Revision document references an unknown or modified stage record.")
            if record.worker_request_id in seen:
                continue
            seen.add(record.worker_request_id)
            for ref in (record.request_ref, record.result_ref, record.validation_ref):
                if ref.ref not in documents:
                    documents[ref.ref] = Path(ref.ref).read_bytes()
            original = json.loads(documents[record.request_ref.ref])
            previous = original["arguments"].get("revision_context")
            if previous is not None:
                revision = PlanningRevisionContext.model_validate(previous)
                pending.extend([*revision.history, revision.latest])
        return documents

    def prepare(
        self, scope: PlanningRevisionScope, *, history_request_ids: Sequence[str] | None = None,
    ) -> tuple[PlanningRevisionContext | None, dict[str, bytes], str | None]:
        """Latest compatible body plus optional earlier sources, in original order.

        None offers every compatible older record; () offers only latest. Older
        bodies are readable via result_ref, not all inlined into the prompt.
        """
        compatible = [record for record in self.records.values() if _compatible(record.scope, scope)]
        if not compatible:
            if history_request_ids:
                raise ValueError("No compatible revision history for the selected request IDs.")
            return None, {}, None
        latest, older = compatible[-1], compatible[:-1]
        if history_request_ids is not None:
            chosen = set(history_request_ids)
            if len(chosen) != len(history_request_ids) or not chosen <= {r.worker_request_id for r in older}:
                raise ValueError("History selection must contain unique, compatible older worker IDs.")
            older = [record for record in older if record.worker_request_id in chosen]
        documents = self.documents([*older, latest])
        body = _MODELS[scope.result_type].model_validate_json(documents[latest.result_ref.ref])
        revision = PlanningRevisionContext(latest=latest, latest_result=body, history=older)
        signatures = {record.worker_request_id: _candidate_key(record, json.loads(documents[record.result_ref.ref]))
                      for record in [*older, latest]}
        # Repeated copies of an identical version in history do not buy retries.
        older_keys = sorted(set(signatures[r.worker_request_id] for r in older) - {signatures[latest.worker_request_id]})
        key = sha256(_json({"latest": signatures[latest.worker_request_id], "history": older_keys}).encode()).hexdigest()
        return revision, documents, key

    def router_history(self, history, base_plan_ref) -> tuple[dict[str, Any], ...]:
        """Annotate existing history with version/scope/diagnostic links only."""
        entries = []
        for entry in history:
            row = dict(entry)
            worker_request_id = row.get("worker_request_id")
            record = self.records.get(worker_request_id) if worker_request_id is not None else None
            if record is not None:
                compatible = [r for r in self.records.values() if _compatible(r.scope, record.scope)]
                row["revision"] = {
                    **record.model_dump(mode="json"),
                    "is_current_base": record.scope.base_plan_ref == base_plan_ref,
                    "is_latest_for_scope": compatible[-1].worker_request_id == record.worker_request_id,
                }
            entries.append(row)
        return tuple(entries)


__all__ = ["RevisionHistory", "revision_scope"]