"""Prepare one fixed workflow for environment building and baseline reproduction.

Only Stage 4's report and its hash-bound terminal materials are consumed. This
module reuses their paper records and experiment budget; it does not recollect
discovery/license/triage, download papers or execute an upstream draft plan.

Collection is read-only: no agent calls, workspace creation, environment build,
attempt history, config loading, runtime budget accounting or persistence.
The returned fixed_parameters become a baseline stage_input only after stage
has saved context and EnvBuildResult/WorkflowEnvBuildResult and bound their real
DocumentRefs through connect_baseline_environment. A workflow reference keeps
the complete repo catalog; an arbitrary atomic build is not its replacement.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import Any

from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import (
    EnvInspectionScope, EnvRepositoryRef, SequenceRepositoryBinding,
)
from src.contracts.models.workspace import WorkflowRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.validation.env_building_and_baseline_reproduction.common import (
    snapshot_payload, strict_json_loads,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    DocumentReader, prepare_inspection_call, read_verified, validate_collection_handoff,
)
from .connect_reproduction_context import project_reproduction_context


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LocalPathResolver = Callable[[str], str | Path]


@dataclass(frozen=True)
class PreparedBaselineReproductionInput:
    """Internal Python envelope, not a new persisted/input schema.

    source_report stays available for stage auditing; do not inline the whole
    envelope into a prompt. fixed_parameters omits context_ref/env_build_ref
    until stage persists them. IDs are caller-assigned and must be unique for
    their stage/run, never keyed solely by workflow_id or paper_id across repos.
    fixed_parameters retains the full workflow selection; environment calls use
    environment_fixed_parameters to narrow it to inspection_scope.sequence_ids.
    frozen prevents field assignment, not mutation of nested models/dicts.
    """
    source_report: ReproducibilityReport
    reproduction_context: ReproductionContext
    fixed_parameters: dict[str, Any]
    inspection_scope: EnvInspectionScope
    source_dir: Path | None
    source_materials: dict[str, Any]
    preparation_gaps: tuple[dict[str, Any], ...]


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_baseline_reproduction_input(
    report_path: str | Path, *, stage_input_id: str, reproduction_id: str,
    sequence_ids: Sequence[str], reference_criteria_refs: Mapping[str, Sequence[str]],
    inspection_scope: str, workflow: WorkflowRef, repositories: Sequence[EnvRepositoryRef],
    sequence_repository_bindings: Sequence[SequenceRepositoryBinding],
    repo_id: str | None = None, project_root: str | Path = PROJECT_ROOT,
    expected_report_ref: DocumentRef | None = None,
    read_document: DocumentReader | None = None,
    resolve_local_path: LocalPathResolver | None = None,
) -> PreparedBaselineReproductionInput:
    """Collect source-faithful context and current local material observations.

    Explicit paths and relative upstream references default to project_root.
    read_document resolves hash-bound documents; resolve_local_path maps source/
    paper locations when moving hosts. Neither mapping rewrites source identity.
    There is no directory-layout guessing or implicit URL fetching.

    The report's original experiment budget/constraints are inherited. Budget
    source is an exact pointer in the hash-verified terminal materials, so an
    overwritten live budgets.yaml cannot silently replace the declared profile.
    Runtime agent-call budgets/permissions are supplied later by stage/config.

    No analysis or invalid identity/hash is a preparation error. Missing source/
    paper files and changed paper hashes are explicit preparation gaps; stage
    decides the next action. Old paper_access observations are never current
    verification. Directory existence does not certify snapshot integrity.

    Selection and reference criteria are explicit; [] is never 'all'. Empty
    criterion lists remain empty, allowing inspection but no reference pass.
    No filter on completed/stopped/failed, owner_stage, or upstream triage decision
    silently drops a retained plan, open issue or deferred obligation.
    """
    project = Path(project_root).expanduser()
    if not project.is_absolute():
        raise ValueError("project_root must be an absolute development-repository path.")
    project = project.resolve(strict=True)
    if not project.is_dir():
        raise NotADirectoryError(project)

    def path(value: str | Path, *, mapped: bool = True) -> Path:
        resolved = resolve_local_path(str(value)) if mapped and resolve_local_path is not None else value
        local = Path(resolved).expanduser()
        return (local if local.is_absolute() else project / local).resolve()

    report_file = path(report_path, mapped=False)
    raw = report_file.read_bytes()
    reference = DocumentRef(ref=str(report_file), sha256=sha256(raw).hexdigest())
    if expected_report_ref is not None:
        expected = DocumentRef.model_validate(expected_report_ref.model_dump(mode="json"))
        if path(expected.ref) != report_file or expected.sha256 != reference.sha256:
            raise ValueError("Report path/bytes differ from expected_report_ref.")
        reference = expected
    report = ReproducibilityReport.model_validate(strict_json_loads(raw))
    context = project_reproduction_context(report, report_ref=reference, sequence_ids=sequence_ids,
        workflow=workflow, repositories=repositories, sequence_repository_bindings=sequence_repository_bindings)
    reader = read_document if read_document is not None else lambda ref: path(ref.ref).read_bytes()
    materials = strict_json_loads(read_verified(report.materials_ref, reader))
    source = context.source
    if repo_id is None:
        repo_id = next((repo.repo_id for repo in context.repositories
            if (repo.source_id, repo.commit_sha, repo.snapshot_ref) ==
               (source.source_id, source.commit_sha, source.snapshot_ref)), None)
        if repo_id is None:
            raise ValueError("Select repo_id explicitly when the report source is outside the execution catalog.")
    repository = next((repo for repo in context.repositories if repo.repo_id == repo_id), None)
    if repository is None:
        raise ValueError(f"Unknown fixed repo_id: {repo_id!r}")
    assigned = [binding.sequence_id for binding in context.sequence_repository_bindings
                if binding.sequence_id is not None and any(repo.repo_id == repo_id for repo in binding.repositories)]
    scope = EnvInspectionScope(**repository.model_dump(mode="json"), workflow=context.workflow,
        sequence_ids=assigned, inspection_scope=inspection_scope)
    materials, criteria = validate_collection_handoff(report, context, materials,
        stage_input_id=stage_input_id, reproduction_id=reproduction_id,
        reference_criteria_refs=reference_criteria_refs, inspection_scope=scope)
    source_path = path(repository.snapshot_ref)
    if path(materials["source_dir"]) != path(source.snapshot_ref):
        raise ValueError("Terminal materials source_dir differs from the fixed source snapshot.")
    gaps: list[dict[str, Any]] = []

    def gap(kind: str, description: str, document: DocumentRef, pointer: str, paper_id: str | None = None) -> None:
        gaps.append({"kind": kind, "description": description, "paper_id": paper_id,
                     "source": ReproductionRecordRef(document_ref=document, pointer=pointer).model_dump(mode="json")})

    source_available = source_path.is_dir()
    if not source_available:
        gap("unavailable_snapshot", f"Source snapshot is not an available directory at {source_path}.",
            context.workflow.definition_ref, "")
    upstream_sources = materials["source_materials"]
    paper_records = upstream_sources.get("paper_materials", [])
    by_id = {item["paper_id"]: (i, item) for i, item in enumerate(paper_records)}
    paper_access = []
    for i, pid in enumerate(source.scope.paper_ids):
        current = {"paper_id": pid, "local_path": None, "expected_sha256": None,
                   "actual_sha256": None, "status": "missing_record", "error": None}
        if pid not in by_id:
            gap("missing_paper_record", f"Terminal materials have no record for paper_id={pid!r}.",
                reference, f"/input/scope/paper_ids/{i}", pid)
        else:
            index, record = by_id[pid]
            pointer = f"/source_materials/paper_materials/{index}"
            if record["status"] != "ready":
                current["status"] = "upstream_" + record["status"]
                gap("unavailable_paper", f"Upstream paper preparation status is {record['status']!r}; retain its pending checks/error.",
                    report.materials_ref, pointer, pid)
            else:
                local = path(record["local_path"])
                current.update(local_path=str(local), expected_sha256=record["sha256"])
                try:
                    actual = _file_hash(local)
                except OSError as exc:
                    current.update(status="unavailable", error=str(exc))
                    gap("unavailable_paper", f"Cannot read {pid!r} at {local}: {exc}", report.materials_ref, pointer, pid)
                else:
                    current.update(actual_sha256=actual,
                                   status="verified_local_file" if actual == record["sha256"] else "hash_mismatch")
                    if actual != record["sha256"]:
                        gap("paper_hash_mismatch", f"Local bytes for {pid!r} differ from the indexed paper at {local}.",
                            report.materials_ref, pointer, pid)
        paper_access.append(current)
    budget_source = ReproductionRecordRef(document_ref=report.materials_ref, pointer="/budget_profile")
    fixed = {"stage_input_id": stage_input_id, "reproduction_id": reproduction_id,
             "source_report_ref": reference.model_dump(mode="json"),
             "upstream_materials_ref": report.materials_ref.model_dump(mode="json"),
             "sequence_ids": [item.sequence_id for item in context.sequences], "reference_criteria_refs": criteria,
             "execution_constraints": report.input.execution_constraints.model_dump(mode="json"),
             "budget_profile": materials["budget_profile"], "budget_source": budget_source.model_dump(mode="json")}
    sources = {"upstream_materials_ref": report.materials_ref.model_dump(mode="json"),
               "upstream_source_materials": upstream_sources,
               "source_access": {"local_path": str(source_path),
                                 "status": "available_directory" if source_available else "unavailable"},
               "repository_access": [dict(repository=repo.model_dump(mode="json"),
                    local_path=str(path(repo.snapshot_ref)),
                    status="available_directory" if path(repo.snapshot_ref).is_dir() else "unavailable")
                    for repo in context.repositories],
               "paper_access": paper_access,
               "access_notes": [
                   "upstream_source_materials retains historical observations; source_access/paper_access describe this collection only.",
                   "A readable matching paper hash does not establish PDF identity, scientific correctness or permission.",
                   "Directory availability does not verify the snapshot commit or authorize writes; runtime must verify it before workspace preparation.",
               ]}
    return PreparedBaselineReproductionInput(report, context,
        snapshot_payload(fixed, "fixed_parameters"), scope, source_path if source_available else None,
        snapshot_payload(sources, "source_materials"), tuple(gaps))


def make_inspection_request(
    prepared: PreparedBaselineReproductionInput, *, input_id: str, id_namespace: str,
) -> dict[str, Any]:
    """Return the detached request for standalone callers."""
    request, _ = prepare_repository_inspection(prepared, input_id=input_id, id_namespace=id_namespace)
    return request


def prepare_repository_inspection(
    prepared: PreparedBaselineReproductionInput, *, input_id: str, id_namespace: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Prepare the request and its output bindings in one pass before dispatch."""
    request = {"input_id": input_id, "id_namespace": id_namespace,
               "scope": prepared.inspection_scope,
               "fixed_parameters": environment_fixed_parameters(prepared),
               "reproduction_context": prepared.reproduction_context,
               "source_materials": prepared.source_materials,
               "preparation_gaps": prepared.preparation_gaps}
    return prepare_inspection_call(request)


def environment_fixed_parameters(prepared: PreparedBaselineReproductionInput) -> dict[str, Any]:
    """Keep the full workflow selection in collection; narrow only a repo call."""
    fixed = snapshot_payload(prepared.fixed_parameters, "fixed_parameters")
    fixed["sequence_ids"] = list(prepared.inspection_scope.sequence_ids)
    if "reference_criteria_refs" in fixed:
        fixed["reference_criteria_refs"] = {key: value for key, value in fixed["reference_criteria_refs"].items()
                                            if key in prepared.inspection_scope.sequence_ids}
    return fixed


def repository_snapshot_roots(prepared: PreparedBaselineReproductionInput) -> dict[str, Path]:
    """Resolve the complete catalog from collection's explicit local mapping."""
    rows = prepared.source_materials.get("repository_access", [])
    mapped = {}
    catalog = {repo.repo_id: repo for repo in prepared.reproduction_context.repositories}
    for row in rows:
        repo = EnvRepositoryRef.model_validate(row["repository"])
        if repo.repo_id in mapped or catalog.get(repo.repo_id) != repo:
            raise ValueError("Repository access mapping differs from the fixed catalog.")
        mapped[repo.repo_id] = row["local_path"]
    selected = prepared.inspection_scope.repo_id
    current = prepared.source_materials["source_access"]["local_path"]
    if selected in mapped and Path(mapped[selected]).resolve() != Path(current).resolve():
        raise ValueError("source_access differs from this repo's fixed snapshot mapping.")
    mapped[selected] = current
    result = {}
    for repo in catalog.values():
        local = Path(mapped.get(repo.repo_id, repo.snapshot_ref)).expanduser()
        if not local.is_absolute():
            raise ValueError("Each source snapshot requires an explicit absolute local mapping.")
        declared = Path(repo.snapshot_ref).expanduser()
        if declared.is_absolute() and declared.resolve() != local.resolve():
            raise ValueError("Local snapshot mapping differs from its absolute snapshot_ref.")
        result[repo.repo_id] = local.resolve()
    return result


def select_repository_input(prepared: PreparedBaselineReproductionInput, repo_id: str) -> PreparedBaselineReproductionInput:
    """Select one repo without reprojection or losing the workflow-wide catalog."""
    repository = next((repo for repo in prepared.reproduction_context.repositories if repo.repo_id == repo_id), None)
    if repository is None:
        raise ValueError(f"Unknown fixed repo_id: {repo_id!r}")
    assigned = [binding.sequence_id for binding in prepared.reproduction_context.sequence_repository_bindings
                if binding.sequence_id is not None and any(repo.repo_id == repo_id for repo in binding.repositories)]
    scope = EnvInspectionScope(**repository.model_dump(mode="json"), workflow=prepared.reproduction_context.workflow,
        sequence_ids=assigned, inspection_scope=prepared.inspection_scope.inspection_scope)
    sources = snapshot_payload(prepared.source_materials, "source_materials")
    local = repository_snapshot_roots(prepared)[repo_id]
    sources["source_access"] = dict(local_path=str(local), status="available_directory" if local.is_dir() else "unavailable")
    return replace(prepared, inspection_scope=scope, source_dir=local if local.is_dir() else None, source_materials=sources)


__all__ = ["PreparedBaselineReproductionInput", "collect_baseline_reproduction_input", "make_inspection_request",
           "prepare_repository_inspection", "environment_fixed_parameters", "repository_snapshot_roots",
           "select_repository_input"]
