"""Pure semantic checks for baseline inputs and results.

These checks establish internal consistency and necessary evidence conditions.
They do not execute commands, infer truth from prose, enforce a sandbox, or
certify the applicability of an old measurement to a changed environment.
semantics.py exposes these rules; run.py composes them with fixed input bindings
and optional runtime/material checks. No agent or runtime imports belong here.
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, cast

from pydantic import BaseModel

from ...models.env_building_and_baseline_reproduction.baseline_reproduction import (
    BaselineReproductionResult, ReproductionAssessment,
)
from ...models.env_building_and_baseline_reproduction.env_build import BuiltEnvironment, EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, WorkflowEnvInspectionResult
from ...models.env_building_and_baseline_reproduction.reproduction_attempt import (
    BaselineReproductionAttemptResult, ReproductionAttemptAssessment,
)
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.quality_suitability_triage.common import CheckResult, EvidenceRef
from ...models.reproducibility_analysis.common import (
    ComponentRef, DocumentRef, SourceCheckRef, SourceMilestoneRef, SourceSequenceRef,
)
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis, ReproducibilityReport
from ...models.workspace import WorkspaceStateRef, WorkspaceRef, RepositoryStateRef
from .workspace_semantics import (validate_workspace, validate_state_owner, validate_repo_state,
    validate_repository_catalog, repository_data, path_repository)
from .common import repository_observation_data


def require(condition: Any, path: str, message: str) -> None:
    if not condition:
        raise ValueError(f"{path}: {message}")


def index(items: Sequence[Any], key: str, path: str) -> dict[str, Any]:
    result = {}
    for item in items:
        identifier = getattr(item, key)
        require(identifier not in result, path, f"duplicate {key} {identifier!r}")
        result[identifier] = item
    return result


def unique(items: Sequence[Any], path: str) -> None:
    require(len(items) == len(set(items)), path, "duplicate references")


def references(items: Sequence[str], catalog: Mapping[str, Any] | set[str], path: str) -> None:
    unique(items, path)
    missing = set(items) - set(catalog)
    require(not missing, path, f"unknown references {sorted(missing)}")


def relative_path(value: str, path: str, *, root: bool = False) -> None:
    """Lexical validation only; runtime must check real paths and links."""
    parts = value.replace("\\", "/").split("/")
    require(bool(value) and "\x00" not in value and not PurePosixPath(value).is_absolute()
            and not PureWindowsPath(value).drive and not value.startswith("\\")
            and ".." not in parts, path, "must stay relative to the declared root")
    require(root or value not in {".", "./"}, path, "must identify a file/path below the root")


def pointer_tokens(pointer: str, path: str) -> list[str]:
    require(pointer == "" or pointer.startswith("/"), path, "must be a JSON Pointer")
    require(re.search(r"~(?![01])", pointer) is None, path, "invalid JSON Pointer escape")
    return [] if pointer == "" else [part.replace("~1", "/").replace("~0", "~")
                                  for part in pointer[1:].split("/")]


def resolve_pointer(document: Any, pointer: str, path: str) -> Any:
    value = document
    for token in pointer_tokens(pointer, path):
        if isinstance(value, list):
            require(re.fullmatch(r"0|[1-9][0-9]*", token) is not None,
                    path, "invalid array index")
            require(int(token) < len(value), path, "array index is outside the document")
            value = value[int(token)]
        else:
            require(isinstance(value, dict) and token in value, path, "pointer target does not exist")
            value = value[token]
    return value


def _walk(value: Any, path: str = "output"):
    if isinstance(value, BaseModel):
        yield path, value
        for name in type(value).model_fields:
            yield from _walk(getattr(value, name), f"{path}.{name}")
    elif isinstance(value, Mapping):
        for key, child in value.items():
            yield from _walk(child, f"{path}[{key!r}]")
    elif isinstance(value, (list, tuple)):
        for position, child in enumerate(value):
            yield from _walk(child, f"{path}[{position}]")


def validate_record_integrity(result: BaseModel) -> None:
    """An identity cannot change meaning inside one result, even in nested records."""
    states = {}
    workspaces = {}
    for path, value in _walk(result):
        if isinstance(value, EvidenceRef):
            # Repeated evidence may be summarized differently. Its text is not
            # an identity key; reference/material checks establish availability.
            continue
        elif isinstance(value, WorkspaceRef):
            validate_workspace(value)
            require(value.workspace_id not in workspaces or workspaces[value.workspace_id] == value,
                    path, "one workspace identity has conflicting workflow/repo bindings")
            workspaces[value.workspace_id] = value
        elif isinstance(value, WorkspaceStateRef):
            key = (value.workspace_id, value.state_id)
            require(key not in states or states[key] == value, path,
                    "one workspace/state identity has conflicting manifests")
            states[key] = value
        elif isinstance(value, ReproductionRecordRef):
            pointer_tokens(value.pointer, path + ".pointer")
        elif isinstance(value, CheckResult):
            if value.status in {"pass", "fail"}:
                require(value.evidence, path + ".evidence", "pass/fail needs actual supporting evidence")
        elif isinstance(value, (ReproductionAssessment, ReproductionAttemptAssessment)):
            pending = (value.unmet_requirements if isinstance(value, ReproductionAssessment)
                       else value.pending_checks)
            if value.status == "pass":
                require(value.evidence and not pending, path, "pass needs evidence and no unmet scope requirements")
            if isinstance(value, ReproductionAssessment) and value.status == "unknown":
                require(pending, path + ".unmet_requirements", "final unknown must retain the unmet requirements")
        elif isinstance(value, BuiltEnvironment):
            unique(value.managers, path + ".managers")
            index(value.runtimes, "name", path + ".runtimes")
            for runtime in value.runtimes:
                relative_path(runtime.working_directory, path + ".runtimes.working_directory", root=True)
            # Non-venv managers may use runtime/container references. The repo
            # environment validator separately binds local venvs to <repo_path>/.venv.


def _workspace_states(result: Any, *, final: bool = False) -> None:
    workspace = result.workspace
    if workspace is not None:
        validate_workspace(workspace)
    for key in ("input_state_ref", "output_state_ref"):
        state = getattr(result, key)
        if isinstance(result, EnvBuildResult):
            validate_repo_state(state, workspace, result.scope.repo_id, key)
        else:
            validate_state_owner(state, workspace, key)


def validate_inspection_result(result: EnvInspectionResult) -> None:
    validate_repository_catalog(result.scope.workflow, [result.scope])
    unique(result.scope.sequence_ids, "scope.sequence_ids")
    sources = index(result.sources, "env_source_id", "sources")
    requirements = index(result.requirements, "requirement_id", "requirements")
    index(result.setup_instructions, "instruction_id", "setup_instructions")
    index(result.issues, "issue_id", "issues")
    for source in result.sources:
        relative_path(source.path, f"sources[{source.env_source_id}].path")
        # referenced_paths may retain an unresolved original spelling. An issue,
        # rather than a fabricated safe path, records that unresolved declaration.
    for item in [*result.requirements, *result.setup_instructions, *result.issues]:
        references(item.source_ids, sources, type(item).__name__ + ".source_ids")
    for item in result.issues:
        references(item.requirement_ids, requirements, f"issues[{item.issue_id}].requirement_ids")
    for item in result.setup_instructions:
        if item.working_directory is not None:
            relative_path(item.working_directory, "setup_instructions.working_directory", root=True)
    # Repeated recipe_id is intentional: it groups distinct instructions.


def validate_build_result(result: EnvBuildResult) -> None:
    from .repo_environment_semantics import validate_repo_environment
    _workspace_states(result)
    validate_repo_environment(result)
    validate_repository_catalog(result.scope.workflow, [result.scope])
    unique(result.scope.sequence_ids, "scope.sequence_ids")
    checks = index(result.checks, "check_id", "checks")
    index(result.changes, "change_id", "changes")
    index(result.issues, "issue_id", "issues")
    unique(result.selected_recipe_ids, "selected_recipe_ids")
    expected = set(result.scope.sequence_ids) or {None}
    actual = [item.sequence_id for item in result.readiness]
    unique(actual, "readiness.sequence_id")
    require(set(actual) == expected, "readiness", "must cover exactly the fixed target scopes")
    if result.workspace is not None:
        catalog = validate_workspace(result.workspace, workflow=result.scope.workflow)
        require(result.scope.repo_id in catalog and
                repository_data(catalog[result.scope.repo_id]) == repository_data(result.scope),
                "workspace.repositories", "scope differs from its registered repo entry")
    for check in result.checks:
        require(check.sequence_id is None or check.sequence_id in expected,
                f"checks[{check.check_id}].sequence_id", "outside fixed scope")
        unique(check.requirement_ids, f"checks[{check.check_id}].requirement_ids")
        validate_repo_state(check.checked_state_ref, result.workspace, result.scope.repo_id,
                            f"checks[{check.check_id}].checked_state_ref")
    for item in result.readiness:
        path = f"readiness[{item.sequence_id}]"
        references(item.check_ids, checks, path + ".check_ids")
        selected = [checks[key] for key in item.check_ids]
        require(all(check.sequence_id in {None, item.sequence_id} for check in selected),
                path, "uses a check for another sequence")
        if item.status == "ready":
            require(result.environment is not None and result.environment.runtimes
                    and result.output_state_ref is not None and result.execution_log_ref is not None,
                    path, "ready requires an actual environment, entrypoint, state and execution log")
            required = [check for check in selected if check.required_for_readiness]
            require(required, path, "ready cannot be supported only by optional or absent checks")
            for check in required:
                require(check.result.status in {"pass", "not_applicable"}, path,
                        f"required check {check.check_id!r} has not passed or been exempted")
                if check.result.status == "pass":
                    require(check.checked_state_ref is not None, path,
                            f"required check {check.check_id!r} has no checked state")
            for recorded in result.checks:
                if recorded.required_for_readiness and recorded.sequence_id in {None, item.sequence_id}:
                    covered = [check for check in required if check.kind == recorded.kind
                               and check.sequence_id == recorded.sequence_id]
                    require(covered and set(recorded.requirement_ids) <=
                            {key for check in covered for key in check.requirement_ids}, path,
                            f"omitted required check coverage for {recorded.check_id!r}")
            require(any(check.kind in {"runtime", "entrypoint"} and check.result.status == "pass"
                        for check in required), path, "ready needs a passed runtime/entrypoint identity check")
            # Do not demand inclusion of obsolete failed retries or equality with
            # output_state_ref. Reuse applicability and N/A permission require
            # fixed verification policy / runtime evidence, not prose inference.
    for item in result.issues:
        references(item.check_ids, checks, f"issues[{item.issue_id}].check_ids")
        unique(item.inspection_issue_ids, f"issues[{item.issue_id}].inspection_issue_ids")
        if item.status == "resolved":
            require(item.next_stage is None, f"issues[{item.issue_id}].next_stage", "resolved cannot be deferred")
            require(item.evidence or any(checks[key].result.status == "pass" for key in item.check_ids),
                    f"issues[{item.issue_id}]", "resolved needs closure evidence")
    for item in result.changes:
        for path in item.affected_paths:
            # Accept a directory marker in change reports without rewriting the
            # saved output or relaxing canonical paths in other fields.
            require(path_repository(path.rstrip("/"), {result.scope.repo_id: result.scope}, "changes.affected_paths") == result.scope.repo_id,
                    "changes.affected_paths", "single-repo build may only change paths inside its declared repo")


def validate_build_context(result: EnvBuildResult, inspection: EnvInspectionResult) -> None:
    require(result.scope == inspection.scope, "scope", "differs from the fixed inspection")
    references(result.selected_recipe_ids, {item.recipe_id for item in inspection.setup_instructions},
               "selected_recipe_ids")
    requirements = {item.requirement_id for item in inspection.requirements}
    issues = {item.issue_id for item in inspection.issues}
    covered = set()
    for item in result.checks:
        references(item.requirement_ids, requirements, f"checks[{item.check_id}].requirement_ids")
    for item in result.issues:
        references(item.inspection_issue_ids, issues, f"issues[{item.issue_id}].inspection_issue_ids")
        covered.update(item.inspection_issue_ids)
    require(covered == issues, "issues", "must retain a disposition for every inspection issue")


def validate_routing_shape(result: BaselineReproductionRoutingDecision) -> None:
    for field in ("sequence_ids", "work_ids"):
        unique(getattr(result, field), field)
    refs = [(ref.sequence_id, ref.milestone_id) for ref in result.milestone_refs]
    unique(refs, "milestone_refs")
    if result.action in {"stop", "finalise"}:
        require(not result.sequence_ids and not refs and not result.work_ids,
                "action", "stop/finalise cannot select worker objects")
    elif result.action.endswith("_milestone"):
        require(len(result.sequence_ids) == 1 and refs
                and all(seq == result.sequence_ids[0] for seq, _ in refs),
                "milestone_refs", "milestone action requires one parent and nonempty milestones")
    else:
        require(result.sequence_ids and not refs, "sequence_ids", "sequence action needs sequences and no milestone selection")
    if result.action == "stop":
        require(not result.instructions and result.expected_progress is None and result.stop_reason is not None,
                "action", "stop requires no instructions/progress and an explicit stop_reason")
    else:
        require(result.instructions and result.expected_progress is not None and result.stop_reason is None,
                "action", "non-stop requires instructions/progress and no stop_reason")


def validate_execution_records(result: BaselineReproductionAttemptResult | BaselineReproductionResult) -> None:
    final = isinstance(result, BaselineReproductionResult)
    _workspace_states(result, final=final)
    from .repository_reproduction import validate_repository_shape
    validate_repository_shape(result)
    artifacts = index(result.artifacts, "instance_id", "artifacts")
    executions = index(result.milestone_executions, "execution_id", "milestone_executions")
    evaluations = index(result.criterion_evaluations, "evaluation_id", "criterion_evaluations")
    index(result.sequences, "sequence_id", "sequences")
    index(result.changes, "change_id", "changes")
    index(result.issues, "issue_id", "issues")
    index(result.checkers, "checker_artifact_instance_id", "checkers")
    attempts = set()
    for item in result.milestone_executions:
        path = f"milestone_executions[{item.execution_id}]"
        for field in ("input_artifact_instance_ids", "output_artifact_instance_ids"):
            references(getattr(item, field), artifacts, path + "." + field)
        references(item.evaluation_ids, evaluations, path + ".evaluation_ids")
        if item.execution_status in {"not_run", "reused"}:
            require(item.attempt_index is None, path + ".attempt_index", "not_run/reused is not a new execution")
        if item.execution_status == "not_run":
            require(not item.output_artifact_instance_ids, path, "not_run cannot claim generated output artifacts")
        if item.execution_status == "reused":
            require(item.reused_from, path + ".reused_from", "reuse needs an exact source record")
        if not final and item.attempt_index is not None:
            key = (item.milestone_ref.sequence_id, item.milestone_ref.milestone_id, item.attempt_index)
            require(key not in attempts, path + ".attempt_index", "duplicate local milestone attempt index")
            attempts.add(key)
        # Final records can retain equal local attempt indexes from different calls.
    for item in result.criterion_evaluations:
        path = f"criterion_evaluations[{item.evaluation_id}]"
        references(item.artifact_instance_ids, artifacts, path + ".artifact_instance_ids")
        references(item.execution_ids, executions, path + ".execution_ids")
        require((item.effective_spec_ref is None) == (item.specification_reason is None),
                path, "an effective specification and its reason must be supplied together")
    for item in result.sequences:
        path = f"sequences[{item.sequence_id}]"
        references(item.selected_execution_ids, executions, path + ".selected_execution_ids")
        references(item.reference_artifact_instance_ids, artifacts, path + ".reference_artifact_instance_ids")
        references(item.evaluation_ids, evaluations, path + ".evaluation_ids")
        unique(item.reference_criteria_refs, path + ".reference_criteria_refs")
        chosen = [executions[key] for key in item.selected_execution_ids]
        require(all(execution.milestone_ref.sequence_id == item.sequence_id for execution in chosen),
                path, "selected execution belongs to another sequence")
        unique([execution.milestone_ref.milestone_id for execution in chosen], path + ".selected_execution_ids")
        if item.reproduction.status == "pass":
            require(item.reference_criteria_refs, path, "an empty reference scope cannot pass")
            _criteria_pass(item.reference_criteria_refs, item.evaluation_ids, evaluations, path)
    probe_ids = []
    for item in result.checkers:
        references([item.checker_artifact_instance_id], artifacts, "checkers.checker_artifact_instance_id")
        unique(item.sequence_ids, "checkers.sequence_ids")
        unique(item.criterion_ids, "checkers.criterion_ids")
        probe_ids.extend(probe.probe_id for probe in item.checks)
    unique(probe_ids, "checkers.checks.probe_id")
    for item in result.changes:
        if item.execution_id is not None:
            references([item.execution_id], executions, f"changes[{item.change_id}].execution_id")
        for path in item.affected_paths:
            relative_path(path, f"changes[{item.change_id}].affected_paths")
    for item in result.issues:
        references(item.evaluation_ids, evaluations, f"issues[{item.issue_id}].evaluation_ids")
        if item.status == "resolved":
            require(item.evidence or any(evaluations[key].result.status == "pass" for key in item.evaluation_ids),
                    f"issues[{item.issue_id}]", "resolved needs closure evidence")
    if final:
        validate_provenance(result)


def _criteria_pass(required: Sequence[str], selected_ids: Sequence[str], evaluations: Mapping[str, Any], path: str) -> None:
    selected = [evaluations[key] for key in selected_ids]
    for identifier in required:
        matches = [item for item in selected if item.criterion_id == identifier]
        require(matches and all(item.result.status in {"pass", "not_applicable"} for item in matches),
                path, f"criterion {identifier!r} is absent or has a selected non-passing evaluation")
    # All selected versions matter. Never use an existential old pass to silently
    # override a simultaneously selected fail. N/A admissibility remains policy.


def validate_provenance(result: BaselineReproductionResult) -> None:
    fields = ("artifacts", "milestone_executions", "criterion_evaluations", "sequences", "checkers", "changes", "issues")
    expected = {f"/{field}/{i}" for field in fields for i in range(len(getattr(result, field)))}
    if result.plan_completion is not None:
        expected.add("/plan_completion")
    seen = set()
    document = result.model_dump(mode="json")
    for item in result.provenance:
        tokens = pointer_tokens(item.result_pointer, "provenance.result_pointer")
        require(tokens and (tokens[0] in fields or tokens[0] == "plan_completion"),
                "provenance.result_pointer", "must target an aggregated record")
        resolve_pointer(document, item.result_pointer, "provenance.result_pointer")
        require(item.result_pointer not in seen, "provenance", "merge sources for the same target pointer")
        seen.add(item.result_pointer)
    require(expected <= seen, "provenance", f"missing record mappings {sorted(expected - seen)}")
    # Multiple adopted records/rounds may cite the same saved source document.


def validate_result_semantics(result: BaseModel) -> None:
    """Default output gate; safe to use without storage or a running workspace."""
    validate_record_integrity(result)
    if isinstance(result, EnvInspectionResult):
        validate_inspection_result(result)
    elif isinstance(result, EnvBuildResult):
        validate_build_result(result)
    elif isinstance(result, WorkflowEnvInspectionResult):
        from .repo_environment_semantics import validate_workflow_inspection_result
        validate_workflow_inspection_result(result)
    elif isinstance(result, WorkflowEnvBuildResult):
        from .repo_environment_semantics import validate_workflow_build_result
        validate_workflow_build_result(result)
    elif isinstance(result, BaselineReproductionRoutingDecision):
        validate_routing_shape(result)
    elif isinstance(result, (BaselineReproductionAttemptResult, BaselineReproductionResult)):
        validate_execution_records(result)


def validate_context(context: ReproductionContext) -> None:
    """Check the executable definition closure; whole-plan lineage may be external."""
    from .repository_reproduction import context_catalog
    context_catalog(context)
    require(context.workflow.workflow_id == context.source.scope.workflow_id
            and set(context.workflow.paper_ids) == set(context.source.scope.paper_ids),
            "context.workflow", "workflow and paper scope differ from the fixed report namespace")
    catalogs = {field: index(getattr(context, field), key, "context." + field) for field, key in (
        ("sequences", "sequence_id"), ("targets", "target_id"), ("protocols", "protocol_id"),
        ("artifacts", "artifact_id"), ("oracles", "oracle_id"), ("acceptance_criteria", "criterion_id"),
        ("issues", "issue_id"), ("sequence_groups", "group_id"))}
    criteria = catalogs["acceptance_criteria"]
    artifacts = catalogs["artifacts"]
    unique(context.resolved_issue_refs, "context.resolved_issue_refs")
    require(not set(context.resolved_issue_refs) & catalogs["issues"].keys(),
            "context.resolved_issue_refs", "resolved issues must not also have bodies")
    issue_ids = catalogs["issues"].keys() | set(context.resolved_issue_refs)
    references(context.plan_completion_criteria_refs, criteria, "context.plan_completion_criteria_refs")
    for sequence in context.sequences:
        prefix = f"context.sequences[{sequence.sequence_id}]"
        milestones = index(sequence.milestones, "milestone_id", prefix + ".milestones")
        for name, catalog in (("target_refs", catalogs["targets"]), ("protocol_refs", catalogs["protocols"]),
                              ("initial_input_refs", artifacts), ("final_output_refs", artifacts),
                              ("completion_criteria_refs", criteria)):
            references(getattr(sequence, name), catalog, prefix + "." + name)
        for milestone in sequence.milestones:
            path = prefix + f".milestones[{milestone.milestone_id}]"
            for name, catalog in (("target_refs", catalogs["targets"]), ("protocol_refs", catalogs["protocols"]),
                                  ("depends_on", milestones), ("precondition_refs", criteria),
                                  ("expected_output_refs", artifacts), ("acceptance_criteria_refs", criteria)):
                references(getattr(milestone, name), catalog, path + "." + name)
            for item in milestone.inputs:
                references([item.artifact_ref], artifacts, path + ".inputs.artifact_ref")
                references(item.required_criteria_refs, criteria, path + ".inputs.required_criteria_refs")
                if item.producer_milestone_id is not None:
                    references([item.producer_milestone_id], milestones, path + ".inputs.producer_milestone_id")
                    require(item.artifact_ref in milestones[item.producer_milestone_id].expected_output_refs,
                            path + ".inputs", "producer does not declare this artifact")
        # Kahn-style closure includes both explicit ordering and producer edges.
        remaining = {key: set(item.depends_on) | {value.producer_milestone_id for value in item.inputs
                     if value.producer_milestone_id is not None} for key, item in milestones.items()}
        completed = set()
        while remaining:
            ready = {key for key, deps in remaining.items() if deps <= completed}
            require(ready, prefix + ".milestones", "cyclic milestone dependencies")
            completed.update(ready)
            remaining = {key: deps for key, deps in remaining.items() if key not in ready}
    for target in context.targets:
        references(target.protocol_refs, catalogs["protocols"], "context.targets.protocol_refs")
        references(target.acceptance_criteria_refs, criteria, "context.targets.acceptance_criteria_refs")
    for protocol in context.protocols:
        references(protocol.input_artifact_refs, artifacts, "context.protocols.input_artifact_refs")
        references(protocol.pending_issue_refs, issue_ids, "context.protocols.pending_issue_refs")
    for criterion in context.acceptance_criteria:
        references(criterion.target_artifact_refs, artifacts, "context.acceptance_criteria.target_artifact_refs")
        references(criterion.oracle_refs, catalogs["oracles"], "context.acceptance_criteria.oracle_refs")
        references(criterion.pending_issue_refs, issue_ids, "context.acceptance_criteria.pending_issue_refs")
        if criterion.expected.reference_artifact_ref is not None:
            references([criterion.expected.reference_artifact_ref], artifacts, "context.acceptance_criteria.expected.reference_artifact_ref")
    for oracle in context.oracles:
        references(oracle.artifact_refs, artifacts, "context.oracles.artifact_refs")
        references(oracle.pending_issue_refs, issue_ids, "context.oracles.pending_issue_refs")
    for issue in context.issues:
        references(issue.closure_criteria_refs, criteria, "context.issues.closure_criteria_refs")
        # affected/resolving/blocked refs are intentionally resolved in the full
        # original plan, which may include unexpanded sequences and targets.
    members = []
    for group in context.sequence_groups:
        unique(group.sequence_ids, "context.sequence_groups.sequence_ids")
        members.extend(group.sequence_ids)
    unique(members, "context.sequence_groups membership")
    validate_record_integrity(context)
    paper_ids = set(context.source.scope.paper_ids)
    unique(context.source.scope.paper_ids, "context.source.scope.paper_ids")
    unique(context.source.scope.dataset_ids, "context.source.scope.dataset_ids")
    evidence = index(context.reference_evidence, "evidence_id", "context.reference_evidence")
    for path, value in _walk(context, "context"):
        if isinstance(value, ComponentRef):
            require(value.paper_id in paper_ids, path + ".paper_id", "paper is outside the fixed workflow scope")
        elif isinstance(value, (SourceCheckRef, SourceSequenceRef, SourceMilestoneRef)):
            require(value.report_id == context.source.upstream_triage.report_id,
                    path + ".report_id", "differs from the bound upstream triage report")
            if isinstance(value, SourceCheckRef):
                pointer_tokens(value.result_pointer, path + ".result_pointer")
                if value.paper_id is not None:
                    require(value.paper_id in paper_ids, path + ".paper_id", "paper is outside the fixed workflow scope")
        if isinstance(value, BaseModel) and "evidence_refs" in type(value).model_fields:
            references(getattr(value, "evidence_refs"), evidence, path + ".evidence_refs")
        if isinstance(value, BaseModel) and "pending_issue_refs" in type(value).model_fields:
            # Includes protocol assumptions, not just top-level definitions.
            references(getattr(value, "pending_issue_refs"), issue_ids, path + ".pending_issue_refs")


def validate_context_projection(
    context: ReproductionContext, report: ReproducibilityReport, *,
    report_ref: DocumentRef, sequence_ids: Sequence[str],
) -> None:
    """Check the projection against the fixed source, including paper ownership.

    Context-only checks cannot detect swapped paper IDs that are both in scope.
    This gate compares retained fields to original objects, checks the exact
    selected milestones, and verifies every object's evidence association.
    Component IDs are paper-local; plan IDs remain plan-local. It does not load
    paper bytes, re-run Stage 4 admission, or infer associations from prose.
    """
    validate_context(context)
    require(report.analysis is not None, "projection.report", "no accepted analysis.plan")
    analysis = cast(ReproducibilityAnalysis, report.analysis)
    require(analysis.input_id == report.input.input_id, "projection.report", "analysis belongs to another input")
    plan = analysis.plan
    source = context.source
    expected_source = {
        "report_ref": report_ref, "report_id": report.report_id,
        "upstream_triage": report.input.upstream_triage,
        "triage_context_ref": report.context_ref,
        "input_id": report.input.input_id, "plan_id": plan.plan_id,
        "source_id": report.input.source_id, "commit_sha": report.input.commit_sha,
        "snapshot_ref": report.input.snapshot_ref, "scope": report.input.scope,
        "report_status": report.status, "stop_reason": report.stop_reason,
    }
    for name, expected in expected_source.items():
        require(getattr(source, name) == expected, "projection.source." + name, "differs from fixed report")
    for name, expected in (
        ("objective", plan.objective), ("planning_coverage", analysis.coverage.status),
        ("planning_pending_checks", analysis.coverage.pending_checks),
        ("sequence_groups", plan.sequence_groups),
        ("plan_completion_criteria_refs", plan.completion_criteria_refs),
        ("deferred_items", report.deferred_items),
    ):
        require(getattr(context, name) == expected, "projection." + name, "changed the original report obligation")
    originals = index(plan.sequences, "sequence_id", "projection.plan.sequences")
    plan_milestones = {key: index(item.milestones, "milestone_id", f"projection.plan.sequences[{key}]")
                       for key, item in originals.items()}
    plan_targets = index(plan.targets, "target_id", "projection.plan.targets")
    plan_issues = index(plan.issue_resolutions, "issue_id", "projection.plan.issue_resolutions")
    open_ids = {key for key, item in plan_issues.items() if item.disposition == "open"}
    references(report.open_issue_refs, plan_issues, "projection.report.open_issue_refs")
    require(set(report.open_issue_refs) == open_ids, "projection.report.open_issue_refs",
            "index disagrees with the complete plan's open issues")
    for group in context.sequence_groups:
        references(group.sequence_ids, originals, "projection.sequence_groups.sequence_ids")
    references(sequence_ids, originals, "projection.sequence_ids")
    require(sequence_ids, "projection.sequence_ids", "selection must be explicit and nonempty")
    selected = [item for item in plan.sequences if item.sequence_id in sequence_ids]
    require([item.sequence_id for item in context.sequences] == [item.sequence_id for item in selected],
            "projection.sequences", "changed the selected sequence set or source order")
    source_evidence: dict[str, EvidenceRef] = {}

    def same(projected: BaseModel, original: BaseModel, path: str) -> None:
        removed = type(original).model_fields.keys() - type(projected).model_fields.keys()
        require(removed <= {"evidence"}, path, "unreviewed source fields would be dropped")
        for name in type(projected).model_fields:
            if name == "milestones":
                continue  # Checked below with sequence-local milestone identities.
            expected = (list(dict.fromkeys(item.evidence_id for item in getattr(original, "evidence")))
                        if name == "evidence_refs" else getattr(original, name))
            require(getattr(projected, name) == expected, path + "." + name,
                    "differs from the original object; paper/source/criterion bindings must be preserved")
        if "evidence_refs" in type(projected).model_fields:
            for item in getattr(original, "evidence"):
                require(item.evidence_id not in source_evidence or source_evidence[item.evidence_id] == item,
                        path + ".evidence_refs", "source evidence ID has conflicting content")
                source_evidence[item.evidence_id] = item

    for projected, original in zip(context.sequences, selected):
        path = f"projection.sequences[{projected.sequence_id}]"
        same(projected, original, path)
        lineage = {(ref.report_id, ref.sequence_id) for ref in projected.source_sequence_refs}
        require([item.milestone_id for item in projected.milestones] == [item.milestone_id for item in original.milestones],
                path + ".milestones", "changed the complete original milestone set or order")
        for step, original_step in zip(projected.milestones, original.milestones):
            same(step, original_step, path + f".milestones[{step.milestone_id}]")
            require(all((ref.report_id, ref.sequence_id) in lineage for ref in step.source_milestone_refs),
                    path + f".milestones[{step.milestone_id}].source_milestone_refs",
                    "source milestone belongs to a different upstream sequence")
    for context_field, plan_field, identity in (
        ("targets", "targets", "target_id"), ("protocols", "protocols", "protocol_id"),
        ("artifacts", "artifacts", "artifact_id"), ("oracles", "oracles", "oracle_id"),
        ("acceptance_criteria", "acceptance_criteria", "criterion_id"),
        ("issues", "issue_resolutions", "issue_id"),
    ):
        catalog = index(getattr(plan, plan_field), identity, "projection.plan." + plan_field)
        values = getattr(context, context_field)
        keys = [getattr(item, identity) for item in values]
        references(keys, catalog, "projection." + context_field)
        for item in values:
            key = getattr(item, identity)
            same(item, catalog[key], f"projection.{context_field}[{key}]")
        included = set(keys)
        require(keys == [key for key in catalog if key in included],
                "projection." + context_field, "changed the source definition order")
    require(open_ids <= {item.issue_id for item in context.issues},
            "projection.issues", "dropped a reported open issue")
    referenced_issues = {key for _, value in _walk(context) if "pending_issue_refs" in type(value).model_fields
                         for key in getattr(value, "pending_issue_refs")}
    expected_resolved = [key for key, item in plan_issues.items()
                         if key in referenced_issues and item.disposition == "resolved_by_analysis"]
    require(context.resolved_issue_refs == expected_resolved, "projection.resolved_issue_refs",
            "must retain only referenced resolved IDs in source order")
    for issue in context.issues:
        path = f"projection.issues[{issue.issue_id}]"
        require(issue.disposition == "open" or issue.issue_id in referenced_issues,
                path, "unreferenced out_of_scope issue should not be expanded")
        references(issue.affected_target_refs, plan_targets, path + ".affected_target_refs")
        for name in ("resolving_milestone_refs", "blocked_milestone_refs"):
            refs = getattr(issue, name)
            unique([(ref.sequence_id, ref.milestone_id) for ref in refs], path + "." + name)
            for ref in refs:
                require(ref.sequence_id in plan_milestones and ref.milestone_id in plan_milestones[ref.sequence_id],
                        path + "." + name, "unknown milestone in the full source plan")
    actual_evidence = {item.evidence_id: item for item in context.reference_evidence}
    require(actual_evidence == source_evidence, "projection.reference_evidence",
            "does not match the evidence of the projected source objects")


def validate_result_context(
    result: BaselineReproductionAttemptResult | BaselineReproductionResult,
    context: ReproductionContext, *, sequence_ids: Sequence[str],
    reference_criteria_refs: Mapping[str, Sequence[str]],
) -> None:
    """Validate reported records within the context, not call-selection coverage.

    Results may be partial or include records from earlier calls. Source
    availability is checked by the reference/material gates when a reader is
    supplied; reporting a historical sequence does not authorise new execution.
    """
    from .repository_reproduction import validate_repository_shape
    validate_repository_shape(result, context=context)
    sequences = {item.sequence_id: item for item in context.sequences}
    criteria = {item.criterion_id: item for item in context.acceptance_criteria}
    plan_artifacts = {item.artifact_id for item in context.artifacts}
    actual = {item.sequence_id: item for item in result.sequences}
    references(list(actual), sequences, "sequences.sequence_id")
    # The input mapping describes the initial scope, not an immutable result
    # selection. New/revised definitions are carried by effective_spec_ref.
    available_criteria = set(criteria) | {item.criterion_id for item in result.criterion_evaluations
                                         if item.effective_spec_ref is not None}
    executions = {item.execution_id: item for item in result.milestone_executions}
    evaluations = {item.evaluation_id: item for item in result.criterion_evaluations}
    artifacts = {item.instance_id: item for item in result.artifacts}
    for item in result.artifacts:
        if item.artifact_id is not None:
            references([item.artifact_id], plan_artifacts, f"artifacts[{item.instance_id}].artifact_id")
    for item in result.milestone_executions:
        ref = item.milestone_ref
        require(ref.sequence_id in sequences and ref.milestone_id in
                {m.milestone_id for m in sequences[ref.sequence_id].milestones},
                f"milestone_executions[{item.execution_id}].milestone_ref", "outside selected original milestones")
    for item in result.criterion_evaluations:
        references([item.criterion_id], criteria if item.effective_spec_ref is None else available_criteria,
                   f"criterion_evaluations[{item.evaluation_id}].criterion_id")
        if item.result.status == "pass" and item.effective_spec_ref is None:
            original = criteria[item.criterion_id]
            require(original.expected.determination != "pending",
                    f"criterion_evaluations[{item.evaluation_id}]", "pending expected outcome cannot silently pass")
            actual_artifacts = {artifacts[key].artifact_id for key in item.artifact_instance_ids}
            needed = set(original.target_artifact_refs)
            if original.expected.reference_artifact_ref is not None:
                needed.add(original.expected.reference_artifact_ref)
            require(needed <= actual_artifacts, f"criterion_evaluations[{item.evaluation_id}]",
                    "passed evaluation lacks the specified target/reference artifact versions")
    for checker in result.checkers:
        references(checker.sequence_ids, sequences, "checkers.sequence_ids")
        references(checker.criterion_ids, available_criteria, "checkers.criterion_ids")
    for identifier, summary in actual.items():
        sequence = sequences[identifier]
        path = f"sequences[{identifier}]"
        references(summary.reference_criteria_refs, available_criteria, path + ".reference_criteria_refs")
        selected = {executions[key].milestone_ref.milestone_id: executions[key]
                    for key in summary.selected_execution_ids}
        if summary.completion.status == "pass":
            require(selected and all(item.execution_status in {"completed", "reused"} for item in selected.values()),
                    path + ".completion", "cannot complete an empty, failed or unexecuted sequence")
            _criteria_pass(sequence.completion_criteria_refs, summary.evaluation_ids, evaluations, path + ".completion")
            delivered = {artifacts[key].artifact_id for item in selected.values()
                         for key in item.output_artifact_instance_ids}
            require(set(sequence.final_output_refs) <= delivered, path + ".completion", "missing declared final outputs")
            for milestone in sequence.milestones:
                execution = selected.get(milestone.milestone_id)
                if execution is None:
                    continue
                needed = [*milestone.precondition_refs, *milestone.acceptance_criteria_refs]
                for consumed in milestone.inputs:
                    needed.extend(consumed.required_criteria_refs)
                    versions = {key for key in execution.input_artifact_instance_ids
                                if artifacts[key].artifact_id == consumed.artifact_ref}
                    require(versions, path + ".completion", "missing required input artifact version")
                    if consumed.producer_milestone_id is not None:
                        producer = selected.get(consumed.producer_milestone_id)
                        # Partial results need not repeat the producer's execution.
                        if producer is not None:
                            require(versions <= set(producer.output_artifact_instance_ids),
                                    path + ".completion", "consumer uses a different artifact version from selected producer")
                _criteria_pass(needed, execution.evaluation_ids, evaluations, path + ".completion")
    assessment = (result.plan_completion if isinstance(result, BaselineReproductionResult) else result.plan_progress)
    if assessment is not None and assessment.status == "pass":
        require(context.sequence_groups, "plan_completion", "whole-plan pass requires the original group obligations")
        for group in context.sequence_groups:
            passed = [key in actual and actual[key].completion.status == "pass" for key in group.sequence_ids]
            require(all(passed) if group.completion_mode == "all" else any(passed), "plan_completion",
                    f"original {group.completion_mode} group {group.group_id!r} is not satisfied")
        selected_evaluations = list(dict.fromkeys(key for item in result.sequences for key in item.evaluation_ids))
        _criteria_pass(context.plan_completion_criteria_refs, selected_evaluations, evaluations, "plan_completion")


def validate_attempt_context(
    result: BaselineReproductionAttemptResult, context: ReproductionContext, *,
    stage_input_id: str, reproduction_id: str, context_ref: DocumentRef,
    env_build_ref: DocumentRef, sequence_ids: Sequence[str],
    reference_criteria_refs: Mapping[str, Sequence[str]],
) -> None:
    """Reuse result gates with the fixed stage identity and versioned criteria."""
    unique(sequence_ids, "attempt.sequence_ids")
    # History without an original request may infer an empty scope from a
    # partial result. Actual worker requests are checked before dispatch.
    require(set(sequence_ids) <= {item.sequence_id for item in context.sequences},
            "attempt.sequence_ids", "must identify sequences in the fixed context")
    for key, expected in (("stage_input_id", stage_input_id), ("reproduction_id", reproduction_id),
                          ("context_ref", context_ref), ("env_build_ref", env_build_ref)):
        require(getattr(result, key) == expected, "attempt." + key, "differs from the fixed stage binding")
    if result.workspace is not None:
        validate_workspace(result.workspace, workflow=context.workflow, repositories=context.repositories)
    validate_result_semantics(result)
    validate_result_context(result, context, sequence_ids=sequence_ids,
                            reference_criteria_refs=reference_criteria_refs)


def validate_attempt_output_state_binding(
    original: BaselineReproductionAttemptResult,
    assembled: BaselineReproductionAttemptResult,
) -> None:
    """Allow stage to fill only the call's terminal checkpoint and repo selectors.

    The raw agent output predates post-call capture. Null output references may
    therefore be filled from one actual whole-workspace checkpoint. Existing
    non-null declarations must agree; identity, input state, environments, gaps,
    observations and every nested execution/evaluation/artifact stay unchanged.
    This is a transformation check, not acceptance or proof of saved state bytes.
    Invalid scientific candidates can still be retained for repair.
    """
    before = original.model_dump(mode="json")
    after = assembled.model_dump(mode="json")
    if before == after:
        return
    workspace, state = assembled.workspace, assembled.output_state_ref
    if workspace is None or state is None:
        raise ValueError("attempt.output_state_binding: binding requires a workspace and an actual terminal checkpoint")
    catalog = validate_workspace(workspace)
    validate_state_owner(state, workspace, "attempt.output_state_ref")
    require(original.output_state_ref is None or original.output_state_ref == assembled.output_state_ref,
            "attempt.output_state_ref", "cannot replace an existing agent checkpoint declaration")
    old_rows, new_rows = original.repository_states, assembled.repository_states
    require(len(old_rows) == len(new_rows), "attempt.repository_states", "binding cannot change the repo catalog")
    ids = [row.repository.repo_id for row in new_rows]
    unique(ids, "attempt.repository_states.repo_id")
    require(set(ids) == set(catalog), "attempt.repository_states", "binding must retain every registered repo")
    before["output_state_ref"] = after["output_state_ref"]
    for number, (old, new) in enumerate(zip(old_rows, new_rows)):
        label = f"attempt.repository_states[{number}].output_state_ref"
        require(repository_data(new.repository) == repository_data(catalog[new.repository.repo_id]),
                label, "repository differs from the registered workspace")
        require(old.output_state_ref is None or old.output_state_ref == new.output_state_ref,
                label, "cannot replace an existing agent repo checkpoint declaration")
        validate_repo_state(new.output_state_ref, workspace, new.repository.repo_id, label,
                            checkpoint=state, match_checkpoint=True)
        require(new.output_state_ref is not None, label, "terminal binding must cover every repo selector")
        before["repository_states"][number]["output_state_ref"] = after["repository_states"][number]["output_state_ref"]
    require(before == after, "attempt.output_state_binding",
            "stage may fill only root/repo output_state_ref; all other agent content must remain unchanged")


def validate_attempt_runtime_binding(
    result: BaselineReproductionAttemptResult, record: ReproductionAttemptRecord,
    *, workspace: WorkspaceRef | None,
) -> None:
    """Strictly bind an assembled result to stage facts, never the raw candidate."""
    for key in ("attempt_id", "attempt_index", "stage_input_id", "reproduction_id", "input_id",
                "input_state_ref", "output_state_ref", "execution_status"):
        require(getattr(result, key) == getattr(record, key), "attempt.runtime_binding." + key,
                "assembled result differs from its runtime record")
    require(repository_observation_data(result.repository_states)
            == repository_observation_data(record.repository_states), "attempt.runtime_binding.repository_states",
            "assembled result differs from runtime endpoint/environment facts")
    require(result.workspace == workspace, "attempt.runtime_binding.workspace",
            "assembled result differs from the registered workspace")


def validate_history_attempt(
    result: BaselineReproductionAttemptResult, record: ReproductionAttemptRecord,
    history: BaselineReproductionHistoryContext, context: ReproductionContext, *,
    reference_criteria_refs: Mapping[str, Sequence[str]] | None = None,
    request: Mapping[str, Any] | None = None,
) -> None:
    """Recheck accepted history without rejecting a candidate retained for repair.

    The record is runtime-owned. A needs_revision/unavailable candidate may have
    wrong identity, references or result semantics; retain it unchanged. The
    document gate separately verifies the stored candidate and any stage-only
    terminal binding against its immutable raw output.
    Historical requests, when available, are that attempt's requests, never the
    current worker selection. Without one, only the declared historical scope
    and the fixed stage criterion mapping can be checked.
    """
    if record.contract_status != "valid":
        return
    require(record.result_ref is not None and record.validation_ref is not None,
            "history.records", "valid requires a saved result and validation record")
    validate_attempt_runtime_binding(result, record, workspace=history.resume.workspace)
    selected = [item.sequence_id for item in result.sequences]
    if request is not None:
        for key in ("input_id", "attempt_id", "attempt_index"):
            require(request.get(key) == getattr(record, key), "history.request." + key,
                    "original request differs from its runtime record")
        selected = request.get("sequence_ids")
        require(isinstance(selected, list) and all(isinstance(item, str) for item in selected),
                "history.request.sequence_ids", "original request must provide sequence IDs")
        selected = cast(list[str], selected)
        unique(selected, "history.request.sequence_ids")
    criteria = (reference_criteria_refs if reference_criteria_refs is not None else
                {item.sequence_id: item.reference_criteria_refs for item in result.sequences})
    validate_attempt_context(result, context, stage_input_id=history.stage_input_id,
        reproduction_id=history.reproduction_id, context_ref=history.context_ref,
        env_build_ref=history.env_build_ref, sequence_ids=selected, reference_criteria_refs=criteria)


def validate_attempt_history(
    result: BaselineReproductionAttemptResult, context: ReproductionContext,
    history: BaselineReproductionHistoryContext, *, sequence_ids: Sequence[str],
    reference_criteria_refs: Mapping[str, Sequence[str]],
) -> None:
    """Bind a new attempt to this round's actual resume, not the latest old state."""
    validate_attempt_context(result, context, stage_input_id=history.stage_input_id,
        reproduction_id=history.reproduction_id, context_ref=history.context_ref,
        env_build_ref=history.env_build_ref, sequence_ids=sequence_ids,
        reference_criteria_refs=reference_criteria_refs)
    require(result.attempt_index == history.next_attempt_index, "attempt.attempt_index",
            "does not match this history's next attempt")
    records = [*history.history, *([] if history.latest is None else [history.latest])]
    require(all(result.attempt_id != record.attempt_id and result.input_id != record.input_id
                for record in records), "attempt.identity", "reuses a retained attempt/input identity")
    require(result.workspace == history.resume.workspace, "attempt.workspace", "differs from actual resume")
    if history.resume.state_ref is not None or history.resume.workspace is None:
        require(result.input_state_ref == history.resume.state_ref, "attempt.input_state_ref",
                "differs from actual resume")
    # A missing initial capture may be obtained during this call. Repairs can
    # change output state/environment; a recorded resume can also restore an
    # older state. None of those must equal latest.output_state_ref.


def validate_history(
    history: BaselineReproductionHistoryContext, context: ReproductionContext, *,
    reference_criteria_refs: Mapping[str, Sequence[str]] | None = None,
) -> None:
    """Validate accounting and bindings without summing independent wall times."""
    from .repository_reproduction import validate_resume_shape, validate_attempt_repository_records
    validate_resume_shape(history, context)
    budget = history.budget
    require(history.next_attempt_index == budget.attempts_started + 1,
            "history.next_attempt_index", "must follow all started calls, including invalid ones")
    require(budget.attempts_remaining == max(0, budget.attempt_limit - budget.attempts_started),
            "history.budget.attempts_remaining", "incorrect remaining attempt count")
    index(budget.resources, "metric", "history.budget.resources")
    for counter in budget.resources:
        require(counter.metric != "attempts", "history.budget.resources", "attempts has its own counter")
        if counter.consumed is None:
            require(counter.remaining is None, "history.budget.resources", "unknown consumption cannot produce remaining budget")
        else:
            require(counter.remaining is not None and math.isclose(counter.remaining, max(0, counter.limit - counter.consumed),
                    rel_tol=1e-9, abs_tol=1e-9), "history.budget.resources", "incorrect remaining resource budget")
    if budget.dispatch_status == "available":
        require(budget.attempts_remaining > 0 and all(counter.remaining is not None and counter.remaining > 0
                for counter in budget.resources), "history.budget.dispatch_status", "available contradicts remaining budget")
    if history.loop.decision == "continue":
        require(budget.dispatch_status == "available", "history.loop.decision", "continue requires confirmed available budget")
        for count, limit in ((history.loop.consecutive_no_progress, history.loop.no_progress_limit),
                             (history.loop.consecutive_repeated_attempts, history.loop.repeated_attempt_limit)):
            require(limit is None or count < limit, "history.loop.decision", "continue contradicts a reached stop threshold")
    require((history.latest is None) == (budget.attempts_started == 0),
            "history.latest", "latest must retain the last started/ended call")
    records = [*history.history, *([] if history.latest is None else [history.latest])]
    validate_attempt_repository_records(records, None, context, workspace=history.resume.workspace)
    record_map = index(records, "attempt_id", "history.records")
    unique([record.input_id for record in records], "history.records.input_id")
    state_bindings = {}
    for path, value in _walk([history.resume, *records], "history.runtime"):
        if isinstance(value, WorkspaceStateRef):
            key = (value.workspace_id, value.state_id)
            require(key not in state_bindings or state_bindings[key] == value, path,
                    "one runtime state identity has conflicting manifests")
            state_bindings[key] = value
    indices = [item.attempt_index for item in records]
    require(indices == sorted(set(indices)), "history.history", "records must be unique and ordered, without latest repeated")
    if history.latest is not None:
        require(history.latest.attempt_index == budget.attempts_started, "history.latest", "does not identify the latest call")
    for record in records:
        require(record.stage_input_id == history.stage_input_id and record.reproduction_id == history.reproduction_id,
                "history.records", "record belongs to another stage")
        if record.contract_status == "valid":
            require(record.result_ref is not None and record.validation_ref is not None,
                    "history.records", "valid requires a saved result and validation record")
    require(history.latest_result is None or history.latest is not None, "history.latest_result", "has no latest record")
    inline = dict(history.history_results)
    references(list(inline), {item.attempt_id for item in history.history}, "history.history_results")
    if history.latest_result is not None:
        inline[cast(ReproductionAttemptRecord, history.latest).attempt_id] = history.latest_result
    for identifier, result in inline.items():
        record = record_map[identifier]
        require(record.result_ref is not None, "history.inline_result", "record has no saved result")
        validate_history_attempt(result, record, history, context,
                                 reference_criteria_refs=reference_criteria_refs)
    bindings = index(history.artifact_bindings, "binding_id", "history.artifact_bindings")
    index(history.repair_targets, "work_id", "history.repair_targets")
    for binding in history.artifact_bindings:
        for path in binding.workspace_paths:
            relative_path(path, "history.artifact_bindings.workspace_paths")
        if binding.availability == "present":
            require(binding.checked_state_ref is not None and binding.workspace_paths and binding.evidence,
                    "history.artifact_bindings", "present requires a recorded placement check")
            # A retained artifact can keep an earlier checked snapshot. Reading
            # its source/content, rather than checkpoint equality, validates its
            # availability; scientific reuse applicability is a separate judgment.
        if binding.availability == "stored":
            require(binding.evidence, "history.artifact_bindings", "stored requires material verification evidence")
    milestones = {(seq.sequence_id, item.milestone_id) for seq in context.sequences for item in seq.milestones}
    for target in history.repair_targets:
        references(target.artifact_binding_ids, bindings, "history.repair_targets.artifact_binding_ids")
        # Definitions may live in saved attempts or resume.effective_spec_sources
        # outside the compact inline history. Resolve them in the document gate.
        unique(target.recheck_criteria_refs, "history.repair_targets.recheck_criteria_refs")
        refs = [(ref.sequence_id, ref.milestone_id) for ref in target.milestone_refs]
        unique(refs, "history.repair_targets.milestone_refs")
        require(set(refs) <= milestones, "history.repair_targets.milestone_refs", "outside the current context")


def validate_routing_context(
    result: BaselineReproductionRoutingDecision, context: ReproductionContext,
    history: BaselineReproductionHistoryContext, sequence_ids: Sequence[str],
) -> None:
    validate_routing_shape(result)
    references(result.sequence_ids, set(sequence_ids), "routing.sequence_ids")
    milestones = {(seq.sequence_id, item.milestone_id) for seq in context.sequences for item in seq.milestones}
    require({(ref.sequence_id, ref.milestone_id) for ref in result.milestone_refs} <= milestones,
            "routing.milestone_refs", "unknown original milestone")
    targets = {item.work_id: item for item in history.repair_targets}
    references(result.work_ids, targets, "routing.work_ids")
    for key in result.work_ids:
        refs = targets[key].milestone_refs
        require(all(ref.sequence_id in result.sequence_ids for ref in refs), "routing.work_ids", "work item exceeds selected sequences")
        if result.action.endswith("_milestone"):
            selected = {(ref.sequence_id, ref.milestone_id) for ref in result.milestone_refs}
            require({(ref.sequence_id, ref.milestone_id) for ref in refs} <= selected,
                    "routing.work_ids", "work item exceeds selected milestones")
    if result.action not in {"stop", "finalise"}:
        require(history.budget.dispatch_status == "available" and history.loop.decision == "continue",
                "routing.action", "worker dispatch is not allowed by current budget/loop facts")
    # Finaliser allowance is separate from exhausted worker attempts. The caller's
    # allowed_actions must come from current finalisation authorization/budget.


__all__ = ["validate_result_semantics", "validate_build_context", "validate_context", "validate_context_projection",
           "validate_result_context", "validate_history", "validate_routing_context",
           "validate_attempt_context", "validate_history_attempt", "validate_attempt_history",
           "resolve_pointer", "pointer_tokens", "references", "require"]
