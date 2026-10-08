"""Semantic rules extracted from the baseline agent adapters.

Checks fixed identity/provenance, workspace-state bindings, selections, reference
criteria, routing handoff/allowed actions and the complete finalisation index.
Input snapshots retain extra material and never mutate the caller's models.

Result and context rules are factored into result_semantics.py and exposed here.
Manifest consistency rules also live here. Saved byte/pointer verification
is composed by validation.run through an authorised reader. Scientific evidence applicability,
live execution isolation, Git verification and restoration remain runtime duties.
No imports from src.agents or src.runtime, filesystem changes or model calls.
"""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from ...models.env_building_and_baseline_reproduction.env_build import BuiltEnvironment, EnvBuildResult, WorkflowEnvBuildResult
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, EnvInspectionScope
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionAttemptRecord,
)
from ...models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from ...models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from ...models.reproducibility_analysis.common import DocumentRef, MilestoneRef
from ...models.workspace import WorkspaceRef, WorkspaceStateRef
from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from ...models.env_building_and_baseline_reproduction.workspace_manifest import DirectoryManifest, WorkspaceStateManifest
from .common import (
    WorkerAction, contract_data, match_bindings, nonempty_text,
    require_keys, snapshot_payload, unique_ids, ManifestIssue,
)
from .result_semantics import (
    validate_result_semantics, validate_build_context, validate_context, validate_context_projection,
    validate_result_context, validate_history, validate_routing_context,
    validate_attempt_context, validate_history_attempt, validate_attempt_history,
    resolve_pointer, require,
)

from .repository_reproduction import (
    normalize_environment, validate_environment_selection, validate_repository_history,
    validate_reproduction_repositories, validate_attempt_repository_records, validate_terminal_repository_states,
)

_WORKER_ACTIONS = {"reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"}
_ACTIONS = _WORKER_ACTIONS | {"finalise", "stop"}

def validate_workspace_binding(value: Any, state: Any, source: Mapping[str, Any]) -> tuple[Any, Any]:
    ws = None if value is None else contract_data(WorkspaceRef, value)
    state = None if state is None else contract_data(WorkspaceStateRef, state)
    if ws is None:
        if state is not None:
            raise ValueError("A state binding requires a workspace binding.")
    else:
        match_bindings(ws, {"source_id": source["source_id"],
                    "source_commit_sha": source["commit_sha"],
                    "source_snapshot_ref": source["snapshot_ref"]}, "workspace")
        if state is not None:
            match_bindings(state, {"workspace_id": ws["workspace_id"]}, "state")
    return ws, state


def validate_baseline_inputs(
    stage_input: Mapping[str, Any], reproduction_context: ReproductionContext,
    env_build_result: EnvBuildResult | WorkflowEnvBuildResult, history_context: BaselineReproductionHistoryContext,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    fixed = snapshot_payload(stage_input, "stage_input")
    require_keys(fixed, "stage_input_id", "reproduction_id", "context_ref", "env_build_ref",
             "sequence_ids", "reference_criteria_refs")
    for key in ("stage_input_id", "reproduction_id"):
        nonempty_text(fixed[key], key)
    for key in ("context_ref", "env_build_ref"):
        fixed[key] = contract_data(DocumentRef, fixed[key])
    context = contract_data(ReproductionContext, reproduction_context)
    build_model = normalize_environment(env_build_result)
    build = build_model.model_dump(mode="json")
    history = contract_data(BaselineReproductionHistoryContext, history_context)
    validate_context(ReproductionContext.model_validate(context))
    validate_result_semantics(build_model)
    match_bindings(history, {key: fixed[key] for key in (
        "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}, "history_context")
    selected = unique_ids(fixed["sequence_ids"], "stage_input.sequence_ids")
    if not set(selected) <= {item["sequence_id"] for item in context["sequences"]}:
        raise ValueError("stage_input.sequence_ids must refer to ReproductionContext.")
    criteria = fixed["reference_criteria_refs"]
    if not isinstance(criteria, dict) or set(criteria) != set(selected):
        raise ValueError("reference_criteria_refs must explicitly map every selected sequence.")
    known = {item["criterion_id"] for item in context["acceptance_criteria"]}
    for seq, refs in criteria.items():
        if not set(unique_ids(refs, f"reference_criteria_refs[{seq}]")) <= known:
            raise ValueError("Reference criterion is absent from ReproductionContext.")
    validate_history(BaselineReproductionHistoryContext.model_validate(history),
                     ReproductionContext.model_validate(context), reference_criteria_refs=criteria)
    validate_repository_history(BaselineReproductionHistoryContext.model_validate(history),
                                build_model, ReproductionContext.model_validate(context), sequence_ids=selected)
    resume = history["resume"]
    validate_workspace_binding(resume["workspace"], resume["state_ref"], context["source"])
    return fixed, context, build, history


def validate_worker_request(
    action: WorkerAction, request: Mapping[str, Any], fixed: dict[str, Any],
    context: dict[str, Any], history: dict[str, Any],
    routing: BaselineReproductionRoutingDecision | None,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    task = snapshot_payload(request, "request")
    require(action in _WORKER_ACTIONS, "request.action", "unknown worker action")
    require(history["budget"]["dispatch_status"] == "available" and history["loop"]["decision"] == "continue",
            "request.action", "worker dispatch is not allowed by current budget/loop facts")
    require_keys(task, "input_id", "attempt_id", "attempt_index", "action", "sequence_ids",
             "milestone_refs", "work_ids", "instructions", "id_namespace")
    for key in ("input_id", "attempt_id", "id_namespace"):
        nonempty_text(task[key], key)
    if type(task["attempt_index"]) is not int or task["attempt_index"] < 1:
        raise ValueError("attempt_index must be a positive integer.")
    match_bindings(task, {"action": action, "attempt_index": history["next_attempt_index"]}, "request")
    sequences = unique_ids(task["sequence_ids"], "request.sequence_ids", nonempty=True)
    if not set(sequences) <= set(fixed["sequence_ids"]):
        raise ValueError("Worker selection is outside the fixed stage selection.")
    if not isinstance(task["milestone_refs"], list):
        raise TypeError("milestone_refs must be a list.")
    task["milestone_refs"] = [contract_data(MilestoneRef, value) for value in task["milestone_refs"]]
    refs = [(ref["sequence_id"], ref["milestone_id"]) for ref in task["milestone_refs"]]
    if action.endswith("_milestone"):
        known = {(seq["sequence_id"], item["milestone_id"])
                 for seq in context["sequences"] for item in seq["milestones"]}
        if len(sequences) != 1 or not refs or len(set(refs)) != len(refs):
            raise ValueError("Milestone calls require one sequence and unique, nonempty milestone_refs.")
        if any(ref not in known or ref[0] != sequences[0] for ref in refs):
            raise ValueError("Milestone selection is absent from the selected parent sequence.")
    elif refs:
        raise ValueError("Sequence calls require milestone_refs=[].")
    work_ids = unique_ids(task["work_ids"], "request.work_ids")
    if not set(work_ids) <= {item["work_id"] for item in history["repair_targets"]}:
        raise ValueError("work_ids must refer to the current history.repair_targets.")
    for target in history["repair_targets"]:
        if target["work_id"] in work_ids:
            selected_refs = {(ref["sequence_id"], ref["milestone_id"]) for ref in target["milestone_refs"]}
            require(all(seq in sequences for seq, _ in selected_refs), "request.work_ids",
                    "work item exceeds selected sequences")
            if action.endswith("_milestone"):
                require(selected_refs <= set(refs), "request.work_ids", "work item exceeds selected milestones")
    unique_ids(task["instructions"], "request.instructions", nonempty=True)
    decision = None if routing is None else contract_data(BaselineReproductionRoutingDecision, routing)
    if decision is not None:
        require_keys(task, "routing_request_id", "history_context_ref")
        match_bindings(decision, {"stage_input_id": fixed["stage_input_id"],
                          "reproduction_id": fixed["reproduction_id"],
                          "context_ref": fixed["context_ref"],
                          "request_id": task["routing_request_id"],
                          "history_context_ref": contract_data(DocumentRef, task["history_context_ref"]),
                          **{key: task[key] for key in (
                              "action", "sequence_ids", "milestone_refs", "work_ids", "instructions")}},
               "routing")
    return task, decision


def validate_inspection_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Snapshot an inspection request and validate its fixed identity/scope."""
    task = snapshot_payload(request, "request")
    require_keys(task, "input_id", "scope", "id_namespace")
    for key in ("input_id", "id_namespace"):
        nonempty_text(task[key], key)
    task["scope"] = contract_data(EnvInspectionScope, task["scope"])
    return task


def validate_build_request(
    inspection_result: EnvInspectionResult, request: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind build identity, source and initial workspace state to inspection."""
    task = snapshot_payload(request, "request")
    require_keys(task, "input_id", "build_id", "inspection_ref", "workspace", "input_state_ref", "id_namespace")
    for key in ("input_id", "build_id", "id_namespace"):
        nonempty_text(task[key], key)
    inspection = contract_data(EnvInspectionResult, inspection_result)
    validate_result_semantics(EnvInspectionResult.model_validate(inspection))
    task["inspection_ref"] = contract_data(DocumentRef, task["inspection_ref"])
    task["workspace"], task["input_state_ref"] = validate_workspace_binding(
        task["workspace"], task["input_state_ref"], inspection["scope"])
    return task, inspection


def validate_routing_request(request: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the route request identity and allowed action catalog."""
    task = snapshot_payload(request, "request")
    require_keys(task, "request_id", "history_context_ref", "allowed_actions")
    nonempty_text(task["request_id"], "request_id")
    task["history_context_ref"] = contract_data(DocumentRef, task["history_context_ref"])
    allowed = unique_ids(task["allowed_actions"], "allowed_actions", nonempty=True)
    if "stop" not in allowed or not set(allowed) <= _ACTIONS:
        raise ValueError("allowed_actions must contain stop and only baseline routing actions.")
    return task


def validate_routing_decision(
    result: BaselineReproductionRoutingDecision, *, allowed_actions: Sequence[str],
) -> None:
    """Enforce action shape and allowance; live dispatch authority stays in stage."""
    validate_result_semantics(result)
    if result.action not in allowed_actions:
        raise ValueError("Router selected an action outside allowed_actions.")


def validate_output_bindings(result: BaseModel, expected_bindings: Mapping[str, Any]) -> None:
    """Reject changed identity/terminal facts without repairing model output."""
    match_bindings(result.model_dump(mode="json"), expected_bindings, "output")




def validate_finalised_sources(
    result: BaselineReproductionResult, attempt_records: Sequence[ReproductionAttemptRecord],
) -> None:
    """Keep declared adopted attempts aligned with actual record source mappings."""
    for record in attempt_records:
        require(record.stage_input_id == result.input_id and record.reproduction_id == result.reproduction_id,
                "source_attempt_refs", "complete index contains a record from another stage")
    known = {(item.result_ref.ref, item.result_ref.sha256) for item in attempt_records if item.result_ref is not None}
    declared = {(item.ref, item.sha256) for item in result.source_attempt_refs}
    require(declared <= known, "source_attempt_refs", "attempt is absent from the complete index")
    sources = [source for item in result.provenance for source in item.sources]
    sources.extend(item.source_record_ref for item in result.artifacts if item.source_record_ref is not None)
    sources.extend(source for item in result.milestone_executions for source in item.reused_from)
    sources.extend(item.reused_from for item in result.criterion_evaluations if item.reused_from is not None)
    sources.extend(source for item in result.issues for source in item.sources)
    used = {(item.document_ref.ref, item.document_ref.sha256) for item in sources} & known
    require(declared == used, "source_attempt_refs", "must match the attempts actually adopted through source records")


def validate_finalisation_request(
    request: Mapping[str, Any], attempt_records: Sequence[ReproductionAttemptRecord],
    record_catalog: Mapping[str, Any], fixed: dict[str, Any],
    context: dict[str, Any], history: dict[str, Any],
    *, env_build_result: EnvBuildResult | WorkflowEnvBuildResult | Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Bind terminal facts and require the complete ordered attempt index."""
    task = snapshot_payload(request, "request")
    require_keys(task, "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref",
             "environment", "execution_status", "stop_reason", "execution_log_ref", "instructions")
    task["attempt_index_ref"] = contract_data(DocumentRef, task["attempt_index_ref"])
    nonempty_text(task["stop_reason"], "stop_reason")
    unique_ids(task["instructions"], "instructions", nonempty=True)
    task["workspace"], task["output_state_ref"] = validate_workspace_binding(
        task["workspace"], task["output_state_ref"], context["source"])
    # The stage's initial state can belong to another workspace after a genuine
    # runtime-recorded migration. Do not force it to equal the terminal workspace.
    for key, model_type in (("input_state_ref", WorkspaceStateRef),
                            ("environment", BuiltEnvironment), ("execution_log_ref", DocumentRef)):
        if task[key] is not None:
            task[key] = contract_data(model_type, task[key])
    if task["execution_status"] not in {"completed", "failed", "timed_out", "cancelled", "blocked"}:
        raise ValueError("Unknown stage execution_status.")
    task["repository_states"] = [contract_data(RepositoryExecutionState, item)
                                 for item in task.get("repository_states", [])]
    if env_build_result is not None:
        from types import SimpleNamespace
        from .repository_reproduction import _fixed_rows, _anchor
        terminal = SimpleNamespace(**task)
        terminal.repository_states = [RepositoryExecutionState.model_validate(item) for item in task["repository_states"]]
        for field, model in (("workspace", WorkspaceRef), ("input_state_ref", WorkspaceStateRef),
                             ("output_state_ref", WorkspaceStateRef), ("environment", BuiltEnvironment)):
            setattr(terminal, field, None if task[field] is None else model.model_validate(task[field]))
        rows, _ = _fixed_rows(terminal.repository_states, normalize_environment(env_build_result),
                             ReproductionContext.model_validate(context), final=True)
        if rows:
            _anchor(terminal, rows, ReproductionContext.model_validate(context))
    records = [contract_data(ReproductionAttemptRecord, item) for item in attempt_records]
    if env_build_result is not None:
        validate_terminal_repository_states(terminal.repository_states, normalize_environment(env_build_result),
            ReproductionContext.model_validate(context),
            attempt_records=[ReproductionAttemptRecord.model_validate(item) for item in records])
    if len(records) != history["budget"]["attempts_started"]:
        raise ValueError("attempt_records must include every started attempt, not trimmed history.")
    seen: set[str] = set()
    for index, record in enumerate(records, start=1):
        match_bindings(record, {"stage_input_id": fixed["stage_input_id"],
                        "reproduction_id": fixed["reproduction_id"],
                        "attempt_index": index}, "attempt_records")
        if record["attempt_id"] in seen:
            raise ValueError("attempt_records contains a duplicate attempt_id.")
        seen.add(record["attempt_id"])
    indexed = {record["attempt_id"]: record for record in records}
    retained = [*history["history"], *([] if history["latest"] is None else [history["latest"]])]
    for record in retained:
        require(indexed.get(record["attempt_id"]) == record, "attempt_records",
                "complete finalisation index disagrees with the retained history record")
    catalog = snapshot_payload(record_catalog, "record_catalog")
    return task, records, catalog



def _under(path: str, parent: str) -> bool:
    return path == parent or path.startswith(parent + "/")


def _path(value: str, label: str, issues: list[ManifestIssue], *, root: bool = False) -> None:
    if root and value == ".":
        return
    parts = value.split("/")
    if (not value or value.startswith("/") or "\\" in value or "\x00" in value
            or re.match(r"^[A-Za-z]:", value) or any(p in ("", ".", "..") for p in parts)):
        issues.append(ManifestIssue("path.invalid", label, "Expected a canonical relative POSIX path."))
    if any(p.casefold() == ".git" for p in parts):
        issues.append(ManifestIssue("path.git_metadata", label, "Material/deletion paths cannot target .git metadata."))


def _unique(paths: Sequence[str], label: str, issues: list[ManifestIssue]) -> None:
    seen: set[str] = set()
    for index, value in enumerate(paths):
        _path(value, f"{label}/{index}", issues)
        if value in seen:
            issues.append(ManifestIssue("path.duplicate", f"{label}/{index}", value))
        seen.add(value)


def validate_directory_semantics(manifest: DirectoryManifest) -> list[ManifestIssue]:
    issues: list[ManifestIssue] = []
    _path(manifest.root_path, "/root_path", issues, root=True)
    _unique([e.path for e in manifest.entries], "/entries", issues)
    _unique(list(manifest.omitted_paths), "/omitted_paths", issues)
    entries = {e.path: e for e in manifest.entries}
    for index, entry in enumerate(manifest.entries):
        label = f"/entries/{index}"
        if entry.kind == "file":
            if entry.content_ref is None or entry.symlink_target is not None:
                issues.append(ManifestIssue("entry.file_fields", label, "A file requires content_ref and no symlink_target."))
        elif entry.kind == "directory":
            if entry.content_ref is not None or entry.symlink_target is not None:
                issues.append(ManifestIssue("entry.directory_fields", label, "A directory has no content_ref or symlink_target."))
        elif entry.content_ref is not None or entry.mode is not None or entry.symlink_target is None:
            issues.append(ManifestIssue("entry.symlink_fields", label, "A symlink requires only its literal target, with no content_ref/mode."))
        if entry.symlink_target is not None and "\x00" in entry.symlink_target:
            issues.append(ManifestIssue("entry.symlink_nul", label, "A link target cannot contain NUL."))
        if entry.kind != "symlink" and entry.mode is None and not manifest.capture_gaps:
            issues.append(ManifestIssue("entry.mode_gap", label, "Uncaptured permissions require a capture gap."))
        components = entry.path.split("/")
        for length in range(1, len(components)):
            ancestor = entries.get("/".join(components[:length]))
            if ancestor is not None and ancestor.kind != "directory":
                issues.append(ManifestIssue("entry.ancestor_conflict", label, ancestor.path))
        for omitted in manifest.omitted_paths:
            if _under(entry.path, omitted) or (entry.kind != "directory" and _under(omitted, entry.path)):
                issues.append(ManifestIssue("entry.omission_conflict", label, omitted))
    if manifest.omitted_paths and not manifest.capture_gaps:
        issues.append(ManifestIssue("directory.omission_gap", "/capture_gaps", "Summarise the scope/impact of omitted material."))
    return issues


def validate_state_semantics(
    manifest: WorkspaceStateManifest, *, workspace: WorkspaceRef,
    state_ref: WorkspaceStateRef, files: DirectoryManifest | None = None,
    required_extra_paths: Sequence[str] = (),
) -> list[ManifestIssue]:
    """Check one state; required_extra_paths is a runtime-supplied material requirement.

    It is not inferred from model prose, ignored status or a successful exit code.
    These paths must be directly saved file/symlink entries; tracked code is
    represented by Git and must not be passed as an extra-material requirement.
    """
    issues: list[ManifestIssue] = []
    if manifest.workspace_id != workspace.workspace_id or manifest.workspace_id != state_ref.workspace_id:
        issues.append(ManifestIssue("state.workspace_mismatch", "/workspace_id", "Manifest, ref and registered workspace disagree."))
    if manifest.state_id != state_ref.state_id:
        issues.append(ManifestIssue("state.id_mismatch", "/state_id", "Manifest and ref disagree."))
    if (manifest.files_manifest_ref is None) != (files is None):
        issues.append(ManifestIssue("state.files_binding", "/files_manifest_ref", "Supply exactly the referenced directory manifest."))
    if files is not None:
        issues.extend(validate_directory_semantics(files))
        if files.root_path != ".":
            issues.append(ManifestIssue("state.files_root", "/files_manifest_ref", "State material paths must be workspace relative (root_path='.')."))
        if files.capture_gaps and not manifest.capture_gaps:
            issues.append(ManifestIssue("state.files_gap", "/capture_gaps", "Retain the referenced directory capture limitations."))
    saved = {e.path: e for e in files.entries} if files is not None else {}
    omissions = files.omitted_paths if files is not None else {}
    _unique(required_extra_paths, "/required_extra_paths", issues)
    for required in required_extra_paths:
        if required not in saved or saved[required].kind == "directory":
            issues.append(ManifestIssue("state.required_material", "/files_manifest_ref", f"Required material is not saved: {required}"))

    git = manifest.git
    current_extra: set[str] = set()
    tracked_deleted: set[str] = set()
    if git is None:
        if not manifest.capture_gaps:
            issues.append(ManifestIssue("git.missing_gap", "/git", "Missing Git capture needs an explicit gap."))
    else:
        _path(git.repo_path, "/git/repo_path", issues)
        if git.tracked_changes in ("clean", "unknown") and git.diff_ref is not None:
            issues.append(ManifestIssue("git.patch_status", "/git/diff_ref", "Only modified tracked content has an applicable patch."))
        if (git.tracked_changes == "unknown" or (git.tracked_changes == "modified" and git.diff_ref is None)) and not manifest.capture_gaps:
            issues.append(ManifestIssue("git.patch_gap", "/capture_gaps", "Missing/unknown tracked differences need an explicit gap."))
        history = git.history
        if history is None:
            if not manifest.capture_gaps:
                issues.append(ManifestIssue("git.history_gap", "/git/history", "Missing object history needs an explicit gap."))
        elif history.kind == "repository":
            if history.repository_ref is None or history.retained_ref is None or history.bundle_ref is not None:
                issues.append(ManifestIssue("git.repository_fields", "/git/history", "Repository history requires repository_ref and retained_ref only."))
            elif (not history.retained_ref.startswith("refs/") or history.retained_ref.endswith(("/", "."))
                  or any(not p or p.endswith(".lock") for p in history.retained_ref.split("/"))
                  or re.search(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{", history.retained_ref)):
                issues.append(ManifestIssue("git.retained_ref", "/git/history/retained_ref", "Expected a full fixed Git ref; runtime must also check its target/retention."))
        elif history.bundle_ref is None or history.repository_ref is not None or history.retained_ref is not None:
            issues.append(ManifestIssue("git.bundle_fields", "/git/history", "Bundle history requires only bundle_ref."))

        inventory = git.file_inventory
        if inventory is None:
            if not manifest.capture_gaps:
                issues.append(ManifestIssue("inventory.missing_gap", "/git/file_inventory", "Missing classification is not an empty inventory."))
        else:
            for field in ("untracked_paths", "ignored_paths", "deleted_tracked_paths"):
                _unique(getattr(inventory, field), f"/git/file_inventory/{field}", issues)
            if set(inventory.untracked_paths) & set(inventory.ignored_paths):
                issues.append(ManifestIssue("inventory.class_overlap", "/git/file_inventory", "Nonignored untracked and ignored paths must be disjoint."))
            if inventory.status == "complete":
                if inventory.capture_gaps:
                    issues.append(ManifestIssue("inventory.complete_gap", "/git/file_inventory", "A complete scan cannot have unresolved scan gaps."))
            elif not inventory.capture_gaps or not manifest.capture_gaps:
                issues.append(ManifestIssue("inventory.partial_gap", "/git/file_inventory", "Partial/unknown capture needs local and state gaps."))
            if inventory.status == "unknown" and (inventory.untracked_paths or inventory.ignored_paths or inventory.deleted_tracked_paths or inventory.ignore_sources):
                issues.append(ManifestIssue("inventory.unknown_data", "/git/file_inventory", "Use partial for any reliably captured classification."))
            if inventory.status != "unknown" and inventory.evidence_ref is None:
                issues.append(ManifestIssue("inventory.evidence", "/git/file_inventory/evidence_ref", "Observed classification requires runtime evidence."))
            if inventory.deleted_tracked_paths and git.tracked_changes == "clean":
                issues.append(ManifestIssue("inventory.deleted_clean", "/git/tracked_changes", "HEAD-relative tracked deletions imply modified content."))
            seen_rules: set[tuple[str, str]] = set()
            for index, source in enumerate(inventory.ignore_sources):
                label = f"/git/file_inventory/ignore_sources/{index}"
                key = (source.kind, source.location)
                if key in seen_rules:
                    issues.append(ManifestIssue("ignore.duplicate", label, "Duplicate rule source."))
                seen_rules.add(key)
                if source.kind == "gitignore":
                    _path(source.location, label + "/location", issues)
                    if source.location.split("/")[-1] != ".gitignore":
                        issues.append(ManifestIssue("ignore.filename", label, "gitignore sources must identify a .gitignore file."))
                    captured = saved.get(git.repo_path + "/" + source.location)
                    if captured is not None and (captured.kind != "file" or captured.content_ref is None or captured.content_ref.sha256 != source.content_ref.sha256):
                        issues.append(ManifestIssue("ignore.version", label, "Rule bytes disagree with the separately captured file version."))
            current_extra = {git.repo_path + "/" + p for p in [*inventory.untracked_paths, *inventory.ignored_paths]}
            tracked_deleted = {git.repo_path + "/" + p for p in inventory.deleted_tracked_paths}
            for path in sorted(current_extra):
                preserved = path in saved and saved[path].kind != "directory"
                omitted = any(_under(path, parent) for parent in omissions)
                if not preserved and not omitted:
                    if files is not None or not manifest.capture_gaps:
                        issues.append(ManifestIssue("inventory.unaccounted", "/files_manifest_ref", f"Save or explicitly explain omission: {path}"))

    _unique([d.path for d in manifest.deleted_paths], "/deleted_paths", issues)
    for index, deleted in enumerate(manifest.deleted_paths):
        label = f"/deleted_paths/{index}"
        previous = deleted.previous_state_ref
        if (previous.workspace_id, previous.state_id) == (manifest.workspace_id, manifest.state_id):
            issues.append(ManifestIssue("deletion.self_reference", label, "Deletion must refer to an earlier saved state."))
        if previous.workspace_id != workspace.workspace_id and previous != workspace.parent_state_ref:
            issues.append(ManifestIssue("deletion.unrelated_workspace", label, "Cross-workspace basis must be the registered creation parent state."))
        if deleted.path in tracked_deleted:
            issues.append(ManifestIssue("deletion.tracked_duplicate", label, "Tracked deletions belong to the Git patch/inventory."))
        if any(_under(p, deleted.path) for p in current_extra):
            issues.append(ManifestIssue("deletion.still_present", label, "Inventory still observes this path or its children."))
        for entry in saved.values():
            if _under(entry.path, deleted.path) or (entry.kind != "directory" and _under(deleted.path, entry.path)):
                issues.append(ManifestIssue("deletion.saved_conflict", label, entry.path))
        if any(_under(p, deleted.path) or _under(deleted.path, p) for p in omissions):
            issues.append(ManifestIssue("deletion.omission_conflict", label, "Omission is not evidence of deletion."))
        if any(other.path != deleted.path and _under(deleted.path, other.path) for other in manifest.deleted_paths):
            issues.append(ManifestIssue("deletion.ancestor_duplicate", label, "Parent deletion already covers this path."))
    return issues
