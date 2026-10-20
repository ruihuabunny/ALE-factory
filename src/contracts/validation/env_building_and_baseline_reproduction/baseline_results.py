"""Complete stage-facing gates for intermediate and final baseline results.

Compose existing input, context/history, material, binding and provenance rules.
These functions never dispatch agents, capture states, rewrite candidates or
save records. Readers and runtime observations are supplied by the owning stage.
Rejected intermediate candidates remain available to that stage for repair.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from src.contracts.models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from .common import DocumentReader, json_value
from .finalisation import validate_finalisation_catalog
from .reference_checks import read_nonempty_reference, validate_checkpoint_documents
from .result_semantics import require, validate_attempt_context
from .workspace_semantics import validate_repository_reference, validate_workspace_identity
from .run import (
    make_finalisation_output_check, make_output_validator, make_reproduction_output_check, make_routing_output_check,
    prepare_finalisation_call, validate_saved_attempt_result,
)


def make_baseline_routing_validator(
    expected_bindings: Mapping[str, Any], *, allowed_actions: Sequence[str],
    reproduction_context: ReproductionContext, history: BaselineReproductionHistoryContext,
    sequence_ids: Sequence[str],
) -> Callable[[str], BaselineReproductionRoutingDecision]:
    check = make_routing_output_check(allowed_actions, context=reproduction_context,
        history=history, sequence_ids=sequence_ids)
    return make_output_validator(BaselineReproductionRoutingDecision, expected_bindings, output_check=check)


def validate_attempt_observations(
    candidate: BaselineReproductionAttemptResult, *,
    repository_states: Sequence[RepositoryExecutionState],
) -> None:
    """Check repo ownership without equating report and runtime observations.

    The stage supplies the registered repo catalog through its observations;
    a report may omit repo rows or update copied metadata. Declared repo IDs
    must resolve to nonempty registered entries, not equal the copied objects.
    Git checkpoint validation owns actual repository state.
    """
    observed = {row.repository.repo_id: row for row in repository_states}
    declared = {row.repository.repo_id: row for row in candidate.repository_states}
    require(len(observed) == len(repository_states) and len(declared) == len(candidate.repository_states),
            "attempt.repository_states", "duplicate repo observations")
    catalog = {repo_id: row.repository for repo_id, row in observed.items()}
    for repo_id, proposed in declared.items():
        validate_repository_reference(proposed.repository, catalog,
            f"attempt.repository_states.{repo_id}.repository")


def make_baseline_attempt_validator(
    expected_bindings: Mapping[str, Any], *, reproduction_context: ReproductionContext,
    sequence_ids: Sequence[str], reference_criteria_refs: Mapping[str, Sequence[str]],
    history: BaselineReproductionHistoryContext, env_build_result: WorkflowEnvBuildResult,
    read_document: DocumentReader,
    observed_repository_states: Sequence[RepositoryExecutionState] | None = None,
    workspaces: Mapping[str, WorkspaceRef] | None = None,
) -> Callable[[str], BaselineReproductionAttemptResult]:
    """Check raw declarations or, with observations+reader, an assembled Attempt.

    Every declared checkpoint must resolve to nonempty saved JSON through the
    authorized reader; it need not appear in this run's state map or history.
    The raw gate still permits null terminal endpoints under existing gap rules.
    After stage copies saved Git checkpoint references into the result,
    recreate this gate with observations and the workspace reference registry.
    No candidate repair or endpoint binding takes place inside validation.
    """
    if not callable(read_document):
        raise TypeError("Attempt checkpoint availability requires an authorized document reader.")
    if observed_repository_states is not None and workspaces is None:
        raise ValueError("Observed Attempt validation requires the material reader and registered workspaces.")
    observations = None if observed_repository_states is None else tuple(
        row.model_copy(deep=True) for row in observed_repository_states)

    def observations_check(candidate: BaselineReproductionAttemptResult) -> None:
        validate_checkpoint_documents(candidate, read_document=read_document)
        if observations is not None:
            validate_attempt_observations(candidate, repository_states=observations)
        if candidate.execution_log_ref is not None:
            read_nonempty_reference(candidate.execution_log_ref, read_document)

    check = make_reproduction_output_check(reproduction_context, sequence_ids=sequence_ids,
        reference_criteria_refs=reference_criteria_refs, history=history, env_build_result=env_build_result,
        read_document=read_document, workspaces=workspaces, output_check=observations_check)
    return make_output_validator(BaselineReproductionAttemptResult, expected_bindings, output_check=check)


def validate_recorded_baseline_attempt(
    candidate: BaselineReproductionAttemptResult, record: ReproductionAttemptRecord, *,
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, request: Mapping[str, Any],
    read_document: DocumentReader, workspaces: Mapping[str, WorkspaceRef],
) -> None:
    """Recheck a saved accepted Attempt before admitting its facts to finalise."""
    validate_saved_attempt_result(candidate, record, workspace=env_build_result.workspace, read_document=read_document)
    validate_attempt_context(candidate, reproduction_context,
        stage_input_id=stage_input["stage_input_id"], reproduction_id=stage_input["reproduction_id"],
        context_ref=DocumentRef.model_validate(stage_input["context_ref"]),
        env_build_ref=DocumentRef.model_validate(stage_input["env_build_ref"]),
        sequence_ids=request["sequence_ids"], reference_criteria_refs=stage_input["reference_criteria_refs"])
    make_reproduction_output_check(reproduction_context, sequence_ids=request["sequence_ids"],
        reference_criteria_refs=stage_input["reference_criteria_refs"], env_build_result=env_build_result,
        read_document=read_document, workspaces=workspaces)(candidate)


def validate_finalisation_handoff(
    history: BaselineReproductionHistoryContext, *, history_index_ref: DocumentRef,
    constraints_ref: DocumentRef, workspace: WorkspaceRef | None,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, request: Mapping[str, Any],
) -> None:
    """Check terminal history against the caller-read immutable registry facts."""
    require(history.history_index_ref == history_index_ref and history.budget.constraints_ref == constraints_ref,
        "finalisation.history", "terminal history differs from the complete index or fixed budget allocation")
    require(history.loop.decision == "stop", "finalisation.history.loop",
        "finalisation requires an ended loop; reconcile/continue is not a terminal handoff")
    validate_workspace_identity(env_build_result.workspace, workspace, "finalisation.workspace")
    requested = request["workspace"]
    validate_workspace_identity(None if requested is None else WorkspaceRef.model_validate(requested),
                                workspace, "finalisation.workspace")


def make_baseline_final_result_validator(
    stage_input: Mapping[str, Any], *, reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult,
    history: BaselineReproductionHistoryContext, request: Mapping[str, Any],
    attempt_records: Sequence[ReproductionAttemptRecord], record_catalog: Mapping[str, Any],
    read_document: DocumentReader, workspaces: Mapping[str, WorkspaceRef],
    attempt_request_pointers: Mapping[str, str] | None = None,
) -> Callable[[str], BaselineReproductionResult]:
    """Full final-output gate shared by model reports and deterministic fallback.

    Reuse frozen request binding, complete Attempt index, context/result rules,
    source provenance, saved materials and the actual finalisation catalog.
    A failure raises; only the caller may decide whether/how to save diagnostics.
    """
    require(history.loop.decision == "stop", "finalisation.history.loop", "finalisation requires an ended loop")
    prepared = prepare_finalisation_call(stage_input, reproduction_context, env_build_result, history,
        request, attempt_records, record_catalog, read_document=read_document,
        attempt_request_pointers=attempt_request_pointers)
    catalog = prepared[-2]

    def catalog_check(candidate: BaselineReproductionResult) -> None:
        validate_finalisation_catalog(candidate, record_catalog=catalog, read_document=read_document)

    check = make_finalisation_output_check(reproduction_context, sequence_ids=prepared[0]["sequence_ids"],
        reference_criteria_refs=prepared[0]["reference_criteria_refs"], attempt_records=attempt_records,
        env_build_result=env_build_result, read_document=read_document, workspaces=workspaces,
        output_check=catalog_check)
    return make_output_validator(BaselineReproductionResult, prepared[-1], output_check=check)


def make_baseline_final_output_check(
    validator: Callable[[str], BaselineReproductionResult],
) -> Callable[[BaselineReproductionResult], None]:
    """Adapt the same full final gate to an existing agent output_check hook."""
    def check(candidate: BaselineReproductionResult) -> None:
        validator(candidate.model_dump_json())
    return check
