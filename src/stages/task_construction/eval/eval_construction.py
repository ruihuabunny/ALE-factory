"""Stage 6 serial prompt/finder/rubrics chain plus parallel environment collection.

The caller supplies the Stage 4 report and explicit per-repo original/successful
source paths. The stage saves private result indexes/rubrics after host collection;
it does not select historical success states, judge candidates or publish repos.
Construction checks live in contracts.validation.task_construction.eval.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
import fcntl
import json
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any, Iterator, Literal
from urllib.parse import quote
from uuid import uuid4

from ....agents.task_construction import (
    find_reproduction_results, write_eval_task_prompt, write_judge_rubrics,
)
from ....config.task_construction_options import TaskRepositoryInput
from ....contracts.models.task_construction.eval.task_prompt import EvalTaskPromptResult
from ....contracts.models.task_construction.harbor_env_requirement import HarborEnvRequirementResult
from ....contracts.models.task_construction.eval.find_reproduction_results import (
    FindReproductionResultsInput, FindReproductionResultsResult, ReproductionResultsWorkspace,
)
from ....contracts.models.task_construction.eval.judge_rubrics import (
    JudgeRubricsConstructionInput, JudgeRubricsConstructionResult,
    JudgeRubricsReferenceRoot, JudgeRubricsSourceRef,
)
from ....contracts.models.task_construction.run import export_schemas
from ....contracts.validation.task_construction.eval.eval_construction import (
    validate_candidate_repository_layout, validate_construction_inputs,
    validate_construction_paths, validate_renderable_task_prompt, validate_taskspace_path,
)
from ....integrations.taskspaces import (
    collect_reference_repository, prepare_candidate_repository, resolve_taskspaces_root,
)
from ....runtime.codex_runner import CodexRunControl
from ..connect_reproducibility_report_context import connect_reproducibility_report_context
from ..connect_env_inspection_context import connect_env_inspection_context
from ..collect_harbor_environment import run_harbor_environment_collection
from .reference_paths import (
    collect_result_locations, guest_result_locations, host_rubrics_references,
)

if TYPE_CHECKING:
    from ....sandbox.runner import SandboxSession

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_PROMPT_PATH = _PROJECT_ROOT / "src/agents/prompts/task_construction/eval_task_prompt_writing.md"
ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
WebSearch = Literal["disabled", "cached", "live"]


@dataclass(frozen=True)
class EvalTaskConstructionRun:
    status: Literal["constructed", "draft"]
    taskspace_path: Path
    task_prompt_path: Path | None
    context_path: Path
    agent_result_path: Path
    manifest_path: Path
    run_dir: Path
    agent_result: EvalTaskPromptResult
    finder_result_path: Path | None = None
    judge_rubrics_path: Path | None = None
    finder_result: FindReproductionResultsResult | None = None
    rubrics_result: JudgeRubricsConstructionResult | None = None
    environment_result_path: Path | None = None
    environment_path: Path | None = None
    task_config_path: Path | None = None
    environment_result: HarborEnvRequirementResult | None = None


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(text)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_json(path: Path, value: Any) -> None:
    _write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


@contextmanager
def _task_lock(task: Path) -> Iterator[None]:
    descriptor = os.open(task / ".construction.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        # Other tasks remain independent; the same task cannot be assembled concurrently.
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def _render_task(result: EvalTaskPromptResult, repositories: list[dict[str, Any]],
                 candidate_instructions: Sequence[str]) -> str:
    prompt = validate_renderable_task_prompt(result)
    lines = [f"# {prompt.title}", "", prompt.objective, ""]
    for sequence in prompt.milestone_sequences:
        lines.extend([f"## {sequence.sequence_id}", "", sequence.objective, ""])
        for milestone in sequence.milestones:
            lines.extend([f"### {milestone.milestone_id}", "", milestone.objective, ""])
            if milestone.completion_criteria:
                lines.extend(["Completion criteria:", ""])
                lines.extend(f"- {criterion}" for criterion in milestone.completion_criteria)
                lines.append("")
            if milestone.depends_on:
                lines.extend(["Required prerequisite objectives:" + ", ".join(milestone.depends_on), ""])
    if prompt.execution_constraints:
        lines.extend(["## Task constraints", ""])
        lines.extend(f"- {constraint}" for constraint in prompt.execution_constraints)
        lines.append("")
    if result.supporting_documents:
        lines.extend(["## Supplementary scientific specifications", ""])
        for document in result.supporting_documents:
            link = quote("documents/" + Path(document.path).as_posix(), safe="/")
            lines.append(f"- [{document.path}]({link})：{document.description}")
        lines.append("")
    lines.extend(["## Workspace and result submission", "", "The following paths are relative to the directory containing this task's TASK.md:", ""])
    for repository in repositories:
        location = repository["candidate_relative_path"]
        lines.append(f"- repo `{repository['repo_id']}`: `{location}/`; results: `{location}/reproduction/`.")
    lines.extend([
        "",
        "Save final reproduction results, figures, "
        "necessary run records, and a brief explanation relevant to this task in each repo's reproduction/. Choose filenames and organization as needed. Source changes may "
        "remain in their normal repo locations. If an existing tool must save artifacts elsewhere, use "
        "reproduction/ to explain their repo-relative locations and how they were generated, so evaluators can locate and inspect them. "
        "Completion claims should be supported by actual artifacts or execution evidence.",
        "",
    ])
    if candidate_instructions:
        lines.extend(["## Runtime conventions", ""])
        lines.extend(f"- {instruction}" for instruction in candidate_instructions)
        lines.append("")
    return "\n".join(lines)


def run_eval_task_construction(
    report_path: str | Path,
    *,
    workflow_id: str,
    task_id: str,
    repositories: Sequence[TaskRepositoryInput],
    sequence_ids: Sequence[str] | None = None,
    baseline_result_path: str | Path | None = None,
    env_inspection_path: str | Path | None = None,
    env_build_path: str | Path | None = None,
    env_requirement_timeout_s: float | None = None,
    env_requirement_prompt_path: str | Path | None = None,
    env_requirement_schema_path: str | Path | None = None,
    env_requirement_options: Mapping[str, Any] | None = None,
    env_requirement_codex_bin: str | None = None,
    taskspaces_root: str | Path | None = None,
    project_root: str | Path | None = None,
    run_dir: str | Path | None = None,
    input_id: str | None = None,
    timeout_s: float = 600.0,
    finder_timeout_s: float | None = None,
    rubrics_timeout_s: float | None = None,
    model: str | None = "gpt-6-sol",
    reasoning_effort: ReasoningEffort | None = "xhigh",
    web_search: WebSearch = "disabled",
    candidate_instructions: Sequence[str] = (),
    prompt_path: str | Path = _PROMPT_PATH,
    schema_path: str | Path | None = None,
    finder_prompt_path: str | Path | None = None,
    finder_schema_path: str | Path | None = None,
    rubrics_prompt_path: str | Path | None = None,
    rubrics_schema_path: str | Path | None = None,
    run_control: CodexRunControl | None = None,
    profile: str | None = None,
    codex_bin: str = "codex",
    env: Mapping[str, str] | None = None,
    execution: SandboxSession | None = None,
    sandbox_template: str | None = None,
) -> EvalTaskConstructionRun:
    """Assemble the serial chain alongside an optional environment collector.

    env_inspection_path enables a local inline-only call in a worker thread.
    Its optional build JSON is passed whole; no extra sandbox or source mounts
    are created. The existing three-agent session is never shared concurrently.
    Omit env_inspection_path to retain the original three-call behavior.

    Order is prompt writing -> finder -> rubrics. A null public prompt skips
    the latter calls; partial finder results/issues are handed to rubrics. A
    null rubrics spec keeps the task draft. Each response is collected to host
    logs, then saved by this stage into taskspaces before the next call.

    Every repo needs an original Discovery snapshot and an explicitly selected
    successful Stage 5 repo path. The latter may be a separately restored copy.
    The caller ensures stable source states/read locks; no HEAD/attempt is
    guessed. sequence_ids=None projects all Stage 4 sequences; pass selected
    final-plan IDs for a subset. No full upstream report validation is repeated.

    Repeated calls reuse prepared/frozen repo copies and call the prompt agent
    again. Use a new task_id for different original/reference source states.
    Invocation records and raw agent outputs are kept separately. Failed calls
    retain copied materials and diagnostics, then re-raise the original error.

    execution borrows a caller-owned sandbox; its grants must cover agent_workspace,
    candidate/, verifier/ and the selected Stage 5 source repos (all material
    mounts read-only). sandbox_template opens one session for all three calls.
    Host/guest references are converted only through that fixed mount grant.
    Supplying neither uses the agent adapter's local read-only runner.

    Candidate runtime constraints must be supplied explicitly in
    candidate_instructions; timeout_s is the WRITING agent's budget, not the
    candidate's. Finder/rubrics inherit it unless their own timeouts are supplied;
    these are per-call limits, not a cumulative stage or candidate budget.
    """
    validate_construction_inputs(
        workflow_id=workflow_id, task_id=task_id, repositories=repositories,
        execution=execution,
        sandbox_template=sandbox_template,
    )
    if env_build_path is not None and env_inspection_path is None:
        raise ValueError("env_build_path requires env_inspection_path.")
    project = Path(project_root or _PROJECT_ROOT).expanduser().resolve()
    root = resolve_taskspaces_root(taskspaces_root, project_root=project)
    task = validate_taskspace_path(root, Path(workflow_id) / task_id)
    invocation_id = uuid4().hex
    record_dir = validate_taskspace_path(task, Path("records/construction") / invocation_id)
    logs = (
        Path(run_dir).expanduser().resolve() if run_dir is not None
        else project / "runs/task_construction" / workflow_id / task_id / invocation_id
    )
    validate_construction_paths(task, logs, repositories)
    task.mkdir(parents=True, exist_ok=True)
    record_dir.mkdir(parents=True)
    logs.mkdir(parents=True, exist_ok=True)
    manifest_path = task / "construction_manifest.json"
    record_path = record_dir / "run.json"
    context_path = validate_taskspace_path(task, "verifier/reproducibility_report_context.json")
    context_snapshot = validate_taskspace_path(task, Path("verifier/contexts") / invocation_id / "reproducibility_report_context.json")
    result_path = record_dir / "task_prompt_agent_result.json"
    call_id = input_id if input_id is not None else f"task-prompt:{task_id}:{invocation_id}"
    finder_result_path = validate_taskspace_path(task, "verifier/find_reproduction_results.json")
    judge_rubrics_path = validate_taskspace_path(task, "verifier/judge_rubrics.json")
    finder_result = None
    rubrics_result = None
    environment_run = None
    environment_future = None
    environment_pool = None
    # Child cancellation never cancels another task sharing the caller's limit.
    active_control = ((run_control.child() if run_control is not None else CodexRunControl(2))
                      if env_inspection_path is not None else run_control)
    state: dict[str, Any] = {
        "schema_version": "0.1", "workflow_id": workflow_id, "task_id": task_id,
        "invocation_id": invocation_id, "input_id": call_id, "status": "preparing",
        "report_path": str(Path(report_path).expanduser().resolve()),
        "sequence_ids": None if sequence_ids is None else list(sequence_ids),
        "run_dir": str(logs), "record_path": str(record_path), "repositories": [],
        "finder_result_path": None, "judge_rubrics_path": None,
        "environment_result_path": None, "environment_path": None, "task_config_path": None,
        "environment_file_paths": [], "environment_status": "disabled" if env_inspection_path is None else "pending",
    }

    with _task_lock(task):
        try:
            previous_manifest = json.loads(manifest_path.read_bytes()) if manifest_path.exists() else {}
            # Previous invocation outputs remain in records/, never as this call's latest result.
            finder_result_path.unlink(missing_ok=True)
            judge_rubrics_path.unlink(missing_ok=True)
            _write_json(record_path, state)
            report_copy = record_dir / "reproducibility_report.json"
            shutil.copy2(Path(report_path).expanduser(), report_copy)
            context = connect_reproducibility_report_context(report_copy, sequence_ids=sequence_ids)
            _write_json(record_dir / "reproducibility_report_context.json", context.model_dump(mode="json"))
            _write_json(context_path, context.model_dump(mode="json"))
            _write_json(context_snapshot, context.model_dump(mode="json"))
            state.update(context_path=str(context_path), context_snapshot_path=str(context_snapshot), report_copy=str(report_copy))
            candidate_root = validate_taskspace_path(task, "candidate")
            verifier_root = validate_taskspace_path(task, "verifier")
            validate_candidate_repository_layout(candidate_root, repositories)
            for source in repositories:
                candidate = prepare_candidate_repository(
                    source.snapshot_path, workflow_id=workflow_id, task_id=task_id,
                    repo_id=source.repo_id, project_root=project, taskspaces_root=root,
                    candidate_relative_path=source.candidate_relative_path,
                )
                reference = collect_reference_repository(
                    source.reference_repository_path, workflow_id=workflow_id, task_id=task_id,
                    repo_id=source.repo_id, project_root=project, taskspaces_root=root,
                    source_ref=source.reference_source_ref,
                    reference_relative_path=source.reference_relative_path,
                    exclude_paths=source.reference_exclude_paths,
                )
                state["repositories"].append({
                    "repo_id": source.repo_id,
                    "snapshot_path": str(Path(source.snapshot_path).expanduser().resolve()),
                    "candidate_path": str(candidate.repository_path),
                    "candidate_relative_path": candidate.repository_path.relative_to(candidate_root).as_posix(),
                    "candidate_record": str(candidate.preparation_record),
                    "reference_source_path": str(reference.source_repository_path),
                    "reference_path": str(reference.repository_path),
                    "reference_record": str(reference.collection_record),
                })
                _write_json(record_path, state)
            if baseline_result_path is not None:
                baseline_copy = validate_taskspace_path(task, "verifier/reference/reports/baseline_result.json")
                baseline_copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(baseline_result_path).expanduser(), baseline_copy)
                state["baseline_result_copy"] = str(baseline_copy)

            workspace = validate_taskspace_path(task, "agent_workspace")
            workspace.mkdir(exist_ok=True)
            schemas = {path.stem.removesuffix(".schema"): path
                       for path in export_schemas(logs / "schemas")}
            chosen_schema = (Path(schema_path).expanduser() if schema_path is not None
                             else schemas["eval_task_prompt_result"])
            if env_inspection_path is not None:
                env_context = connect_env_inspection_context(env_inspection_path, env_build_path=env_build_path)
                environment_record = record_dir / "environment"
                state.update(environment_status="running", environment_record_path=str(environment_record / "run.json"))
                _write_json(record_path, state)
                environment_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="harbor-env")
                environment_options = dict(env_requirement_options or {})
                if sandbox_template is not None:
                    environment_options.setdefault("base_image", sandbox_template)
                environment_future = environment_pool.submit(
                    run_harbor_environment_collection, env_context,
                    task=task, record_dir=environment_record, workspace=logs / "environment_workspace",
                    previous_file_paths=previous_manifest.get("environment_file_paths", []),
                    run_dir=logs / "calls/environment",
                    timeout_s=timeout_s if env_requirement_timeout_s is None else env_requirement_timeout_s,
                    schema_path=(Path(env_requirement_schema_path).expanduser() if env_requirement_schema_path is not None
                                 else schemas["harbor_env_requirement_result"]),
                    material_context=environment_options, model=model, reasoning_effort=reasoning_effort,
                    run_control=active_control, profile=profile,
                    codex_bin=codex_bin if env_requirement_codex_bin is None else env_requirement_codex_bin,
                    env=env, **({"prompt_path": env_requirement_prompt_path} if env_requirement_prompt_path is not None else {}),
                )
            session_context: Any = nullcontext(execution)
            if sandbox_template is not None:
                from ....sandbox.resources import SandboxMount, SandboxSpec
                from ....sandbox.runner import sandbox_session

                source_roots = {Path(item["reference_source_path"])
                                for item in state["repositories"]}
                # One explicit RO parent covers any separately named nested repo.
                distinct_sources = sorted(path for path in source_roots
                    if not any(path != other and path.is_relative_to(other) for other in source_roots))
                spec = SandboxSpec(
                    workspace_id=f"task-{invocation_id}", environment_id=f"writer-{invocation_id}",
                    template=sandbox_template, primary_workspace=workspace,
                    mounts=tuple(SandboxMount(host_path=path, mode="ro")
                                 for path in [candidate_root, verifier_root, *distinct_sources]),
                )
                session_context = sandbox_session(spec, state_dir=logs / "sandbox")
            with session_context as session:
                if session is not None:
                    session.spec.require_read_only([
                        candidate_root, verifier_root,
                        *(item["reference_source_path"] for item in state["repositories"]),
                    ])

                def visible(path: str | Path) -> str:
                    return session.guest_path(path) if session is not None else str(path)

                materials: dict[str, Any] = {
                    "public_document_root": "documents/",
                    "repositories": [{
                        "repo_id": item["repo_id"],
                        "candidate_repository": visible(item["candidate_path"]),
                        "private_reference_repository": visible(item["reference_path"]),
                    } for item in state["repositories"]],
                    "candidate_execution_constraints": list(candidate_instructions),
                }
                if state.get("baseline_result_copy"):
                    materials["private_baseline_result"] = visible(state["baseline_result_copy"])
                state.update(
                    status="writing_prompt", execution_backend="sandbox" if session is not None else "local",
                    agent_material_context=materials, agent_context_ref=visible(context_snapshot),
                )
                _write_json(record_path, state)
                result = write_eval_task_prompt(
                    context, workspace=workspace, run_dir=logs / "calls/task_prompt",
                    timeout_s=timeout_s, input_id=call_id, context_ref=visible(context_snapshot),
                    material_context=materials, prompt_path=prompt_path, schema_path=chosen_schema,
                    model=model, reasoning_effort=reasoning_effort, web_search=web_search,
                    run_control=active_control, profile=profile, codex_bin=codex_bin,
                    env=env, execution=session,
                )
                _write_json(result_path, result.model_dump(mode="json"))
                state["agent_result_path"] = str(result_path)
                public_task = None
                document_root = validate_taskspace_path(candidate_root, "documents")
                documents = []
                if result.task_prompt is not None:
                    # Resolve every document destination before writing any public output.
                    documents = [
                        (validate_taskspace_path(document_root, document.path), document.content)
                        for document in result.supporting_documents
                    ]
                    for destination, content in documents:
                        _write_text(destination, content)
                    _write_json(validate_taskspace_path(candidate_root, "task_prompt.json"), result.task_prompt.model_dump(mode="json"))
                    public_task = validate_taskspace_path(candidate_root, "TASK.md")
                    task_text = _render_task(result, state["repositories"], candidate_instructions)
                    _write_text(record_dir / "TASK.md", task_text)
                    _write_text(public_task, task_text)
                else:
                    # These files are stage-owned and prior responses remain in records/.
                    for name in ("TASK.md", "task_prompt.json"):
                        validate_taskspace_path(candidate_root, name).unlink(missing_ok=True)
                new_document_paths = {path for path, _ in documents}
                for old_document in previous_manifest.get("supporting_document_paths", []):
                    relative = Path(old_document).relative_to(document_root)
                    old_path = validate_taskspace_path(document_root, relative)
                    if old_path not in new_document_paths:
                        old_path.unlink(missing_ok=True)
                state["supporting_document_paths"] = [str(path) for path, _ in documents]
                state["task_prompt_path"] = None if public_task is None else str(public_task)
                _write_json(record_path, state)

                if result.task_prompt is not None:
                    finder_input = FindReproductionResultsInput(
                        input_id=f"find-results:{task_id}:{invocation_id}",
                        task_prompt=result.task_prompt,
                        workspace_roots=[ReproductionResultsWorkspace(
                            repo_id=item["repo_id"], path=visible(item["reference_source_path"]),
                        ) for item in state["repositories"]],
                    )
                    _write_json(record_dir / "finder_input.json", finder_input.model_dump(mode="json"))
                    state["status"] = "finding_results"
                    _write_json(record_path, state)
                    raw_finder = find_reproduction_results(
                        finder_input, workspace=workspace, run_dir=logs / "calls/finder",
                        timeout_s=timeout_s if finder_timeout_s is None else finder_timeout_s,
                        schema_path=(Path(finder_schema_path).expanduser() if finder_schema_path is not None
                                     else schemas["find_reproduction_results_result"]),
                        model=model, reasoning_effort=reasoning_effort, web_search=web_search,
                        run_control=active_control, profile=profile, codex_bin=codex_bin,
                        env=env, execution=session,
                        **({"prompt_path": finder_prompt_path} if finder_prompt_path is not None else {}),
                    )
                    raw_finder_path = record_dir / "finder_agent_result.json"
                    _write_json(raw_finder_path, raw_finder.model_dump(mode="json"))
                    state["finder_agent_result_path"] = str(raw_finder_path)
                    finder_result = collect_result_locations(raw_finder, state["repositories"], session)
                    _write_json(record_dir / "find_reproduction_results.json", finder_result.model_dump(mode="json"))
                    _write_json(finder_result_path, finder_result.model_dump(mode="json"))
                    state["finder_result_path"] = str(finder_result_path)
                    guest_index = context_snapshot.parent / "find_reproduction_results.json"
                    _write_json(guest_index, guest_result_locations(finder_result, session).model_dump(mode="json"))
                    public_context = context_snapshot.parent / "public_task.json"
                    _write_json(public_context, {
                        "task_prompt": result.task_prompt.model_dump(mode="json"),
                        "supporting_documents": [doc.model_dump(mode="json") for doc in result.supporting_documents],
                        "candidate_execution_constraints": list(candidate_instructions),
                    })
                    rubrics_input = JudgeRubricsConstructionInput(
                        input_id=f"judge-rubrics:{task_id}:{invocation_id}",
                        task_prompt_ref=JudgeRubricsSourceRef(ref=visible(public_context)),
                        stage5_result_ref=JudgeRubricsSourceRef(ref=visible(guest_index)),
                        reproducibility_context_ref=JudgeRubricsSourceRef(ref=visible(context_snapshot)),
                        reference_roots=[JudgeRubricsReferenceRoot(
                            path=visible(item["reference_path"]),
                            description=f"Selected Stage 5 reference copy for repo {item['repo_id']}.",
                        ) for item in state["repositories"]],
                    )
                    _write_json(record_dir / "rubrics_input.json", rubrics_input.model_dump(mode="json"))
                    state["status"] = "writing_rubrics"
                    _write_json(record_path, state)
                    raw_rubrics = write_judge_rubrics(
                        rubrics_input, workspace=workspace, run_dir=logs / "calls/rubrics",
                        timeout_s=timeout_s if rubrics_timeout_s is None else rubrics_timeout_s,
                        schema_path=(Path(rubrics_schema_path).expanduser() if rubrics_schema_path is not None
                                     else schemas["judge_rubrics_construction_result"]),
                        model=model, reasoning_effort=reasoning_effort, web_search=web_search,
                        run_control=active_control, profile=profile, codex_bin=codex_bin,
                        env=env, execution=session,
                        **({"prompt_path": rubrics_prompt_path} if rubrics_prompt_path is not None else {}),
                    )
                    raw_rubrics_path = record_dir / "rubrics_agent_result.json"
                    _write_json(raw_rubrics_path, raw_rubrics.model_dump(mode="json"))
                    state["rubrics_agent_result_path"] = str(raw_rubrics_path)
                    rubrics_result = host_rubrics_references(raw_rubrics, session)
                    _write_json(record_dir / "judge_rubrics.json", rubrics_result.model_dump(mode="json"))
                    _write_json(judge_rubrics_path, rubrics_result.model_dump(mode="json"))
                    state["judge_rubrics_path"] = str(judge_rubrics_path)
            if environment_future is not None:
                state["status"] = "waiting_environment"
                _write_json(record_path, state)
                environment_run = environment_future.result()
                state.update(
                    environment_status="collected", environment_result_path=str(environment_run.result_path),
                    environment_path=str(environment_run.environment_path), task_config_path=str(environment_run.task_config_path),
                    environment_file_paths=[str(path) for path in environment_run.file_paths],
                )
            status = ("constructed" if public_task is not None and rubrics_result is not None
                      and rubrics_result.rubrics is not None
                      and (environment_run is None or not environment_run.result.copy_files) else "draft")
            state.update(
                status=status, task_prompt_path=None if public_task is None else str(public_task),
                agent_result_path=str(result_path),
            )
            _write_json(record_path, state)
            _write_json(manifest_path, state)
            return EvalTaskConstructionRun(
                status, task, public_task, context_path, result_path, manifest_path, logs, result,
                finder_result_path if finder_result is not None else None,
                judge_rubrics_path if rubrics_result is not None else None,
                finder_result, rubrics_result,
                environment_run.result_path if environment_run is not None else None,
                environment_run.environment_path if environment_run is not None else None,
                environment_run.task_config_path if environment_run is not None else None,
                environment_run.result if environment_run is not None else None,
            )
        except BaseException as exc:
            if environment_pool is not None:
                active_control.cancel()
                environment_pool.shutdown(wait=True, cancel_futures=True)
                if environment_future is not None and environment_future.done() and not environment_future.cancelled():
                    env_error = environment_future.exception()
                    if env_error is not None:
                        state.update(environment_status="failed", environment_error={"type": type(env_error).__name__, "message": str(env_error)})
                    else:
                        completed_env = environment_future.result()
                        state.update(environment_status="collected", environment_result_path=str(completed_env.result_path),
                                     environment_path=str(completed_env.environment_path), task_config_path=str(completed_env.task_config_path),
                                     environment_file_paths=[str(path) for path in completed_env.file_paths])
            state.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
            try:
                _write_json(record_path, state)
                _write_json(manifest_path, state)
            except Exception as record_error:
                exc.add_note(f"Could not save construction diagnostics: {record_error}")
            raise
        finally:
            if environment_pool is not None:
                active_control.cancel()
                environment_pool.shutdown(wait=True, cancel_futures=True)


__all__ = ["TaskRepositoryInput", "EvalTaskConstructionRun", "run_eval_task_construction"]
