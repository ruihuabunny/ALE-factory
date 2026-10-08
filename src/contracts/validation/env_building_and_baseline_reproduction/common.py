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


def _repository_runtime_files(
    access: dict[str, Any], bindings: Sequence[Mapping[str, Any]],
    selected: Sequence[Mapping[str, Any]] | None, *, runtime: Path, logs: Path,
    source: Path, project_root: Path, writable: bool,
    workspace_binding: Mapping[str, Any] | None,
) -> None:
    """Bind declared runtime paths to the already validated repository catalog.

    No runtime text grants write access: the selected fixed repository bindings
    supply its upper bound. Stage still owns process isolation and nested-file
    link/hardlink checks; resolving roots alone is not a filesystem sandbox.
    """
    def key(repository: Mapping[str, Any]) -> tuple[str, str, str]:
        return tuple(repository[field] for field in ("source_id", "commit_sha", "snapshot_ref"))

    catalog = {key(item["repository"]): item for item in bindings}
    if len(catalog) != len(bindings):
        raise ValueError("Repository call bindings must be unique.")
    selected_keys = set(catalog) if selected is None else {key(item) for item in selected}
    if not selected_keys <= catalog.keys():
        raise ValueError("Selected repositories must belong to the fixed call bindings.")
    rows = access.get("repository_runtime")
    if not isinstance(rows, list) or len(rows) != len(catalog):
        raise ValueError("repository_runtime must cover every bound repository exactly once.")
    sources = [source]
    roots: dict[tuple[str, str, str], Path] = {}
    seen: set[tuple[str, str, str]] = set()
    workspace_ids: set[str] = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("repository_runtime entries must be objects.")
        require_keys(row, "repository", "workspace_id", "workspace_root", "snapshot_root")
        identity = key(row["repository"])
        if identity not in catalog or identity in seen:
            raise ValueError("repository_runtime contains an unbound or duplicate repository.")
        seen.add(identity)
        snapshot = Path(nonempty_text(row["snapshot_root"], "repository snapshot_root")).expanduser()
        if not snapshot.is_absolute():
            raise ValueError("Each repository snapshot_root must be absolute.")
        snapshot = snapshot.resolve()
        declared_snapshot = Path(identity[2]).expanduser()
        # Stage may explicitly resolve a stored snapshot reference to a relocated
        # local copy. Neither the declared absolute location nor the mapped copy
        # may become writable; relocation changes access, not source identity.
        if declared_snapshot.is_absolute():
            sources.append(declared_snapshot.resolve())
        sources.append(snapshot)
        row["snapshot_root"] = str(snapshot)
        binding = catalog[identity]["workspace"]
        if binding is None:
            if row["workspace_id"] is not None or row["workspace_root"] is not None:
                raise ValueError("A missing bound workspace requires null runtime workspace fields.")
            if row.get("repository_path") is not None or row.get("default_python_argv_prefix") is not None:
                raise ValueError("An unavailable repository cannot declare a runtime entrypoint.")
            row["workspace_available"] = False
            continue
        workspace_id = binding["workspace_id"]
        if row["workspace_id"] != workspace_id or workspace_id in workspace_ids:
            raise ValueError("repository_runtime workspace_id differs from its unique fixed binding.")
        workspace_ids.add(workspace_id)
        root = Path(nonempty_text(row["workspace_root"], "repository workspace_root")).expanduser()
        if not root.is_absolute():
            raise ValueError("Each repository workspace_root must be absolute.")
        # Saved workspace bindings remain useful to read-only finalisation and
        # to calls selecting other repositories after a directory is unmounted.
        # Canonical paths still enforce all identity and overlap checks below.
        root = root.resolve()
        available = root.is_dir()
        if writable and identity in selected_keys and not available:
            raise NotADirectoryError(root)
        reference = Path(binding["workspace_ref"]).expanduser()
        if reference.is_absolute() and reference.resolve() != root:
            raise ValueError("repository workspace_root differs from its fixed WorkspaceRef.")
        repo = root / "repo"
        if repo.resolve() != repo or (repo / ".venv").resolve() != repo / ".venv":
            raise ValueError("Repository or venv directory must not escape its bound workspace via symlinks.")
        expected_repo = str(repo)
        expected_python = [str(repo / ".venv" / "bin" / "python")]
        if row.get("repository_path", expected_repo) != expected_repo:
            raise ValueError("repository_path must be the bound workspace's repo directory.")
        if row.get("default_python_argv_prefix", expected_python) != expected_python:
            raise ValueError("Default Python entrypoint must belong to the repository's own venv.")
        row.update(workspace_root=str(root), repository_path=expected_repo,
                   default_python_argv_prefix=expected_python, workspace_available=available)
        roots[identity] = root
    for index, root in enumerate(roots.values()):
        if any(_overlaps(root, item) for item in [project_root, logs, *sources]):
            raise ValueError("Repository workspaces must be separate from factory, logs and all snapshots.")
        if any(_overlaps(root, other) for other in list(roots.values())[:index]):
            raise ValueError("Different repository workspace roots must be disjoint.")
    if any(_overlaps(logs, item) for item in sources):
        raise ValueError("run_dir must be separate from every repository snapshot.")
    active = [root for identity, root in roots.items() if identity in selected_keys]
    if writable:
        if runtime not in active:
            raise ValueError("Writable runtime cwd must be a selected bound repository workspace root.")
        if workspace_binding is not None:
            anchor = next((roots[identity] for identity in roots
                if identity in selected_keys and catalog[identity]["workspace"]["workspace_id"]
                == workspace_binding["workspace_id"]), None)
            if anchor is not None and runtime != anchor:
                raise ValueError("Use the selected anchor repository as the CLI workspace.")
    access["writable_roots"] = [str(root) for root in active] if writable else []


def validate_call_files(
    *, runtime_context: Mapping[str, Any], workspace_binding: Mapping[str, Any] | None,
    writable: bool, workspace: str | Path, run_dir: str | Path,
    project_root: Path, prompt_path: str | Path, schema_path: str | Path,
    output_model: type[ResultT],
    repository_bindings: Sequence[Mapping[str, Any]] = (),
    selected_repositories: Sequence[Mapping[str, Any]] | None = None,
) -> tuple[Path, Path, dict[str, Any], Path, str, Path]:
    """Resolve/check one call's files; do not create directories or run tools."""
    runtime = Path(workspace).expanduser().resolve(strict=True)
    logs = Path(run_dir).expanduser().resolve()
    if not runtime.is_dir():
        raise NotADirectoryError(runtime)
    access = snapshot_payload(runtime_context, "runtime_context")
    if "writable_roots" in access:
        raise ValueError("Writable roots are derived from fixed bindings, not runtime_context text.")
    require_keys(access, "snapshot_root")
    source = Path(nonempty_text(access["snapshot_root"], "snapshot_root")).expanduser()
    if not source.is_absolute():
        raise ValueError("runtime_context.snapshot_root must be an absolute resolved location.")
    source = source.resolve()  # A missing/unreadable snapshot can yield a blocked inspection.
    if _overlaps(logs, source) or _overlaps(logs, runtime):
        raise ValueError("run_dir must be separate from snapshot_root and runtime workspace.")
    if repository_bindings:
        _repository_runtime_files(access, repository_bindings, selected_repositories,
            runtime=runtime, logs=logs, source=source, project_root=project_root.resolve(),
            writable=writable, workspace_binding=workspace_binding)
    elif access.get("repository_runtime"):
        raise ValueError("repository_runtime requires validated repository call bindings.")
    elif writable:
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
