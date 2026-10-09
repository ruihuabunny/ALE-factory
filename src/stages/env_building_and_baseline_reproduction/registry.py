"""Immutable, stage-local registration for one baseline reproduction run.

Initialize after the fixed baseline input/environment handoff is saved. All
registry files live below PROJECT_ROOT/runs, outside the mutable workspace.
This is a metadata index, not an artifact store, scheduler, budget meter or
workspace restore facility. Agent contracts and scientific statuses are unchanged.

Callers supply authorized readers and runtime-owned facts. A saved start is a
write-ahead dispatch reservation, NOT proof that a subprocess actually launched.
An unresolved start blocks another worker and finalisation; runtime must reconcile
processes, workspace and accounting and supply an ended record. Router/finaliser
calls are not reproduction attempts; their logs/costs remain in the runtime ledger.

Each update publishes objects/history first and a numbered revision LAST. Only
revisions are commit records; abandoned content-addressed objects are never
promoted by scanning. Old history arrays/records are never replaced. Existing
identical registrations are idempotent, including retries with an older expected
revision; other stale writes raise RegistryConflictError. Publication errors
propagate; no record is deleted as a retry strategy.

Layout: registration.json freezes the binding; revisions/00000000.json and later
numbered files commit snapshots; records/<sha256>.json retains dispatch/attempt
records; history/<sha256>.json contains complete ReproductionAttemptRecord arrays.
Content-addressed staging avoids reserving a semantic ordinal with orphan bytes.
Ended records also register their verified input/output states. Artifacts must be
registered explicitly: invalid candidate declarations are not automatically trusted.

record_lock protects only local metadata reads/checks/publication. Material
verification happens before this lock, against immutable references. Never call
this module while holding another record_lock, or give agents registry write
access. Workspace/repo locking, stop/join and actual capture remain caller duties.
"""
from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from typing import Any, cast

from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionArtifact, ReproductionRecordRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionAttemptRecord
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    DocumentReader, contract_data, json_value, nonempty_text, strict_json_loads, unique_ids,
)
from src.contracts.validation.env_building_and_baseline_reproduction.repository_reproduction import (
    normalize_environment, validate_attempt_repository_records,
)
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import (
    pointer_tokens, resolve_pointer, validate_attempt_context,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    read_verified, validate_directory_manifest, validate_environment_catalog,
    validate_manifest_references, validate_workspace_state,
)
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_semantics import validate_workspace
from .stage_records import local_reader, record_lock, require_separate, write_bytes


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUNS_ROOT = PROJECT_ROOT / "runs"
_VERSION = "1"  # Stage storage format, independent of agent contract versions.
_REVISION = re.compile(r"[0-9]{8}\.json\Z")
_FIELDS = {"schema_version", "revision", "registration_ref", "previous_ref", "history_index_ref",
           "starts", "attempt_record_refs", "workspace_states", "artifacts", "final_result"}
_WORKERS = {"reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"}


class RegistryConflictError(ValueError):
    """Stale revision, changed fixed binding or reused identity with other content."""


class RegistryPendingAttemptError(RuntimeError):
    """A reserved dispatch has not been reconciled into an ended attempt."""


class RegistryIntegrityError(ValueError):
    """Committed registry metadata is malformed or internally inconsistent."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RegistryIntegrityError(message)


def _root(value: Path) -> Path:
    root = Path(value)
    if (not root.is_absolute() or root.anchor != "/" or ".." in root.parts
            or "\0" in str(root) or root == RUNS_ROOT or not root.is_relative_to(RUNS_ROOT)):
        raise ValueError(f"registry_dir must be an absolute child of {RUNS_ROOT} without '..'.")
    return root


def _reader(root: Path, external: DocumentReader) -> DocumentReader:
    if not callable(external):
        raise TypeError("read_document must be an authorized byte reader.")
    local = local_reader(root)

    def read(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        # Local failures must not fall through to a more permissive reader.
        return local(reference) if path.is_absolute() and path.is_relative_to(root) else external(reference)
    return read


def _document(reference: DocumentRef | dict, reader: DocumentReader) -> Any:
    return strict_json_loads(read_verified(DocumentRef.model_validate(json_value(reference)), reader))


def _bytes(value: Any) -> bytes:
    return (json.dumps(json_value(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _write_once(root: Path, path: Path, value: Any) -> DocumentRef:
    raw = _bytes(value)
    reference = DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())
    try:
        return write_bytes(path, raw, record_root=root)
    except FileExistsError:
        if read_verified(reference, local_reader(root)) != raw:
            raise RegistryConflictError(f"Existing immutable record differs: {path}")
        # Also reconcile an earlier link publication whose directory fsync failed.
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return reference


def _put(root: Path, folder: str, value: Any) -> DocumentRef:
    digest = sha256(_bytes(value)).hexdigest()
    return _write_once(root, root / folder / (digest + ".json"), value)


def _directories(fd: int) -> None:
    for name in ("revisions", "records", "history"):
        try:
            os.mkdir(name, mode=0o700, dir_fd=fd)
        except FileExistsError:
            pass
        child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        os.close(child)
    os.fsync(fd)


def _latest(root: Path, fd: int) -> DocumentRef | None:
    try:
        child = os.open("revisions", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    except FileNotFoundError:
        return None
    try:
        names = os.listdir(child)
    finally:
        os.close(child)
    revisions = []
    for name in names:
        if name.startswith(".ale-record-") and name.endswith(".tmp"):
            continue
        _require(bool(_REVISION.fullmatch(name)), f"Unexpected revision entry: {name}")
        revisions.append(int(name[:-5]))
    if not revisions:
        return None
    revisions.sort()
    _require(revisions == list(range(len(revisions))), "Committed revision sequence has a gap.")
    path = root / "revisions" / f"{revisions[-1]:08d}.json"
    raw = local_reader(root)(DocumentRef(ref=str(path), sha256="0" * 64))
    return DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())


def _registration(snapshot: dict, reader: DocumentReader) -> dict:
    value = _document(snapshot["registration_ref"], reader)
    _require(isinstance(value, dict) and set(value) == {
        "schema_version", "stage_input_ref", "stage_input_id", "reproduction_id", "workspace", "constraints_ref"
    } and value["schema_version"] == _VERSION, "Unsupported registry registration.")
    for key in ("stage_input_ref", "constraints_ref"):
        DocumentRef.model_validate(value[key])
    for key in ("stage_input_id", "reproduction_id"):
        nonempty_text(value[key], key)
    if value["workspace"] is not None:
        WorkspaceRef.model_validate(value["workspace"])
    return value


def _fixed(registration: dict, reader: DocumentReader):
    fixed = _document(registration["stage_input_ref"], reader)
    _require(isinstance(fixed, dict), "stage_input_ref must identify an object.")
    for key in ("stage_input_id", "reproduction_id"):
        _require(fixed.get(key) == registration[key], f"Fixed {key} differs from registration.")
        nonempty_text(fixed[key], key)
    context = ReproductionContext.model_validate(_document(fixed["context_ref"], reader))
    build = normalize_environment(_document(fixed["env_build_ref"], reader))
    workspace = None if registration["workspace"] is None else WorkspaceRef.model_validate(registration["workspace"])
    _require(build.workspace == workspace, "Initial environment has another workspace binding.")
    return fixed, context, build, workspace


def _snapshot(reference: DocumentRef, external: DocumentReader) -> tuple[Path, dict, DocumentReader]:
    reference = DocumentRef.model_validate(contract_data(DocumentRef, reference))
    path = Path(reference.ref)
    root = _root(path.parent.parent)
    _require(path.parent == root / "revisions" and bool(_REVISION.fullmatch(path.name)),
             "registry_ref must identify a numbered committed revision.")
    reader = _reader(root, external)
    result = _document(reference, reader)
    _require(isinstance(result, dict) and set(result) == _FIELDS, "Malformed registry revision.")
    current, current_ref = result, reference
    # Verify the complete parent hash chain; never silently fall back past corruption.
    while True:
        _require(isinstance(current, dict) and set(current) == _FIELDS
                 and current["schema_version"] == _VERSION, "Unsupported registry revision.")
        index = current["revision"]
        _require(type(index) is int and 0 <= index < 100_000_000
                 and current_ref.ref == str(root / "revisions" / f"{index:08d}.json"), "Revision identity mismatch.")
        _require(current["registration_ref"] == result["registration_ref"], "Registry binding changed in history.")
        if index == 0:
            _require(current["previous_ref"] is None, "Initial revision has a parent.")
            break
        previous = DocumentRef.model_validate(current["previous_ref"])
        _require(previous.ref == str(root / "revisions" / f"{index - 1:08d}.json"), "Revision parent is not consecutive.")
        current, current_ref = _document(previous, reader), previous
    registration = _registration(result, reader)
    _require(DocumentRef.model_validate(result["registration_ref"]).ref == str(root / "registration.json"),
             "Registration is outside this registry.")
    for key in ("starts", "attempt_record_refs", "workspace_states", "artifacts"):
        _require(isinstance(result[key], list), f"{key} must be an array.")

    def internal(value, folder):
        ref = DocumentRef.model_validate(value)
        _require(ref.ref == str(root / folder / (ref.sha256 + ".json")), "Internal record is outside its content-addressed namespace.")

    internal(result["history_index_ref"], "history")
    for value in [*result["starts"], *result["attempt_record_refs"]]:
        internal(value, "records")
    states = {}
    for value in result["workspace_states"]:
        state = WorkspaceStateRef.model_validate(value)
        key = (state.workspace_id, state.state_id)
        _require(key not in states and registration["workspace"] is not None
                 and state.workspace_id == registration["workspace"]["workspace_id"], "Duplicate or foreign workspace state.")
        states[key] = value
    artifact_keys, instance_keys = set(), set()
    for value in result["artifacts"]:
        _require(isinstance(value, dict) and set(value) == {
            "source_record_ref", "artifact", "is_directory_manifest", "capture_ref"
        } and type(value["is_directory_manifest"]) is bool, "Malformed artifact registration.")
        source = ReproductionRecordRef.model_validate(value["source_record_ref"])
        pointer_tokens(source.pointer, "artifact pointer")
        artifact = ReproductionArtifact.model_validate(value["artifact"])
        key = (source.document_ref.ref, source.document_ref.sha256, source.pointer)
        instance = (*key[:2], artifact.instance_id)
        _require(key not in artifact_keys and instance not in instance_keys, "Duplicate artifact registration.")
        _require(not value["is_directory_manifest"] or artifact.content_kind == "manifest", "Directory registration points to a file.")
        artifact_keys.add(key)
        instance_keys.add(instance)
        if value["capture_ref"] is not None:
            DocumentRef.model_validate(value["capture_ref"])
    history = _document(result["history_index_ref"], reader)
    _require(isinstance(history, list) and len(history) == len(result["attempt_record_refs"]), "History is not the complete array.")
    _require(len(history) <= len(result["starts"]) <= len(history) + 1, "Invalid number of pending starts.")
    ids, input_ids = set(), set()
    for index, start_ref in enumerate(result["starts"], start=1):
        start = _document(start_ref, reader)
        _require(isinstance(start, dict) and set(start) == {
            "attempt_id", "input_id", "attempt_index", "input_ref", "request_pointer", "action"
        }, "Malformed dispatch reservation.")
        for key in ("attempt_id", "input_id"):
            nonempty_text(start[key], key)
        DocumentRef.model_validate(start["input_ref"])
        pointer_tokens(start["request_pointer"], "request_pointer")
        _require(type(start["attempt_index"]) is int and start["attempt_index"] == index
                 and start["attempt_id"] not in ids and start["input_id"] not in input_ids
                 and start["action"] in _WORKERS, "Invalid attempt identity/order.")
        ids.add(start["attempt_id"])
        input_ids.add(start["input_id"])
        if index <= len(history):
            saved = _document(result["attempt_record_refs"][index - 1], reader)
            _require(saved == history[index - 1], "History entry differs from its immutable record.")
            record = ReproductionAttemptRecord.model_validate(saved)
            for key in ("attempt_index", "attempt_id", "input_id", "input_ref"):
                _require(json_value(getattr(record, key)) == start[key], "Ended record differs from its dispatch reservation.")
            for key in ("stage_input_id", "reproduction_id"):
                _require(getattr(record, key) == registration[key], "Attempt belongs to another run.")
            for state in (record.input_state_ref, record.output_state_ref):
                if state is not None:
                    _require(states.get((state.workspace_id, state.state_id)) == json_value(state),
                             "Attempt state is absent or conflicts with the state index.")
    if result["final_result"] is not None:
        _require(len(history) == len(result["starts"]), "Final result has an unresolved dispatch.")
        final = result["final_result"]
        _require(isinstance(final, dict) and set(final) == {"result_ref", "validation_ref"}, "Malformed final result registration.")
        DocumentRef.model_validate(final["result_ref"])
        if final["validation_ref"] is not None:
            DocumentRef.model_validate(final["validation_ref"])
    return root, result, reader


def initialize_registry(
    registry_dir: Path, *, stage_input_ref: DocumentRef, workspace: WorkspaceRef | None,
    constraints_ref: DocumentRef, read_document: DocumentReader, timeout_s: float = 0.0,
) -> DocumentRef:
    """Freeze the saved baseline handoff and publish a real empty history array.

    Parent must exist. A retry accepts only identical fixed bindings. The supplied
    constraints_ref identifies runtime's immutable budget/stop-policy allocation;
    its interpretation and enforcement remain in runtime. No workspace is created.
    """
    root = _root(registry_dir)
    reader = _reader(root, read_document)
    stage_ref = DocumentRef.model_validate(contract_data(DocumentRef, stage_input_ref))
    constraints = DocumentRef.model_validate(contract_data(DocumentRef, constraints_ref))
    fixed = _document(stage_ref, reader)
    if not isinstance(fixed, dict):
        raise ValueError("stage_input_ref must identify an object.")
    registration = dict(schema_version=_VERSION, stage_input_ref=json_value(stage_ref),
        stage_input_id=nonempty_text(fixed.get("stage_input_id"), "stage_input_id"),
        reproduction_id=nonempty_text(fixed.get("reproduction_id"), "reproduction_id"),
        workspace=None if workspace is None else contract_data(WorkspaceRef, workspace),
        constraints_ref=json_value(constraints))
    fixed, context, build, owner = _fixed(registration, reader)
    unique_ids(fixed["sequence_ids"], "sequence_ids", nonempty=True)
    validate_environment_catalog(build, context, sequence_ids=fixed["sequence_ids"])
    read_verified(constraints, reader)
    if owner is not None:
        validate_workspace(owner, workflow=context.workflow, repositories=context.repositories)
        require_separate(root, Path(owner.workspace_ref), "Registry/workspace")
        require_separate(PROJECT_ROOT, Path(owner.workspace_ref), "Factory/workspace")
    for repo in context.repositories:
        source = Path(repo.snapshot_ref)
        if not source.is_absolute() and ":" not in repo.snapshot_ref:
            source = PROJECT_ROOT / source
        if source.is_absolute():
            require_separate(root, source, "Registry/source snapshot")
    with record_lock(root, create=True, timeout_s=timeout_s) as fd:
        _directories(fd)
        existing = _latest(root, fd)
        if existing is not None:
            _, saved, authorized = _snapshot(existing, reader)
            if _registration(saved, authorized) != registration:
                raise RegistryConflictError("Registry already belongs to another fixed input/workspace/allocation.")
            return existing
        reference = _write_once(root, root / "registration.json", registration)
        empty = _put(root, "history", [])
        initial = dict(schema_version=_VERSION, revision=0, registration_ref=json_value(reference),
            previous_ref=None, history_index_ref=json_value(empty), starts=[], attempt_record_refs=[],
            workspace_states=[], artifacts=[], final_result=None)
        return _write_once(root, root / "revisions" / "00000000.json", initial)


def load_registry(registry_dir: Path, *, read_document: DocumentReader, timeout_s: float = 0.0) -> DocumentRef:
    """Return the latest committed revision; corruption is an error, not rollback."""
    root = _root(registry_dir)
    with record_lock(root, timeout_s=timeout_s) as fd:
        reference = _latest(root, fd)
        if reference is None:
            raise FileNotFoundError("Registry has no committed initial revision; reconcile initialization.")
        _snapshot(reference, read_document)
        return reference


def read_registry(registry_ref: DocumentRef, *, read_document: DocumentReader) -> dict[str, Any]:
    """Read a detached metadata snapshot, including unresolved dispatch references.

    This validates index integrity; it does not re-read every artifact byte or
    establish that the live workspace matches any registered state.
    """
    return deepcopy(_snapshot(registry_ref, read_document)[1])


def read_attempt_history(
    registry_ref: DocumentRef, *, read_document: DocumentReader, allow_pending: bool = False,
) -> tuple[DocumentRef, list[ReproductionAttemptRecord]]:
    """Return the exact complete ended-attempt array for this immutable revision.

    Pending dispatches normally raise, preventing an incomplete next-call context.
    allow_pending=True is for diagnostics/reconciliation only, not agent dispatch.
    """
    if type(allow_pending) is not bool:
        raise TypeError("allow_pending must be a boolean.")
    _, snapshot, reader = _snapshot(registry_ref, read_document)
    if not allow_pending and len(snapshot["starts"]) != len(snapshot["attempt_record_refs"]):
        raise RegistryPendingAttemptError("Reconcile the outstanding dispatch before preparing another history context.")
    reference = DocumentRef.model_validate(snapshot["history_index_ref"])
    return reference, [ReproductionAttemptRecord.model_validate(row) for row in _document(reference, reader)]


def _prepare(registry_dir: Path, expected: DocumentRef, reader: DocumentReader):
    root, snapshot, authorized = _snapshot(expected, reader)
    if root != _root(registry_dir):
        raise RegistryConflictError("Expected revision belongs to another registry.")
    return root, snapshot, authorized


def _add_states(current: dict, states: list[dict], *, write: bool) -> bool:
    """Check index uniqueness only; contract/material validation is separate."""
    known = {(row["workspace_id"], row["state_id"]): row for row in current["workspace_states"]}
    additions = []
    for state in states:
        key = (state["workspace_id"], state["state_id"])
        if key in known:
            if known[key] != state:
                raise RegistryConflictError("State identity already points to another manifest.")
        else:
            known[key] = state
            additions.append(state)
    if write:
        current["workspace_states"].extend(additions)
    return bool(additions)


def _commit(
    root: Path, expected: DocumentRef, reader: DocumentReader,
    change: Callable[[dict, DocumentReader, bool], bool], *, timeout_s: float,
) -> DocumentRef:
    with record_lock(root, timeout_s=timeout_s) as fd:
        reference = _latest(root, fd)
        if reference is None:
            raise RegistryIntegrityError("Registry lost its committed head.")
        _, current, authorized = _snapshot(reference, reader)
        updated = deepcopy(current)
        # Dry run detects identical retries, without writing orphan objects.
        if not change(updated, authorized, False):
            return reference
        if reference != expected:
            raise RegistryConflictError("Registry advanced; reload and reconcile before retrying this change.")
        if current["final_result"] is not None:
            raise RegistryConflictError("Registry is finalised; new facts require a new explicit run.")
        change(updated, authorized, True)
        index = current["revision"] + 1
        if index >= 100_000_000:
            raise OverflowError("Registry revision namespace exhausted.")
        updated.update(revision=index, previous_ref=json_value(reference))
        return _write_once(root, root / "revisions" / f"{index:08d}.json", updated)


def register_workspace_state(
    registry_dir: Path, *, state_ref: WorkspaceStateRef, expected_registry_ref: DocumentRef,
    read_document: DocumentReader, timeout_s: float = 0.0,
) -> DocumentRef:
    """Verify and register a checkpoint; partial capture gaps remain unchanged."""
    root, snapshot, reader = _prepare(registry_dir, expected_registry_ref, read_document)
    registration = _registration(snapshot, reader)
    if registration["workspace"] is None:
        raise ValueError("No workspace is bound to this registry.")
    state = WorkspaceStateRef.model_validate(contract_data(WorkspaceStateRef, state_ref))
    validate_workspace_state(state, workspace=WorkspaceRef.model_validate(registration["workspace"]), read_document=reader)
    value = json_value(state)

    def change(current, authorized, write):
        return _add_states(current, [value], write=write)
    return _commit(root, expected_registry_ref, reader, change, timeout_s=timeout_s)


def register_artifact(
    registry_dir: Path, *, source_record_ref: ReproductionRecordRef,
    is_directory_manifest: bool, expected_registry_ref: DocumentRef, read_document: DocumentReader,
    capture_ref: DocumentRef | None = None, timeout_s: float = 0.0,
) -> DocumentRef:
    """Register a saved artifact by source document + pointer, not local instance ID.

    capture_ref optionally retains artifacts.py's capture.json (selection/gaps).
    The source can be /artifact in that capture or /artifacts/N in an attempt.
    History bindings must still use the original attempt-result source required
    by their contract. Generic manifests are byte-verified, not interpreted as
    directory manifests. Registration never grants present/stored/pass status.
    """
    if type(is_directory_manifest) is not bool:
        raise TypeError("is_directory_manifest must be explicit.")
    root, snapshot, reader = _prepare(registry_dir, expected_registry_ref, read_document)
    source = ReproductionRecordRef.model_validate(contract_data(ReproductionRecordRef, source_record_ref))
    original = resolve_pointer(_document(source.document_ref, reader), source.pointer, "artifact source")
    artifact = ReproductionArtifact.model_validate(original)
    if json_value(artifact) != original:
        raise ValueError("Source artifact needs normalization; retain it unchanged and correct the source separately.")
    if is_directory_manifest:
        if artifact.content_kind != "manifest":
            raise ValueError("Directory artifacts require content_kind='manifest'.")
        validate_directory_manifest(artifact.content_ref, read_document=reader)
    else:
        read_verified(artifact.content_ref, reader)
    capture = None if capture_ref is None else DocumentRef.model_validate(contract_data(DocumentRef, capture_ref))
    if capture is not None:
        captured = _document(capture, reader)
        if not isinstance(captured, dict) or captured.get("artifact") != original:
            raise ValueError("capture_ref does not describe this exact artifact record.")
    value = dict(source_record_ref=json_value(source), artifact=original,
                 is_directory_manifest=is_directory_manifest, capture_ref=json_value(capture))

    def change(current, authorized, write):
        for previous in current["artifacts"]:
            previous_source = previous["source_record_ref"]
            if previous_source == value["source_record_ref"]:
                if previous != value:
                    raise RegistryConflictError("Artifact source already has different metadata.")
                return False
            if (previous_source["document_ref"] == json_value(source.document_ref)
                    and previous["artifact"]["instance_id"] == artifact.instance_id):
                raise RegistryConflictError("One source document reuses an artifact instance ID at another pointer.")
        if write:
            current["artifacts"].append(value)
        return True
    return _commit(root, expected_registry_ref, reader, change, timeout_s=timeout_s)


def register_attempt_start(
    registry_dir: Path, *, input_ref: DocumentRef, request_pointer: str,
    expected_registry_ref: DocumentRef, read_document: DocumentReader, timeout_s: float = 0.0,
) -> DocumentRef:
    """Reserve one worker dispatch from its saved request, before launching it.

    request_pointer explicitly locates the worker request in the saved envelope;
    use '' only for a root-level request. This checks identity/ordering, not the
    routing/permission/budget gate: the stage must call prepare_worker_call first.
    Existing unresolved reservations block another worker. No IDs are allocated
    here and there is no automatic cancellation or budget reset on restart.
    """
    root, snapshot, reader = _prepare(registry_dir, expected_registry_ref, read_document)
    reference = DocumentRef.model_validate(contract_data(DocumentRef, input_ref))
    request = resolve_pointer(_document(reference, reader), request_pointer, "request_pointer")
    if not isinstance(request, dict) or request.get("action") not in _WORKERS:
        raise ValueError("The saved request must identify a reproduction worker action.")
    index = request.get("attempt_index")
    if type(index) is not int or index < 1:
        raise ValueError("attempt_index must be a positive integer.")
    registration = _registration(snapshot, reader)
    for key in ("stage_input_id", "reproduction_id"):
        if key in request and request[key] != registration[key]:
            raise ValueError(f"Request has another {key}.")
    start = dict(attempt_id=nonempty_text(request.get("attempt_id"), "attempt_id"),
        input_id=nonempty_text(request.get("input_id"), "input_id"), attempt_index=index,
        input_ref=json_value(reference), request_pointer=request_pointer, action=request["action"])

    def change(current, authorized, write):
        for previous_ref in current["starts"]:
            previous = _document(previous_ref, authorized)
            if previous == start:
                return False
            if any(previous[key] == start[key] for key in ("attempt_id", "input_id", "attempt_index")):
                raise RegistryConflictError("Attempt/input identity or ordinal is already reserved.")
        if len(current["starts"]) != len(current["attempt_record_refs"]):
            raise RegistryPendingAttemptError("An earlier dispatch still needs reconciliation.")
        if index != len(current["starts"]) + 1:
            raise RegistryConflictError("Attempt index must follow the complete history without gaps.")
        if write:
            current["starts"].append(json_value(_put(root, "records", start)))
        return True
    return _commit(root, expected_registry_ref, reader, change, timeout_s=timeout_s)


def register_attempt_end(
    registry_dir: Path, *, record: ReproductionAttemptRecord, expected_registry_ref: DocumentRef,
    read_document: DocumentReader, timeout_s: float = 0.0,
) -> DocumentRef:
    """Register an ended runtime record and publish a new full history array.

    No parsed result is required; needs_revision candidates remain unchanged,
    including bad candidate identity/semantics. Runtime record identity and the
    full repo catalog must still be correct. Missing actual materials must be
    represented by nullable refs/gaps/diagnostics, not a nonexistent non-null ref.
    Valid requires a saved validation report; status is supplied by the caller,
    not inferred from report prose, process exit status or artifact availability.
    """
    root, snapshot, reader = _prepare(registry_dir, expected_registry_ref, read_document)
    actual = ReproductionAttemptRecord.model_validate(contract_data(ReproductionAttemptRecord, record))
    registration = _registration(snapshot, reader)
    fixed, context, build, owner = _fixed(registration, reader)
    for key in ("stage_input_id", "reproduction_id"):
        if getattr(actual, key) != registration[key]:
            raise RegistryConflictError(f"Ended attempt has another {key}.")
    validate_attempt_repository_records([actual], build, context, workspace=owner)
    validate_manifest_references(actual, read_document=reader,
        workspaces={} if owner is None else {owner.workspace_id: owner})
    candidate = None if actual.result_ref is None else BaselineReproductionAttemptResult.model_validate(_document(actual.result_ref, reader))
    if actual.contract_status == "valid":
        if candidate is None or actual.validation_ref is None:
            raise ValueError("A valid record requires a parseable result and a saved validation report.")
        for key in ("attempt_index", "attempt_id", "input_id", "stage_input_id", "reproduction_id",
                    "input_state_ref", "output_state_ref", "repository_states", "execution_status", "execution_log_ref"):
            if getattr(actual, key) != getattr(candidate, key):
                raise ValueError(f"Validated candidate differs from runtime record: {key}.")
        if candidate.workspace != owner:
            raise ValueError("Validated candidate differs from registered workspace.")
    value = json_value(actual)
    states = []
    for state in (actual.input_state_ref, actual.output_state_ref):
        if state is not None:
            if json_value(state) not in states:
                states.append(json_value(state))

    def change(current, authorized, write):
        for previous_ref in current["attempt_record_refs"]:
            previous = _document(previous_ref, authorized)
            if previous["attempt_id"] == actual.attempt_id:
                if previous != value:
                    raise RegistryConflictError("Ended attempt identity already has a different immutable record.")
                return False
        index = len(current["attempt_record_refs"])
        if len(current["starts"]) != index + 1:
            raise RegistryConflictError("No pending dispatch matches this ended attempt.")
        start = _document(current["starts"][index], authorized)
        for key in ("attempt_index", "attempt_id", "input_id", "input_ref"):
            if value[key] != start[key]:
                raise RegistryConflictError(f"Ended attempt differs from its reservation: {key}.")
        _add_states(current, states, write=write)
        if write:
            old = _document(current["history_index_ref"], authorized)
            current["attempt_record_refs"].append(json_value(_put(root, "records", value)))
            current["history_index_ref"] = json_value(_put(root, "history", [*old, value]))
        return True

    # Semantic validation stays in contracts.validation and outside the record lock.
    if actual.contract_status == "valid":
        if not 1 <= actual.attempt_index <= len(snapshot["starts"]):
            raise RegistryConflictError("No saved request for this validated result.")
        start = _document(snapshot["starts"][actual.attempt_index - 1], reader)
        request = resolve_pointer(_document(actual.input_ref, reader), start["request_pointer"], "request_pointer")
        validate_attempt_context(cast(BaselineReproductionAttemptResult, candidate), context, stage_input_id=actual.stage_input_id,
            reproduction_id=actual.reproduction_id, context_ref=DocumentRef.model_validate(fixed["context_ref"]),
            env_build_ref=DocumentRef.model_validate(fixed["env_build_ref"]), sequence_ids=request["sequence_ids"],
            reference_criteria_refs=fixed["reference_criteria_refs"])
    return _commit(root, expected_registry_ref, reader, change, timeout_s=timeout_s)


def register_final_result(
    registry_dir: Path, *, result_ref: DocumentRef, validation_ref: DocumentRef | None,
    expected_registry_ref: DocumentRef, read_document: DocumentReader, timeout_s: float = 0.0,
) -> DocumentRef:
    """Bind the terminal report to the complete ended history and close registration.

    Saving is not acceptance: validation_ref may be absent and its report may
    contain errors. Runtime/finalisation validation owns the scientific judgment.
    Unparseable finaliser output belongs in runtime logs, not result_ref.
    """
    root, snapshot, reader = _prepare(registry_dir, expected_registry_ref, read_document)
    result_reference = DocumentRef.model_validate(contract_data(DocumentRef, result_ref))
    validation = None if validation_ref is None else DocumentRef.model_validate(contract_data(DocumentRef, validation_ref))
    result = BaselineReproductionResult.model_validate(_document(result_reference, reader))
    if validation is not None:
        read_verified(validation, reader)
    registration = _registration(snapshot, reader)
    fixed, context, build, owner = _fixed(registration, reader)
    if (result.input_id != registration["stage_input_id"] or result.reproduction_id != registration["reproduction_id"]
            or json_value(result.context_ref) != fixed["context_ref"] or json_value(result.env_build_ref) != fixed["env_build_ref"]
            or result.workspace != owner):
        raise RegistryConflictError("Final report differs from the fixed stage binding.")
    value = dict(result_ref=json_value(result_reference), validation_ref=json_value(validation))

    def change(current, authorized, write):
        if current["final_result"] is not None:
            if current["final_result"] != value:
                raise RegistryConflictError("Another final report is already registered.")
            return False
        if len(current["starts"]) != len(current["attempt_record_refs"]):
            raise RegistryPendingAttemptError("Reconcile the pending worker before finalisation.")
        if json_value(result.attempt_index_ref) != current["history_index_ref"]:
            raise RegistryConflictError("Final report does not reference the complete current attempt index.")
        known = [row["result_ref"] for row in _document(current["history_index_ref"], authorized) if row["result_ref"] is not None]
        if any(json_value(ref) not in known for ref in result.source_attempt_refs):
            raise RegistryConflictError("Final report selects an attempt outside the registered history.")
        if write:
            current["final_result"] = value
        return True
    return _commit(root, expected_registry_ref, reader, change, timeout_s=timeout_s)


__all__ = [
    "RegistryConflictError", "RegistryPendingAttemptError", "RegistryIntegrityError",
    "initialize_registry", "load_registry", "read_registry", "read_attempt_history",
    "register_workspace_state", "register_artifact", "register_attempt_start",
    "register_attempt_end", "register_final_result",
]
