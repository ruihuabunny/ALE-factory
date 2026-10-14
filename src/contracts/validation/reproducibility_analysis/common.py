"""Serialization, call-file checks and output binding validation; no agent imports."""
from __future__ import annotations
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import fields, is_dataclass
from pathlib import Path
from typing import Any, TypeVar
from pydantic import BaseModel
ResultT = TypeVar("ResultT", bound=BaseModel)

def json_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: json_value(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("JSON input mappings must have string keys.")
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return value


def validate_identifier(value: object, label: str) -> None:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{label} must be a non-empty, whitespace-trimmed string.")


def validate_unique(values: Sequence[Any], label: str) -> None:
    keys = [json.dumps(json_value(value), sort_keys=True, allow_nan=False) for value in values]
    if len(keys) != len(set(keys)):
        raise ValueError(f"{label} contains duplicate selections.")


def validate_instructions(values: Sequence[str], label: str, *, required: bool = False) -> None:
    if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
        raise TypeError(f"{label} must be a sequence of strings, not one string.")
    if (required and not values) or any(not isinstance(item, str) or not item.strip() for item in values):
        raise ValueError(f"{label} must contain explicit, non-empty instructions.")


def typed_items(value: Any, accepted: tuple[type, ...], label: str) -> tuple[Any, ...]:
    if value is None:
        return ()
    if isinstance(value, accepted):
        return (value,)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        result = tuple(value)
        if all(isinstance(item, accepted) for item in result):
            return result
    raise TypeError(f"{label} must contain existing typed context/plan objects.")


def validate_call_files(
    source: Path, runtime: Path, logs: Path, prompt: str,
    schema: Any, output_model: type[BaseModel],
) -> None:
    for label, path in (("source_dir", source), ("workspace", runtime)):
        if not path.is_dir():
            raise NotADirectoryError(f"{label} must be a directory: {path}")
    if logs.is_relative_to(source):
        raise ValueError("run_dir must be outside the source snapshot.")
    if logs.exists() and not logs.is_dir():
        raise NotADirectoryError(logs)
    if not prompt.strip():
        raise ValueError("prompt_path must contain instructions; the repository stub is empty.")
    if not isinstance(schema, dict) or schema.get("title") != output_model.__name__:
        raise ValueError(f"schema_path must be the exported {output_model.__name__} schema.")


def make_output_validator(
    output_model: type[ResultT], expected_bindings: Mapping[str, Any], *,
    plan_id: str | None = None,
    semantic_validator: Callable[[ResultT], None] | None = None,
) -> Callable[[str], ResultT]:
    """Freeze expected identities and validate inside runner's invalid_output gate."""
    expected = json.loads(json.dumps(json_value(expected_bindings), allow_nan=False))

    def validate(text: str) -> ResultT:
        result = output_model.model_validate_json(text)
        payload = result.model_dump(mode="json")
        for key, value in expected.items():
            if payload[key] != value:
                raise ValueError(f"Output changed the caller's {key} binding.")
        if plan_id is not None and payload["plan"]["plan_id"] != plan_id:
            raise ValueError("Output changed the caller's plan_id binding.")
        if semantic_validator is not None:
            semantic_validator(result)
        return result

    return validate