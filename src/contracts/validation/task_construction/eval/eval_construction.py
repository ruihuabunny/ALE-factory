"""Existing Eval construction checks, without stage execution or file writes."""

from collections.abc import Sequence
from pathlib import Path

from .....config.task_construction_options import TaskRepositoryInput
from ....models.task_construction.eval.task_prompt import EvalTaskPrompt, EvalTaskPromptResult


def validate_construction_inputs(
    *,
    workflow_id: str,
    task_id: str,
    repositories: Sequence[TaskRepositoryInput],
    execution: object | None,
    sandbox_template: str | None,
) -> None:
    if not repositories:
        raise ValueError("At least one repository source pair is required.")
    if execution is not None and sandbox_template is not None:
        raise ValueError("Supply execution or sandbox_template, not both.")
    for label, value in (("workflow_id", workflow_id), ("task_id", task_id)):
        if (not value or value in {".", ".."} or any(c in value for c in "/\\\0\n\r")):
            raise ValueError(f"{label} must be one nonempty path component.")


def validate_taskspace_path(root: Path, relative: str | Path) -> Path:
    """Return a taskspace child after the existing traversal/symlink checks."""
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


def validate_construction_paths(
    task: Path,
    logs: Path,
    repositories: Sequence[TaskRepositoryInput],
) -> None:
    if logs.is_relative_to(task) or task.is_relative_to(logs):
        raise ValueError("Agent logs/control records must be separate from the taskspace.")
    for repository in repositories:
        for location in (repository.snapshot_path, repository.reference_repository_path):
            source = Path(location).expanduser().resolve(strict=True)
            if any(output.is_relative_to(source) or source.is_relative_to(output)
                   for output in (task, logs)):
                raise ValueError("Taskspace and agent logs must not overlap an input source.")


def validate_candidate_repository_layout(
    candidate_root: Path,
    repositories: Sequence[TaskRepositoryInput],
) -> None:
    repo_locations: list[Path] = []
    managed = [candidate_root / name for name in ("TASK.md", "task_prompt.json", "documents")]
    for source in repositories:
        relative = source.candidate_relative_path
        location = validate_taskspace_path(
            candidate_root, relative if relative is not None else Path("repos") / source.repo_id,
        )
        if any(location.is_relative_to(other) or other.is_relative_to(location)
               for other in (*managed, *repo_locations)):
            raise ValueError("Candidate repos must be separate from each other and stage-owned public files.")
        repo_locations.append(location)


def validate_renderable_task_prompt(result: EvalTaskPromptResult) -> EvalTaskPrompt:
    if result.task_prompt is None:
        raise ValueError("A null task prompt cannot be rendered.")
    return result.task_prompt


__all__ = [
    "validate_construction_inputs", "validate_taskspace_path",
    "validate_construction_paths", "validate_candidate_repository_layout",
    "validate_renderable_task_prompt",
]
