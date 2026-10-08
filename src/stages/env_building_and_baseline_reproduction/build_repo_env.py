"""One bounded static inspection followed by one workspace environment build.

Stage owns ordering, fixed references, persistence and failure reporting. The two
existing agents own environment reasoning; semantic rules stay in validation.
No scientific reproduction runs and no environment-ready verdict is inferred
from a successful agent process.

Runtime state/command capture is an explicit caller-supplied facility. An agent
conversation is not an experiment execution log; a commit is not a state capture.
Without recording facilities, nullable references stay null and readiness cannot
be ready. Partial changes and raw outputs survive failures for later diagnosis.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from pathlib import Path
import time
from typing import Any, Literal

from src.agents import env_building_and_baseline_reproduction as agents
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import snapshot_payload, strict_json_loads
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    DocumentReader, make_build_output_check, make_manifest_output_check, make_output_validator,
    prepare_build_call, prepare_inspection_call, prepare_environment_verification,
    read_verified, validate_environment_scope, validate_environment_verification,
    validate_environment_workspace, validate_reproduction_context_projection, validate_workspace_state,
)
from src.integrations import git
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl, CodexRunError
from .collection import PROJECT_ROOT, PreparedBaselineReproductionInput, make_inspection_request
from .create_workspace import CreatedWorkspace
from .stage_records import absolute_path, local_reader, reject_escaping_links, require_separate, workspace_writer, write_json


@dataclass(frozen=True)
class EnvironmentAgentOptions:
    """Already-resolved call settings; stage does not load config."""
    timeout_s: float
    model: str | None = "gpt-6-sol"
    reasoning_effort: agents.ReasoningEffort | None = None  # Use role default.
    web_search: agents.WebSearch = "disabled"
    profile: str | None = None
    codex_bin: str = "codex"
    env: Mapping[str, str] | None = field(default=None, repr=False)

    def arguments(self, role: str) -> dict[str, Any]:
        if (isinstance(self.timeout_s, bool) or not isinstance(self.timeout_s, (int, float))
                or not math.isfinite(self.timeout_s) or self.timeout_s <= 0):
            raise ValueError("Agent timeout_s must be finite and positive.")
        return dict(timeout_s=self.timeout_s, model=self.model,
                    reasoning_effort=self.reasoning_effort or agents.DEFAULT_AGENT_REASONING_EFFORT[role],
                    web_search=self.web_search, profile=self.profile, codex_bin=self.codex_bin,
                    env=None if self.env is None else dict(self.env))


@dataclass(frozen=True)
class RepositoryEnvironmentRun:
    """Stage outcome; completed means valid returns, not an environment verdict."""
    status: Literal["completed", "failed", "timed_out", "cancelled", "blocked"]
    workspace: WorkspaceRef
    context_ref: DocumentRef
    inspection_result: EnvInspectionResult | None
    inspection_ref: DocumentRef | None
    env_build_result: EnvBuildResult | None
    env_build_ref: DocumentRef | None
    record_ref: DocumentRef
    run_dir: Path


def _runtime_context(extra: Mapping[str, Any], *, snapshot: Path, root: Path, repo: Path, writable: bool) -> dict[str, Any]:
    context = snapshot_payload(extra, "runtime_context")
    fixed = dict(snapshot_root=str(snapshot), workspace_root=str(root), repository_path=str(repo))
    for key, value in fixed.items():
        if key in context and context[key] != value:
            raise ValueError(f"runtime_context cannot change fixed {key}.")
    context.update(fixed)
    context["stage_writable_workspace"] = str(root) if writable else None
    context["stage_recording_boundary"] = (
        "Stage saves call inputs/results and raw Codex files outside the workspace. "
        "They are not command receipts or WorkspaceStateManifests. Use only actual "
        "capture interfaces supplied here; if absent, record missing state/log facts "
        "and null references. Never manufacture them. Do not detach writers."
    )
    return context


def build_repo_env(
    prepared: PreparedBaselineReproductionInput, created: CreatedWorkspace, *,
    run_dir: str | Path, inspection_input_id: str, build_input_id: str,
    build_id: str, id_namespace: str,
    inspection_options: EnvironmentAgentOptions, build_options: EnvironmentAgentOptions,
    verification_requirements: Sequence[Mapping[str, Any]],
    runtime_context: Mapping[str, Any],
    inspection_runtime_context: Mapping[str, Any] | None = None,
    input_state_ref: WorkspaceStateRef | None = None,
    read_document: DocumentReader | None = None,
    inspection_output_check: Callable[[EnvInspectionResult], None] | None = None,
    build_output_check: Callable[[EnvBuildResult], None] | None = None,
    run_control: CodexRunControl | None = None,
    project_root: str | Path = PROJECT_ROOT,
) -> RepositoryEnvironmentRun:
    """Inspect the discovery snapshot, then build in the fork-backed workspace.

    New run_dir/build_id/namespace per call. No hidden retries or config reads.
    Partial/blocked inspections may inform a bounded build; missing snapshots or
    invalid inspections stop before the writable call. Call timeouts are explicit.
    Runtime must enforce resource/network constraints; JSON does not enforce them.

    verification_requirements uses rows documented by prepare_environment_verification.
    The local reader permits this run and workspace. read_document additionally
    resolves explicitly authorized external/older records. All result DocumentRefs
    and state manifests are byte-verified. Additional output checks must be
    read-only/repeatable and may enforce live state, isolation and evidence coverage.
    An input_state_ref proves a saved record, not its match to live files; runtime
    must establish that match. No automatic cleanup, reset or retry follows failure.
    """
    prepared = deepcopy(prepared)
    created = deepcopy(created)
    inspection_args = inspection_options.arguments("inspect_environment")
    build_args = build_options.arguments("build_environment")
    for label, value in (("inspection_input_id", inspection_input_id), ("build_input_id", build_input_id),
                         ("build_id", build_id), ("id_namespace", id_namespace)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be nonempty.")
    scope = prepared.inspection_scope.model_copy(deep=True)
    validate_environment_scope(scope, prepared.reproduction_context, prepared.fixed_parameters)
    validate_reproduction_context_projection(prepared.reproduction_context, report=prepared.source_report,
        report_ref=prepared.reproduction_context.source.report_ref, sequence_ids=scope.sequence_ids)
    workspace = WorkspaceRef.model_validate(created.workspace.model_dump(mode="json"))
    validate_environment_workspace(scope, workspace)
    root = absolute_path(workspace.workspace_ref, "workspace_ref")
    repo = absolute_path(created.repository_path, "repository_path")
    snapshot = absolute_path(prepared.source_materials["source_access"]["local_path"], "snapshot location")
    logs = absolute_path(run_dir, "run_dir")
    project = absolute_path(project_root, "project_root")
    for left, right, label in ((root, snapshot, "Workspace/source"), (root, project, "Workspace/factory"),
                               (logs, root, "Records/workspace"), (logs, snapshot, "Records/source")):
        require_separate(left, right, label)
    if repo != root / "repo" or not repo.is_dir() or (root / "repo").is_symlink():
        raise ValueError("Created repository must be the real workspace repo/ directory.")
    if Path(run_dir).expanduser().exists() or Path(run_dir).expanduser().is_symlink():
        raise FileExistsError(f"A new run_dir is required: {run_dir}")
    provenance_reader = local_reader(Path(created.workspace_ref.ref).parent, Path(created.creation_record_ref.ref).parent)
    saved_workspace = WorkspaceRef.model_validate(strict_json_loads(read_verified(created.workspace_ref, provenance_reader)))
    creation = strict_json_loads(read_verified(created.creation_record_ref, provenance_reader))
    if (saved_workspace != workspace or creation.get("status") != "completed"
            or creation.get("workspace_ref") != created.workspace_ref.model_dump(mode="json")
            or creation.get("checked_out_commit") != workspace.source_commit_sha
            or creation.get("repository_path") != str(repo)
            or creation.get("fork_repository", {}).get("clone_url") != created.fork_url
            or creation.get("source_repository", {}).get("clone_url") != created.upstream_url):
        raise ValueError("CreatedWorkspace differs from saved creation records.")
    policy = prepare_environment_verification(verification_requirements, sequence_ids=scope.sequence_ids)
    inspection_access = _runtime_context(inspection_runtime_context or {}, snapshot=snapshot,
                                         root=snapshot, repo=snapshot, writable=False)
    build_access = _runtime_context(runtime_context, snapshot=snapshot, root=root, repo=repo, writable=True)
    initial_state = None if input_state_ref is None else WorkspaceStateRef.model_validate(input_state_ref.model_dump(mode="json"))
    read_local = local_reader(logs, root)

    def reader(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        if path.is_absolute():
            resolved = path.resolve()
            if any(resolved == parent or parent in resolved.parents for parent in (logs, root)):
                return read_local(reference)
        if read_document is not None:
            return read_document(reference)
        raise ValueError(f"Document is outside registered record roots: {reference.ref}")

    inspect_request = make_inspection_request(prepared, input_id=inspection_input_id, id_namespace=id_namespace + ":inspect")
    inspect_request, inspection_bindings = prepare_inspection_call(inspect_request)

    with workspace_writer(root):
        if initial_state is not None:
            validate_workspace_state(initial_state, workspace=workspace, read_document=reader)
        for remote, expected in (("origin", created.fork_url), ("upstream", created.upstream_url)):
            if git.run_git(["remote", "get-url", remote], cwd=repo).stdout.strip() != expected:
                raise ValueError(f"Workspace {remote} differs from the saved fork/source binding.")
        reject_escaping_links(repo)
        logs.mkdir(parents=True)
        started = time.monotonic()
        context_ref = write_json(logs / "reproduction_context.json", prepared.reproduction_context)
        write_json(logs / "input.json", dict(
            fixed_parameters=prepared.fixed_parameters, context_ref=context_ref,
            workspace=workspace, creation_record_ref=created.creation_record_ref,
            input_state_ref=initial_state, verification_requirements=policy,
            inspection_settings={k: v for k, v in inspection_args.items() if k != "env"},
            build_settings={k: v for k, v in build_args.items() if k != "env"},
        ))
        inspection = result = None
        inspection_ref = result_ref = None
        error = None
        status = "failed"
        step = "inspect_environment"
        try:
            if not snapshot.is_dir():
                status = "blocked"
                raise FileNotFoundError(f"Discovery snapshot unavailable: {snapshot}")
            write_json(logs / "inspection_input.json", dict(request=inspect_request, runtime_context=inspection_access))
            candidate = agents.inspect_environment(
                request=snapshot_payload(inspect_request, "inspection_request"),
                runtime_context=inspection_access, workspace=snapshot, run_dir=logs / "inspection_agent",
                run_control=run_control, output_check=inspection_output_check, **inspection_args,
            )
            write_json(logs / "inspection_candidate.json", candidate)
            inspection = make_output_validator(EnvInspectionResult, inspection_bindings,
                output_check=inspection_output_check)(candidate.model_dump_json())
            inspection_ref = write_json(logs / "inspection_result.json", inspection)
            step = "build_environment"
            request = dict(input_id=build_input_id, build_id=build_id, inspection_ref=inspection_ref,
                workspace=workspace, input_state_ref=initial_state, id_namespace=id_namespace + ":build",
                fixed_parameters=prepared.fixed_parameters, context_ref=context_ref,
                reproduction_context=prepared.reproduction_context, source_materials=prepared.source_materials,
                preparation_gaps=prepared.preparation_gaps, verification_requirements=policy)
            request, _, bindings = prepare_build_call(inspection, request)

            def check_build(candidate: EnvBuildResult) -> None:
                validate_environment_verification(candidate, policy)
                if build_output_check is not None:
                    build_output_check(candidate)

            material_check = make_manifest_output_check(read_document=reader,
                workspaces={workspace.workspace_id: workspace}, output_check=check_build)
            check = make_build_output_check(inspection, output_check=material_check)
            write_json(logs / "build_input.json", dict(request=request, runtime_context=build_access))
            candidate = agents.build_environment(
                inspection_result=inspection.model_copy(deep=True), request=snapshot_payload(request, "build_request"),
                runtime_context=build_access, workspace=root, run_dir=logs / "build_agent",
                run_control=run_control, output_check=material_check, **build_args,
            )
            write_json(logs / "build_candidate.json", candidate)
            result = make_output_validator(EnvBuildResult, bindings, output_check=check)(candidate.model_dump_json())
            result_ref = write_json(logs / "env_build_result.json", result)
            status = "completed"
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit, CodexRunCancelled)):
                status = "cancelled"
            elif isinstance(exc, CodexRunError) and exc.kind == "cancelled":
                status = "cancelled"
            elif isinstance(exc, TimeoutError) or isinstance(exc, CodexRunError) and exc.kind in {"timeout", "timed_out"}:
                status = "timed_out"
            elif status != "blocked":
                status = "failed"
            error = dict(step=step, kind=getattr(exc, "kind", type(exc).__name__), message=str(exc),
                         attempt_dir=str(exc.attempt_dir) if isinstance(exc, CodexRunError) else None)
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
        finally:
            record_ref = write_json(logs / "run.json", dict(
                status=status, error=error, workspace=workspace, context_ref=context_ref,
                inspection_ref=inspection_ref, env_build_ref=result_ref,
                elapsed_s=time.monotonic() - started, finished_at=datetime.now(timezone.utc).isoformat(),
                agent_run_directories=dict(inspection=str(logs / "inspection_agent"), build=str(logs / "build_agent")),
                readiness=None if result is None else [item.model_dump(mode="json") for item in result.readiness],
                note="Orchestration completion is not environment readiness or scientific reproduction. "
                     "Preserve partial changes after failure; reconcile live writers before retry.",
            ))
        return RepositoryEnvironmentRun(status=status, workspace=workspace, context_ref=context_ref,
            inspection_result=inspection, inspection_ref=inspection_ref, env_build_result=result,
            env_build_ref=result_ref, record_ref=record_ref, run_dir=logs)


__all__ = ["EnvironmentAgentOptions", "RepositoryEnvironmentRun", "build_repo_env"]
