"""Load task-construction YAML and resolve input paths; never execute a stage."""

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from .task_construction_options import TaskRepositoryInput


_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _local_path(value: str | Path, root: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else root / path).resolve()


def load_task_construction_config(
    config_path: str | Path,
    *,
    project_root: str | Path | None = None,
) -> dict[str, Any]:
    """Return arguments for run_eval_task_construction from one YAML file.

    Relative config paths use the supplied project_root or the installed project
    root. YAML may specify project_root relative to that root; an explicit
    argument takes precedence. All host input/output paths then use this resolved
    project root, including when the config file is stored elsewhere. Taskspace
    destination paths and reference exclusions stay relative to their own repos.
    Only the YAML file is read here; materials and agents belong to the stage.
    """
    base = Path(project_root).expanduser().resolve() if project_root is not None else _PROJECT_ROOT
    source = _local_path(config_path, base)
    if source.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError(f"Expected a YAML config (.yaml or .yml): {source}")
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError(f"Task-construction config must be a mapping: {source}")
    settings = dict(raw)
    required = {"report_path", "workflow_id", "task_id", "repositories"}
    if missing := required - settings.keys():
        raise ValueError(f"Missing task-construction config fields: {sorted(missing)}")
    root = base if project_root is not None else _local_path(settings.get("project_root") or base, base)
    settings["project_root"] = root
    for name in (
        "report_path", "baseline_result_path", "taskspaces_root", "run_dir",
        "prompt_path", "schema_path",
    ):
        if settings.get(name) is not None:
            settings[name] = _local_path(settings[name], root)

    repositories = settings["repositories"]
    if not isinstance(repositories, list) or not repositories:
        raise ValueError("repositories must be a nonempty list of repository mappings.")
    resolved = []
    for repository in repositories:
        if not isinstance(repository, Mapping):
            raise ValueError("Each repositories entry must be a mapping.")
        values = dict(repository)
        for name in ("snapshot_path", "reference_repository_path"):
            values[name] = _local_path(values[name], root)
        resolved.append(TaskRepositoryInput(**values))
    settings["repositories"] = resolved
    return settings


__all__ = ["load_task_construction_config"]