"""Shared structural, serialization and call-file checks.

No agent/runtime imports and no model calls. These utilities preserve the
original adapter's strict JSON snapshots, path checks and schema comparison.
Filesystem isolation beyond these path checks remains a stage/runtime duty.
"""
from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from ...models.reproducibility_analysis.common import DocumentRef

ResultT = TypeVar("ResultT", bound=BaseModel)
WorkerAction = Literal["reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"]


def strict_json_loads(raw: str | bytes | bytearray) -> Any:
    """Reject ambiguous duplicate keys and non-finite JSON numbers."""
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON object key: {key!r}")
            result[key] = value
        return result

    result = json.loads(raw, object_pairs_hook=pairs)
    json.dumps(result, allow_nan=False)  # Also rejects exponent overflow (1e400).
    return result

def json_value(value: Any) -> Any:
    """Copy mutable inputs into JSON values without editing the caller's models."""
    if isinstance(value, BaseModel):
        return json_value(value.model_dump(mode="json"))
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("Payload object keys must be strings.")
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise TypeError(f"Unsupported prompt value: {type(value).__name__}")


def snapshot_payload(value: Mapping[str, Any], label: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{label} must be a mapping.")
    return json.loads(json.dumps(json_value(value), ensure_ascii=False, allow_nan=False))


def contract_data(model: type[ResultT], value: Any) -> dict[str, Any]:
    # JSON roundtrip also checks mutated/model_construct instances.
    return model.model_validate_json(
        json.dumps(json_value(value), ensure_ascii=False, allow_nan=False)
    ).model_dump(mode="json")


def require_keys(payload: Mapping[str, Any], *keys: str) -> None:
    missing = [key for key in keys if key not in payload]
    if missing:
        raise ValueError(f"Missing call binding(s): {', '.join(missing)}")


def nonempty_text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"{label} must be a nonempty string without surrounding whitespace.")
    return value


def unique_ids(value: Any, label: str, *, nonempty: bool = False) -> list[str]:
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f"{label} must be {'a nonempty' if nonempty else 'a'} list.")
    for item in value:
        nonempty_text(item, label)
    if len(set(value)) != len(value):
        raise ValueError(f"{label} must not contain duplicates.")
    return value


def match_bindings(actual: Mapping[str, Any], expected: Mapping[str, Any], label: str) -> None:
    for key, value in expected.items():
        if key not in actual or actual[key] != value:
            raise ValueError(f"{label}.{key} differs from the fixed call binding.")


def _overlaps(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def validate_call_files(
    *, runtime_context: Mapping[str, Any], workspace_binding: Mapping[str, Any] | None,
    writable: bool, workspace: str | Path, run_dir: str | Path,
    project_root: Path, prompt_path: str | Path, schema_path: str | Path,
    output_model: type[ResultT],
) -> tuple[Path, Path, dict[str, Any], Path, str, Path]:
    """Resolve/check one call's files; do not create directories or run tools."""
    runtime = Path(workspace).expanduser().resolve(strict=True)
    logs = Path(run_dir).expanduser().resolve()
    if not runtime.is_dir():
        raise NotADirectoryError(runtime)
    access = snapshot_payload(runtime_context, "runtime_context")
    require_keys(access, "snapshot_root")
    source = Path(nonempty_text(access["snapshot_root"], "snapshot_root")).expanduser()
    if not source.is_absolute():
        raise ValueError("runtime_context.snapshot_root must be an absolute resolved location.")
    source = source.resolve()  # A missing/unreadable snapshot can yield a blocked inspection.
    if _overlaps(logs, source) or _overlaps(logs, runtime):
        raise ValueError("run_dir must be separate from snapshot_root and runtime workspace.")
    if writable:
        if workspace_binding is None:
            raise ValueError("A writable call requires a stage-bound WorkspaceRef.")
        if _overlaps(runtime, source) or _overlaps(runtime, project_root):
            raise ValueError("Writable workspace must be separate from source and ALE-factory.")
        ref_path = Path(workspace_binding["workspace_ref"]).expanduser()
        if ref_path.is_absolute() and ref_path.resolve() != runtime:
            raise ValueError("workspace does not match the absolute WorkspaceRef.workspace_ref.")
    instructions = Path(prompt_path).expanduser().resolve(strict=True).read_text(encoding="utf-8")
    if not instructions.strip():
        raise ValueError("The selected prompt is empty.")
    schema = Path(schema_path).expanduser().resolve(strict=True)
    if json.loads(schema.read_text(encoding="utf-8")) != output_model.model_json_schema(mode="validation"):
        raise ValueError(f"Schema differs from {output_model.__name__}; export the current contracts first.")

    return runtime, logs, access, source, instructions, schema


DocumentReader = Callable[[DocumentRef], bytes]


@dataclass(frozen=True)
class ManifestIssue:
    code: str
    path: str
    message: str


class ManifestValidationError(ValueError):
    def __init__(self, issues: Sequence[ManifestIssue]):
        self.issues = tuple(issues)
        super().__init__("; ".join(f"{i.code} at {i.path}: {i.message}" for i in self.issues))


def raise_issues(issues: Sequence[ManifestIssue]) -> None:
    if issues:
        raise ManifestValidationError(issues)