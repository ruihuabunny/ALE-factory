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

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import subprocess
import time
from typing import Any, Literal, cast

from src.agents import env_building_and_baseline_reproduction as agents
from src.config.baseline_options import EnvironmentAgentOptions as EnvironmentAgentOptions
from src.contracts.models.env_building_and_baseline_reproduction.env_build import (
    EnvBuildResult, RepositoryBuildRecord, WorkflowEnvBuildResult, WorkflowEnvReadinessAssessment,
)
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import (
    EnvInspectionResult, EnvRepositoryRef, RepositoryInspectionRecord,
    SequenceRepositoryBinding, WorkflowEnvInspectionResult,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkflowRef, WorkspaceRef, WorkspaceStateRef, RepositoryStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import snapshot_payload, strict_json_loads, DocumentReader
from src.contracts.validation.env_building_and_baseline_reproduction.workspace_semantics import validate_workspace
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    make_build_output_check, make_manifest_output_check, make_output_validator,
    prepare_build_call, prepare_inspection_call, prepare_environment_verification,
    read_verified, validate_environment_scope, validate_environment_verification,
    validate_environment_workspace, validate_reproduction_context_projection, validate_workspace_state,
    make_workflow_build_output_check, validate_workflow_environment_documents,
    validate_repository_state_references,
)
from src.integrations import git
from src.sandbox.runner import SandboxCleanupError
from .sandbox_execution import WorkflowSandbox, call_agent
from .agent_boundary import AgentBoundaryStartHook, AgentBoundaryHook, AgentBoundaryCaptureError
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl, CodexRunError
from .baseline_collection import (PROJECT_ROOT, PreparedBaselineReproductionInput, make_inspection_request,
    environment_fixed_parameters, repository_snapshot_roots)
from .create_workspace import CreatedWorkspace, PAPER_DIRECTORY
from .stage_records import (
    WorkspaceAccess, WorkspaceSession, absolute_path, local_reader,
    reject_escaping_links, repository_access, require_separate,
    workspace_exclusive, workspace_session, write_json,
)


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


@dataclass(frozen=True, kw_only=True)
class RepositoryEnvironmentRequest:
    prepared: PreparedBaselineReproductionInput
    created: CreatedWorkspace
    inspection_input_id: str
    build_input_id: str
    build_id: str
    id_namespace: str
    verification_requirements: Sequence[Mapping[str, Any]]
    runtime_context: Mapping[str, Any]
    environment_id: str | None = None
    inspection_runtime_context: Mapping[str, Any] | None = None
    input_state_ref: RepositoryStateRef | None = None


@dataclass(frozen=True)
class WorkflowEnvironmentRun:
    status: Literal["completed", "failed", "timed_out", "cancelled", "blocked"]
    inspection_result: WorkflowEnvInspectionResult
    inspection_ref: DocumentRef
    env_build_result: WorkflowEnvBuildResult
    env_build_ref: DocumentRef
    repository_runs: tuple[RepositoryEnvironmentRun, ...]
    failures: tuple[dict[str, Any], ...]
    record_ref: DocumentRef
    run_dir: Path


@contextmanager
def _environment_access(
    workspace: WorkspaceRef, *, run_dir: Path, session: WorkspaceSession | None,
    access: WorkspaceAccess | None, timeout_s: float, repo_id: str | None = None,
) -> Iterator[WorkspaceAccess]:
    """Borrow checked access or acquire it in ownership -> workspace -> repo order.

    A standalone call retains exclusive access for its existing capture hooks.
    A repo worker in a caller-owned session takes only its own repo write lock.
    The workflow state chain (repo_id=None) always needs exclusive access.
    """
    if session is not None and access is not None:
        raise ValueError("Supply session or access, not both.")
    if access is not None and not isinstance(access, WorkspaceAccess):
        raise TypeError("access must be a live WorkspaceAccess.")
    if (isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float))
            or not math.isfinite(timeout_s) or timeout_s < 0):
        raise ValueError("lock_timeout_s must be finite and nonnegative.")
    with ExitStack() as stack:
        if access is None:
            standalone = session is None
            owner_session = session if session is not None else stack.enter_context(
                workspace_session(workspace, run_id=str(run_dir), timeout_s=timeout_s))
            access = stack.enter_context(
                workspace_exclusive(owner_session, timeout_s=timeout_s)
                if standalone or repo_id is None else
                repository_access(owner_session, write_repo_ids=[repo_id], timeout_s=timeout_s))
        access.require(workspace, write_repo_ids=() if repo_id is None else [repo_id],
                       exclusive_workspace=repo_id is None)
        yield access


def _runtime_context(extra: Mapping[str, Any], *, prepared: PreparedBaselineReproductionInput,
                     created: CreatedWorkspace, writable: bool,
                     access: WorkspaceAccess, environment_id: str | None = None, isolated: bool = False) -> dict[str, Any]:
    context = snapshot_payload(extra, "runtime_context")
    scope = prepared.inspection_scope
    snapshots = repository_snapshot_roots(prepared)
    root, repo = Path(created.workspace.workspace_ref), created.repository_path
    selected = EnvRepositoryRef.model_validate({name: getattr(scope, name) for name in EnvRepositoryRef.model_fields})
    catalog = created.workspace.repositories if writable else [selected]
    rows = [dict(repository=item.model_dump(mode="json"),
                 workspace_id=created.workspace.workspace_id if writable else None,
                 workspace_root=str(root) if writable else None, snapshot_root=str(snapshots[item.repo_id]))
            for item in catalog]
    fixed: dict[str, Any] = dict(snapshot_root=str(snapshots[scope.repo_id]), repository_runtime=rows,
                 paper_directory=str(created.paper_directory), paper_materials=list(created.paper_materials),
                 stage_workspace_access=dict(
                     read_repo_ids=sorted(access.read_repo_ids) if writable else [scope.repo_id],
                     write_repo_ids=[scope.repo_id] if writable else [],
                     whole_workspace_capture_allowed=writable and access.exclusive_workspace))
    if writable:
        if not isinstance(environment_id, str) or not environment_id.strip():
            raise ValueError("A writable build requires a stage-assigned environment_id.")
        fixed.update(environment_id=environment_id,
                     default_environment_ref=scope.repo_path + "/.venv", environment_path=str(repo / ".venv"),
                     default_python_argv_prefix=[str(repo / ".venv" / "bin" / "python")],
                     command_working_directory=str(repo), gitignore_path=str(repo / ".gitignore"))
    for key, value in fixed.items():
        if key in context and context[key] != value:
            raise ValueError(f"runtime_context cannot change fixed {key}.")
    context.update(fixed)
    context["stage_recording_boundary"] = (
        "Stage saves call inputs/results and raw Codex files outside the workspace. "
        "Stage owns Git checkpoint commits, patches and restore; do not commit, reset, switch branches or push. "
        "Git inventory classifications and extra-material lists need not remain equal across calls. "
        "They are not command receipts or WorkspaceStateManifests. Use only actual "
        "capture interfaces supplied here; if absent, record missing state/log facts "
        "and null references. Never manufacture them. Do not detach writers. "
        + ("Stage enforces this repo grant with exact RO/RW sandbox mounts. " if isolated else
           "The declared repo scope is cooperative; the CLI sandbox still covers the workspace root. ")
        + "Read live repos only within stage_workspace_access.read_repo_ids; "
        "ordinary writes stay within stage_workspace_access.write_repo_ids. "
        "Do not acquire or upgrade locks inside an agent call. "
        "When whole_workspace_capture_allowed is false, do not capture/restore a "
        "whole-workspace state. Exclusive capture permission does not grant "
        "ordinary writes outside the selected repo. Leave "
        "uncaptured state references null; the owning stage captures writable "
        "build endpoints after all writers have finished. Readonly inspection "
        "does not create a checkpoint or a new state capture."
    )
    return context


def _verify_live_repo_environment(result: EnvBuildResult, *, repo: Path, timeout_s: float,
                                  sandbox: WorkflowSandbox | None = None, access: WorkspaceAccess | None = None,
                                  git_runner: Callable[..., subprocess.CompletedProcess[bytes]] | None = None) -> dict[str, Any]:
    """Observe venv location, tracked files, ignore provenance and Python prefix.

    Standard venv Python executable symlinks are allowed. sys.prefix, rather
    than the executable's resolved inode, establishes the active venv.
    """
    def run_git(arguments: list[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
        if git_runner is None:
            return git.run_git(arguments, cwd=cwd, check=check)
        result = git_runner(cwd, arguments, allowed=(0,) if check else (0, 1))
        if check and result.returncode:
            raise ValueError("Isolated repository Git check failed.")
        return subprocess.CompletedProcess(result.args, result.returncode,
            result.stdout.decode("utf-8"), result.stderr.decode("utf-8"))
    if run_git(["ls-files", "-z", "--", PAPER_DIRECTORY], cwd=repo).stdout:
        raise ValueError("Downloaded paper materials contain Git-tracked files.")
    papers_ignore = run_git(["check-ignore", "-v", "--no-index", "--", f"{PAPER_DIRECTORY}/__ale_ignore_probe__"],
                               cwd=repo, check=False)
    if (papers_ignore.returncode != 0 or not papers_ignore.stdout.startswith(".gitignore:")
            or papers_ignore.stdout.split("\t", 1)[0].rsplit(":", 1)[-1].startswith("!")):
        raise ValueError("The repo root .gitignore must exclude the downloaded paper directory.")
    target = repo / ".venv"
    expects_venv = result.environment is not None and "venv" in {m.casefold() for m in result.environment.managers}
    if target.is_symlink():
        raise ValueError("The repo .venv cannot link to another environment.")
    if not target.exists() and not expects_venv:
        return {"venv_present": False, "verification": "No venv was recorded or found."}
    if not target.is_dir():
        raise ValueError("Recorded repo venv is not an available directory.")
    if run_git(["ls-files", "-z", "--", ".venv"], cwd=repo).stdout:
        raise ValueError("repo/.venv contains Git-tracked files.")
    ignored = run_git(["check-ignore", "-v", "--no-index", "--", ".venv/__ale_ignore_probe__"],
                          cwd=repo, check=False)
    if (ignored.returncode != 0 or not ignored.stdout.startswith(".gitignore:")
            or ignored.stdout.split("\t", 1)[0].rsplit(":", 1)[-1].startswith("!")):
        raise ValueError("The repo root .gitignore must exclude /.venv/.")
    observed: dict[str, Any] = dict(venv_present=True, environment_path=str(target), tracked_venv_files=False,
                    gitignore_match=ignored.stdout.strip(), python_prefixes=[])
    if result.environment is not None:
        for runtime in result.environment.runtimes:
            executable = Path(runtime.argv_prefix[0])
            python = (re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", runtime.name, re.I)
                      or re.fullmatch(r"python(?:\d+(?:\.\d+)*)?(?:\.exe)?", executable.name, re.I))
            if python:
                if executable.parent not in {target / "bin", target / "Scripts"}:
                    raise ValueError("Recorded Python must belong to this repo/.venv, not the factory or another repo.")
                # Query the interpreter itself; optional entrypoint arguments
                # must not replace this stage-owned probe with arbitrary code.
                probe_argv = [str(executable), "-I", "-c", "import json,sys; print(json.dumps({'prefix':sys.prefix}))"]
                if sandbox is not None:
                    if access is None:
                        raise ValueError("Sandbox environment probe requires live stage access.")
                    observed.setdefault("pending_python_names", []).append(executable.name)
                    continue
                probe = subprocess.run(probe_argv,
                    cwd=repo, check=True, shell=False, capture_output=True, text=True, timeout=timeout_s)
                prefix = Path(strict_json_loads(probe.stdout)["prefix"]).resolve()
                if prefix != target.resolve():
                    raise ValueError("Recorded Python starts a different repo/factory environment.")
                observed["python_prefixes"].append(dict(argv_prefix=runtime.argv_prefix, probe_argv=probe_argv,
                                                       returncode=probe.returncode, prefix=str(prefix)))
    return observed


def build_repo_env(
    prepared: PreparedBaselineReproductionInput, created: CreatedWorkspace, *,
    run_dir: str | Path, inspection_input_id: str, build_input_id: str,
    build_id: str, id_namespace: str,
    inspection_options: EnvironmentAgentOptions, build_options: EnvironmentAgentOptions,
    verification_requirements: Sequence[Mapping[str, Any]],
    runtime_context: Mapping[str, Any],
    environment_id: str | None = None,
    inspection_runtime_context: Mapping[str, Any] | None = None,
    input_state_ref: RepositoryStateRef | None = None,
    read_document: DocumentReader | None = None,
    inspection_output_check: Callable[[EnvInspectionResult], None] | None = None,
    build_output_check: Callable[[EnvBuildResult], None] | None = None,
    run_control: CodexRunControl | None = None,
    project_root: str | Path = PROJECT_ROOT,
    session: WorkspaceSession | None = None, access: WorkspaceAccess | None = None,
    lock_timeout_s: float = 0.0,
    sandbox: WorkflowSandbox | None = None,
    after_agent_call: AgentBoundaryHook | None = None,
    before_agent_call: AgentBoundaryStartHook | None = None,
) -> RepositoryEnvironmentRun:
    """Inspect the discovery snapshot, then build in the fork-backed workspace.

    New run_dir/build_id/namespace per call. No hidden retries or config reads.
    environment_id binds the repo environment, not this build attempt. When
    omitted, stage allocates a stable identity from workspace_id and repo_id.
    Reuse it for repairs of that environment; state references record versions.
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
    Workspace/root remains the agent CLI sandbox root. Runtime explicitly binds
    commands to scope.repo_path and Python to that repo/.venv/bin/python. Result venvs
    must be local, ignored by repo/.gitignore, untracked, and use that venv prefix.

    Supply either session or access. A caller-owned session permits independent
    repo workers; a supplied access must cover this repo for writing. Neither is
    reacquired/closed by this call. Join workers before closing the session.
    Locks coordinate cooperative callers, not OS write permissions. A repo-only
    access cannot authorise new whole-workspace captures; use exclusive access
    for capture-capable calls. Standalone calls retain that exclusive behaviour.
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
    validate_environment_scope(scope, prepared.reproduction_context, environment_fixed_parameters(prepared))
    validate_reproduction_context_projection(prepared.reproduction_context, report=prepared.source_report,
        report_ref=prepared.reproduction_context.source.report_ref,
        sequence_ids=[seq.sequence_id for seq in prepared.reproduction_context.sequences])
    workspace = WorkspaceRef.model_validate(created.workspace.model_dump(mode="json"))
    if environment_id is None:
        environment_id = f"{workspace.workspace_id}:environment:{scope.repo_id}"
    if not isinstance(environment_id, str) or not environment_id.strip():
        raise ValueError("environment_id must be nonempty.")
    validate_environment_workspace(scope, workspace)
    validate_workspace(workspace, workflow=prepared.reproduction_context.workflow,
                       repositories=prepared.reproduction_context.repositories)
    root = absolute_path(workspace.workspace_ref, "workspace_ref")
    repo = absolute_path(created.repository_path, "repository_path")
    snapshot = absolute_path(prepared.source_materials["source_access"]["local_path"], "snapshot location")
    project = absolute_path(project_root, "project_root")
    logs = absolute_path(run_dir, "run_dir", base=project)
    for left, right, label in ((root, snapshot, "Workspace/source"), (root, project, "Workspace/factory"),
                               (logs, root, "Records/workspace"), (logs, snapshot, "Records/source")):
        require_separate(left, right, label)
    expected_repository = EnvRepositoryRef.model_validate({name: getattr(scope, name) for name in EnvRepositoryRef.model_fields})
    if created.repository != expected_repository or repo != root / scope.repo_path:
        raise ValueError("Created repository must match the fixed workspace repo binding/path.")
    for source in repository_snapshot_roots(prepared).values():
        require_separate(root, source, "Workspace/any snapshot")
        require_separate(logs, source, "Records/any snapshot")
    if logs.exists() or logs.is_symlink():
        raise FileExistsError(f"A new run_dir is required: {run_dir}")
    provenance_reader = local_reader(Path(created.workspace_ref.ref).parent, Path(created.creation_record_ref.ref).parent)
    saved_workspace = WorkspaceRef.model_validate(strict_json_loads(read_verified(created.workspace_ref, provenance_reader)))
    creation = strict_json_loads(read_verified(created.creation_record_ref, provenance_reader))
    if (saved_workspace != workspace or creation.get("status") != "completed"
            or creation.get("workspace_ref") != created.workspace_ref.model_dump(mode="json")
            or creation.get("checked_out_commit") != scope.commit_sha
            or creation.get("repository") != expected_repository.model_dump(mode="json")
            or creation.get("repository_path") != str(repo)
            or creation.get("fork_repository", {}).get("clone_url") != created.fork_url
            or creation.get("source_repository", {}).get("clone_url") != created.upstream_url):
        raise ValueError("CreatedWorkspace differs from saved creation records.")
    if "scope" in creation and creation["scope"] != scope.model_dump(mode="json"):
        raise ValueError("Creation record belongs to another repo inspection scope.")
    policy = prepare_environment_verification(verification_requirements, sequence_ids=scope.sequence_ids)
    saved_papers = strict_json_loads(read_verified(created.paper_materials_ref, provenance_reader))
    if (creation.get("paper_materials_ref") != created.paper_materials_ref.model_dump(mode="json")
            or saved_papers != list(created.paper_materials)
            or creation.get("paper_directory") != str(created.paper_directory)):
        raise ValueError("CreatedWorkspace paper records differ from saved creation records.")
    initial_state = None if input_state_ref is None else RepositoryStateRef.model_validate(input_state_ref.model_dump(mode="json"))
    if initial_state is not None and initial_state.repo_id != scope.repo_id:
        raise ValueError("input_state_ref selects another repo.")
    read_local = local_reader(logs, root)

    def reader(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        is_local = path.is_absolute() and any(path.resolve().is_relative_to(parent) for parent in (logs, root))
        # The owning stage may retain an older Git version of this same path.
        # Consult that reader before looking at the current workspace file.
        if read_document is not None:
            try:
                return read_document(reference)
            except (ValueError, OSError):
                if not is_local:
                    raise
        if is_local:
            return read_local(reference)
        raise ValueError(f"Document is outside registered record roots: {reference.ref}")

    inspect_request = make_inspection_request(prepared, input_id=inspection_input_id, id_namespace=id_namespace + ":inspect")
    inspect_request, inspection_bindings = prepare_inspection_call(inspect_request)

    with _environment_access(workspace, run_dir=logs, session=session, access=access,
                             timeout_s=lock_timeout_s, repo_id=scope.repo_id) as held_access:
        if not repo.is_dir() or (root / scope.repo_path).resolve() != root / scope.repo_path:
            raise ValueError("Created repository must match the fixed workspace repo binding/path.")
        for paper in saved_papers:
            if paper.get("status") == "ready":
                reference = DocumentRef(ref=paper["local_path"], sha256=paper["sha256"])
                read_verified(reference, local_reader(created.paper_directory))
        inspection_access = _runtime_context(inspection_runtime_context or {}, prepared=prepared,
            created=created, writable=False, access=held_access, isolated=sandbox is not None)
        build_access = _runtime_context(runtime_context, prepared=prepared,
            created=created, writable=True, access=held_access, environment_id=environment_id, isolated=sandbox is not None)
        if initial_state is not None:
            validate_workspace_state(initial_state.workspace_state_ref, workspace=workspace, read_document=reader)
        with (sandbox.git(held_access, timeout_s=sandbox.options.git_timeout_s) if sandbox is not None else nullcontext(None)) as git_runner:
            def preflight(arguments: list[str]) -> str:
                if git_runner is None:
                    return git.run_git(arguments, cwd=repo).stdout.strip()
                response = git_runner(repo, arguments)
                if response.returncode:
                    raise ValueError("Isolated Git preflight failed.")
                return response.stdout.decode("utf-8").strip()
            for remote, expected in (("origin", created.fork_url), ("upstream", created.upstream_url)):
                if preflight(["remote", "get-url", remote]) != expected:
                    raise ValueError(f"Workspace {remote} differs from the saved fork/source binding.")
            if initial_state is None and preflight(["rev-parse", "HEAD"]) != scope.commit_sha:
                raise ValueError("A changed workspace requires an explicitly recorded input_state_ref.")
        if sandbox is None:
            reject_escaping_links(repo)
        logs.mkdir(parents=True)
        started = time.monotonic()
        context_ref = write_json(logs / "reproduction_context.json", prepared.reproduction_context, record_root=logs)
        write_json(logs / "input.json", dict(
            fixed_parameters=environment_fixed_parameters(prepared), context_ref=context_ref,
            workspace=workspace, environment_id=environment_id, creation_record_ref=created.creation_record_ref,
            input_state_ref=initial_state, verification_requirements=policy,
            inspection_settings={k: v for k, v in inspection_args.items() if k != "env"},
            build_settings={k: v for k, v in build_args.items() if k != "env"},
        ), record_root=logs)
        inspection = result = None
        inspection_ref = result_ref = None
        error = None
        status = "failed"
        step = "inspect_environment"
        try:
            if not snapshot.is_dir():
                status = "blocked"
                raise FileNotFoundError(f"Discovery snapshot unavailable: {snapshot}")
            write_json(logs / "inspection_input.json", dict(request=inspect_request, runtime_context=inspection_access), record_root=logs)
            candidate = call_agent(agents.inspect_environment, sandbox=sandbox, access=held_access, after_call=after_agent_call, before_call=before_agent_call,
                agent_role="inspect_environment",
                request=snapshot_payload(inspect_request, "inspection_request"),
                runtime_context=inspection_access, workspace=snapshot, run_dir=logs / "inspection_agent",
                run_control=run_control, output_check=inspection_output_check, **inspection_args,
            )
            write_json(logs / "inspection_candidate.json", candidate, record_root=logs)
            inspection = make_output_validator(EnvInspectionResult, inspection_bindings,
                output_check=inspection_output_check)(candidate.model_dump_json())
            inspection_ref = write_json(logs / "inspection_result.json", inspection, record_root=logs)
            step = "build_environment"
            request = dict(input_id=build_input_id, build_id=build_id, inspection_ref=inspection_ref,
                workspace=workspace, input_state_ref=initial_state, id_namespace=id_namespace + ":build",
                fixed_parameters=environment_fixed_parameters(prepared), context_ref=context_ref,
                reproduction_context=prepared.reproduction_context, source_materials=prepared.source_materials,
                preparation_gaps=prepared.preparation_gaps, verification_requirements=policy)
            request, _, bindings = prepare_build_call(inspection, request)

            def check_build(candidate: EnvBuildResult) -> None:
                # Existing immutable input records may be read under repo access.
                # A newly claimed whole-workspace capture needs the global barrier.
                if any(state is not None and state != initial_state
                       for state in (candidate.input_state_ref, candidate.output_state_ref)):
                    held_access.require(workspace, exclusive_workspace=True)
                validate_environment_verification(candidate, policy)
                if build_output_check is not None:
                    build_output_check(candidate)

            material_check = make_manifest_output_check(read_document=reader,
                workspaces={workspace.workspace_id: workspace}, output_check=check_build)
            check = make_build_output_check(inspection, environment_id=environment_id, read_document=reader,
                sequence_ids=bindings["scope"]["sequence_ids"], output_check=material_check)
            write_json(logs / "build_input.json", dict(request=request, runtime_context=build_access), record_root=logs)
            candidate = call_agent(agents.build_environment, sandbox=sandbox, access=held_access, write_repo_ids=[scope.repo_id], after_call=after_agent_call, before_call=before_agent_call,
                agent_role="build_environment",
                inspection_result=inspection.model_copy(deep=True), request=snapshot_payload(request, "build_request"),
                runtime_context=build_access, workspace=root, run_dir=logs / "build_agent",
                run_control=run_control, output_check=check, **build_args,
            )
            write_json(logs / "build_candidate.json", candidate, record_root=logs)
            result = make_output_validator(EnvBuildResult, bindings, output_check=check)(candidate.model_dump_json())
            if result.environment is not None:
                read_verified(result.environment.manifest_ref, reader)
                if result.environment.rebuild_recipe_ref is not None:
                    read_verified(result.environment.rebuild_recipe_ref, reader)
            if result.execution_log_ref is not None:
                read_verified(result.execution_log_ref, reader)
            with (sandbox.git(held_access, timeout_s=sandbox.options.git_timeout_s) if sandbox is not None else nullcontext(None)) as git_runner:
                live = _verify_live_repo_environment(result, repo=repo, timeout_s=min(build_options.timeout_s, 30),
                    git_runner=git_runner, sandbox=sandbox, access=held_access)
            if sandbox is not None:
                live["python_prefixes"] = [sandbox.probe(held_access, repo_id=scope.repo_id,
                    timeout_s=min(build_options.timeout_s, 30), python_name=name)
                    for name in live.pop("pending_python_names", [])]
            write_json(logs / "live_environment_checks.json", live, record_root=logs)
            result_ref = write_json(logs / "env_build_result.json", result, record_root=logs)
            status = "completed"
        except BaseException as exc:
            if isinstance(exc, (SandboxCleanupError, AgentBoundaryCaptureError)):
                raise
            if isinstance(exc, (KeyboardInterrupt, SystemExit, CodexRunCancelled)):
                status = "cancelled"
            elif isinstance(exc, CodexRunError) and exc.kind == "cancelled":
                status = "cancelled"
            elif isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) or isinstance(exc, CodexRunError) and exc.kind in {"timeout", "timed_out"}:
                status = "timed_out"
            elif status != "blocked":
                status = "failed"
            error = dict(step=step, kind=getattr(exc, "kind", type(exc).__name__), message=str(exc),
                         attempt_dir=str(exc.attempt_dir) if isinstance(exc, CodexRunError) else None)
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
        finally:
            record_ref = write_json(logs / "run.json", dict(
                status=status, error=error, workspace=workspace, environment_id=environment_id, context_ref=context_ref,
                inspection_ref=inspection_ref, env_build_ref=result_ref,
                elapsed_s=time.monotonic() - started, finished_at=datetime.now(timezone.utc).isoformat(),
                agent_run_directories=dict(inspection=str(logs / "inspection_agent"), build=str(logs / "build_agent")),
                readiness=None if result is None else [item.model_dump(mode="json") for item in result.readiness],
                note="Orchestration completion is not environment readiness or scientific reproduction. "
                     "Preserve partial changes after failure; reconcile live writers before retry.",
            ), record_root=logs)
        return RepositoryEnvironmentRun(status=status, workspace=workspace, context_ref=context_ref,
            inspection_result=inspection, inspection_ref=inspection_ref, env_build_result=result,
            env_build_ref=result_ref, record_ref=record_ref, run_dir=logs)


def _repo_key(value: EnvRepositoryRef) -> str:
    return value.repo_id


def build_workflow_env(
    requests: Sequence[RepositoryEnvironmentRequest], *, run_dir: str | Path,
    inspection_input_id: str, build_input_id: str, build_id: str, workflow: WorkflowRef,
    sequence_ids: Sequence[str], repositories: Sequence[EnvRepositoryRef],
    sequence_repository_bindings: Sequence[SequenceRepositoryBinding],
    inspection_options: EnvironmentAgentOptions, build_options: EnvironmentAgentOptions,
    read_document: DocumentReader | None = None, run_control: CodexRunControl | None = None,
    project_root: str | Path = PROJECT_ROOT,
    workspace: WorkspaceRef | None = None,
    input_state_ref: WorkspaceStateRef | None = None,
    capture_output_state: Callable[[WorkspaceRef, WorkspaceAccess], WorkspaceStateRef] | None = None,
    session: WorkspaceSession | None = None, access: WorkspaceAccess | None = None,
    lock_timeout_s: float = 0.0,
    sandbox: WorkflowSandbox | None = None,
    after_agent_call: AgentBoundaryHook | None = None,
    before_agent_call: AgentBoundaryStartHook | None = None,
) -> WorkflowEnvironmentRun:
    """Run one inspection/build per available repo and save both workflow reports.

    repositories and sequence_repository_bindings are the caller's COMPLETE
    frozen selection, including repos whose workspace creation failed. Requests
    may cover a subset of repos and sequences; absent readiness remains unknown.
    Each prepared envelope binds the fixed context and its own repo scope.
    All requests share one session; exclusive access spans the sequential state
    chain. Children borrow that checked handle instead of reacquiring locks.
    This wrapper does not parallelise whole-workspace state transitions.
    input_state_ref is a whole-workspace checkpoint, while per-repo requests use
    RepositoryStateRef. Successful recorded states flow into the next call.
    capture_output_state(workspace, access), when supplied, receives the live
    exclusive handle and must persist a real final checkpoint without reacquiring
    locks or leaving writers running. It must not upgrade from repo access.
    Without that callback, only the last successfully recorded state can be reused.
    Earlier ready records must retain resolvable workspace/repository references;
    material signature equality is not a readiness gate. Invalid references keep
    their raw reports and failure records, with the repo missing from delivery.
    No package list, environment or local recipe/issue IDs are merged across repos.
    Pass the returned env_build_result and env_build_ref to
    connect_baseline_environment with the fixed reproduction context. Baseline
    history and agents consume this full workflow result, not one chosen build.
    """
    requests = deepcopy(tuple(requests))
    project = absolute_path(project_root, "project_root")
    logs = absolute_path(run_dir, "run_dir", base=project)
    if logs.exists() or logs.is_symlink():
        raise FileExistsError(logs)
    inspection_options.arguments("inspect_environment")
    build_options.arguments("build_environment")
    selection = WorkflowEnvInspectionResult(input_id=inspection_input_id, workflow=workflow,
        sequence_ids=list(sequence_ids), repositories=[EnvRepositoryRef.model_validate(repo.model_dump(mode="json")) for repo in repositories],
        sequence_repository_bindings=[SequenceRepositoryBinding.model_validate(row.model_dump(mode="json"))
                                      for row in sequence_repository_bindings],
        inspections=[], inspection_status="blocked", summary="Frozen complete repo selection; no inspections dispatched yet.")
    expected = {name: getattr(selection, name) for name in
                ("workflow", "sequence_ids", "repositories", "sequence_repository_bindings")}
    make_output_validator(WorkflowEnvInspectionResult, expected)(selection.model_dump_json())
    for label, value in (("build_input_id", build_input_id), ("build_id", build_id)):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{label} must be nonempty.")
    catalog = {_repo_key(repo) for repo in selection.repositories}
    seen_repos = set()
    shared_workspace = deepcopy(workspace) if workspace is not None else (deepcopy(requests[0].created.workspace) if requests else None)
    if shared_workspace is not None:
        validate_workspace(shared_workspace, workflow=selection.workflow, repositories=selection.repositories)
        shared_root = absolute_path(shared_workspace.workspace_ref, "workspace_ref")
        if not shared_root.is_dir():
            raise NotADirectoryError(shared_root)
        require_separate(logs, shared_root, "Workflow records/workspace")
        require_separate(shared_root, project, "Workspace/factory")
        for repository in shared_workspace.repositories:
            if Path(repository.snapshot_ref).is_absolute():
                source = Path(repository.snapshot_ref).resolve()
                require_separate(shared_root, source, "Workspace/any snapshot")
                require_separate(logs, source, "Workflow records/any snapshot")
    elif (input_state_ref is not None or capture_output_state is not None
          or session is not None or access is not None):
        raise ValueError("State capture/reference or access requires the shared workflow workspace.")
    identity_sets = {key: set() for key in ("inspection_input_id", "build_input_id", "build_id", "id_namespace")}
    roots = []
    snapshots = []
    for item in requests:
        scope = item.prepared.inspection_scope
        key = _repo_key(scope)
        if (key not in catalog or key in seen_repos or scope.workflow != selection.workflow
                or not set(scope.sequence_ids) <= set(selection.sequence_ids)):
            raise ValueError("Repo request has an unknown/duplicate repo, workflow mismatch or unknown sequence reference.")
        seen_repos.add(key)
        workspace = item.created.workspace
        validate_environment_workspace(scope, workspace)
        if workspace != shared_workspace:
            raise ValueError("All repo builds must share one identical workflow workspace.")
        for name, used in identity_sets.items():
            value = getattr(item, name)
            if not isinstance(value, str) or not value.strip() or value in used:
                raise ValueError(f"Repo calls require independent {name} values.")
            used.add(value)
        root = absolute_path(workspace.workspace_ref, "workspace_ref")
        require_separate(logs, root, "Workflow records/repo workspace")
        require_separate(root, project, "Repo workspace/factory")
        roots.append(root)
        snapshot = absolute_path(item.prepared.source_materials["source_access"]["local_path"], "snapshot location")
        require_separate(logs, snapshot, "Workflow records/source snapshot")
        snapshots.append(snapshot)
    for left in roots:
        for snapshot in snapshots:
            require_separate(left, snapshot, "Repo workspace/any original snapshot")
    started = time.monotonic()
    runs = []
    failures = []
    interrupted = None
    workflow_input = None if input_state_ref is None else WorkspaceStateRef.model_validate(input_state_ref.model_dump(mode="json"))
    current_state = workflow_input
    final_state = None

    def reader(reference: DocumentRef) -> bytes:
        path = Path(reference.ref)
        allowed = [logs] + ([] if shared_workspace is None else [Path(shared_workspace.workspace_ref)])
        is_local = path.is_absolute() and any(path.resolve().is_relative_to(root) for root in allowed)
        if read_document is not None:
            try:
                return read_document(reference)
            except (ValueError, OSError):
                if not is_local:
                    raise
        if is_local:
            return local_reader(*allowed)(reference)
        raise ValueError("Workflow document is outside the authorized record roots.")

    lock = nullcontext(None) if shared_workspace is None else _environment_access(
        shared_workspace, run_dir=logs, session=session, access=access, timeout_s=lock_timeout_s)
    with lock as held_access:
        logs.mkdir(parents=True)
        write_json(logs / "selection.json", selection, record_root=logs)
        if workflow_input is not None:
            validate_workspace_state(workflow_input, workspace=cast(WorkspaceRef, shared_workspace), read_document=reader)
        try:
            for i, item in enumerate(requests, 1):
                try:
                    state = item.input_state_ref
                    if current_state is not None:
                        selected = RepositoryStateRef(workspace_state_ref=current_state, repo_id=item.prepared.inspection_scope.repo_id)
                        if state is not None and state != selected:
                            raise ValueError("Repo request input state differs from the current shared workspace state.")
                        state = selected
                    # A dispatched build may change the shared root even if it fails.
                    current_state = None
                    run = build_repo_env(item.prepared, item.created, run_dir=logs / f"repo-{i:04d}",
                        inspection_input_id=item.inspection_input_id, build_input_id=item.build_input_id,
                        build_id=item.build_id, id_namespace=item.id_namespace,
                        inspection_options=inspection_options, build_options=build_options,
                        verification_requirements=item.verification_requirements, runtime_context=item.runtime_context,
                        environment_id=item.environment_id,
                        inspection_runtime_context=item.inspection_runtime_context, input_state_ref=state,
                        read_document=reader, run_control=run_control, project_root=project, access=held_access,
                        lock_timeout_s=lock_timeout_s, sandbox=sandbox, after_agent_call=after_agent_call, before_agent_call=before_agent_call)
                    runs.append(run)
                    if run.status == "completed" and run.env_build_result is not None and run.env_build_result.output_state_ref is not None:
                        current_state = run.env_build_result.output_state_ref.workspace_state_ref
                    if run.status == "cancelled":
                        interrupted = "cancelled"
                        break
                except (KeyboardInterrupt, SystemExit):
                    interrupted = "cancelled"
                    raise
                except (SandboxCleanupError, AgentBoundaryCaptureError):
                    raise
                except Exception as exc:
                    failures.append(dict(scope=item.prepared.inspection_scope, error_type=type(exc).__name__, error=str(exc)))
        finally:
            if sandbox is not None:
                sandbox.ensure_quiescent()
            final_state = current_state
            if capture_output_state is not None and shared_workspace is not None:
                try:
                    held_access = cast(WorkspaceAccess, held_access)
                    held_access.require(shared_workspace, exclusive_workspace=True)
                    final_state = WorkspaceStateRef.model_validate(
                        capture_output_state(shared_workspace, held_access).model_dump(mode="json"))
                    validate_workspace_state(final_state, workspace=shared_workspace, read_document=reader)
                except Exception as exc:
                    final_state = None
                    failures.append(dict(step="capture_output_state", error_type=type(exc).__name__, error=str(exc)))

            records = [RepositoryInspectionRecord(inspection_ref=run.inspection_ref, result=run.inspection_result)
                       for run in runs if run.inspection_result is not None and run.inspection_ref is not None]
            complete = len(records) == len(selection.repositories) and all(
                row.result.inspection_status == "complete"
                and {binding.sequence_id for binding in selection.sequence_repository_bindings
                     if binding.sequence_id is not None
                     and any(repo.repo_id == row.result.scope.repo_id for repo in binding.repositories)}
                    <= set(row.result.scope.sequence_ids)
                for row in records)
            inspection = selection.model_copy(update=dict(inspections=records,
                inspection_status="complete" if complete else "partial" if any(row.result.inspection_status != "blocked" for row in records) else "blocked",
                summary=f"Recorded {len(records)}/{len(selection.repositories)} required repo inspections; preserve missing/blocked coverage."))
            inspection = make_output_validator(WorkflowEnvInspectionResult, expected)(inspection.model_dump_json())
            validate_workflow_environment_documents(inspection, read_document=reader)
            inspection_ref = write_json(logs / "workflow_env_inspection_result.json", inspection, record_root=logs)
            builds = [RepositoryBuildRecord(build_ref=run.env_build_ref, result=run.env_build_result)
                      for run in runs if run.env_build_result is not None and run.env_build_ref is not None]
            # Original repo reports stay immutable. Resolve their saved endpoints;
            # Git inventory/extra-material equality is not an environment check.
            delivered = []
            for row in builds:
                if any(item.status == "ready" for item in row.result.readiness):
                    try:
                        validate_repository_state_references(cast(RepositoryStateRef, row.result.output_state_ref).workspace_state_ref,
                            final_state, repository_ids=[row.result.scope.repo_id], workspace=shared_workspace, read_document=reader)
                    except Exception as exc:
                        failures.append(dict(scope=row.result.scope, step="verify_final_delivery", build_ref=row.build_ref,
                            error_type=type(exc).__name__, error=str(exc)))
                        continue
                delivered.append(row)
            builds = delivered
            by_repo = {_repo_key(row.result.scope): row.result for row in builds}
            readiness = []
            for binding in selection.sequence_repository_bindings:
                available = [by_repo[_repo_key(repo)] for repo in binding.repositories if _repo_key(repo) in by_repo]
                missing = [repo for repo in binding.repositories if _repo_key(repo) not in by_repo]
                statuses = [next((item.status for item in unit.readiness
                                  if item.sequence_id == binding.sequence_id), "unknown") for unit in available]
                state = "not_ready" if "not_ready" in statuses else "unknown" if missing or "unknown" in statuses else "ready"
                readiness.append(WorkflowEnvReadinessAssessment(sequence_id=binding.sequence_id, status=state,
                    repository_build_ids=[unit.build_id for unit in available], missing_repositories=missing,
                    reason=f"Required repo coverage {len(available)}/{len(binding.repositories)}; all current repo judgments are retained."))
            outcomes = [run.status for run in runs] + [row.result.execution_status for row in builds]
            status = ("cancelled" if interrupted or "cancelled" in outcomes else "timed_out" if "timed_out" in outcomes
                      else "failed" if failures or "failed" in outcomes else "blocked" if len(builds) < len(catalog) or "blocked" in outcomes else "completed")
            index_ref = write_json(logs / "execution_index.json", dict(
                status=status, repo_runs=[dict(record_ref=run.record_ref, status=run.status, workspace=run.workspace,
                    inspection_ref=run.inspection_ref, env_build_ref=run.env_build_ref) for run in runs],
                failures=failures, elapsed_s=time.monotonic() - started,
                finished_at=datetime.now(timezone.utc).isoformat(),
                note="Workflow scheduling index; actual experiment command logs remain in the atomic results."), record_root=logs)
            build = WorkflowEnvBuildResult(input_id=build_input_id, build_id=build_id, inspection_ref=inspection_ref,
                **expected, workspace=shared_workspace, input_state_ref=workflow_input, output_state_ref=final_state,
                builds=builds, readiness=readiness, execution_status=status, execution_log_ref=index_ref,
                summary=f"Recorded {len(builds)}/{len(catalog)} independent repo environments; no shared dependency installation or scientific reproduction verdict.")
            check = make_workflow_build_output_check(inspection, inspection_ref=inspection_ref, read_document=reader)
            build = make_output_validator(WorkflowEnvBuildResult, {**expected, "input_id": build_input_id,
                "build_id": build_id, "inspection_ref": inspection_ref}, output_check=check)(build.model_dump_json())
            validate_workflow_environment_documents(build, read_document=reader)
            if shared_workspace is not None:
                make_manifest_output_check(read_document=reader, workspaces={shared_workspace.workspace_id: shared_workspace})(build)
            build_ref = write_json(logs / "workflow_env_build_result.json", build, record_root=logs)
            record_ref = write_json(logs / "run.json", dict(status=status, inspection_ref=inspection_ref,
                env_build_ref=build_ref, execution_index_ref=index_ref, elapsed_s=time.monotonic() - started,
                finished_at=datetime.now(timezone.utc).isoformat()), record_root=logs)
    return WorkflowEnvironmentRun(status, inspection, inspection_ref, build, build_ref,
                                  tuple(runs), tuple(failures), record_ref, logs)


__all__ = ["EnvironmentAgentOptions", "RepositoryEnvironmentRun", "RepositoryEnvironmentRequest",
           "WorkflowEnvironmentRun", "build_repo_env", "build_workflow_env"]

