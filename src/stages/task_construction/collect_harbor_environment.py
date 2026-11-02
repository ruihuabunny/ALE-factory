"""Collect an inline environment context independently of the serial agent chain.

No sandbox session, source mounts or source-file copying. This worker writes its
own invocation record, leaving the outer stage's manifest to its main thread.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
import json
import math
from pathlib import Path
import tomllib
from typing import Any

from ...agents.task_construction import collect_env_requirement_as_harbor
from ...contracts.models.task_construction.env_inspection_context import EnvInspectionContext
from ...contracts.models.task_construction.harbor_env_requirement import HarborEnvRequirementResult
from ...contracts.validation.task_construction.eval.eval_construction import validate_taskspace_path


@dataclass(frozen=True)
class HarborEnvironmentRun:
    result_path: Path
    environment_path: Path
    task_config_path: Path
    file_paths: tuple[Path, ...]
    result: HarborEnvRequirementResult


def _toml_value(value: Any) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("TOML environment values must be finite.")
        return str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(json.dumps(str(key)) + " = " + _toml_value(item)
                                  for key, item in value.items()) + " }"
    raise ValueError(f"Unsupported TOML value: {type(value).__name__}; omit unknown values.")


def run_harbor_environment_collection(
    context: EnvInspectionContext, *, task: Path, record_dir: Path,
    workspace: Path, previous_file_paths: list[str], **agent_options: Any,
) -> HarborEnvironmentRun:
    """One host-side read-only agent call followed by stage-owned persistence.

    All model output is retained before file destinations are checked. Copy
    requests are recorded as unresolved, never followed: an inline-only call
    cannot establish that a host source path is an approved readable asset.
    """
    # Reuse the stage's atomic writers without creating an import-time cycle.
    from .eval.eval_construction import _write_json, _write_text

    record_dir.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    record = {"status": "running", "context_path": str(record_dir / "context.json")}
    _write_json(record_dir / "context.json", context.model_dump(mode="json"))
    _write_json(record_dir / "run.json", record)
    try:
        result = collect_env_requirement_as_harbor(context, workspace=workspace, **agent_options)
        result_path = record_dir / "agent_result.json"
        _write_json(result_path, result.model_dump(mode="json"))
        environment = validate_taskspace_path(task, "environment")
        destinations = [validate_taskspace_path(environment, item.path) for item in result.files]
        for index, destination in enumerate(destinations):
            if any(destination.is_relative_to(other) or other.is_relative_to(destination)
                   for other in destinations[:index]):
                raise ValueError("Environment output paths overlap or repeat.")
        old_paths = [validate_taskspace_path(environment, Path(name).relative_to(environment))
                     for name in previous_file_paths]
        task_config = validate_taskspace_path(task, "task.toml")
        config = tomllib.loads(task_config.read_text(encoding="utf-8")) if task_config.exists() else {}
        # The model returns TOML text: free-form JSON objects are unsupported by
        # Codex output schemas. Parse only the environment table on the host.
        proposed = tomllib.loads(result.environment_config)
        if set(proposed) != {"environment"} or not isinstance(proposed["environment"], dict):
            raise ValueError("environment_config must contain only a TOML [environment] table.")
        # Preserve every other task.toml section; replace this stage-owned table.
        config["environment"] = proposed["environment"]
        config_lines = [json.dumps(key) + " = " + _toml_value(value)
                        for key, value in config.items() if not isinstance(value, dict)]
        for key, table in config.items():
            if isinstance(table, dict):
                header = key if key.isascii() and key.replace("_", "").isalnum() else json.dumps(key)
                config_lines.extend(["", f"[{header}]"])
                config_lines.extend(json.dumps(name) + " = " + _toml_value(value)
                                    for name, value in table.items())
        config_text = "\n".join(config_lines).lstrip("\n") + "\n"
        tomllib.loads(config_text)
        for item, destination in zip(result.files, destinations):
            _write_text(destination, item.content)
            destination.chmod(0o755 if item.executable else 0o644)
        for old_path in old_paths:
            if old_path not in destinations:
                old_path.unlink(missing_ok=True)
        _write_text(task_config, config_text)
        record.update(
            status="collected", result_path=str(result_path), environment_path=str(environment),
            task_config_path=str(task_config), file_paths=[str(path) for path in destinations],
            pending_copy_files=[item.model_dump(mode="json") for item in result.copy_files],
        )
        _write_json(record_dir / "run.json", record)
        return HarborEnvironmentRun(result_path, environment, task_config, tuple(destinations), result)
    except BaseException as exc:
        record.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
        try:
            _write_json(record_dir / "run.json", record)
        except Exception as record_error:
            exc.add_note(f"Could not save environment diagnostics: {record_error}")
        raise


__all__ = ["HarborEnvironmentRun", "run_harbor_environment_collection"]
