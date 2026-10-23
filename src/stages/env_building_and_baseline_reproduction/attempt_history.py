"""Save worker candidates and prepare immutable, stage-owned attempt history.

A parseable candidate survives semantic rejection, with its original bytes and
diagnostics. Runtime identities/states come from the dispatch reservation and
observed workspace, never from a rejected candidate. Only contract_status marks
configured validation acceptance; execution and scientific outcomes are separate.

The caller registers starts/ends with registry.py, saves validation/runtime
reports, and supplies actual resume/budget/loop facts. This module neither calls
agents nor meters budgets, restores workspaces, captures artifacts, or finalises
results. Router/finaliser calls are not worker attempts. All output documents
stay below PROJECT_ROOT/runs; completed history arrays belong to registry.py.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import BaselineExecutionStatus, ReproductionRecordRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionArtifactBinding, ReproductionAttemptDiagnostic,
    ReproductionAttemptRecord, ReproductionBudgetSnapshot, ReproductionLoopState,
    ReproductionRepairTarget, ReproductionResumeContext,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, contract_data, json_value, strict_json_loads,
)
from src.contracts.validation.env_building_and_baseline_reproduction.repository_reproduction import (
    normalize_environment, validate_attempt_repository_records,
)
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import (
    resolve_pointer, validate_attempt_context, validate_attempt_output_state_binding,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    read_verified, validate_manifest_references, validate_saved_attempt_result,
)
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import read_nonempty_reference, validate_checkpoint_documents
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_semantics import validate_workspace_identity, validate_state_owner
from .connect_reproduction_history_context import connect_reproduction_history_context
from .registry import (
    RegistryIntegrityError, RegistryPendingAttemptError, read_attempt_history, read_registry,
)
from .stage_records import record_lock, write_bytes, write_json


RUNS_ROOT = Path(__file__).resolve().parents[3] / "runs"


@dataclass(frozen=True)
class SavedAttemptOutput:
    """Saved references, not an acceptance decision or an agent contract.

    Initially candidate_result_ref names raw_output_ref when parsing succeeds.
    bind_attempt_output_state may publish a separate candidate, with an immutable
    binding receipt; raw bytes remain unchanged. Neither operation accepts the
    candidate. Parsing errors point to saved detailed reports. Callers must not
    mutate the referenced models after construction.
    """

    raw_output_ref: DocumentRef | None
    candidate_result_ref: DocumentRef | None
    parse_diagnostics: tuple[ReproductionAttemptDiagnostic, ...]
    binding_ref: DocumentRef | None = None


def _reference(value: DocumentRef | dict[str, Any]) -> DocumentRef:
    return DocumentRef.model_validate(contract_data(DocumentRef, value))


def _document(value: DocumentRef | dict[str, Any], reader: DocumentReader) -> Any:
    return strict_json_loads(read_verified(_reference(value), reader))


def _inputs(snapshot: dict[str, Any], reader: DocumentReader):
    """Load fixed inputs through public readers, keeping the registry binding."""
    registration = _document(snapshot["registration_ref"], reader)
    fixed = _document(registration["stage_input_ref"], reader)
    if not isinstance(fixed, dict) or any(
        fixed.get(key) != registration[key] for key in ("stage_input_id", "reproduction_id")
    ):
        raise RegistryIntegrityError("Fixed stage input differs from the registry binding.")
    context = ReproductionContext.model_validate(_document(fixed["context_ref"], reader))
    build = normalize_environment(_document(fixed["env_build_ref"], reader))
    workspace = (None if registration["workspace"] is None
                 else WorkspaceRef.model_validate(registration["workspace"]))
    validate_workspace_identity(build.workspace, workspace, "initial_environment.workspace")
    return registration, fixed, context, build, workspace


def _new_output_directory(output_dir: Path) -> Path:
    directory = Path(output_dir)
    if (not directory.is_absolute() or directory.anchor != "/" or ".." in directory.parts
            or "\0" in str(directory) or directory == RUNS_ROOT
            or not directory.is_relative_to(RUNS_ROOT)):
        raise ValueError(f"output_dir must be an absolute child of {RUNS_ROOT} without '..'.")
    with record_lock(directory.parent) as parent_fd:
        os.mkdir(directory.name, mode=0o700, dir_fd=parent_fd)
        os.fsync(parent_fd)
    return directory


def save_attempt_output(
    *,
    output_dir: Path,
    raw_output: bytes | None,
) -> SavedAttemptOutput:
    """Publish original bytes first, then check structural parseability only.

    output_dir must be a NEW absolute directory under runs, outside the mutable
    workspace, with an existing real parent. Reserve it without overwrite using
    stage_records' public directory lock. Do not call while holding record_lock.
    IO/publication errors propagate and leave already-published bytes intact.

    Parseable output keeps a candidate reference even when semantics are wrong.
    Malformed output retains raw bytes plus structural details. None means no
    output existed; the caller supplies its actual runtime diagnostic. Empty
    bytes are malformed output, not None. No candidate is rewritten/normalised.
    """
    if raw_output is not None and not isinstance(raw_output, bytes):
        raise TypeError("raw_output must be immutable bytes or None.")
    directory = _new_output_directory(output_dir)
    if raw_output is None:
        return SavedAttemptOutput(None, None, ())
    reference = write_bytes(directory / "raw_output.json", raw_output, record_root=directory)
    try:
        BaselineReproductionAttemptResult.model_validate(strict_json_loads(raw_output))
    except ValueError as exc:
        # Surrogate-bearing invalid input must not break diagnostic publication.
        message = str(exc).encode("utf-8", errors="backslashreplace").decode("utf-8")
        details: dict[str, Any] = {}
        if isinstance(exc, ValidationError):
            details["errors"] = exc.errors(include_url=False, include_context=False, include_input=False)
        elif isinstance(exc, json.JSONDecodeError):
            details.update(line=exc.lineno, column=exc.colno, position=exc.pos)
        elif isinstance(exc, UnicodeDecodeError):
            details.update(encoding=exc.encoding, start=exc.start, end=exc.end, reason=exc.reason)
        report = dict(kind="attempt_output_structure", raw_output_ref=json_value(reference),
                      error_type=type(exc).__name__, message=message, details=details)
        report_bytes = (json.dumps(report, ensure_ascii=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
        diagnostic_ref = write_bytes(directory / "structure_diagnostics.json", report_bytes, record_root=directory)
        diagnostic = ReproductionAttemptDiagnostic(category="structure",
            source_ref=ReproductionRecordRef(document_ref=diagnostic_ref, pointer=""), message=message)
        return SavedAttemptOutput(reference, None, (diagnostic,))
    return SavedAttemptOutput(reference, reference.model_copy(deep=True), ())


def _saved_candidate(saved: SavedAttemptOutput, reader: DocumentReader):
    """Check the return container without silently dropping an existing body."""
    if not isinstance(saved, SavedAttemptOutput):
        raise TypeError("saved_output must be SavedAttemptOutput.")
    raw_ref = None if saved.raw_output_ref is None else _reference(saved.raw_output_ref)
    candidate_ref = None if saved.candidate_result_ref is None else _reference(saved.candidate_result_ref)
    diagnostics = [ReproductionAttemptDiagnostic.model_validate(contract_data(ReproductionAttemptDiagnostic, item))
                   for item in saved.parse_diagnostics]
    if any(item.category != "structure" for item in diagnostics):
        raise ValueError("parse_diagnostics must contain structural diagnostics only.")
    if raw_ref is None:
        if candidate_ref is not None or diagnostics or saved.binding_ref is not None:
            raise ValueError("Missing raw output cannot have a candidate or parsing diagnostics.")
        return raw_ref, candidate_ref, diagnostics, None
    # Invalid raw output (including empty CLI output) is retained with parse
    # diagnostics; accepted references still require nonempty content.
    raw = read_verified(raw_ref, reader) if diagnostics else read_nonempty_reference(raw_ref, reader)
    try:
        candidate = BaselineReproductionAttemptResult.model_validate(strict_json_loads(raw))
    except ValueError as exc:
        if candidate_ref is not None or not diagnostics:
            raise ValueError("Malformed output requires a null candidate and saved parsing diagnostics.") from exc
        candidate = None
    else:
        if candidate_ref is None or diagnostics:
            raise ValueError("Parseable output must retain its candidate, without parsing-error diagnostics.")
        if candidate_ref != raw_ref:
            assembled = BaselineReproductionAttemptResult.model_validate(
                strict_json_loads(read_nonempty_reference(candidate_ref, reader)))
            validate_attempt_output_state_binding(candidate, assembled)
            candidate = assembled
    if saved.binding_ref is not None:
        if candidate is None or candidate_ref is None:
            raise ValueError("A terminal binding receipt requires a parseable candidate.")
        read_nonempty_reference(saved.binding_ref, reader)
    return raw_ref, candidate_ref, diagnostics, candidate


def bind_attempt_output_state(
    saved_output: SavedAttemptOutput, *, workspace: WorkspaceRef,
    output_state_ref: WorkspaceStateRef | None, output_dir: Path,
    read_document: DocumentReader, artifact_content_refs: Mapping[int, DocumentRef] | None = None,
) -> SavedAttemptOutput:
    """Bind an already captured call endpoint; preserve the raw agent document.

    Call only after writers have stopped and stage has published the actual
    terminal checkpoint when available. Artifact copies can be bound even when
    checkpoint capture failed. This does not infer process completion.
    Copy the supplied saved checkpoint reference into the root endpoint and
    missing repo selectors. Existing repo selectors remain historical references.
    Commit/patch/reverse information stays in its original Git records; assembly
    does not regenerate an inventory or revalidate those records' dependencies.
    Raw bytes remain intact even when the root endpoint was already populated.

    output_dir is NEW under runs with an existing parent. The binding receipt can
    be referenced by the caller's validation report. The returned candidate still
    needs the complete context/material/runtime checks before contract_status can
    be valid. Keep using the original saved_output if assembly is rejected.
    """
    raw_ref, _, diagnostics, candidate = _saved_candidate(saved_output, read_document)
    if candidate is None or raw_ref is None:
        raise ValueError("Terminal state binding requires a parseable saved agent candidate.")
    owner = WorkspaceRef.model_validate(contract_data(WorkspaceRef, workspace))
    state = (None if output_state_ref is None else
             WorkspaceStateRef.model_validate(contract_data(WorkspaceStateRef, output_state_ref)))
    body = candidate.model_dump(mode="json")
    if state is not None:
        validate_workspace_identity(candidate.workspace, owner, "candidate.workspace")
        validate_state_owner(state, owner, "output_state_ref")
        validate_checkpoint_documents(state, read_document=read_document)
        body["output_state_ref"] = state.model_dump(mode="json")
        for row, original in zip(body["repository_states"], candidate.repository_states):
            if original.output_state_ref is None:
                row["output_state_ref"] = RepositoryStateRef(
                    workspace_state_ref=state, repo_id=original.repository.repo_id).model_dump(mode="json")
    for number, reference in (artifact_content_refs or {}).items():
        body["artifacts"][number]["content_ref"] = reference.model_dump(mode="json")
    assembled = BaselineReproductionAttemptResult.model_validate(body)
    validate_attempt_output_state_binding(candidate, assembled)
    directory = _new_output_directory(output_dir)
    result_ref = write_json(directory / "assembled_result.json", assembled, record_root=directory)
    binding_ref = write_json(directory / "state_binding.json", dict(schema_version="1",
        kind="attempt_output_state_binding", raw_output_ref=raw_ref, result_ref=result_ref,
        output_state_ref=state, artifact_content_refs={str(i): ref for i, ref in (artifact_content_refs or {}).items()}), record_root=directory)
    return SavedAttemptOutput(raw_ref, result_ref, tuple(diagnostics), binding_ref)


def build_attempt_record(
    registry_ref: DocumentRef,
    *,
    saved_output: SavedAttemptOutput,
    contract_status: Literal["valid", "needs_revision", "unavailable"],
    validation_ref: DocumentRef | None,
    diagnostics: Sequence[ReproductionAttemptDiagnostic],
    execution_status: BaselineExecutionStatus,
    input_state_ref: WorkspaceStateRef | None,
    output_state_ref: WorkspaceStateRef | None,
    repository_states: Sequence[RepositoryExecutionState],
    execution_log_ref: DocumentRef | None,
    summary: str,
    read_document: DocumentReader,
) -> ReproductionAttemptRecord:
    """Build a detached ended record for the one pending worker reservation.

    Identities come from registry/request bytes. Actual states, all fixed repos,
    environments and capture gaps come from the caller. Bind a post-call terminal
    capture with bind_attempt_output_state before accepting a raw null endpoint.
    Rejected candidates and their incorrect declarations remain unchanged.
    Validators stay in contracts.validation; only accepted candidates receive
    those checks here.

    Supply actual configured validation status/report and saved diagnostics,
    including the concrete cause of CodexRunError, not just 'invalid_output'.
    Missing materials use nulls/gaps; nonexistent non-null refs are errors.
    No record is registered here: publish with register_attempt_end using the
    same expected_registry_ref, or reconcile a concurrent registry change.
    """
    snapshot = read_registry(registry_ref, read_document=read_document)
    if len(snapshot["starts"]) != len(snapshot["attempt_record_refs"]) + 1:
        raise RegistryPendingAttemptError("Building an ended record requires exactly one pending worker reservation.")
    registration, fixed, context, build, workspace = _inputs(snapshot, read_document)
    start = _document(snapshot["starts"][-1], read_document)
    request = resolve_pointer(_document(start["input_ref"], read_document), start["request_pointer"], "request_pointer")
    if not isinstance(request, dict) or any(request.get(key) != start[key]
            for key in ("attempt_id", "input_id", "attempt_index", "action")):
        raise RegistryIntegrityError("Original worker request differs from its dispatch reservation.")
    raw_ref, candidate_ref, parse_diagnostics, candidate = _saved_candidate(saved_output, read_document)
    record = ReproductionAttemptRecord.model_validate(json_value(dict(
        stage_input_id=registration["stage_input_id"], reproduction_id=registration["reproduction_id"],
        attempt_id=start["attempt_id"], input_id=start["input_id"], attempt_index=start["attempt_index"],
        input_ref=start["input_ref"], result_ref=candidate_ref, raw_output_ref=raw_ref,
        validation_ref=validation_ref, contract_status=contract_status,
        diagnostics=[*parse_diagnostics, *diagnostics], execution_status=execution_status,
        input_state_ref=input_state_ref, output_state_ref=output_state_ref,
        repository_states=list(repository_states), execution_log_ref=execution_log_ref,
        summary=candidate.summary if candidate is not None else summary,
    )))
    if record.contract_status == "valid":
        if candidate is None or record.validation_ref is None:
            raise ValueError("A valid record requires a parseable candidate and a saved validation report.")
        validate_saved_attempt_result(candidate, record, workspace=workspace, read_document=read_document)
        validate_attempt_context(candidate, context, stage_input_id=record.stage_input_id,
            reproduction_id=record.reproduction_id, context_ref=_reference(fixed["context_ref"]),
            env_build_ref=_reference(fixed["env_build_ref"]), sequence_ids=request["sequence_ids"],
            reference_criteria_refs=fixed["reference_criteria_refs"])
    validate_attempt_repository_records([record], build, context, workspace=workspace)
    # Walk runtime-owned facts and document references, never the rejected body.
    validate_manifest_references(record, read_document=read_document,
        workspaces={} if workspace is None else {workspace.workspace_id: workspace})
    return record


def prepare_attempt_history(
    registry_ref: DocumentRef,
    *,
    resume: ReproductionResumeContext,
    budget: ReproductionBudgetSnapshot,
    loop: ReproductionLoopState,
    read_document: DocumentReader,
    history_attempt_ids: Sequence[str] | None = None,
    inline_history_attempt_ids: Sequence[str] = (),
    artifact_bindings: Sequence[ReproductionArtifactBinding] = (),
    repair_targets: Sequence[ReproductionRepairTarget] = (),
    summary: str | None = None,
) -> BaselineReproductionHistoryContext:
    """Connect one complete immutable registry revision to the next input.

    Pending dispatches must first be reconciled into ended records. Fixed inputs
    and original request pointers are read from registration, never guessed.
    The authorized reader must cover the registry, stage inputs, original Stage 4
    report, candidates/diagnostics, and actual resume/budget/loop source documents.

    None selects all older records; () selects none. Latest remains mandatory,
    including rejected/absent results. Older bodies are inlined only on request.
    Selection does not change the complete ledger or attempt numbering.

    Caller supplies verified actual resume and runtime budget/loop facts. This
    function neither resumes old files nor grants dispatch approval. Stop or
    exhausted contexts may be used for finalisation. Save the returned context
    immutably; recheck workspace/budget/registry freshness before dispatch.
    """
    history_ref, _ = read_attempt_history(registry_ref, read_document=read_document)
    snapshot = read_registry(registry_ref, read_document=read_document)
    registration, fixed, context, build, workspace = _inputs(snapshot, read_document)
    resume = ReproductionResumeContext.model_validate(contract_data(ReproductionResumeContext, resume))
    budget = ReproductionBudgetSnapshot.model_validate(contract_data(ReproductionBudgetSnapshot, budget))
    loop = ReproductionLoopState.model_validate(contract_data(ReproductionLoopState, loop))
    if budget.constraints_ref != _reference(registration["constraints_ref"]):
        raise ValueError("Budget constraints differ from the fixed registry allocation.")
    owners = {} if workspace is None else {workspace.workspace_id: workspace}
    for actual in (resume, budget, loop):
        validate_manifest_references(actual, read_document=read_document, workspaces=owners)
    pointers = {}
    for reference in snapshot["starts"]:
        start = _document(reference, read_document)
        pointers[start["attempt_id"]] = start["request_pointer"]
    return connect_reproduction_history_context(
        stage_input=fixed, stage_input_ref=_reference(registration["stage_input_ref"]),
        reproduction_context=context, env_build_result=build,
        history_index_ref=history_ref, read_document=read_document,
        resume=resume, budget=budget, loop=loop,
        history_attempt_ids=history_attempt_ids, inline_history_attempt_ids=inline_history_attempt_ids,
        artifact_bindings=artifact_bindings, repair_targets=repair_targets,
        attempt_request_pointers=pointers, summary=summary,
    )


__all__ = ["SavedAttemptOutput", "save_attempt_output", "bind_attempt_output_state",
           "build_attempt_record", "prepare_attempt_history"]
