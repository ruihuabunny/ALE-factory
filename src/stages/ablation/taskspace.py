"""Publish one completed synthesis in the layout consumed by the Harbor exporter."""
from pathlib import Path
import shutil
import tomllib

from ...contracts.models.task_construction.eval.judge_rubrics import JudgeRubricsConstructionResult
from ...contracts.models.task_construction.eval.task_prompt import EvalTaskPromptResult
from ...contracts.validation.task_construction.eval.eval_construction import validate_taskspace_path
from ...integrations.taskspaces import _copy_tree
from ..harbor_export.scoring import check_rubric
from ..task_construction.collect_harbor_environment import _toml_value
from ..task_construction.eval.eval_construction import _render_task, _write_json, _write_text


def _new_path(root, relative):
    dest = validate_taskspace_path(root, relative)
    if dest.exists():
        raise ValueError(f"Duplicate output path: {relative}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    return dest


def _environment(task, proposed, frozen, guest_root, limits):
    env = task / "environment"
    files = set()
    directories = set()
    for item in proposed.files:
        path = _new_path(env, item.path)
        _write_text(path, item.content)
        path.chmod(0o755 if item.executable else 0o644)
        files.add(path)
    for item in proposed.copy_files:
        relative = Path(item.source)
        if relative.is_absolute():
            relative = relative.relative_to(guest_root)
        source = validate_taskspace_path(frozen, relative)
        path = _new_path(env, item.path)
        if source.is_dir():
            _copy_tree(source, path)
            directories.add(path)
        elif source.is_file():
            shutil.copy2(source, path)
            files.add(path)
        else:
            raise ValueError(f"Expected a public file or directory for environment copy: {item.source}")
    if not (env / "Dockerfile").is_file():
        raise ValueError("Candidate environment is missing its Dockerfile")
    conf = tomllib.loads(proposed.environment_config)
    if set(conf) != {"environment"} or not isinstance(conf["environment"], dict):
        raise ValueError("Expected only the [environment] table")
    values = dict(conf["environment"], cpus=limits.cpus, memory_mb=limits.memory_mib)
    _write_text(task / "task.toml", "environment = " + _toml_value(values) + "\n")
    # A declared directory carries its entire tree, including empty directories and internal links.
    def manifest_paths(paths):
        return sorted(str(p) for p in paths if directories.isdisjoint(p.parents))

    return manifest_paths(files), manifest_paths(directories)


def construct(task, *, result, work, frozen, guest_root, target, limits):
    if result.task_prompt is None or result.rubrics is None or result.candidate_environment is None:
        raise ValueError("A completed task needs a prompt, rubrics and candidate environment")
    if not result.private_reference_files:
        raise ValueError("A completed task needs private reproduction evidence")
    rubric = result.rubrics.model_copy(deep=True)
    check_rubric(rubric)
    candidate = task / "candidate"
    _copy_tree(frozen, candidate)
    reference = task / "verifier" / "reference"
    repositories = []
    for repo in sorted((candidate / "repos").iterdir()):
        output_dir = validate_taskspace_path(repo, "reproduction")
        output_dir.mkdir(exist_ok=True)
        rel = repo.relative_to(candidate)
        (reference / rel).mkdir(parents=True)
        repositories.append(dict(repo_id=repo.name, candidate_relative_path=rel.as_posix(),
                                 reference_path=str(reference / rel), reference_source_path=str(work / rel)))
    public = EvalTaskPromptResult(input_id=result.input_id, task_prompt=result.task_prompt,
                                  supporting_documents=result.supporting_documents)
    notes = []
    if (candidate / "inputs").is_dir():
        notes.append("Local public materials for this task are under inputs/.")
    _write_text(candidate / "TASK.md", _render_task(public, repositories, notes))
    _write_json(candidate / "task_prompt.json", result.task_prompt.model_dump(mode="json"))
    for doc in public.supporting_documents:
        _write_text(_new_path(candidate / "documents", doc.path), doc.content)

    # The exporter rebases absolute frozen references into /tests/private/.
    files = {}
    for item in result.private_reference_files:
        src = validate_taskspace_path(work, item.path)
        if not src.is_file():
            raise ValueError(f"Missing private reference: {item.path}")
        dest = _new_path(reference, item.path)
        shutil.copy2(src, dest)
        files[item.path] = str(dest)
    for criterion in rubric.criteria:
        evidence = [*criterion.reference_refs, *(m.reference_ref for m in criterion.metrics),
                    *(r for cond in criterion.protocol_conditions for r in cond.reference_refs)]
        for ref in evidence:
            if ref.ref not in files:
                raise ValueError(f"Rubric reference is absent from private_reference_files: {ref.ref}")
            ref.ref = files[ref.ref]
    _write_json(task / "verifier" / "judge_rubrics.json", JudgeRubricsConstructionResult(
        input_id=result.input_id, rubrics=rubric).model_dump(mode="json"))
    _write_json(task / "verifier" / "private_reference_files.json",
                [item.model_dump(mode="json") for item in result.private_reference_files])
    env_files, env_directories = _environment(task, result.candidate_environment, frozen, guest_root, limits)
    return dict(status="constructed", environment_status="collected", invocation_id=result.input_id,
                workflow_id=target, task_id=task.name, repositories=repositories,
                environment_path=str(task / "environment"), environment_file_paths=env_files,
                environment_directory_paths=env_directories,
                task_prompt_path=str(candidate / "TASK.md"))
