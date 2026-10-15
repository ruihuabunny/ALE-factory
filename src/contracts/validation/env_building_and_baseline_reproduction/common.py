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
from typing import Any, Literal, TypeVar, cast

from pydantic import BaseModel

from ...models.reproducibility_analysis.common import DocumentRef

ResultT = TypeVar("ResultT", bound=BaseModel)


class GitDocumentBytes(bytes):
    """Bytes resolved by the stage from a recorded Git object, not a live path.

    Only the authorized reader constructs this marker. Legacy DocumentRef
    digests remain transport metadata; the retained Git version is authoritative.
    """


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


def environment_binding_data(value: Any) -> Any:
    """Compare machine environment bindings, excluding descriptive observations."""
    if value is None:
        return None
    data = json_value(value)
    return {
        **{key: data[key] for key in (
            "environment_id", "workspace_id", "repo_id", "environment_ref", "manifest_ref")},
        "managers": sorted(data["managers"]),
        "runtimes": {row["name"]: {key: row[key] for key in (
            "name", "version", "working_directory", "argv_prefix")} for row in data["runtimes"]},
    }


def repository_observation_data(rows: Any) -> dict[str, Any]:
    """Keep endpoints/environment facts and gap presence, not gap wording."""
    return {row["repository"]["repo_id"]: {
        **{key: row[key] for key in ("repository", "input_state_ref", "output_state_ref")},
        "environment": environment_binding_data(row["environment"]),
        "has_capture_gaps": bool(row["capture_gaps"]),
    } for row in json_value(rows)}


def attempt_record_identity(value: Any) -> dict[str, Any]:
    """Bind a history entry to its call without comparing prose/source copies."""
    data = json_value(value)
    identity = {key: data[key] for key in (
        "attempt_id", "attempt_index", "input_id", "stage_input_id", "reproduction_id",
        "contract_status", "execution_status", "input_state_ref", "output_state_ref")}
    identity["repository_states"] = repository_observation_data(data["repository_states"])
    return identity


def _overlaps(left: Path, right: Path) -> bool:
    return left == right or left in right.parents or right in left.parents


def _repository_runtime_files(
    access: dict[str, Any], bindings: Sequence[Mapping[str, Any]],
    selected: Sequence[Mapping[str, Any]] | None, *, runtime: Path, logs: Path,
    source: Path, project_root: Path, writable: bool,
    workspace_binding: Mapping[str, Any] | None,
    shared_writable_paths: Sequence[str] = (),
) -> None:
    """Resolve one shared root and derive only explicitly selected repo writes.

    Binding rows contain repository identities, not independent workspaces.
    shared_writable_paths is a separate stage-owned allowance; runtime prose
    cannot enlarge it. These checks do not replace an execution sandbox.
    """
    from ...models.workspace import WorkspaceRef, WorkspaceRepositoryRef
    from .workspace_semantics import validate_workspace, validate_repository_catalog, repository_data, canonical_path, under

    ws = None if workspace_binding is None else WorkspaceRef.model_validate(workspace_binding)
    catalog = {} if ws is None else validate_workspace(ws)
    bound = {}
    for item in bindings:
        require_keys(item, "repository")
        repo = WorkspaceRepositoryRef.model_validate(item["repository"])
        if repo.repo_id in bound:
            raise ValueError("Repository call bindings must have unique repo_id values.")
        if ws is not None and (repo.repo_id not in catalog or repository_data(repo) != repository_data(catalog[repo.repo_id])):
            raise ValueError("Repository call binding differs from the shared workspace catalog.")
        if "workspace" in item and item["workspace"] != workspace_binding:
            raise ValueError("Repository call bindings cannot allocate separate workspaces.")
        bound[repo.repo_id] = repo
    validate_repository_catalog(None if ws is None else ws.workflow, list(bound.values()))
    if ws is not None and set(bound) != set(catalog):
        raise ValueError("Repository call bindings must retain the complete shared-workspace catalog.")
    if writable and selected is None:
        raise ValueError("Writable calls require an explicit fixed selected_repositories list.")
    chosen = list(bound.values()) if selected is None else [WorkspaceRepositoryRef.model_validate(item) for item in selected]
    selected_ids = unique_ids([repo.repo_id for repo in chosen], "selected_repositories", nonempty=writable)
    for repo in chosen:
        if repo.repo_id not in bound or repository_data(repo) != repository_data(bound[repo.repo_id]):
            raise ValueError("Selected repository differs from the fixed catalog entry.")
    rows = access.get("repository_runtime")
    if not isinstance(rows, list) or len(rows) != len(bound):
        raise ValueError("repository_runtime must cover every fixed repo exactly once.")
    sources = [source]
    roots: dict[str, Path] = {}
    shared_root: Path | None = None
    seen = set()
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("repository_runtime entries must be objects.")
        row = cast(dict[str, Any], row)  # snapshot_payload produces mutable JSON objects.
        require_keys(row, "repository", "workspace_id", "workspace_root", "snapshot_root")
        repo = WorkspaceRepositoryRef.model_validate(row["repository"])
        if repo.repo_id not in bound or repo.repo_id in seen or repository_data(repo) != repository_data(bound[repo.repo_id]):
            raise ValueError("repository_runtime contains a duplicate or changed repo binding.")
        seen.add(repo.repo_id)
        if "repo_id" in row and row["repo_id"] != repo.repo_id:
            raise ValueError("repository_runtime.repo_id differs from its fixed repository.")
        snapshot = Path(nonempty_text(row["snapshot_root"], "repository snapshot_root")).expanduser()
        if not snapshot.is_absolute():
            raise ValueError("Each repository snapshot_root must be absolute.")
        snapshot = snapshot.resolve()
        declared = Path(repo.snapshot_ref).expanduser()
        if declared.is_absolute():
            if declared.resolve() != snapshot:
                raise ValueError("snapshot_root differs from its fixed repository snapshot_ref.")
            sources.append(declared.resolve())
        sources.append(snapshot)
        row["snapshot_root"] = str(snapshot)
        row["repo_id"] = repo.repo_id
        if ws is None:
            if row["workspace_id"] is not None or row["workspace_root"] is not None:
                raise ValueError("An unbound workspace requires null runtime workspace fields.")
            if row.get("repository_path") is not None or row.get("default_python_argv_prefix") is not None:
                raise ValueError("An unbound workspace cannot declare a repo runtime entrypoint.")
            row.update(workspace_available=False, repository_available=False)
            continue
        if row["workspace_id"] != ws.workspace_id:
            raise ValueError("All repos must share the fixed workflow workspace_id.")
        root = Path(nonempty_text(row["workspace_root"], "workspace_root")).expanduser()
        if not root.is_absolute():
            raise ValueError("The shared workspace_root must be absolute.")
        root = root.resolve()
        if shared_root is not None and shared_root != root:
            raise ValueError("All repo runtime rows must use one shared workspace_root.")
        shared_root = root
        reference = Path(ws.workspace_ref).expanduser()
        if reference.is_absolute() and reference.resolve() != root:
            raise ValueError("workspace_root differs from its fixed WorkspaceRef.")
        if writable and not root.is_dir():
            raise NotADirectoryError(root)
        canonical_path(repo.repo_path, "repository.repo_path")
        directory = root / repo.repo_path
        if directory.resolve() != directory or (directory / ".venv").resolve() != directory / ".venv":
            raise ValueError("Repo/venv paths cannot be symlinked into another repo or source.")
        if directory.exists() and not directory.is_dir():
            raise NotADirectoryError(directory)
        expected_repo = str(directory)
        expected_python = [str(directory / ".venv" / "bin" / "python")]
        if row.get("repository_path", expected_repo) != expected_repo:
            raise ValueError("repository_path differs from the registered repo_path.")
        if row.get("default_python_argv_prefix", expected_python) != expected_python:
            raise ValueError("Default Python must belong to this repo's .venv.")
        row.update(workspace_root=str(root), repository_path=expected_repo,
                   default_python_argv_prefix=expected_python, workspace_available=root.is_dir(),
                   repository_available=directory.is_dir())
        roots[repo.repo_id] = directory
    if shared_root is not None and any(_overlaps(shared_root, item) for item in [project_root, logs, *sources]):
        raise ValueError("Shared workspace must be separate from factory, logs and every snapshot.")
    if any(_overlaps(logs, item) for item in sources):
        raise ValueError("run_dir must be separate from every source snapshot.")
    active = [roots[key] for key in selected_ids if key in roots]
    shared = []
    for path in unique_ids(list(shared_writable_paths), "shared_writable_paths"):
        canonical_path(path, "shared_writable_paths")
        if ws is None or shared_root is None:
            raise ValueError("Shared write allowances require the bound workflow workspace.")
        if any(under(path.casefold(), repo.repo_path.casefold()) or under(repo.repo_path.casefold(), path.casefold()) for repo in bound.values()):
            raise ValueError("Shared write allowances must not overlap or contain any repo root.")
        target = shared_root / path
        if target.resolve() != target:
            raise ValueError("Shared write paths must not follow symlinks.")
        shared.append(target)
    if writable and (ws is None or shared_root is None or runtime != shared_root):
        raise ValueError("Writable runtime cwd must be the one bound shared workspace root.")
    access["writable_roots"] = [str(path) for path in [*active, *shared]] if writable else []


def validate_call_files(
    *, runtime_context: Mapping[str, Any], workspace_binding: Mapping[str, Any] | None,
    writable: bool, workspace: str | Path, run_dir: str | Path,
    project_root: Path, prompt_path: str | Path, schema_path: str | Path,
    output_model: type[ResultT],
    repository_bindings: Sequence[Mapping[str, Any]] = (),
    selected_repositories: Sequence[Mapping[str, Any]] | None = None,
    shared_writable_paths: Sequence[str] = (),
) -> tuple[Path, Path, dict[str, Any], Path, str, Path]:
    """Resolve/check one call's files; do not create directories or run tools."""
    runtime = Path(workspace).expanduser().resolve(strict=True)
    logs = Path(run_dir).expanduser().resolve()
    if not runtime.is_dir():
        raise NotADirectoryError(runtime)
    access = snapshot_payload(runtime_context, "runtime_context")
    if "writable_roots" in access or "shared_writable_paths" in access:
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
            writable=writable, workspace_binding=workspace_binding, shared_writable_paths=shared_writable_paths)
    elif access.get("repository_runtime"):
        raise ValueError("repository_runtime requires validated repository call bindings.")
    elif writable or workspace_binding is not None or shared_writable_paths:
        raise ValueError("Bound workspace calls require explicit complete repository_bindings and runtime rows.")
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
