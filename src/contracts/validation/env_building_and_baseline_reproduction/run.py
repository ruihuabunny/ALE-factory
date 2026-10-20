"""Validation integration entry for all eight baseline agent functions.

Prepare detached input payloads and fixed output bindings, compose semantic
checks, and expose output_validator callbacks for the existing Codex runner.
Request rules live in semantics.py, result/context rules in result_semantics.py;
structural/file utilities live in common.py. Import rules from their defining
modules directly rather than routing calls through incidental re-exports.
make_manifest_output_check composes this stage's workspace manifest checks
through the existing output_check argument when runtime provides
actual persisted materials and an authorised reader.
This module does not assemble prompts, call a model, dispatch workers, count
budgets or save stage results. Stage may reuse these entry points independently.
"""
from __future__ import annotations

from src.contracts.environment_capture import is_environment_path, under_roots, workspace_environment_roots

from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast
from hashlib import sha256
import json

from pydantic import BaseModel

from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord, ReproductionArtifactBinding,
)
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, WorkflowEnvInspectionResult
from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult, ReproductionResultProvenance
from ...models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from ...models.env_building_and_baseline_reproduction.git_operations import GitOperationFollowup, GitOperationRequestBase
from .git_operations import validate_git_operation_request
from .common import ResultT, WorkerAction, json_value, validate_call_files, strict_json_loads, contract_data
from .common import attempt_record_identity
from .reference_checks import (
    read_nonempty_reference, validate_record_reference, validate_criterion_spec_reference,
    validate_checkpoint_documents, validate_resume_documents, validate_environment_history,
)
from .semantics import (
    validate_baseline_inputs, validate_build_request, validate_finalisation_request,
    validate_finalised_sources, validate_inspection_request, validate_output_bindings,
    validate_routing_decision, validate_routing_request, validate_worker_request,
)
from .result_semantics import (
    require, references, resolve_pointer, validate_attempt_history, validate_build_context,
    validate_context, validate_context_projection, validate_history,
    validate_history_attempt, validate_result_context, validate_result_semantics,
    validate_routing_context, validate_attempt_output_state_binding, validate_attempt_runtime_binding,
)
from ...models.workspace import WorkspaceRef, WorkspaceStateRef, RepositoryStateRef
from ...models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState, RepositoryResumeState
from .workspace_semantics import validate_workspace_registry, path_repository, validate_workspace, validate_workspace_identity
from .workspace_state_semantics import (
    validate_directory_semantics, validate_state_semantics,
)
from ...models.reproducibility_analysis.common import DocumentRef
from ...models.reproducibility_analysis.report import ReproducibilityReport
from ...models.reproducibility_analysis.acceptance import AcceptanceCriterion
from ...models.env_building_and_baseline_reproduction.workspace_manifest import DirectoryManifest, WorkspaceStateManifest
from ...models.env_building_and_baseline_reproduction.reproduction_common import (
    ReproductionArtifact, CriterionEvaluationResult, ReproductionRecordRef,
)
from .common import DocumentReader, ManifestIssue, ManifestValidationError, raise_issues, GitDocumentBytes
from .repo_environment_semantics import validate_workflow_build_context
from .repository_reproduction import (normalize_environment, validate_environment_selection,
    validate_repository_history, validate_reproduction_repositories, validate_attempt_repository_records)
from .environment_preparation import (
    validate_environment_scope, validate_environment_workspace, validate_github_source,
    validate_workspace_fork, validate_collection_handoff, prepare_environment_verification,
    validate_environment_verification,
)


def validate_saved_attempt_result(
    result: BaselineReproductionAttemptResult, record: ReproductionAttemptRecord,
    *, workspace: WorkspaceRef | None, read_document: DocumentReader,
) -> None:
    """Read an accepted result and verify its runtime identity/endpoints.

    Raw and assembled references need existing nonempty records; copied
    observation bodies are not compared. This gate never saves or repairs files.
    Rejected candidates are retained by callers without applying this gate.
    Older records without raw bytes remain readable; a saved raw reference is
    always read, including when it names the result document itself. Inline
    summaries need not equal the saved result's descriptive text.
    Context/scientific and reference-availability checks remain at the caller.
    """
    require(record.result_ref is not None and record.validation_ref is not None,
            "attempt.record", "accepted output needs saved result and validation references")
    validate_attempt_runtime_binding(result, record, workspace=workspace)
    result_ref = cast(DocumentRef, record.result_ref)
    stored = BaselineReproductionAttemptResult.model_validate(strict_json_loads(read_nonempty_reference(result_ref, read_document)))
    validate_attempt_runtime_binding(stored, record, workspace=workspace)
    read_nonempty_reference(cast(DocumentRef, record.validation_ref), read_document)
    if record.raw_output_ref is not None and record.raw_output_ref != result_ref:
        read_nonempty_reference(record.raw_output_ref, read_document)


def validate_environment_catalog(
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult | Mapping[str, Any],
    reproduction_context: ReproductionContext | Mapping[str, Any], *, sequence_ids: Sequence[str],
) -> None:
    """Check the saved environment catalog before stage/history handoff."""
    build = normalize_environment(env_build_result)
    context = ReproductionContext.model_validate(contract_data(ReproductionContext, reproduction_context))
    validate_result_semantics(build)
    validate_context(context)
    require(set(sequence_ids) <= {item.sequence_id for item in context.sequences},
                      "sequence_ids", "outside the fixed reproduction context")
    validate_environment_selection(build, context, sequence_ids)


def validate_reproduction_context_projection(
    context: ReproductionContext, *, report: ReproducibilityReport,
    report_ref: DocumentRef, sequence_ids: Sequence[str],
) -> None:
    """Resolve a detached projection's references in the supplied source report.

    The connector binds the actual report bytes before calling this entry point.
    No source is read and no context is saved by this validator.
    """
    validate_context_projection(
        ReproductionContext.model_validate(contract_data(ReproductionContext, context)),
        ReproducibilityReport.model_validate(contract_data(ReproducibilityReport, report)),
        report_ref=DocumentRef.model_validate(contract_data(DocumentRef, report_ref)),
        sequence_ids=sequence_ids,
    )


def _environment_scope_binding(scope: Mapping[str, Any], request: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve scope IDs from the provided context, including unreported sequences."""
    binding = json_value(scope)
    if request.get("reproduction_context") is not None:
        context = ReproductionContext.model_validate(request["reproduction_context"])
        binding["sequence_ids"] = [seq.sequence_id for seq in context.sequences]
    return binding


def prepare_inspection_call(request: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    task = validate_inspection_request(request)
    return task, {"input_id": task["input_id"], "scope": _environment_scope_binding(task["scope"], task)}


def prepare_build_call(
    inspection_result: EnvInspectionResult, request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    task, inspection = validate_build_request(inspection_result, request)
    expected = {key: task[key] for key in (
        "input_id", "build_id", "inspection_ref", "workspace")}
    if task["input_state_ref"] is not None or task["workspace"] is None:
        expected["input_state_ref"] = task["input_state_ref"]
    expected["scope"] = _environment_scope_binding(inspection["scope"], task)
    return task, inspection, expected


def prepare_baseline_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, history_context: BaselineReproductionHistoryContext, *,
    read_document: DocumentReader | None = None,
    history_context_ref: DocumentRef | Mapping[str, Any] | None = None,
    attempt_request_pointers: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Joint input gate; optional I/O verifies the frozen documents before a call.

    request pointers locate each original worker request inside record.input_ref.
    The caller knows its saved input envelope; no envelope shape is guessed here.
    No reader means semantic checks only, not verified stored bytes.
    """
    payloads = validate_baseline_inputs(
        stage_input, reproduction_context, env_build_result, history_context)
    if read_document is not None:
        validate_baseline_documents(*payloads, read_document=read_document,
            history_context_ref=history_context_ref, attempt_request_pointers=attempt_request_pointers)
    elif attempt_request_pointers is not None:
        raise ValueError("Original request pointers require a document reader.")
    return payloads


def prepare_worker_call(
    action: WorkerAction, stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any], routing: BaselineReproductionRoutingDecision | None,
    *, read_document: DocumentReader | None = None,
    attempt_request_pointers: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], dict[str, Any] | None, dict[str, Any]]:
    fixed, context, build, history = prepare_baseline_call(
        stage_input, reproduction_context, env_build_result, history_context,
        read_document=read_document, history_context_ref=request.get("history_context_ref"),
        attempt_request_pointers=attempt_request_pointers)
    task, decision = validate_worker_request(action, request, fixed, context, history, routing)
    expected = {key: fixed[key] for key in (
        "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}
    expected.update({key: task[key] for key in ("input_id", "attempt_id", "attempt_index")})
    # The semantic/material gates check workspace ownership and saved input
    # references. Generic echo bindings must not reimpose resume equality.
    return fixed, context, build, history, task, decision, expected


def prepare_routing_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any],
    *, read_document: DocumentReader | None = None,
    attempt_request_pointers: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], dict[str, Any]]:
    fixed, context, build, history = prepare_baseline_call(
        stage_input, reproduction_context, env_build_result, history_context,
        read_document=read_document, history_context_ref=request.get("history_context_ref"),
        attempt_request_pointers=attempt_request_pointers)
    task = validate_routing_request(request)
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
        validate_context(fixed_context)
        validate_history(cast(BaselineReproductionHistoryContext, fixed_history), fixed_context)

    def check(result: BaselineReproductionRoutingDecision) -> None:
        validate_routing_decision(result, allowed_actions=allowed)
        if fixed_context is not None:
            validate_routing_context(result, fixed_context,
                                     cast(BaselineReproductionHistoryContext, fixed_history),
                                     cast(tuple[str, ...], selected))
        if output_check is not None:
            output_check(result)

    return check


def prepare_finalisation_call(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, history_context: BaselineReproductionHistoryContext,
    request: Mapping[str, Any], attempt_records: Sequence[ReproductionAttemptRecord],
    record_catalog: Mapping[str, Any],
    *, read_document: DocumentReader | None = None,
    attempt_request_pointers: Mapping[str, str] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any],
           dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    fixed, context, build, history = prepare_baseline_call(
        stage_input, reproduction_context, env_build_result, history_context,
        read_document=read_document, history_context_ref=request.get("history_context_ref"),
        attempt_request_pointers=attempt_request_pointers)
    task, records, catalog = validate_finalisation_request(
        request, attempt_records, record_catalog, fixed, context, history, env_build_result=build)
    if read_document is not None:
        validate_checkpoint_documents(
            [RepositoryExecutionState.model_validate(row) for row in task["repository_states"]],
            read_document=read_document)
        saved = strict_json_loads(read_verified(DocumentRef.model_validate(task["attempt_index_ref"]), read_document))
        require(isinstance(saved, list), "attempt_index_ref", "expected a complete attempt array")
        saved_records = [contract_data(ReproductionAttemptRecord, item) for item in saved]
        require([attempt_record_identity(item) for item in saved_records]
                == [attempt_record_identity(item) for item in records], "attempt_index_ref",
                          "finalisation records differ from the stored complete index")
    expected = {"input_id": fixed["stage_input_id"],
                **{key: fixed[key] for key in ("reproduction_id", "context_ref", "env_build_ref")},
                **{key: task[key] for key in (
                    "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
                    "repository_states", "execution_status", "stop_reason", "execution_log_ref")}}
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
        validate_output_bindings(candidate, bindings)
        validate_result_semantics(candidate)
        if output_check is not None:
            output_check(candidate)
        return candidate

    return validate


def make_build_output_check(
    inspection: EnvInspectionResult | Mapping[str, Any], *,
    environment_id: str | None = None,
    read_document: DocumentReader | None = None,
    sequence_ids: Sequence[str] | None = None,
    output_check: Callable[[EnvBuildResult], None] | None = None,
) -> Callable[[EnvBuildResult], None]:
    """Bind inspection and an optional runtime-assigned environment identity.

    Identity does not require a completed build or a ready environment. Null
    remains valid when no actual environment could be recorded.
    """
    if environment_id is not None and (not isinstance(environment_id, str) or not environment_id.strip()):
        raise ValueError("environment_id must be nonempty when supplied.")
    fixed = EnvInspectionResult.model_validate(contract_data(EnvInspectionResult, inspection))
    validate_result_semantics(fixed)
    known_sequences = None if sequence_ids is None else tuple(sequence_ids)

    def check(result: EnvBuildResult) -> None:
        validate_build_context(result, fixed, sequence_ids=known_sequences)
        if read_document is not None:
            read_nonempty_reference(result.inspection_ref, read_document)
        if environment_id is not None and result.environment is not None:
            require(result.environment.environment_id == environment_id, "environment.environment_id",
                    "differs from the runtime-assigned identity")
        if output_check is not None:
            output_check(result)

    return check


def make_workflow_build_output_check(
    inspection: WorkflowEnvInspectionResult | Mapping[str, Any], *,
    inspection_ref: DocumentRef,
    read_document: DocumentReader | None = None,
    output_check: Callable[[WorkflowEnvBuildResult], None] | None = None,
) -> Callable[[WorkflowEnvBuildResult], None]:
    """Validate workflow references and unordered repository requirements.

    Use with make_output_validator(WorkflowEnvBuildResult, ...). The supplied
    inspection provides the ID catalog; a reader checks saved reference availability.
    """
    fixed = WorkflowEnvInspectionResult.model_validate(contract_data(WorkflowEnvInspectionResult, inspection))
    DocumentRef.model_validate(contract_data(DocumentRef, inspection_ref))
    validate_result_semantics(fixed)

    def check(result: WorkflowEnvBuildResult) -> None:
        validate_result_semantics(result)
        if read_document is not None:
            read_nonempty_reference(result.inspection_ref, read_document)
        validate_workflow_build_context(result, fixed)
        if output_check is not None:
            output_check(result)

    return check


def validate_workflow_environment_documents(
    result: WorkflowEnvInspectionResult | WorkflowEnvBuildResult, *,
    read_document: DocumentReader,
) -> None:
    """Resolve existing nonempty report references without comparing copies.

    Inline results retain their own semantic checks. Saved inspection/build
    documents need not repeat inline scopes, issue lists or descriptive text.
    Live installation and write permissions remain runtime responsibilities.
    """
    if not isinstance(result, (WorkflowEnvInspectionResult, WorkflowEnvBuildResult)):
        raise TypeError("Expected a workflow environment inspection/build result.")
    validate_result_semantics(result)
    if isinstance(result, WorkflowEnvBuildResult):
        read_nonempty_reference(result.inspection_ref, read_document)
        for record in result.builds:
            read_nonempty_reference(record.build_ref, read_document)
            read_nonempty_reference(record.result.inspection_ref, read_document)
        if result.output_state_ref is None:
            validate_checkpoint_documents(result, read_document=read_document)
    else:
        for record in result.inspections:
            read_nonempty_reference(record.inspection_ref, read_document)


def make_reproduction_output_check(
    context: ReproductionContext | Mapping[str, Any], *,
    sequence_ids: Sequence[str], reference_criteria_refs: Mapping[str, Sequence[str]],
    history: BaselineReproductionHistoryContext | Mapping[str, Any] | None = None,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult | Mapping[str, Any] | None = None,
    attempt_records: Sequence[ReproductionAttemptRecord] = (),
    read_document: DocumentReader | None = None,
    workspaces: Mapping[str, WorkspaceRef] | None = None,
    output_check: Callable[[ResultT], None] | None = None,
) -> Callable[[ResultT], None]:
    """Freeze selection; with reader+registry also verify material continuity.

    A reader alone resolves environment history and Git operation request
    identities. Direct documents or legacy environment manifest refs need
    readable, nonblank saved bytes, not membership in the current resume or
    equality of runtime observations. Initial rows may leave environment null.
    Full material checks require the reader and registry; stage supplies
    observations before treating result material as verified.
    """
    if workspaces is not None and read_document is None:
        raise ValueError("Material checks require both read_document and registered workspaces.")
    registered = None if workspaces is None else {key: WorkspaceRef.model_validate(contract_data(WorkspaceRef, value))
                                                for key, value in workspaces.items()}
    fixed = ReproductionContext.model_validate(contract_data(ReproductionContext, context))
    fixed_build = None if env_build_result is None else normalize_environment(env_build_result)
    fixed_records = tuple(ReproductionAttemptRecord.model_validate(contract_data(ReproductionAttemptRecord, item))
                          for item in attempt_records)
    selected = tuple(sequence_ids)
    criteria = {key: tuple(value) for key, value in reference_criteria_refs.items()}
    fixed_history = None if history is None else BaselineReproductionHistoryContext.model_validate(
        contract_data(BaselineReproductionHistoryContext, history))
    validate_context(fixed)
    require(len(selected) == len(set(selected)) and set(selected) <=
                      {item.sequence_id for item in fixed.sequences}, "sequence_ids", "invalid fixed context selection")
    require(set(selected) <= set(criteria), "reference_criteria_refs", "fixed mapping is incomplete")
    if fixed_history is not None:
        validate_history(fixed_history, fixed, reference_criteria_refs=criteria)
        if read_document is not None:
            validate_resume_documents(fixed_history.resume, read_document=read_document,
                                      first_attempt=fixed_history.next_attempt_index == 1)
    if fixed_build is not None:
        validate_result_semantics(fixed_build)
        validate_environment_selection(fixed_build, fixed, selected)
        if fixed_history is not None:
            validate_repository_history(fixed_history, fixed_build, fixed, sequence_ids=selected)

    def check(result: ResultT) -> None:
        if not isinstance(result, (BaselineReproductionAttemptResult, BaselineReproductionResult)):
            raise TypeError("Reproduction checks require an AttemptResult or final Result.")
        validate_result_semantics(result)
        if fixed_history is not None:
            if not isinstance(result, BaselineReproductionAttemptResult):
                raise TypeError("A next-attempt history binding requires an AttemptResult.")
            validate_attempt_history(result, fixed, fixed_history,
                sequence_ids=selected, reference_criteria_refs=criteria)
        else:
            validate_result_context(result, fixed, sequence_ids=selected, reference_criteria_refs=criteria)
        if fixed_build is not None:
            validate_reproduction_repositories(result, fixed_build, fixed, sequence_ids=selected,
                                              history=fixed_history, attempt_records=fixed_records)
        elif result.repository_states:
            raise ValueError("Explicit repository states require the fixed environment catalog.")
        if read_document is not None and registered is None:
            for artifact in result.artifacts:
                read_nonempty_reference(artifact.content_ref, read_document)
            # The raw stage gate runs before output checkpoints are captured.
            # Resolve environment history here too, without requiring a
            # workspace material registry or comparison with a previous row.
            for row in result.repository_states:
                validate_environment_history(row.environment, read_document=read_document,
                    first_attempt=isinstance(result, BaselineReproductionAttemptResult) and result.attempt_index == 1)
            if isinstance(result, BaselineReproductionAttemptResult):
                for request in result.git_operation_requests:
                    validate_git_operation_request(request, read_document=read_document)
        if read_document is not None and registered is not None:
            validate_manifest_references(result, read_document=read_document, workspaces=cast(dict[str, WorkspaceRef], registered))
            if fixed_history is not None:
                selected_repos = {repo.repo_id for binding in fixed.sequence_repository_bindings
                                  if binding.sequence_id in selected for repo in binding.repositories}
                inactive = {repo.repo_id for repo in fixed.repositories} - selected_repos
                # A blocked call may have no workspace/capture at all. _rows
                # requires explicit gaps in that case; do not turn unavailable
                # observations into either claimed equality or invalid history.
                if inactive and result.input_state_ref is not None and result.output_state_ref is not None:
                    validate_repository_state_references(result.input_state_ref, result.output_state_ref,
                        repository_ids=sorted(inactive), workspace=result.workspace, read_document=read_document)
        if output_check is not None:
            output_check(result)

    return check


def make_finalisation_output_check(
    context: ReproductionContext | Mapping[str, Any], *,
    sequence_ids: Sequence[str], reference_criteria_refs: Mapping[str, Sequence[str]],
    attempt_records: Sequence[ReproductionAttemptRecord | Mapping[str, Any]],
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult | Mapping[str, Any] | None = None,
    read_document: DocumentReader | None = None,
    workspaces: Mapping[str, WorkspaceRef] | None = None,
    output_check: Callable[[BaselineReproductionResult], None] | None = None,
) -> Callable[[BaselineReproductionResult], None]:
    records = tuple(ReproductionAttemptRecord.model_validate(contract_data(ReproductionAttemptRecord, item))
                    for item in attempt_records)

    def sources(result: BaselineReproductionResult) -> None:
        validate_finalised_sources(result, records)
        if output_check is not None:
            output_check(result)

    return make_reproduction_output_check(context, sequence_ids=sequence_ids,
                                         reference_criteria_refs=reference_criteria_refs,
                                         env_build_result=env_build_result, attempt_records=records,
                                         read_document=read_document, workspaces=workspaces, output_check=sources)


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
    if not isinstance(content, GitDocumentBytes) and sha256(content).hexdigest() != reference.sha256:
        raise ManifestValidationError([ManifestIssue("document.hash", reference.ref, "Actual bytes disagree with the fixed SHA-256.")])
    return content


def validate_baseline_documents(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext | Mapping[str, Any],
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult | Mapping[str, Any],
    history_context: BaselineReproductionHistoryContext | Mapping[str, Any], *,
    read_document: DocumentReader,
    history_context_ref: DocumentRef | Mapping[str, Any] | None = None,
    attempt_request_pointers: Mapping[str, str] | None = None,
) -> None:
    """Resolve saved context/history and validate their structural bindings.

    This supplements the semantic input gate. It does not recursively replay old
    history, execute experiments, or validate live workspace contents. It verifies
    retained references against the available Stage 4 report, without copy equality. Original request pointers are optional;
    without one a historical result's original selection cannot be reconstructed.
    """
    context = ReproductionContext.model_validate(contract_data(ReproductionContext, reproduction_context))
    build = normalize_environment(env_build_result)
    history = BaselineReproductionHistoryContext.model_validate(contract_data(BaselineReproductionHistoryContext, history_context))
    cache: dict[tuple[str, str], Any] = {}

    def document(reference: DocumentRef) -> Any:
        key = (reference.ref, reference.sha256)
        if key not in cache:
            cache[key] = strict_json_loads(read_nonempty_reference(reference, read_document))
        return cache[key]

    def saved_model(reference: DocumentRef, expected: BaseModel) -> None:
        # Validate the referenced document itself, never a verbatim prose copy.
        actual = type(expected).model_validate(document(reference))
        if isinstance(expected, BaselineReproductionHistoryContext):
            actual_history = cast(BaselineReproductionHistoryContext, actual)
            for field in ("stage_input_id", "reproduction_id", "next_attempt_index"):
                require(getattr(actual_history, field) == getattr(expected, field),
                        "history_context_ref." + field, "saved runtime identity differs")
            for field in ("attempt_limit", "attempts_started", "attempts_remaining", "resources", "dispatch_status"):
                require(getattr(actual_history.budget, field) == getattr(expected.budget, field),
                        "history_context_ref.budget." + field, "saved runtime budget differs")
            for field in ("consecutive_no_progress", "no_progress_limit", "consecutive_repeated_attempts",
                          "repeated_attempt_limit", "decision"):
                require(getattr(actual_history.loop, field) == getattr(expected.loop, field),
                        "history_context_ref.loop." + field, "saved runtime control differs")

    saved_model(DocumentRef.model_validate(stage_input["context_ref"]), context)
    validate_resume_documents(history.resume, read_document=read_document,
                              first_attempt=history.next_attempt_index == 1)
    # The definition may be a workflow input, report or other immutable document;
    # verify its bytes without inventing a universal definition schema.
    read_nonempty_reference(context.workflow.definition_ref, read_document)
    saved_model(DocumentRef.model_validate(stage_input["env_build_ref"]), build)
    if isinstance(build, WorkflowEnvBuildResult):
        validate_workflow_environment_documents(build, read_document=read_document)
    source_report = ReproducibilityReport.model_validate(document(context.source.report_ref))
    validate_context_projection(context, source_report,
        report_ref=context.source.report_ref, sequence_ids=[item.sequence_id for item in context.sequences])
    require(document(history.stage_input_ref) == json_value(stage_input),
                      "history.stage_input_ref", "stored stage input differs from the fixed input")
    if history_context_ref is not None:
        saved_model(DocumentRef.model_validate(history_context_ref), history)
    raw_index = document(history.history_index_ref)
    require(isinstance(raw_index, list), "history.history_index_ref", "expected a complete attempt array")
    records = [ReproductionAttemptRecord.model_validate(item) for item in raw_index]
    validate_checkpoint_documents(records, read_document=read_document)
    validate_attempt_repository_records(records, build, context, workspace=history.resume.workspace)
    require(len(records) == history.budget.attempts_started, "history.history_index_ref",
                      "index must contain all started attempts")
    indexed: dict[str, ReproductionAttemptRecord] = {}
    for position, record in enumerate(records, start=1):
        require(record.attempt_index == position and record.attempt_id not in indexed
                          and record.stage_input_id == history.stage_input_id
                          and record.reproduction_id == history.reproduction_id,
                          "history.history_index_ref", "index identity/order differs from the stage")
        indexed[record.attempt_id] = record
    require((history.latest is None and not records) or history.latest is not None and records
            and attempt_record_identity(history.latest) == attempt_record_identity(records[-1]), "history.latest",
                      "latest differs from the complete stored index")
    retained = [*history.history, *([] if history.latest is None else [history.latest])]
    validate_checkpoint_documents(retained, read_document=read_document)
    for record in retained:
        require(record.attempt_id in indexed and
                attempt_record_identity(indexed[record.attempt_id]) == attempt_record_identity(record), "history.records",
                          "retained record differs from the complete stored index")
    inline = dict(history.history_results)
    if history.latest is not None and history.latest_result is not None:
        inline[history.latest.attempt_id] = history.latest_result
    for identifier, candidate in inline.items():
        if indexed[identifier].contract_status == "valid":
            validate_checkpoint_documents(candidate, read_document=read_document)
    pointers = {} if attempt_request_pointers is None else dict(attempt_request_pointers)
    require(set(pointers) <= set(indexed), "attempt_request_pointers", "unknown attempt identity")
    # Read retained attempts plus explicitly requested older inputs; no recursive
    # traversal of their history contexts and no application of today's request.
    selected_records = {item.attempt_id: item for item in retained}
    selected_records.update({key: indexed[key] for key in pointers})
    available_criteria = {item.criterion_id for item in context.acceptance_criteria}

    def remember_spec(evaluation: CriterionEvaluationResult) -> None:
        specification = validate_criterion_spec_reference(evaluation, read_document=read_document)
        if specification is not None:
            available_criteria.add(specification.criterion_id)

    for record in selected_records.values():
        request = None
        if record.attempt_id in pointers:
            request = resolve_pointer(document(record.input_ref), pointers[record.attempt_id],
                                                "history.request.pointer")
            require(isinstance(request, dict), "history.request", "expected the original worker request")
            for key in ("input_id", "attempt_id", "attempt_index"):
                require(request.get(key) == getattr(record, key), "history.request." + key,
                                  "original request differs from its runtime record")
        if record.result_ref is None:
            require(record.attempt_id not in inline and record.contract_status != "valid",
                              "history.records", "accepted/inline result has no saved result reference")
            continue
        saved = BaselineReproductionAttemptResult.model_validate(document(record.result_ref))
        # Inline summaries and saved candidates can use different wording.
        # Accepted candidates are independently checked against runtime facts.
        validate_history_attempt(saved, record, history, context,
            reference_criteria_refs=stage_input["reference_criteria_refs"], request=request)
        if record.contract_status == "valid":
            validate_checkpoint_documents(saved, read_document=read_document)
            for evaluation in saved.criterion_evaluations:
                remember_spec(evaluation)
            validate_saved_attempt_result(saved, record, workspace=history.resume.workspace,
                                          read_document=read_document)
            validate_reproduction_repositories(saved, build, context,
                sequence_ids=[item.sequence_id for item in saved.sequences], attempt_records=records)
    for binding in history.artifact_bindings:
        if binding.availability in {"present", "stored"}:
            read_nonempty_reference(binding.artifact.content_ref, read_document)
    for source in history.resume.effective_spec_sources:
        remember_spec(CriterionEvaluationResult.model_validate(
            validate_record_reference(source, read_document=read_document)))
    for target in history.repair_targets:
        for source in target.sources:
            value = validate_record_reference(source, read_document=read_document)
            if isinstance(value, dict) and "criterion_id" in value and "effective_spec_ref" in value:
                remember_spec(CriterionEvaluationResult.model_validate(value))
            elif isinstance(value, dict) and "criterion_id" in value and "expected" in value:
                available_criteria.add(AcceptanceCriterion.model_validate(value).criterion_id)
        references(target.recheck_criteria_refs, available_criteria, "history.repair_targets.recheck_criteria_refs")
    for record in retained:
        for diagnostic in record.diagnostics:
            validate_record_reference(diagnostic.source_ref, read_document=read_document)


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
    excluded_content_roots: Sequence[str] = (),
) -> DirectoryManifest:
    manifest = DirectoryManifest.model_validate(_decode(read_verified(reference, read_document)))
    raise_issues(validate_directory_semantics(manifest))
    prefix = "" if manifest.root_path == "." else manifest.root_path + "/"
    for entry in manifest.entries:
        if entry.content_ref is not None and not under_roots(prefix + entry.path, excluded_content_roots):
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
    validate_workspace(workspace)
    reference = DocumentRef(ref=state_ref.manifest_ref, sha256=state_ref.manifest_sha256)
    data = read_verified(reference, read_document)
    manifest = WorkspaceStateManifest.model_validate(_decode(data))
    environment_roots = workspace_environment_roots(r.repo_path for r in workspace.repositories)
    files = None if manifest.files_manifest_ref is None else validate_directory_manifest(
        manifest.files_manifest_ref, read_document=read_document, excluded_content_roots=environment_roots)
    raise_issues(validate_state_semantics(manifest, workspace=workspace, state_ref=state_ref,
                                         files=files, required_extra_paths=required_extra_paths))
    for position, repo in enumerate(manifest.repositories):
        if repo.environment_manifest_ref is not None:
            read_nonempty_reference(repo.environment_manifest_ref, read_document)
        git = repo.git
        if git is None:
            continue
        if git.diff_ref is not None and not read_verified(git.diff_ref, read_document).strip():
            raise ManifestValidationError([ManifestIssue("git.empty_patch", f"/repositories/{position}/git/diff_ref", "A modified capture cannot use an empty patch.")])
        if git.history is not None and git.history.bundle_ref is not None:
            read_verified(git.history.bundle_ref, read_document)
        if git.file_inventory is not None:
            inventory = git.file_inventory
            if inventory.evidence_ref is not None:
                read_verified(inventory.evidence_ref, read_document)
            for source in inventory.ignore_sources:
                if source.kind == "gitignore" and is_environment_path(source.location):
                    continue
                read_verified(source.content_ref, read_document)
    for index, deleted in enumerate(manifest.deleted_paths):
        if under_roots(deleted.path, environment_roots):
            continue
        previous = deleted.previous_state_ref
        old_ref = DocumentRef(ref=previous.manifest_ref, sha256=previous.manifest_sha256)
        old = _decode(read_verified(old_ref, read_document))
        label = f"/deleted_paths/{index}"
        if not isinstance(old, dict) or old.get("workspace_id") != previous.workspace_id or old.get("state_id") != previous.state_id:
            raise ManifestValidationError([ManifestIssue("deletion.basis_identity", label, "Prior manifest does not match its state reference.")])
        if old.get("schema_version") not in ("0.1", "0.2", "0.3") or old.get("files_manifest_ref") is None:
            raise ManifestValidationError([ManifestIssue("deletion.basis_material", label, "Prior state has no supported saved extra-file manifest.")])
        directory_ref = DocumentRef.model_validate(old["files_manifest_ref"])
        old_directory = _decode(read_verified(directory_ref, read_document))
        if isinstance(old_directory, dict) and old_directory.get("schema_version") == "0.1":
            old_directory = {**old_directory, "schema_version": "0.2", "omitted_paths": {}}
        directory = DirectoryManifest.model_validate(old_directory)
        raise_issues(validate_directory_semantics(directory))
        if directory.root_path != ".":
            raise ManifestValidationError([ManifestIssue("deletion.basis_root", label, "Prior extra-file paths must be workspace relative.")])
        matches = [entry for entry in directory.entries if entry.path == deleted.path or entry.path.startswith(deleted.path + "/")]
        if not matches:
            raise ManifestValidationError([ManifestIssue("deletion.no_previous_entry", label, "No preserved entry establishes prior existence.")])
        for entry in matches:
            if entry.content_ref is not None and not under_roots(entry.path, environment_roots):
                read_verified(entry.content_ref, read_document)
        read_verified(deleted.evidence_ref, read_document)
    return manifest


def validate_repository_state_references(
    before: WorkspaceStateRef | None, after: WorkspaceStateRef | None, *,
    repository_ids: Sequence[str], workspace: WorkspaceRef | None, read_document: DocumentReader,
) -> None:
    """Resolve saved endpoints and repository identities without material equality.

    Checkpoint parent commits and patch round trips are checked by the stage's
    GitCheckpointStore. Inventory classifications, environment/extra manifests
    and Git trees may change between these observations. These references do
    not by themselves establish unchanged files or continuing environment readiness.
    """
    require(before is not None and after is not None and workspace is not None,
                      "repository_state_references", "requires actual before/after captures and the registered workspace")
    workspace = cast(WorkspaceRef, workspace)
    catalog = validate_workspace(workspace)
    require(len(repository_ids) == len(set(repository_ids)) and set(repository_ids) <= set(catalog),
                      "repository_state_references", "unknown or duplicate repository IDs")
    for reference in (cast(WorkspaceStateRef, before), cast(WorkspaceStateRef, after)):
        validate_workspace_state(reference, workspace=workspace, read_document=read_document)


# Compatibility for existing callers; this no longer compares material signatures.
validate_repository_material_continuity = validate_repository_state_references


def validate_manifest_references(
    result: BaseModel, *, read_document: DocumentReader,
    workspaces: Mapping[str, WorkspaceRef],
    required_extra_paths: Mapping[tuple[str, str], Sequence[str]] | None = None,
    directory_artifact_ids: Sequence[str] = (),
) -> None:
    """Resolve saved states/artifacts using runtime-provided lookups.

    Baseline reports/history only require existing nonempty checkpoint records.
    Actual environment-build captures retain the separate manifest validation.
    A workflow aggregate without a final checkpoint retains repo references as
    available observations; it does not revalidate their material dependencies.
    The registered workspace map is trusted input, not constructed from the
    candidate. Required paths are scoped to an exact (workspace_id, state_id),
    so finalisation does not apply today's material requirements to every past
    state. directory_artifact_ids is retained for call compatibility only;
    artifact manifests are opaque nonempty files. Missing material raises; no file is saved, restored or deleted.
    """
    workspaces = {key: WorkspaceRef.model_validate(contract_data(WorkspaceRef, value)) for key, value in workspaces.items()}
    validate_workspace_registry(workspaces)
    requirements = {} if required_extra_paths is None else required_extra_paths
    states: dict[tuple[str, str], WorkspaceStateRef] = {}
    manifests: dict[tuple[str, str], WorkspaceStateManifest] = {}
    known_refs: dict[tuple[str, str], WorkspaceStateRef] = {}
    documents: dict[tuple[str, str], bytes] = {}

    def verified(reference: DocumentRef) -> bytes:
        key = (reference.ref, reference.sha256)
        if key not in documents:
            documents[key] = read_verified(reference, read_document)
        return documents[key]

    def remember(reference: WorkspaceStateRef) -> None:
        key = (reference.workspace_id, reference.state_id)
        if key in known_refs and known_refs[key] != reference:
            raise ValueError(f"One state identity points to different manifests: {key}")
        known_refs[key] = reference

    def capture(reference: RepositoryStateRef):
        walk(reference)
        whole = reference.workspace_state_ref
        return next(repo for repo in manifests[(whole.workspace_id, whole.state_id)].repositories
                    if repo.repo_id == reference.repo_id)

    def bind_environment(reference: RepositoryStateRef | None, environment: Any) -> None:
        if reference is not None and environment is not None:
            capture(reference)  # Resolve the saved repo state independently.
            require(environment.repo_id == reference.repo_id
                and environment.workspace_id == reference.workspace_state_ref.workspace_id,
                "environment.manifest_ref", "environment belongs to a different workspace/repo")
            # Worker and stage can retain different observations of an evolving
            # environment. Availability is required, cross-record equality is not.
            read_nonempty_reference(environment.manifest_ref, read_document)

    def walk(value: Any, *, first_attempt: bool = False, references_only: bool = False) -> None:
        references_only = references_only or isinstance(value, (
            BaselineReproductionAttemptResult, BaselineReproductionResult, BaselineReproductionHistoryContext,
            ReproductionAttemptRecord, RepositoryExecutionState, RepositoryResumeState))
        references_only = references_only or isinstance(value, WorkflowEnvBuildResult) and value.output_state_ref is None
        if isinstance(value, BaselineReproductionAttemptResult):
            first_attempt = value.attempt_index == 1
        if isinstance(value, BaselineReproductionHistoryContext):
            for field in type(value).model_fields:
                walk(getattr(value, field), first_attempt=field == "resume" and value.next_attempt_index == 1,
                     references_only=references_only)
            return
        if isinstance(value, ReproductionResultProvenance):
            if value.result_pointer == "/artifacts" or value.result_pointer.startswith("/artifacts/"):
                return
        if isinstance(value, ReproductionArtifactBinding):
            if value.availability in {"present", "stored"}:
                read_nonempty_reference(value.artifact.content_ref, read_document)
            return
        if isinstance(value, GitOperationFollowup):
            # Stage checks dispositions independently against its full Git
            # ledger. Bad followup evidence must not reject other worker facts
            # or make that saved attempt unreadable in subsequent histories.
            return
        if isinstance(value, GitOperationRequestBase):
            # Request sources need saved Git identities, not the full current
            # workspace/environment material gate used for result evidence.
            validate_git_operation_request(value, read_document=read_document)
            return
        if isinstance(value, WorkspaceRef):
            registered = workspaces.get(value.workspace_id)
            if registered is None:
                raise ValueError(f"Unregistered workspace reference: {value.workspace_id}")
            validate_workspace_identity(value, registered, "workspace_ref")
            return
        if isinstance(value, WorkspaceStateRef):
            if references_only:
                require(value.workspace_id in workspaces, "checkpoint_ref", "unknown workspace reference")
                validate_checkpoint_documents(value, read_document=read_document)
                return
            remember(value)
            key = (value.workspace_id, value.state_id)
            if key in states:
                if states[key] != value:
                    raise ValueError(f"One state identity points to different manifests: {key}")
                return
            workspace = workspaces.get(value.workspace_id)
            if workspace is None:
                raise ValueError(f"No registered workspace for referenced state: {key}")
            states[key] = value
            manifest = validate_workspace_state(value, workspace=workspace, read_document=verified,
                                     required_extra_paths=requirements.get(key, ()))
            manifests[key] = manifest
            for deleted in manifest.deleted_paths:
                remember(deleted.previous_state_ref)
            return
        if isinstance(value, RepositoryStateRef):
            walk(value.workspace_state_ref, references_only=references_only)
            if references_only:
                workspace = workspaces[value.workspace_state_ref.workspace_id]
                require(value.repo_id in {repo.repo_id for repo in workspace.repositories},
                        "repo_state_ref", "unknown repository reference")
                return
            whole = value.workspace_state_ref
            manifest = manifests[(whole.workspace_id, whole.state_id)]
            if value.repo_id not in {repo.repo_id for repo in manifest.repositories}:
                raise ValueError("RepositoryStateRef selects an unregistered/missing repo entry.")
            return
        if isinstance(value, DocumentRef):
            read_nonempty_reference(value, read_document)
            return
        if isinstance(value, ReproductionRecordRef):
            validate_record_reference(value, read_document=read_document)
            return
        if isinstance(value, CriterionEvaluationResult) and value.effective_spec_ref is not None:
            validate_criterion_spec_reference(value, read_document=read_document)
        if isinstance(value, EnvBuildResult) and not references_only:
            bind_environment(value.output_state_ref, value.environment)
        if isinstance(value, (RepositoryExecutionState, RepositoryResumeState)):
            validate_environment_history(value.environment, read_document=read_document, first_attempt=first_attempt)
            # Only the saved history reference is required. Do not recurse into
            # legacy runtime metadata/recipes or bind it to the current capture.
            for field in type(value).model_fields:
                if field != "environment":
                    walk(getattr(value, field), first_attempt=first_attempt, references_only=references_only)
            return
        if isinstance(value, WorkflowEnvBuildResult) and value.output_state_ref is not None:
            ready_ids = {repo_id for assessment in value.readiness if assessment.status == "ready"
                for binding in value.sequence_repository_bindings if binding.sequence_id == assessment.sequence_id
                for repo_id in [repo.repo_id for repo in binding.repositories]}
            for record in value.builds:
                unit = record.result
                if unit.scope.repo_id in ready_ids and unit.output_state_ref is not None:
                    validate_repository_state_references(unit.output_state_ref.workspace_state_ref,
                        value.output_state_ref, repository_ids=[unit.scope.repo_id], workspace=value.workspace,
                        read_document=verified)
        if isinstance(value, ReproductionArtifact):
            read_nonempty_reference(value.content_ref, read_document)
            return
        if isinstance(value, BaseModel):
            for field in type(value).model_fields:
                walk(getattr(value, field), first_attempt=first_attempt, references_only=references_only)
        elif isinstance(value, Mapping):
            for child in value.values():
                walk(child, first_attempt=first_attempt, references_only=references_only)
        elif isinstance(value, (list, tuple)):
            for child in value:
                walk(child, first_attempt=first_attempt, references_only=references_only)

    walk(result)
    if set(requirements) - set(states):
        raise ValueError("Required state/material bindings are missing from the result.")

__all__ = [
    "validate_environment_scope", "validate_environment_workspace", "validate_github_source",
    "validate_workspace_fork", "validate_collection_handoff", "prepare_environment_verification",
    "validate_environment_verification",
    "validate_environment_catalog", "validate_reproduction_context_projection", "validate_saved_attempt_result",
    "WorkerAction", "json_value", "validate_call_files", "prepare_inspection_call",
    "prepare_build_call", "prepare_worker_call", "prepare_routing_call",
    "prepare_finalisation_call", "make_routing_output_check", "make_output_validator",
    "make_manifest_output_check",
    "make_build_output_check", "make_reproduction_output_check", "make_finalisation_output_check",
    "make_workflow_build_output_check", "validate_workflow_environment_documents",
    "prepare_baseline_call", "validate_baseline_documents",
    "DocumentReader", "ManifestIssue", "ManifestValidationError", "read_verified",
    "validate_directory_manifest", "validate_workspace_state", "validate_manifest_references",
    "validate_repository_state_references", "validate_repository_material_continuity",
]
