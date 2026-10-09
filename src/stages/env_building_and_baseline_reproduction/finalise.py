"""Bounded finalisation of one ended workflow reproduction.

Use a freshly saved terminal history context from prepare_attempt_history.
terminal_ref identifies an object with workspace, input_state_ref,
output_state_ref, repository_states, execution_status, stop_reason and
execution_log_ref. These are observed stage facts, not finaliser suggestions.

All worker reservations must be ended. The caller owns workflow scheduling and
allocates the remaining finaliser budget; this module never dispatches workers,
restores a workspace or captures new experimental evidence. Model settings do
not allocate additional budget. Calls share one wall-clock deadline, including
semaphore wait, and their runtime receipts remain in the finalisation record.

Only a validated final result is registered. Failed model reports may be used
for bounded report correction; they never become worker attempts. A conservative
fallback preserves verified records and reports unestablished final acceptance
as unknown. Unreadable fixed inputs or an invalid fallback leave result=None.
Storage errors and registry conflicts propagate; already written files remain
for reconciliation. A NEW run_dir beneath PROJECT_ROOT/runs is required.

Dependencies: Python 3.12 standard library and the existing project modules;
Pydantic APIs follow requirement.lock. No dependency or agent schema is added.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from threading import Timer
import time
from typing import Any, Literal

from pydantic import ValidationError

from src.agents import env_building_and_baseline_reproduction as agents
from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import BaselineExecutionStatus
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, json_value, snapshot_payload, strict_json_loads,
)
from src.contracts.validation.env_building_and_baseline_reproduction.finalisation import (
    FACT_KEYS, record_source_key, validate_finalisation_catalog,
)
from src.contracts.validation.env_building_and_baseline_reproduction.repository_reproduction import normalize_environment
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import resolve_pointer, validate_attempt_context
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    make_finalisation_output_check, make_output_validator, make_reproduction_output_check,
    prepare_finalisation_call, read_verified,
)
from src.contracts.validation.env_building_and_baseline_reproduction.semantics import validate_output_bindings
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl, CodexRunError
from .registry import (
    RegistryConflictError, RegistryPendingAttemptError, load_registry, read_attempt_history,
    read_registry, register_final_result,
)
from .stage_records import local_reader, record_lock, require_separate, write_json


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUNS_ROOT = PROJECT_ROOT / "runs"


@dataclass(frozen=True)
class BaselineFinalisationRun:
    """completed means validated and registered, not scientific pass."""

    status: BaselineExecutionStatus
    result: BaselineReproductionResult | None
    result_ref: DocumentRef | None
    result_origin: Literal["agent", "fallback"] | None
    validation_ref: DocumentRef | None
    registry_ref: DocumentRef
    record_ref: DocumentRef
    run_dir: Path


@dataclass(frozen=True)
class _Inputs:
    """Detached internal data, not a persisted or agent-facing contract."""

    fixed: dict[str, Any]
    context: ReproductionContext
    build: EnvBuildResult | WorkflowEnvBuildResult
    history: BaselineReproductionHistoryContext
    records: tuple[ReproductionAttemptRecord, ...]
    snapshot: dict[str, Any]
    request: dict[str, Any]
    pointers: dict[str, str]
    workspaces: dict[str, WorkspaceRef]


def _document(reference: DocumentRef | Mapping[str, Any], reader: DocumentReader) -> Any:
    ref = DocumentRef.model_validate(json_value(reference))
    return strict_json_loads(read_verified(ref, reader))


def _source(reference: DocumentRef | Mapping[str, Any], pointer: str) -> dict[str, Any]:
    return {"document_ref": json_value(reference), "pointer": pointer}


def _identifier(source: Mapping[str, Any], kind: str, local_id: str) -> str:
    raw = json.dumps([json_value(source), kind, local_id], sort_keys=True, ensure_ascii=True).encode()
    return kind + "_" + sha256(raw).hexdigest()


def _diagnostic(exc: Exception) -> dict[str, Any]:
    chain: list[dict[str, Any]] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        row: dict[str, Any] = {"type": type(current).__name__,
            "message": str(current).encode("utf-8", errors="backslashreplace").decode("utf-8")}
        if isinstance(current, ValidationError):
            row["errors"] = current.errors(include_url=False, include_context=False, include_input=False)
        if isinstance(current, CodexRunError):
            row.update(kind=current.kind, attempt_dir=str(current.attempt_dir))
        chain.append(row)
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return {"exception_chain": chain}


def _load_finalisation_inputs(
    registry_ref: DocumentRef, history_ref: DocumentRef, terminal_ref: DocumentRef,
    reader: DocumentReader,
) -> _Inputs:
    history_index, records = read_attempt_history(registry_ref, read_document=reader)
    snapshot = read_registry(registry_ref, read_document=reader)
    if snapshot["final_result"] is not None:
        raise RegistryConflictError("This reproduction already has a registered final result.")
    registration = _document(snapshot["registration_ref"], reader)
    fixed = snapshot_payload(_document(registration["stage_input_ref"], reader), "stage_input")
    context = ReproductionContext.model_validate(_document(fixed["context_ref"], reader))
    build = normalize_environment(_document(fixed["env_build_ref"], reader))
    history = BaselineReproductionHistoryContext.model_validate(_document(history_ref, reader))
    if history.history_index_ref != history_index or history.budget.constraints_ref != DocumentRef.model_validate(registration["constraints_ref"]):
        raise ValueError("Terminal history differs from the registry's complete index or fixed budget allocation.")
    if history.loop.decision != "stop":
        raise ValueError("Finalisation requires an ended loop; reconcile/continue is not a terminal handoff.")
    request = snapshot_payload(_document(terminal_ref, reader), "terminal facts")
    for key, value in {"attempt_index_ref": json_value(history_index), "history_context_ref": json_value(history_ref)}.items():
        if key in request and request[key] != value:
            raise ValueError(f"Terminal facts change {key}.")
        request[key] = value
    request["instructions"] = [
        "Use the complete index and frozen terminal facts. Return the existing final-result schema.",
        "record_catalog.records contains entries with record and sources. Copy selected factual records exactly, including normalised IDs; use their exact sources in provenance.",
        "Retain every issue_sources obligation and every verified change. Include sequence_sources in sequence provenance. Unverified attempts remain diagnostic sources, not new execution facts.",
        "Only final assessments, issue dispositions and summary require judgment. Do not add experiments, restore files, change source observations or promote incompatible old passes.",
    ]
    pointers: dict[str, str] = {}
    for reference in snapshot["starts"]:
        start = _document(reference, reader)
        pointers[start["attempt_id"]] = start["request_pointer"]
    prepare_finalisation_call(fixed, context, build, history, request, records, {},
        read_document=reader, attempt_request_pointers=pointers)
    owner = None if registration["workspace"] is None else WorkspaceRef.model_validate(registration["workspace"])
    if build.workspace != owner or request["workspace"] != json_value(owner):
        raise ValueError("Finalisation changed the registered workflow workspace.")
    return _Inputs(fixed, context, build, history, tuple(records), snapshot, request, pointers,
                   {} if owner is None else {owner.workspace_id: owner})


_LOCAL_FIELDS = {
    "instance_id": "artifact", "artifact_instance_ids": "artifact",
    "input_artifact_instance_ids": "artifact", "output_artifact_instance_ids": "artifact",
    "reference_artifact_instance_ids": "artifact", "checker_artifact_instance_id": "artifact",
    "execution_id": "execution", "execution_ids": "execution", "selected_execution_ids": "execution",
    "evaluation_id": "evaluation", "evaluation_ids": "evaluation", "change_id": "change",
    "issue_id": "issue", "probe_id": "probe", "evidence_id": "evidence",
}


def _normalise(value: Any, document_ref: DocumentRef, mappings: dict[str, dict[str, Any]]) -> Any:
    if isinstance(value, list):
        return [_normalise(child, document_ref, mappings) for child in value]
    if not isinstance(value, dict):
        return value
    output: dict[str, Any] = {}
    for key, child in value.items():
        kind = _LOCAL_FIELDS.get(key)
        if kind is not None and child is not None:
            source = _source(document_ref, "")
            identifiers = child if isinstance(child, list) else [child]
            normalised = []
            for identifier in identifiers:
                renamed = _identifier(source, kind, identifier)
                mappings[renamed] = dict(document_ref=json_value(document_ref), kind=kind,
                                         old_id=identifier, new_id=renamed)
                normalised.append(renamed)
            output[key] = normalised if isinstance(child, list) else normalised[0]
        else:
            output[key] = _normalise(child, document_ref, mappings)
    return output


def _description(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("description", "message", "reason", "summary", "requested_work", "disposition"):
            if isinstance(value.get(key), str) and value[key].strip():
                return value[key]
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def _add_issue(catalog: dict[str, Any], source: dict[str, Any], value: Any) -> None:
    key = record_source_key(source)
    if any(record_source_key(item["source"]) == key for item in catalog["issue_sources"]):
        return
    body = value if isinstance(value, dict) else {}
    catalog["issue_sources"].append(dict(
        source=source, description=_description(value),
        closure_criteria_refs=body.get("closure_criteria_refs", []),
        out_of_scope=body.get("disposition") == "out_of_scope" or body.get("status") == "out_of_scope",
    ))


def _build_record_catalog(inputs: _Inputs, terminal_ref: DocumentRef, reader: DocumentReader) -> dict[str, Any]:
    catalog: dict[str, Any] = {"schema_version": "1", "records": {field: [] for field in FACT_KEYS},
        "issue_sources": [], "sequence_sources": {}, "directory_artifact_ids": [], "unverified_attempts": [], "id_mappings": []}
    context_ref = DocumentRef.model_validate(inputs.fixed["context_ref"])
    build_ref = DocumentRef.model_validate(inputs.fixed["env_build_ref"])
    context_body = inputs.context.model_dump(mode="json")
    for field in ("issues", "deferred_items", "planning_pending_checks"):
        for number, value in enumerate(context_body[field]):
            _add_issue(catalog, _source(context_ref, f"/{field}/{number}"), value)
    build_body = inputs.build.model_dump(mode="json")
    units = [(build_body, "")] if isinstance(inputs.build, EnvBuildResult) else [
        (row["result"], f"/builds/{number}/result") for number, row in enumerate(build_body["builds"])]
    for unit, prefix in units:
        for number, issue in enumerate(unit["issues"]):
            _add_issue(catalog, _source(build_ref, f"{prefix}/issues/{number}"), issue)
        for number, check in enumerate(unit["checks"]):
            if check["result"]["status"] not in {"pass", "not_applicable"}:
                _add_issue(catalog, _source(build_ref, f"{prefix}/checks/{number}"), check["result"])
    for number, row in enumerate(inputs.request["repository_states"]):
        for gap_number, gap in enumerate(row["capture_gaps"]):
            _add_issue(catalog, _source(terminal_ref, f"/repository_states/{number}/capture_gaps/{gap_number}"), gap)
    if inputs.request["execution_status"] != "completed":
        _add_issue(catalog, _source(terminal_ref, "/stop_reason"), inputs.request["stop_reason"])

    directory_contents = {(row["artifact"]["content_ref"]["ref"], row["artifact"]["content_ref"]["sha256"])
                          for row in inputs.snapshot["artifacts"] if row["is_directory_manifest"]}
    for number, record in enumerate(inputs.records):
        record_source = _source(inputs.history.history_index_ref, f"/{number}")
        for index, diagnostic in enumerate(record.diagnostics):
            _add_issue(catalog, _source(inputs.history.history_index_ref, f"/{number}/diagnostics/{index}"),
                       diagnostic.model_dump(mode="json"))
        if record.result_ref is None:
            _add_issue(catalog, record_source, "Worker ended without a parseable report: " + record.summary)
            continue
        candidate = BaselineReproductionAttemptResult.model_validate(_document(record.result_ref, reader))
        body = candidate.model_dump(mode="json")
        for index, issue in enumerate(body["issues"]):
            _add_issue(catalog, _source(record.result_ref, f"/issues/{index}"), issue)
        if record.contract_status != "valid":
            catalog["unverified_attempts"].append(json_value(record))
            _add_issue(catalog, record_source, "Worker report requires verification: " + record.summary)
            continue
        try:
            request = resolve_pointer(_document(record.input_ref, reader), inputs.pointers[record.attempt_id], "worker request")
            validate_output_bindings(candidate, json_value({key: getattr(record, key) for key in (
                "stage_input_id", "reproduction_id", "attempt_id", "input_id", "attempt_index",
                "input_state_ref", "output_state_ref", "repository_states", "execution_status", "execution_log_ref")}))
            validate_attempt_context(candidate, inputs.context, stage_input_id=inputs.fixed["stage_input_id"],
                reproduction_id=inputs.fixed["reproduction_id"], context_ref=context_ref, env_build_ref=build_ref,
                sequence_ids=request["sequence_ids"], reference_criteria_refs=inputs.fixed["reference_criteria_refs"])
            make_reproduction_output_check(inputs.context, sequence_ids=request["sequence_ids"],
                reference_criteria_refs=inputs.fixed["reference_criteria_refs"], env_build_result=inputs.build,
                read_document=reader, workspaces=inputs.workspaces)(candidate)
        except (ValueError, OSError) as exc:
            catalog["unverified_attempts"].append(dict(record=json_value(record), diagnostic=_diagnostic(exc)))
            _add_issue(catalog, record_source, "Stored report cannot currently be verified: " + str(exc))
            continue
        mappings: dict[str, dict[str, Any]] = {}
        normalised = _normalise(body, record.result_ref, mappings)
        catalog["id_mappings"].extend(mappings.values())
        for field in FACT_KEYS:
            for index, row in enumerate(normalised[field]):
                catalog["records"][field].append(dict(record=row, sources=[_source(record.result_ref, f"/{field}/{index}")]))
        for artifact in normalised["artifacts"]:
            content = artifact["content_ref"]
            if (content["ref"], content["sha256"]) in directory_contents:
                catalog["directory_artifact_ids"].append(artifact["instance_id"])

    existing = {(entry["record"]["milestone_ref"]["sequence_id"], entry["record"]["milestone_ref"]["milestone_id"])
                for entry in catalog["records"]["milestone_executions"]}
    repos = {binding.sequence_id: [repo.repo_id for repo in binding.repositories]
             for binding in inputs.context.sequence_repository_bindings}
    for number, sequence in enumerate(inputs.context.sequences):
        if sequence.sequence_id not in inputs.fixed["sequence_ids"]:
            continue
        source = _source(context_ref, f"/sequences/{number}")
        catalog["sequence_sources"][sequence.sequence_id] = source
        for index, milestone in enumerate(sequence.milestones):
            if (sequence.sequence_id, milestone.milestone_id) in existing:
                continue
            origin = _source(context_ref, f"/sequences/{number}/milestones/{index}")
            summary = ("No worker was started before stage termination." if not inputs.records else
                       "Final assessment is blocked: no verified execution record is available; work may have occurred in the retained worker logs.")
            row = dict(execution_id=_identifier(origin, "execution", milestone.milestone_id),
                milestone_ref=dict(sequence_id=sequence.sequence_id, milestone_id=milestone.milestone_id),
                attempt_index=None, execution_status="not_run" if not inputs.records else "blocked",
                repository_ids=repos[sequence.sequence_id], input_state_ref=None, output_state_ref=None,
                input_artifact_instance_ids=[], output_artifact_instance_ids=[], evaluation_ids=[],
                execution_log_ref=None, reused_from=[], summary=summary)
            catalog["records"]["milestone_executions"].append(dict(record=row, sources=[origin, _source(terminal_ref, "")]))
    return catalog


def _build_fallback_result(inputs: _Inputs, catalog: Mapping[str, Any], terminal_ref: DocumentRef) -> BaselineReproductionResult:
    facts = {field: [deepcopy(entry["record"]) for entry in catalog["records"][field]] for field in FACT_KEYS}
    provenance: list[dict[str, Any]] = [dict(result_pointer=f"/{field}/{number}", sources=entry["sources"],
        transformation="Copied verified source with deterministic local IDs, or retained an explicit stage evidence gap.")
        for field in FACT_KEYS for number, entry in enumerate(catalog["records"][field])]
    reason = "Final acceptance and cross-record applicability were not established by finalisation. " + inputs.request["stop_reason"]
    sequences: list[dict[str, Any]] = []
    for identifier in inputs.fixed["sequence_ids"]:
        selected: dict[str, str] = {}
        for row in facts["milestone_executions"]:
            if row["milestone_ref"]["sequence_id"] == identifier:
                selected[row["milestone_ref"]["milestone_id"]] = row["execution_id"]
        assessment = dict(status="unknown", scope=identifier, reason=reason, evidence=[], unmet_requirements=[reason])
        sequences.append(dict(sequence_id=identifier, selected_execution_ids=list(selected.values()),
            reference_artifact_instance_ids=[], reference_criteria_refs=inputs.fixed["reference_criteria_refs"][identifier],
            evaluation_ids=[], reproduction=deepcopy(assessment), completion=deepcopy(assessment)))
        provenance.append(dict(result_pointer=f"/sequences/{len(sequences) - 1}",
            sources=[catalog["sequence_sources"][identifier], _source(terminal_ref, "")],
            transformation="Conservative terminal assessment; original scope and verified observations are unchanged."))
    issues: list[dict[str, Any]] = []
    for item in catalog["issue_sources"]:
        issue = dict(issue_id=_identifier(item["source"], "issue", "terminal"), sources=[item["source"]],
            status="out_of_scope" if item["out_of_scope"] else "unknown", description=item["description"], evaluation_ids=[],
            disposition=("The fixed source explicitly excludes this obligation from the execution scope." if item["out_of_scope"] else
                         "Closure was not established during finalisation; the complete source record is retained."), evidence=[])
        issues.append(issue)
        provenance.append(dict(result_pointer=f"/issues/{len(issues) - 1}", sources=issue["sources"],
            transformation="Retained source obligation without inferring closure."))
    adopted: set[tuple[str, str]] = set()

    def source_documents(value: Any) -> None:
        if isinstance(value, dict):
            if "document_ref" in value and "pointer" in value:
                reference = DocumentRef.model_validate(value["document_ref"])
                adopted.add((reference.ref, reference.sha256))
            for child in value.values():
                source_documents(child)
        elif isinstance(value, list):
            for child in value:
                source_documents(child)

    source_documents(dict(facts=facts, issues=issues, provenance=provenance))
    references = [record.result_ref for record in inputs.records if record.result_ref is not None
                  and (record.result_ref.ref, record.result_ref.sha256) in adopted]
    payload = {key: inputs.request[key] for key in ("attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
        "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
    payload.update(input_id=inputs.fixed["stage_input_id"], reproduction_id=inputs.fixed["reproduction_id"],
        context_ref=inputs.fixed["context_ref"], env_build_ref=inputs.fixed["env_build_ref"], source_attempt_refs=references,
        **facts, sequences=sequences, issues=issues, provenance=provenance, plan_completion=None,
        summary="Deterministic fallback: verified facts retained; final acceptance remains unknown. " + inputs.request["stop_reason"])
    return BaselineReproductionResult.model_validate(json_value(payload))


def _runtime_receipts(directory: Path) -> list[dict[str, Any]]:
    receipts: list[dict[str, Any]] = []
    for path in sorted(directory.glob("codex-*/run.json")):
        row: dict[str, Any] = dict(path=str(path), usage=None, elapsed_s=None, status=None)
        try:
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("Runtime receipts cannot use symlinks.")
            raw = path.read_bytes()
            row["run_ref"] = json_value(DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest()))
            metadata = snapshot_payload(strict_json_loads(raw), "runtime receipt")
            row.update(usage=metadata.get("usage"), elapsed_s=metadata.get("elapsed_s"), status=metadata.get("status"))
        except (ValueError, TypeError, OSError) as exc:
            row["capture_error"] = _diagnostic(exc)
        receipts.append(row)
    return receipts


def _publish_final_result(
    result: BaselineReproductionResult, *, directory: Path, registry_dir: Path,
    expected_registry_ref: DocumentRef, input_ref: DocumentRef,
    catalog_ref: DocumentRef, reader: DocumentReader,
) -> tuple[DocumentRef, DocumentRef, DocumentRef]:
    """Publish a checked result; registry compare-and-swap is the commit point."""
    result_ref = write_json(directory / "result.json", result, record_root=directory)
    validation_ref = write_json(directory / "validation.json", dict(status="valid", result_ref=result_ref,
        input_ref=input_ref, record_catalog_ref=catalog_ref, checks=["structure", "fixed_bindings",
        "context_and_complete_history", "source_fidelity", "materials", "issue_coverage"]), record_root=directory)
    try:
        head = register_final_result(registry_dir, result_ref=result_ref, validation_ref=validation_ref,
            expected_registry_ref=expected_registry_ref, read_document=reader)
    except RegistryConflictError as exc:
        write_json(directory / "publication_error.json", dict(result_ref=result_ref,
            validation_ref=validation_ref, diagnostic=_diagnostic(exc)), record_root=directory)
        raise
    return result_ref, validation_ref, head


def finalise_baseline(
    *, registry_dir: Path, expected_registry_ref: DocumentRef,
    history_context_ref: DocumentRef, terminal_ref: DocumentRef,
    run_dir: Path, read_document: DocumentReader,
    runtime_workspace: Path, runtime_context: Mapping[str, Any],
    max_finalise_calls: int, timeout_s: float, remaining_time_s: float,
    model: str | None = "gpt-6-sol", reasoning_effort: agents.ReasoningEffort | None = None,
    run_control: CodexRunControl | None = None,
    profile: str | None = None, codex_bin: str = "codex", env: Mapping[str, str] | None = None,
) -> BaselineFinalisationRun:
    """Finalise once against an ended registry revision, using resolved settings.

max_finalise_calls counts report calls, including the first; zero selects the
deterministic path. remaining_time_s is a pre-authorised residual allocation,
not a reset of the original stage budget. Other resource limits must already be
enforced by the caller/runtime. The caller retains exclusive scheduling ownership
of this workflow through publication. No long-held metadata or workspace lock
is acquired here. A revision conflict is never automatically retried.
"""
    if type(max_finalise_calls) is not int or max_finalise_calls < 0:
        raise ValueError("max_finalise_calls must be a nonnegative integer.")
    for name, value in (("timeout_s", timeout_s), ("remaining_time_s", remaining_time_s)):
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or value < 0 or name == "timeout_s" and value == 0):
            raise ValueError(f"{name} must be finite and {'positive' if name == 'timeout_s' else 'nonnegative'}.")
    directory, registry = Path(run_dir), Path(registry_dir)
    for name, path in (("run_dir", directory), ("registry_dir", registry)):
        if (not path.is_absolute() or path.anchor != "/" or ".." in path.parts or "\0" in str(path)
                or path == RUNS_ROOT or not path.is_relative_to(RUNS_ROOT)):
            raise ValueError(f"{name} must be an absolute child of {RUNS_ROOT} without '..'.")
    require_separate(directory, registry, "Finalisation/registry")
    if Path(expected_registry_ref.ref).parent != registry / "revisions":
        raise ValueError("expected_registry_ref is outside registry_dir.")
    own_reader = local_reader(directory, registry)

    def reader(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        if path.is_absolute() and (path.is_relative_to(directory) or path.is_relative_to(registry)):
            return own_reader(reference)
        return read_document(reference)

    if load_registry(registry, read_document=reader) != expected_registry_ref:
        raise RegistryConflictError("Registry changed before finalisation; refresh terminal facts first.")
    # Do not reserve a report directory for an outstanding worker.
    read_attempt_history(expected_registry_ref, read_document=reader)
    with record_lock(directory.parent) as parent_fd:
        os.mkdir(directory.name, mode=0o700, dir_fd=parent_fd)
        os.fsync(parent_fd)
    with record_lock(directory) as fd:
        os.mkdir("calls", mode=0o700, dir_fd=fd)
        os.fsync(fd)
    started = time.monotonic()
    deadline = started + remaining_time_s
    errors: list[DocumentRef] = []
    calls: list[dict[str, Any]] = []
    result: BaselineReproductionResult | None = None
    result_ref: DocumentRef | None = None
    validation_ref: DocumentRef | None = None
    origin: Literal["agent", "fallback"] | None = None
    status: BaselineExecutionStatus = "blocked"
    model_stop_reason = "No model call was requested."
    head = expected_registry_ref
    input_ref = write_json(directory / "input.json", dict(registry_ref=expected_registry_ref,
        history_context_ref=history_context_ref, terminal_ref=terminal_ref,
        max_finalise_calls=max_finalise_calls, timeout_s=timeout_s, remaining_time_s=remaining_time_s,
        model=model, reasoning_effort=reasoning_effort or agents.DEFAULT_AGENT_REASONING_EFFORT["finalise"]), record_root=directory)
    try:
        inputs = _load_finalisation_inputs(expected_registry_ref, history_context_ref, terminal_ref, reader)
    except (RegistryConflictError, RegistryPendingAttemptError):
        raise
    except (ValueError, OSError) as exc:
        errors.append(write_json(directory / "input_error.json", _diagnostic(exc), record_root=directory))
        inputs = None

    if inputs is not None:
        for workspace in inputs.workspaces.values():
            require_separate(directory, Path(workspace.workspace_ref), "Finalisation/workspace")
        for repository in inputs.context.repositories:
            source = Path(repository.snapshot_ref)
            if source.is_absolute():
                require_separate(directory, source, "Finalisation/source snapshot")
        catalog = _build_record_catalog(inputs, terminal_ref, reader)
        catalog_ref = write_json(directory / "record_catalog.json", catalog, record_root=directory)
        prepared = prepare_finalisation_call(inputs.fixed, inputs.context, inputs.build, inputs.history,
            inputs.request, inputs.records, catalog, read_document=reader, attempt_request_pointers=inputs.pointers)
        expected = prepared[-1]

        def catalog_check(candidate: BaselineReproductionResult) -> None:
            validate_finalisation_catalog(candidate, record_catalog=catalog, read_document=reader)

        check = make_finalisation_output_check(inputs.context, sequence_ids=inputs.fixed["sequence_ids"],
            reference_criteria_refs=inputs.fixed["reference_criteria_refs"], attempt_records=inputs.records,
            env_build_result=inputs.build, read_document=reader, workspaces=inputs.workspaces, output_check=catalog_check)
        validate = make_output_validator(BaselineReproductionResult, expected, output_check=check)
        control = run_control if run_control is not None else CodexRunControl(1)
        previous: dict[str, Any] | None = None
        for number in range(1, max_finalise_calls + 1):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                status = "timed_out"
                model_stop_reason = "Finaliser time allocation exhausted."
                break
            try:
                control.raise_if_cancelled()
            except CodexRunCancelled:
                status = "cancelled"
                model_stop_reason = "Caller cancelled finalisation before model dispatch."
                break
            call_dir = directory / "calls" / f"{number:04d}"
            with record_lock(call_dir.parent) as parent_fd:
                os.mkdir(call_dir.name, mode=0o700, dir_fd=parent_fd)
                os.fsync(parent_fd)
            request = deepcopy(inputs.request)
            request["report_correction"] = previous
            request_ref = write_json(call_dir / "input.json", dict(request=request, catalog_ref=catalog_ref,
                fixed_input_ref=input_ref, timeout_s=min(timeout_s, remaining)), record_root=directory)
            call: dict[str, Any] = dict(call_index=number, input_ref=json_value(request_ref))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                status = "timed_out"
                model_stop_reason = "Finaliser time allocation exhausted before model dispatch."
                call.update(status=status, dispatched=False, runtime_receipts=[])
                calls.append(call)
                write_json(call_dir / "record.json", call, record_root=directory)
                break
            child = control.child()
            timer = Timer(remaining, child.cancel)
            timer.daemon = True
            timer.start()
            call["dispatched"] = True
            try:
                candidate = agents.finalise_baseline_reproduction(stage_input=inputs.fixed,
                    reproduction_context=inputs.context, env_build_result=inputs.build, history_context=inputs.history,
                    attempt_records=inputs.records, record_catalog=catalog, request=request,
                    runtime_context=runtime_context, workspace=runtime_workspace, run_dir=call_dir,
                    timeout_s=min(timeout_s, remaining), model=model,
                    reasoning_effort=reasoning_effort or agents.DEFAULT_AGENT_REASONING_EFFORT["finalise"],
                    run_control=child, profile=profile, codex_bin=codex_bin, env=env,
                    read_document=reader, workspaces=inputs.workspaces,
                    attempt_request_pointers=inputs.pointers, output_check=catalog_check)
                child.raise_if_cancelled()
                if time.monotonic() >= deadline:
                    raise TimeoutError("Finaliser exceeded its allocated remaining time.")
                result = validate(candidate.model_dump_json())
                call["status"] = "completed"
                origin = "agent"
                model_stop_reason = "Finaliser returned a validated report."
            except (CodexRunError, CodexRunCancelled, ValueError, OSError, TimeoutError) as exc:
                status = ("timed_out" if time.monotonic() >= deadline or isinstance(exc, TimeoutError)
                          or isinstance(exc, CodexRunError) and exc.kind == "timeout" else
                          "cancelled" if isinstance(exc, CodexRunCancelled) else "failed")
                error_ref = write_json(call_dir / "diagnostics.json", _diagnostic(exc), record_root=directory)
                errors.append(error_ref)
                model_stop_reason = f"Finaliser call ended with {status}."
                previous = {"diagnostic_ref": json_value(error_ref), "diagnostics": _diagnostic(exc)}
                if isinstance(exc, CodexRunError) and exc.attempt_dir.is_relative_to(call_dir):
                    raw_path = exc.attempt_dir / "result.json"
                    if raw_path.is_file() and not raw_path.is_symlink():
                        raw = raw_path.read_bytes()
                        previous["raw_output_ref"] = json_value(DocumentRef(ref=str(raw_path), sha256=sha256(raw).hexdigest()))
                        try:
                            previous["candidate"] = strict_json_loads(raw)
                        except (ValueError, UnicodeError):
                            previous["raw_output_text"] = raw.decode("utf-8", errors="backslashreplace")
                call.update(status=status, diagnostic_ref=json_value(error_ref))
            finally:
                timer.cancel()
                timer.join()
                call["runtime_receipts"] = _runtime_receipts(call_dir)
                calls.append(call)
                write_json(call_dir / "record.json", call, record_root=directory)
            if result is not None or status in {"timed_out", "cancelled"}:
                break
        if result is None:
            try:
                fallback = _build_fallback_result(inputs, catalog, terminal_ref)
                result = validate(fallback.model_dump_json())
                origin = "fallback"
            except (ValueError, OSError) as exc:
                status = "failed"
                errors.append(write_json(directory / "fallback_error.json", _diagnostic(exc), record_root=directory))
        if result is not None:
            result_ref, validation_ref, head = _publish_final_result(result, directory=directory,
                registry_dir=registry, expected_registry_ref=expected_registry_ref,
                input_ref=input_ref, catalog_ref=catalog_ref, reader=reader)
            status = "completed"
    record_ref = write_json(directory / "record.json", dict(status=status, result_ref=result_ref,
        result_origin=origin, validation_ref=validation_ref, registry_ref=head, input_ref=input_ref,
        calls=calls, errors=errors, model_stop_reason=model_stop_reason, elapsed_s=time.monotonic() - started,
        finished_at=datetime.now(timezone.utc).isoformat()), record_root=directory)
    return BaselineFinalisationRun(status, result, result_ref, origin, validation_ref, head, record_ref, directory)


__all__ = ["BaselineFinalisationRun", "finalise_baseline"]
