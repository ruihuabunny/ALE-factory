"""Validation integration entry for all eight baseline agent functions.

Prepare detached input payloads and fixed output bindings, compose semantic
checks, and expose output_validator callbacks for the existing Codex runner.
Rules live in semantics.py; structural/file utilities live in common.py.
make_manifest_output_check composes this stage's workspace manifest checks
through the existing output_check argument when runtime provides
actual persisted materials and an authorised reader.
This module does not assemble prompts, call a model, dispatch workers, count
budgets or save stage results. Stage may reuse these entry points independently.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any
from hashlib import sha256
import json

from pydantic import BaseModel

from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult
from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from ...models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from .common import ResultT, WorkerAction, json_value, validate_call_files, strict_json_loads, contract_data
from . import semantics
from ...models.workspace import WorkspaceRef, WorkspaceStateRef
from ...models.reproducibility_analysis.common import DocumentRef
from ...models.reproducibility_analysis.acceptance import AcceptanceCriterion
from ...models.env_building_and_baseline_reproduction.workspace_manifest import DirectoryManifest, WorkspaceStateManifest
from ...models.env_building_and_baseline_reproduction.reproduction_common import (
    ReproductionArtifact, CriterionEvaluationResult, ReproductionRecordRef,
)
from .common import DocumentReader, ManifestIssue, ManifestValidationError, raise_issues


def prepare_inspection_call(request: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    task = semantics.validate_inspection_request(request)
    return task, {key: task[key] for key in ("input_id", "scope")}


def prepare_build_call(
    inspection_result: EnvInspectionResult, request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    task, inspection = semantics.validate_build_request(inspection_result, request)
    expected = {key: task[key] for key in (
        "input_id", "build_id", "inspection_ref", "workspace")}
    if task["input_state_ref"] is not None or task["workspace"] is None:
        expected["input_state_ref"] = task["input_state_ref"]
    expected["scope"] = inspection["scope"]
    return task, inspection, expected


def prepare_worker_call(
    action: WorkerAction, stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any], routing: BaselineReproductionRoutingDecision | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    fixed, context, build, history = semantics.validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    task, decision = semantics.validate_worker_request(action, request, fixed, context, history, routing)
    resume = history["resume"]
    expected = {key: fixed[key] for key in (
        "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}
    expected.update({key: task[key] for key in ("input_id", "attempt_id", "attempt_index")})
    expected["workspace"] = resume["workspace"]
    if resume["state_ref"] is not None or resume["workspace"] is None:
        expected["input_state_ref"] = resume["state_ref"]
    return fixed, context, build, history, task, decision, expected


def prepare_routing_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], dict[str, Any]]:
    fixed, context, build, history = semantics.validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    task = semantics.validate_routing_request(request)
    expected = {key: fixed[key] for key in ("stage_input_id", "reproduction_id", "context_ref")}
    expected.update({key: task[key] for key in ("request_id", "history_context_ref")})
    return fixed, context, build, history, task, expected


def make_routing_output_check(
    allowed_actions: Sequence[str],
    output_check: Callable[[BaselineReproductionRoutingDecision], None] | None = None,
    *, context: ReproductionContext | Mapping[str, Any] | None = None,
    history: BaselineReproductionHistoryContext | Mapping[str, Any] | None = None,
    sequence_ids: Sequence[str] | None = None,
) -> Callable[[BaselineReproductionRoutingDecision], None]:
    allowed = tuple(allowed_actions)
    supplied = (context is not None, history is not None, sequence_ids is not None)
    if any(supplied) and not all(supplied):
        raise ValueError("Routing context, history and sequence_ids must be supplied together.")
    fixed_context = None if context is None else ReproductionContext.model_validate(contract_data(ReproductionContext, context))
    fixed_history = None if history is None else BaselineReproductionHistoryContext.model_validate(contract_data(BaselineReproductionHistoryContext, history))
    selected = None if sequence_ids is None else tuple(sequence_ids)
    if fixed_context is not None:
        semantics.validate_context(fixed_context)
        semantics.validate_history(fixed_history, fixed_context)

    def check(result: BaselineReproductionRoutingDecision) -> None:
        semantics.validate_routing_decision(result, allowed_actions=allowed)
        if fixed_context is not None:
            semantics.validate_routing_context(result, fixed_context, fixed_history, selected)
        if output_check is not None:
            output_check(result)

    return check


def prepare_finalisation_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any], attempt_records: Sequence[ReproductionAttemptRecord],
    record_catalog: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    fixed, context, build, history = semantics.validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    task, records, catalog = semantics.validate_finalisation_request(
        request, attempt_records, record_catalog, fixed, context, history)
    expected = {"input_id": fixed["stage_input_id"],
                **{key: fixed[key] for key in ("reproduction_id", "context_ref", "env_build_ref")},
                **{key: task[key] for key in (
                    "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
                    "environment", "execution_status", "stop_reason", "execution_log_ref")}}
    return fixed, context, build, history, task, records, catalog, expected


def make_output_validator(
    output_model: type[ResultT], expected_bindings: Mapping[str, Any], *,
    output_check: Callable[[ResultT], None] | None = None,
) -> Callable[[str], ResultT]:
    """Parse unambiguous JSON, validate bindings/semantics, then external checks.

    Does not modify the candidate or manufacture an alternate result on failure.
    Exceptions deliberately propagate to run_codex's invalid_output handling.
    """
    bindings = json_value(expected_bindings)

    def validate(raw: str) -> ResultT:
        strict_json_loads(raw)
        candidate = output_model.model_validate_json(raw)
        semantics.validate_output_bindings(candidate, bindings)
        semantics.validate_result_semantics(candidate)
        if output_check is not None:
            output_check(candidate)
        return candidate

    return validate


def make_build_output_check(
    inspection: EnvInspectionResult | Mapping[str, Any], *,
    output_check: Callable[[EnvBuildResult], None] | None = None,
) -> Callable[[EnvBuildResult], None]:
    fixed = EnvInspectionResult.model_validate(contract_data(EnvInspectionResult, inspection))
    semantics.validate_result_semantics(fixed)

    def check(result: EnvBuildResult) -> None:
        semantics.validate_build_context(result, fixed)
        if output_check is not None:
            output_check(result)

    return check


def make_reproduction_output_check(
    context: ReproductionContext | Mapping[str, Any], *,
    sequence_ids: Sequence[str], reference_criteria_refs: Mapping[str, Sequence[str]],
    output_check: Callable[[ResultT], None] | None = None,
) -> Callable[[ResultT], None]:
    """Freeze the call selection independently of mutable prompt dictionaries."""
    fixed = ReproductionContext.model_validate(contract_data(ReproductionContext, context))
    selected = tuple(sequence_ids)
    criteria = {key: tuple(value) for key, value in reference_criteria_refs.items()}
    semantics.validate_context(fixed)
    semantics.require(len(selected) == len(set(selected)) and set(selected) <=
                      {item.sequence_id for item in fixed.sequences}, "sequence_ids", "invalid fixed context selection")
    semantics.require(set(selected) <= set(criteria), "reference_criteria_refs", "fixed mapping is incomplete")

    def check(result: ResultT) -> None:
        if not isinstance(result, (BaselineReproductionAttemptResult, BaselineReproductionResult)):
            raise TypeError("Reproduction checks require an AttemptResult or final Result.")
        semantics.validate_result_context(result, fixed, sequence_ids=selected, reference_criteria_refs=criteria)
        if output_check is not None:
            output_check(result)

    return check


def make_finalisation_output_check(
    context: ReproductionContext | Mapping[str, Any], *,
    sequence_ids: Sequence[str], reference_criteria_refs: Mapping[str, Sequence[str]],
    attempt_records: Sequence[ReproductionAttemptRecord | Mapping[str, Any]],
    output_check: Callable[[BaselineReproductionResult], None] | None = None,
) -> Callable[[BaselineReproductionResult], None]:
    records = tuple(ReproductionAttemptRecord.model_validate(contract_data(ReproductionAttemptRecord, item))
                    for item in attempt_records)

    def sources(result: BaselineReproductionResult) -> None:
        semantics.validate_finalised_sources(result, records)
        if output_check is not None:
            output_check(result)

    return make_reproduction_output_check(context, sequence_ids=sequence_ids,
                                         reference_criteria_refs=reference_criteria_refs, output_check=sources)


def make_manifest_output_check(
    *, read_document: DocumentReader, workspaces: Mapping[str, WorkspaceRef],
    required_extra_paths: Mapping[tuple[str, str], Sequence[str]] | None = None,
    directory_artifact_ids: Sequence[str] = (),
    output_check: Callable[[ResultT], None] | None = None,
) -> Callable[[ResultT], None]:
    """Compose manifest checking through existing agent output_check parameters.

    Stage/runtime must first persist actual capture documents and provide an
    authorised reader plus registered workspaces. The agent adapter does not
    gain storage/Git responsibilities. Without this callback the existing fixed
    binding checks retain their old scope; this is not an automatic I/O hook.
    """
    registered = {key: WorkspaceRef.model_validate(value.model_dump(mode="json"))
                  for key, value in workspaces.items()}
    if any(key != value.workspace_id for key, value in registered.items()):
        raise ValueError("Registered workspace keys must match workspace_id.")
    requirements = {key: tuple(paths) for key, paths in (required_extra_paths or {}).items()}
    directory_ids = tuple(directory_artifact_ids)

    def check(result: ResultT) -> None:
        validate_manifest_references(
            result, read_document=read_document, workspaces=registered,
            required_extra_paths=requirements, directory_artifact_ids=directory_ids)
        if output_check is not None:
            output_check(result)

    return check


def read_verified(reference: DocumentRef, read_document: DocumentReader) -> bytes:
    content = read_document(reference)
    if not isinstance(content, bytes):
        raise TypeError("DocumentReader must return exact bytes.")
    if sha256(content).hexdigest() != reference.sha256:
        raise ManifestValidationError([ManifestIssue("document.hash", reference.ref, "Actual bytes disagree with the fixed SHA-256.")])
    return content


def _decode(content: bytes) -> object:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key!r}")
            result[key] = value
        return result
    def constant(value):
        raise ValueError(f"Non-finite JSON constant: {value}")
    return json.loads(content, object_pairs_hook=pairs, parse_constant=constant)


def validate_directory_manifest(
    reference: DocumentRef, *, read_document: DocumentReader,
) -> DirectoryManifest:
    manifest = DirectoryManifest.model_validate(_decode(read_verified(reference, read_document)))
    raise_issues(semantics.validate_directory_semantics(manifest))
    for entry in manifest.entries:
        if entry.content_ref is not None:
            read_verified(entry.content_ref, read_document)
    return manifest


def validate_workspace_state(
    state_ref: WorkspaceStateRef, *, workspace: WorkspaceRef,
    read_document: DocumentReader, required_extra_paths: Sequence[str] = (),
) -> WorkspaceStateManifest:
    """Validate a stored state and direct material dependencies.

    Prior deletion bases are read only to verify their identity and the old
    preserved path; their full ancestors are not traversed. This avoids cycles
    and unbounded history walks. A prior version 0.1 can provide old identity /
    entry evidence, but is never upgraded into an observed 0.2 inventory.
    """
    reference = DocumentRef(ref=state_ref.manifest_ref, sha256=state_ref.manifest_sha256)
    data = read_verified(reference, read_document)
    manifest = WorkspaceStateManifest.model_validate(_decode(data))
    files = None if manifest.files_manifest_ref is None else validate_directory_manifest(
        manifest.files_manifest_ref, read_document=read_document)
    raise_issues(semantics.validate_state_semantics(manifest, workspace=workspace, state_ref=state_ref,
                                         files=files, required_extra_paths=required_extra_paths))
    if manifest.environment_manifest_ref is not None:
        read_verified(manifest.environment_manifest_ref, read_document)
    git = manifest.git
    if git is not None:
        if git.diff_ref is not None and not read_verified(git.diff_ref, read_document).strip():
            raise ManifestValidationError([ManifestIssue("git.empty_patch", "/git/diff_ref", "A modified capture cannot use an empty patch.")])
        if git.history is not None and git.history.bundle_ref is not None:
            read_verified(git.history.bundle_ref, read_document)
        if git.file_inventory is not None:
            inventory = git.file_inventory
            if inventory.evidence_ref is not None:
                read_verified(inventory.evidence_ref, read_document)
            for source in inventory.ignore_sources:
                read_verified(source.content_ref, read_document)
    for index, deleted in enumerate(manifest.deleted_paths):
        previous = deleted.previous_state_ref
        old_ref = DocumentRef(ref=previous.manifest_ref, sha256=previous.manifest_sha256)
        old = _decode(read_verified(old_ref, read_document))
        label = f"/deleted_paths/{index}"
        if not isinstance(old, dict) or old.get("workspace_id") != previous.workspace_id or old.get("state_id") != previous.state_id:
            raise ManifestValidationError([ManifestIssue("deletion.basis_identity", label, "Prior manifest does not match its state reference.")])
        if old.get("schema_version") not in ("0.1", "0.2") or old.get("files_manifest_ref") is None:
            raise ManifestValidationError([ManifestIssue("deletion.basis_material", label, "Prior state has no supported saved extra-file manifest.")])
        directory_ref = DocumentRef.model_validate(old["files_manifest_ref"])
        old_directory = _decode(read_verified(directory_ref, read_document))
        if isinstance(old_directory, dict) and old_directory.get("schema_version") == "0.1":
            old_directory = {**old_directory, "schema_version": "0.2", "omitted_paths": {}}
        directory = DirectoryManifest.model_validate(old_directory)
        raise_issues(semantics.validate_directory_semantics(directory))
        if directory.root_path != ".":
            raise ManifestValidationError([ManifestIssue("deletion.basis_root", label, "Prior extra-file paths must be workspace relative.")])
        matches = [entry for entry in directory.entries if entry.path == deleted.path or entry.path.startswith(deleted.path + "/")]
        if not matches:
            raise ManifestValidationError([ManifestIssue("deletion.no_previous_entry", label, "No preserved entry establishes prior existence.")])
        for entry in matches:
            if entry.content_ref is not None:
                read_verified(entry.content_ref, read_document)
        read_verified(deleted.evidence_ref, read_document)
    return manifest


def validate_manifest_references(
    result: BaseModel, *, read_document: DocumentReader,
    workspaces: Mapping[str, WorkspaceRef],
    required_extra_paths: Mapping[tuple[str, str], Sequence[str]] | None = None,
    directory_artifact_ids: Sequence[str] = (),
) -> None:
    """Validate saved states/artifact bytes using runtime-provided lookups.

    The registered workspace map is trusted input, not constructed from the
    candidate. Required paths are scoped to an exact (workspace_id, state_id),
    so finalisation does not apply today's material requirements to every past
    state. directory_artifact_ids explicitly names DirectoryManifest artifacts;
    generic environment/other manifests are not silently reinterpreted as that
    schema. Missing material raises; no file is saved, restored or deleted.
    """
    requirements = {} if required_extra_paths is None else required_extra_paths
    expected_directories = set(directory_artifact_ids)
    seen_directories: set[str] = set()
    states: dict[tuple[str, str], WorkspaceStateRef] = {}
    documents: dict[tuple[str, str], bytes] = {}

    def verified(reference: DocumentRef) -> bytes:
        key = (reference.ref, reference.sha256)
        if key not in documents:
            documents[key] = read_verified(reference, read_document)
        return documents[key]

    def walk(value: Any) -> None:
        if isinstance(value, WorkspaceRef):
            registered = workspaces.get(value.workspace_id)
            if registered is None or registered != value:
                raise ValueError(f"Unregistered or changed workspace binding: {value.workspace_id}")
            return
        if isinstance(value, WorkspaceStateRef):
            key = (value.workspace_id, value.state_id)
            if key in states:
                if states[key] != value:
                    raise ValueError(f"One state identity points to different manifests: {key}")
                return
            workspace = workspaces.get(value.workspace_id)
            if workspace is None:
                raise ValueError(f"No registered workspace for referenced state: {key}")
            states[key] = value
            validate_workspace_state(value, workspace=workspace, read_document=verified,
                                     required_extra_paths=requirements.get(key, ()))
            return
        if isinstance(value, DocumentRef):
            verified(value)
            return
        if isinstance(value, ReproductionRecordRef):
            document = strict_json_loads(verified(value.document_ref))
            semantics.resolve_pointer(document, value.pointer, "record_ref.pointer")
            return
        if isinstance(value, CriterionEvaluationResult) and value.effective_spec_ref is not None:
            specification = AcceptanceCriterion.model_validate(strict_json_loads(verified(value.effective_spec_ref)))
            semantics.require(specification.criterion_id == value.criterion_id, "effective_spec_ref",
                    "saved specification changes the original criterion identity")
            if value.result.status == "pass":
                semantics.require(specification.expected.determination != "pending", "effective_spec_ref",
                        "a still-pending effective specification cannot pass")
        if isinstance(value, ReproductionArtifact):
            if value.instance_id in expected_directories:
                if value.content_kind != "manifest":
                    raise ValueError(f"Expected a directory manifest artifact: {value.instance_id}")
                validate_directory_manifest(value.content_ref, read_document=verified)
                seen_directories.add(value.instance_id)
            else:
                verified(value.content_ref)
        if isinstance(value, BaseModel):
            for field in type(value).model_fields:
                walk(getattr(value, field))
        elif isinstance(value, Mapping):
            for child in value.values():
                walk(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                walk(child)

    walk(result)
    if expected_directories != seen_directories:
        raise ValueError(f"Required directory artifact IDs missing: {sorted(expected_directories - seen_directories)}")
    if set(requirements) - set(states):
        raise ValueError("Required state/material bindings are missing from the result.")

__all__ = [
    "WorkerAction", "json_value", "validate_call_files", "prepare_inspection_call",
    "prepare_build_call", "prepare_worker_call", "prepare_routing_call",
    "prepare_finalisation_call", "make_routing_output_check", "make_output_validator",
    "make_manifest_output_check",
    "make_build_output_check", "make_reproduction_output_check", "make_finalisation_output_check",
    "DocumentReader", "ManifestIssue", "ManifestValidationError", "read_verified",
    "validate_directory_manifest", "validate_workspace_state", "validate_manifest_references",
]