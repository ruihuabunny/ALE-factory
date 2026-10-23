"""Minimal Stage 6 Eval construction: prompt generation and local taskspace assembly.

The caller supplies the Stage 4 report and explicit per-repo original/successful
source paths. This entry does not select historical success states, build
rubrics, judge candidates or publish GitHub repositories.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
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

from ....agents.task_construction import write_eval_task_prompt
from ....contracts.models.task_construction.eval.task_prompt import EvalTaskPromptResult
from ....contracts.models.task_construction.run import export_schemas
from ....integrations.taskspaces import (
    collect_reference_repository, prepare_candidate_repository, resolve_taskspaces_root,
)
from ....runtime.codex_runner import CodexRunControl
from ..connect_reproducibility_report_context import connect_reproducibility_report_context

if TYPE_CHECKING:
    from ....sandbox.runner import SandboxSession

_PROJECT_ROOT = Path(__file__).resolve().parents[4]
_PROMPT_PATH = _PROJECT_ROOT / "src/agents/prompts/task_construction/eval_task_prompt_writing.md"
ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
WebSearch = Literal["disabled", "cached", "live"]


@dataclass(frozen=True)
class TaskRepositoryInput:
    repo_id: str
    snapshot_path: str | Path
    reference_repository_path: str | Path
    reference_source_ref: str | None = None
    candidate_relative_path: str | Path | None = None
    reference_relative_path: str | Path | None = None
    reference_exclude_paths: Sequence[str | Path] = ()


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


def _safe_child(root: Path, relative: str | Path) -> Path:
    path = Path(relative)
    if (path.is_absolute() or not path.parts or ".." in path.parts
            or "\\" in str(relative)):
        raise ValueError(f"Expected a nonempty relative taskspace path: {relative}")
    destination = root / path
    if not destination.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Taskspace path escapes its root: {relative}")
    current = root
    for part in path.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"Taskspace path traverses a symlink: {current}")
    return destination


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
    prompt = result.task_prompt
    if prompt is None:
        raise ValueError("A null task prompt cannot be rendered.")
    lines = [f"# {prompt.title}", "", prompt.objective, ""]
    for sequence in prompt.milestone_sequences:
        lines.extend([f"## {sequence.sequence_id}", "", sequence.objective, ""])
        for milestone in sequence.milestones:
            lines.extend([f"### {milestone.milestone_id}", "", milestone.objective, ""])
            if milestone.completion_criteria:
                lines.extend(["完成条件：", ""])
                lines.extend(f"- {criterion}" for criterion in milestone.completion_criteria)
                lines.append("")
            if milestone.depends_on:
                lines.extend(["必要前置目标：" + "、".join(milestone.depends_on), ""])
    if prompt.execution_constraints:
        lines.extend(["## 任务约束", ""])
        lines.extend(f"- {constraint}" for constraint in prompt.execution_constraints)
        lines.append("")
    if result.supporting_documents:
        lines.extend(["## 补充科学规格", ""])
        for document in result.supporting_documents:
            link = quote("documents/" + Path(document.path).as_posix(), safe="/")
            lines.append(f"- [{document.path}]({link})：{document.description}")
        lines.append("")
    lines.extend(["## 工作区与结果提交", "", "以下路径相对于本任务 TASK.md 所在目录：", ""])
    for repository in repositories:
        location = repository["candidate_relative_path"]
        lines.append(f"- repo `{repository['repo_id']}`：`{location}/`；结果入口：`{location}/reproduction/`。")
    lines.extend([
        "",
        "请在各 repo 的 reproduction/ 中保存与本次任务相关的最终复现结果、图表、"
        "必要运行记录和简要说明。文件名和组织方式可按任务需要选择。源码修改可以"
        "保留在 repo 的正常位置。若已有工具的产物必须保存在其他位置，请在"
        "reproduction/ 中说明其 repo 内相对位置及生成方式，使评测者能够定位和核查。"
        "完成结论应有实际产物或执行证据支持。",
        "",
    ])
    if candidate_instructions:
        lines.extend(["## 运行约定", ""])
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
    taskspaces_root: str | Path | None = None,
    project_root: str | Path | None = None,
    run_dir: str | Path | None = None,
    input_id: str | None = None,
    timeout_s: float = 600.0,
    model: str | None = "gpt-6-sol",
    reasoning_effort: ReasoningEffort | None = "xhigh",
    web_search: WebSearch = "disabled",
    candidate_instructions: Sequence[str] = (),
    prompt_path: str | Path = _PROMPT_PATH,
    schema_path: str | Path | None = None,
    run_control: CodexRunControl | None = None,
    profile: str | None = None,
    codex_bin: str = "codex",
    env: Mapping[str, str] | None = None,
    execution: SandboxSession | None = None,
    sandbox_template: str | None = None,
) -> EvalTaskConstructionRun:
    """Assemble one workflow task, with one prompt-agent call per invocation.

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
    candidate/ and verifier/. Alternatively sandbox_template opens one dedicated
    session with only those task-owned mounts (candidate/verifier read-only).
    Supplying neither uses the agent adapter's local read-only runner.

    Candidate runtime constraints must be supplied explicitly in
    candidate_instructions; timeout_s is the WRITING agent's budget, not the
    candidate's. This stage does not invent candidate budgets or environments.
    """
    if not repositories:
        raise ValueError("At least one repository source pair is required.")
    if execution is not None and sandbox_template is not None:
        raise ValueError("Supply execution or sandbox_template, not both.")
    for label, value in (("workflow_id", workflow_id), ("task_id", task_id)):
        if (not value or value in {".", ".."} or any(c in value for c in "/\\\0\n\r")):
            raise ValueError(f"{label} must be one nonempty path component.")
    project = Path(project_root or _PROJECT_ROOT).expanduser().resolve()
    root = resolve_taskspaces_root(taskspaces_root, project_root=project)
    task = _safe_child(root, Path(workflow_id) / task_id)
    invocation_id = uuid4().hex
    record_dir = _safe_child(task, Path("records/construction") / invocation_id)
    logs = (
        Path(run_dir).expanduser().resolve() if run_dir is not None
        else project / "runs/task_construction" / workflow_id / task_id / invocation_id
    )
    if logs.is_relative_to(task) or task.is_relative_to(logs):
        raise ValueError("Agent logs/control records must be separate from the taskspace.")
    for repository in repositories:
        for location in (repository.snapshot_path, repository.reference_repository_path):
            source = Path(location).expanduser().resolve(strict=True)
            if any(output.is_relative_to(source) or source.is_relative_to(output)
                   for output in (task, logs)):
                raise ValueError("Taskspace and agent logs must not overlap an input source.")
    task.mkdir(parents=True, exist_ok=True)
    record_dir.mkdir(parents=True)
    logs.mkdir(parents=True, exist_ok=True)
    manifest_path = task / "construction_manifest.json"
    record_path = record_dir / "run.json"
    context_path = _safe_child(task, "verifier/reproducibility_report_context.json")
    context_snapshot = _safe_child(task, Path("verifier/contexts") / invocation_id / "reproducibility_report_context.json")
    result_path = record_dir / "task_prompt_agent_result.json"
    call_id = input_id if input_id is not None else f"task-prompt:{task_id}:{invocation_id}"
    state: dict[str, Any] = {
        "schema_version": "0.1", "workflow_id": workflow_id, "task_id": task_id,
        "invocation_id": invocation_id, "input_id": call_id, "status": "preparing",
        "report_path": str(Path(report_path).expanduser().resolve()),
        "sequence_ids": None if sequence_ids is None else list(sequence_ids),
        "run_dir": str(logs), "record_path": str(record_path), "repositories": [],
    }

    with _task_lock(task):
        try:
            previous_manifest = json.loads(manifest_path.read_bytes()) if manifest_path.exists() else {}
            _write_json(record_path, state)
            report_copy = record_dir / "reproducibility_report.json"
            shutil.copy2(Path(report_path).expanduser(), report_copy)
            context = connect_reproducibility_report_context(report_copy, sequence_ids=sequence_ids)
            _write_json(record_dir / "reproducibility_report_context.json", context.model_dump(mode="json"))
            _write_json(context_path, context.model_dump(mode="json"))
            _write_json(context_snapshot, context.model_dump(mode="json"))
            state.update(context_path=str(context_path), context_snapshot_path=str(context_snapshot), report_copy=str(report_copy))
            candidate_root = _safe_child(task, "candidate")
            verifier_root = _safe_child(task, "verifier")
            repo_locations: list[Path] = []
            managed = [candidate_root / name for name in ("TASK.md", "task_prompt.json", "documents")]
            for source in repositories:
                relative = source.candidate_relative_path
                location = _safe_child(candidate_root, relative if relative is not None else Path("repos") / source.repo_id)
                if any(location.is_relative_to(other) or other.is_relative_to(location)
                       for other in (*managed, *repo_locations)):
                    raise ValueError("Candidate repos must be separate from each other and stage-owned public files.")
                repo_locations.append(location)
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
                baseline_copy = _safe_child(task, "verifier/reference/reports/baseline_result.json")
                baseline_copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(baseline_result_path).expanduser(), baseline_copy)
                state["baseline_result_copy"] = str(baseline_copy)

            workspace = _safe_child(task, "agent_workspace")
            workspace.mkdir(exist_ok=True)
            chosen_schema = Path(schema_path).expanduser() if schema_path is not None else None
            if chosen_schema is None:
                schemas = export_schemas(logs / "schemas")
                chosen_schema = next(path for path in schemas if path.name == "eval_task_prompt_result.schema.json")
            session_context: Any = nullcontext(execution)
            if sandbox_template is not None:
                from ....sandbox.resources import SandboxMount, SandboxSpec
                from ....sandbox.runner import sandbox_session

                spec = SandboxSpec(
                    workspace_id=f"task-{invocation_id}", environment_id=f"writer-{invocation_id}",
                    template=sandbox_template, primary_workspace=workspace,
                    mounts=(SandboxMount(host_path=candidate_root, mode="ro"),
                            SandboxMount(host_path=verifier_root, mode="ro")),
                )
                session_context = sandbox_session(spec, state_dir=logs / "sandbox")
            with session_context as session:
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
                    run_control=run_control, profile=profile, codex_bin=codex_bin,
                    env=env, execution=session,
                )
            _write_json(result_path, result.model_dump(mode="json"))
            public_task = None
            document_root = _safe_child(candidate_root, "documents")
            documents = []
            if result.task_prompt is not None:
                # Resolve every document destination before writing any public output.
                documents = [
                    (_safe_child(document_root, document.path), document.content)
                    for document in result.supporting_documents
                ]
                for destination, content in documents:
                    _write_text(destination, content)
                _write_json(_safe_child(candidate_root, "task_prompt.json"), result.task_prompt.model_dump(mode="json"))
                public_task = _safe_child(candidate_root, "TASK.md")
                task_text = _render_task(result, state["repositories"], candidate_instructions)
                _write_text(record_dir / "TASK.md", task_text)
                _write_text(public_task, task_text)
            else:
                # These files are stage-owned and prior responses remain in records/.
                for name in ("TASK.md", "task_prompt.json"):
                    _safe_child(candidate_root, name).unlink(missing_ok=True)
            new_document_paths = {path for path, _ in documents}
            for old_document in previous_manifest.get("supporting_document_paths", []):
                relative = Path(old_document).relative_to(document_root)
                old_path = _safe_child(document_root, relative)
                if old_path not in new_document_paths:
                    old_path.unlink(missing_ok=True)
            state["supporting_document_paths"] = [str(path) for path, _ in documents]
            status = "constructed" if public_task is not None else "draft"
            state.update(
                status=status, task_prompt_path=None if public_task is None else str(public_task),
                agent_result_path=str(result_path),
            )
            _write_json(record_path, state)
            _write_json(manifest_path, state)
            return EvalTaskConstructionRun(
                status, task, public_task, context_path, result_path, manifest_path, logs, result,
            )
        except BaseException as exc:
            state.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
            try:
                _write_json(record_path, state)
                _write_json(manifest_path, state)
            except Exception as record_error:
                exc.add_note(f"Could not save construction diagnostics: {record_error}")
            raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True, help="Construction request JSON; paths use the caller's cwd.")
    args = parser.parse_args(argv)
    try:
        request = json.loads(args.request.expanduser().read_bytes())
        request["repositories"] = [TaskRepositoryInput(**item) for item in request["repositories"]]
        result = run_eval_task_construction(**request)
    except Exception as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")
    print(json.dumps({
        "status": result.status, "taskspace_path": str(result.taskspace_path),
        "task_prompt_path": None if result.task_prompt_path is None else str(result.task_prompt_path),
        "manifest_path": str(result.manifest_path), "agent_result_path": str(result.agent_result_path),
        "run_dir": str(result.run_dir),
    }, ensure_ascii=False, indent=2))
    return 0 if result.status == "constructed" else 2


__all__ = ["TaskRepositoryInput", "EvalTaskConstructionRun", "run_eval_task_construction", "main"]
