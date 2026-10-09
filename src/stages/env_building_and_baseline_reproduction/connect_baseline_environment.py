"""Read-only handoff from saved repo environments to baseline reproduction.

The fixed env_build_ref names the complete workflow result. No environment is
merged, no state is captured here, and live state must be confirmed by runtime
before dispatch. History, budget and execution remain separate stage duties.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionResumeContext
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import snapshot_payload, strict_json_loads
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    DocumentReader, read_verified, validate_environment_catalog, validate_workflow_environment_documents,
)
from .baseline_collection import PreparedBaselineReproductionInput
from .connect_reproduction_history_context import initial_reproduction_resume

RepositoryKey = tuple[str, str, str]
EnvironmentResult = EnvBuildResult | WorkflowEnvBuildResult


@dataclass(frozen=True)
class BaselineEnvironmentHandoff:
    """Detached values for stage_input and initial history; not a live check.

    Caller persists stage_input, an empty attempt index and real budget/loop
    records, then calls connect_reproduction_history_context.
    """
    stage_input: dict[str, Any]
    env_build_result: EnvironmentResult
    resume: ReproductionResumeContext


def connect_baseline_environment(
    prepared: PreparedBaselineReproductionInput, *, context_ref: DocumentRef,
    env_build_result: EnvironmentResult, env_build_ref: DocumentRef,
    read_document: DocumentReader,
) -> BaselineEnvironmentHandoff:
    """Bind actual saved bytes, preserving missing/blocked required repos."""
    context_reference = DocumentRef.model_validate(context_ref.model_dump(mode="json"))
    environment_reference = DocumentRef.model_validate(env_build_ref.model_dump(mode="json"))
    context = ReproductionContext.model_validate(prepared.reproduction_context.model_dump(mode="json"))
    saved_context = ReproductionContext.model_validate(strict_json_loads(read_verified(context_reference, read_document)))
    if saved_context != context:
        raise ValueError("Saved reproduction context differs from the prepared fixed context.")
    result_type = WorkflowEnvBuildResult if isinstance(env_build_result, WorkflowEnvBuildResult) else EnvBuildResult
    build = result_type.model_validate(env_build_result.model_dump(mode="json"))
    saved_build = result_type.model_validate(strict_json_loads(read_verified(environment_reference, read_document)))
    if saved_build != build:
        raise ValueError("Saved environment result differs from the supplied handoff.")
    fixed = snapshot_payload(prepared.fixed_parameters, "fixed_parameters")
    validate_environment_catalog(build, context, sequence_ids=fixed["sequence_ids"])
    if isinstance(build, WorkflowEnvBuildResult):
        validate_workflow_environment_documents(build, read_document=read_document)
    fixed.update(context_ref=context_reference.model_dump(mode="json"),
                 env_build_ref=environment_reference.model_dump(mode="json"))
    resume = initial_reproduction_resume(build, reproduction_context=context)
    return BaselineEnvironmentHandoff(fixed, build, resume)


def make_reproduction_runtime_context(
    env_build_result: EnvironmentResult, resume: ReproductionResumeContext, *,
    reproduction_context: ReproductionContext,
    snapshot_roots: Mapping[RepositoryKey, str | Path] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Describe exact repo locations; the adapter validates and limits access.

    snapshot_roots maps exact source triples to local snapshots. Unmapped refs
    must be absolute paths. Writable roots are chosen only from validated repo
    bindings for this worker's selected sequences, never a shared parent.
    All repo rows use resume.workspace, the one shared workflow root. A repo
    with no build/environment still retains its catalog entry and planned path;
    only an unbound shared workspace produces null workspace fields. Actual
    environments and entrypoints remain in resume.repository_resumes, and a
    path never implies readiness.
    """
    context = ReproductionContext.model_validate(reproduction_context.model_dump(mode="json"))
    resume = ReproductionResumeContext.model_validate(resume.model_dump(mode="json"))
    validate_environment_catalog(env_build_result, context,
                                 sequence_ids=[item.sequence_id for item in context.sequences])
    access = snapshot_payload(extra or {}, "runtime_context")
    if "writable_roots" in access:
        raise ValueError("Writable roots are derived from validated repo bindings by the agent adapter.")

    def location(repository) -> str:
        key = (repository.source_id, repository.commit_sha, repository.snapshot_ref)
        path = Path(cast(str | Path, (snapshot_roots or {}).get(key, repository.snapshot_ref))).expanduser()
        if not path.is_absolute():
            raise ValueError("Each repo snapshot needs an explicit absolute local location.")
        return str(path.resolve())

    anchor_snapshot = location(context.source)
    if "snapshot_root" in access and access["snapshot_root"] != anchor_snapshot:
        raise ValueError("runtime_context.snapshot_root differs from the anchor snapshot location.")
    access["snapshot_root"] = anchor_snapshot
    workspace = resume.workspace
    root = None
    if workspace is not None:
        path = Path(workspace.workspace_ref).expanduser()
        if not path.is_absolute():
            raise ValueError("Workflow workspaces must have explicit absolute roots.")
        root = str(path.resolve())
    rows = [dict(repository=item.repository.model_dump(mode="json"),
                 workspace_id=None if workspace is None else workspace.workspace_id,
                 workspace_root=root, snapshot_root=location(item.repository))
            for item in resume.repository_resumes]
    if "repository_runtime" in access and access["repository_runtime"] != rows:
        raise ValueError("runtime_context.repository_runtime differs from the repo handoff.")
    access["repository_runtime"] = rows
    return access


__all__ = ["BaselineEnvironmentHandoff", "connect_baseline_environment", "make_reproduction_runtime_context"]
