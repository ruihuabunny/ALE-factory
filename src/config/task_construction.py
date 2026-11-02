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


def _read_config(
    config_path: str | Path,
    *,
    project_root: str | Path | None = None,
) -> tuple[dict[str, Any], Path]:
    base = Path(project_root).expanduser().resolve() if project_root is not None else _PROJECT_ROOT
    source = _local_path(config_path, base)
    if source.suffix.lower() not in {".yaml", ".yml"}:
        raise ValueError(f"Expected a YAML config (.yaml or .yml): {source}")
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError(f"Task-construction config must be a mapping: {source}")
    settings = dict(raw)
    root = base if project_root is not None else _local_path(settings.get("project_root") or base, base)
    return settings, root


def _resolve_task_options(raw: Mapping[str, Any], root: Path) -> dict[str, Any]:
    settings = dict(raw)
    required = {"report_path", "workflow_id", "task_id", "repositories"}
    if missing := required - settings.keys():
        raise ValueError(f"Missing task-construction config fields: {sorted(missing)}")
    settings["project_root"] = root
    for name in (
        "report_path", "baseline_result_path", "taskspaces_root", "run_dir",
        "prompt_path", "schema_path",
        "finder_prompt_path", "finder_schema_path", "rubrics_prompt_path", "rubrics_schema_path",
        "env_inspection_path", "env_build_path", "env_requirement_prompt_path", "env_requirement_schema_path",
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


def load_task_construction_config(
    config_path: str | Path,
    *,
    project_root: str | Path | None = None,
) -> dict[str, Any]:
    """Load one task's YAML as resolved stage arguments.

    Relative config paths use project_root or the installed project root. YAML
    may declare project_root; the explicit argument takes precedence. All host
    paths use that final root, while repo-internal destinations stay relative.
    Only configuration is read here; materials and agents belong to the stage.
    """
    raw, root = _read_config(config_path, project_root=project_root)
    return _resolve_task_options(raw, root)


def load_task_construction_batch_config(
    config_path: str | Path,
    *,
    project_root: str | Path | None = None,
    output_root: str | Path | None = None,
) -> dict[str, Any]:
    """Resolve YAML inputs + shared runtime for sequential task construction.

    Each input overrides shared stage arguments; lists and mappings are replaced
    as whole values. runtime.output_root holds batch indexes and default job
    logs. Relative paths use the final project root, including explicit CLI
    output_root overrides. A flat single-task YAML remains a one-item batch.
    """
    raw, root = _read_config(config_path, project_root=project_root)
    if "inputs" not in raw:
        inputs = [_resolve_task_options(raw, root)]
        configured_output = "runs/task_construction"
    else:
        entries = raw["inputs"]
        runtime = raw.get("runtime", {})
        if not isinstance(entries, list) or not entries:
            raise ValueError("inputs must be a nonempty list of task mappings.")
        if not isinstance(runtime, Mapping):
            raise ValueError("runtime must be a mapping.")
        shared = dict(runtime)
        configured_output = shared.pop("output_root", "runs/task_construction")
        inputs = []
        for entry in entries:
            if not isinstance(entry, Mapping):
                raise ValueError("Each inputs entry must be a task mapping.")
            inputs.append(_resolve_task_options({**shared, **entry}, root))
    return {
        "project_root": root, "inputs": inputs,
        "output_root": _local_path(output_root if output_root is not None else configured_output, root),
    }


__all__ = ["load_task_construction_config", "load_task_construction_batch_config"]
