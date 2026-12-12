"""Collect one workflow's inputs for quality-suitability triage.


Call three existing connectors, resolve the budget, and use PaperClient to prepare all selected papers.
Consume upstream results as validated artifacts; this module checks only file pairing for this call and does not rerun upstream
semantic validators / evaluator, assemble prompts, call agents, or generate reports.

Admission follows passes_license_filter: allow / review continue; reject returns an explicit
SkippedTriageInput. License review and its pending_checks are preserved unchanged.
Paper ready / needs_resolution / failed statuses are also retained unchanged for later analysis.

The budget YAML/JSON layout is not fixed, so the caller supplies budget_loader(ref).
It must return the actual budget for that pinned reference and raise on parsing failure; neither an empty mapping
nor a reference string may replace the budget. No resource threshold is preset and existing contracts are unchanged.

Example usage (policy and load_budget_profile are supplied by the stage configuration entry point):
    result = collect_triage_input(
        manifest_path, license_decision_path,
        workflow_id=workflow_id, scope_id=scope_id,
        policy=policy, budget_loader=load_budget_profile,
    )
    if isinstance(result, SkippedTriageInput):
        # The batch entry point records result.reason and the original license decision.
        ...
    else:
        # run_dir is an absolute path created by the caller specifically for this workflow.
        write_paper_materials(result, run_dir / "paper_materials.json")
        # Agents subsequently consume result.triage_input, its context, and materials.

Note: ALEWorkspace.source_dir is the access path to source under analysis and is not automatically the Codex
runtime working directory. This module neither searches for nor creates .git, and does not change the runner sandbox.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Any

from src.contracts.models.quality_suitability_triage.triage import (
    TriageInput,
    TriagePolicy,
)

from .connect_ale_workspace import (
    PROJECT_ROOT,
    ALEWorkspace,
    connect_ale_workspace,
)
from .connect_license_gate import (
    PreparedLicenseGateInput,
    connect_license_gate,
    passes_license_filter,
)
from .connect_repo_discovery import (
    PreparedRepoDiscoveryInput,
    connect_repo_discovery,
)

if TYPE_CHECKING:
    from src.integrations.papers import PaperClient, PaperMaterial


BudgetProfileLoader = Callable[[str], Mapping[str, Any]]


@dataclass(frozen=True)
class PreparedTriageInput:
    """Complete preparation result for one workflow analysis; a stage-internal container, not a new contract.

    triage_input: fixed source, scope, and policy for analyses / report binding.
    discovery: complete manifest and selected workflow, papers, datasets, with probes retained.
    license_gate: complete license decision, file path, and original byte hash.
    workspace: source access path and the paper cache directory shared by this candidate.
    budget_profile: independent JSON snapshot of the budget_loader return value.
    paper_materials: same order as discovery.papers, with a record for each, including acquisition failures.

    prepared means only that collection ended, not that materials are complete, licenses were approved, or final triage
    passed. frozen does not freeze internal models and dictionaries; downstream components must treat them as read-only context.
    """

    triage_input: TriageInput
    discovery: PreparedRepoDiscoveryInput
    license_gate: PreparedLicenseGateInput
    workspace: ALEWorkspace
    budget_profile: dict[str, Any]
    paper_materials: tuple[PaperMaterial, ...]


@dataclass(frozen=True)
class SkippedTriageInput:
    """Normal skip caused by upstream license reject, not a preparation exception or new report."""

    discovery: PreparedRepoDiscoveryInput
    license_gate: PreparedLicenseGateInput
    reason: str


def _from_project(value: str | Path, project_root: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else project_root / path).resolve()


def _check_manifest_binding(
    discovery: PreparedRepoDiscoveryInput,
    license_gate: PreparedLicenseGateInput,
) -> None:
    """Prevent mismatched files or workflow for this call; do not recompute license, coverage, or admission decisions.

    Two files passing upstream validation independently does not prove they belong to the same input version.
    Bind content using the original manifest hash; retain the license's original manifest_ref unchanged.
    """

    info = license_gate.license_decision.license_info
    manifest = discovery.manifest
    for field, actual, expected in (
        ("manifest_sha256", info.manifest_sha256, discovery.manifest_sha256),
        ("commit_sha", info.commit_sha, manifest.commit_sha),
        ("source_id", info.repo_identity.source_id, manifest.repo_identity.source_id),
    ):
        if actual != expected:
            raise ValueError(
                f"License decision does not match the selected manifest: {field}."
            )
    if discovery.scope.workflow_id not in info.workflow_ids:
        raise ValueError(
            "The selected workflow_id is absent from license_info.workflow_ids: "
            f"{discovery.scope.workflow_id!r}."
        )


def _load_budget_profile(
    ref: str, loader: BudgetProfileLoader,
) -> dict[str, Any]:
    """Load the actual budget and copy as JSON; the loader owns pinned-version and budget semantics."""

    profile = loader(ref)
    if not isinstance(profile, Mapping) or not profile:
        raise ValueError(
            f"budget_loader({ref!r}) must return a non-empty budget mapping."
        )
    # Do not use default=str, which could silently stringify unresolved objects or invalid configuration.
    return json.loads(json.dumps(dict(profile), ensure_ascii=False, allow_nan=False))


def collect_triage_input(
    manifest_path: str | Path,
    license_decision_path: str | Path,
    *,
    workflow_id: str,
    scope_id: str,
    policy: TriagePolicy,
    budget_loader: BudgetProfileLoader,
    paper_ids: Sequence[str] | None = None,
    dataset_ids: Sequence[str] | None = None,
    description: str | None = None,
    project_root: str | Path = PROJECT_ROOT,
    snapshot_root: str | Path | None = None,
    local_pdfs: Mapping[str, str | Path] | None = None,
    paper_client: PaperClient | None = None,
) -> PreparedTriageInput | SkippedTriageInput:
    """Prepare one workflow; the stage entry point handles batch selection and agent/evaluator calls.

    policy is loaded by the configuration entry point. budget_loader must resolve the pinned reference and load
    the actual budget; budget read/parse failures propagate unchanged and cannot fall back to unbudgeted execution.

    project_root must be an absolute path to the inner development repository. All relative file arguments (including
    local_pdfs) resolve relative to it; snapshot_root follows discovery directory configuration.
    connect_repo_discovery handles paper_ids / dataset_ids selection rules.
    local_pdfs maps selected paper_id -> local PDF path; unknown IDs raise immediately.
    Local PDF paper identity, version, and license scope require later verification; the manifest is not rewritten.

    reject returns before workspace connection, budget loading, or paper preparation, without cache writes.
    Otherwise call prepare_paper for each selected paper; expected acquisition failures
    return failed / needs_resolution and remain in the result; do not discard the paper.

    When paper_client is externally supplied, the caller manages its lifecycle; otherwise, when papers need preparation,
    create and close PaperClient. File/structure/configuration and program errors propagate unchanged.
    This function writes no stage-run artifacts; write_paper_materials may separately save the material index.
    """

    project = Path(project_root).expanduser()
    if not project.is_absolute():
        raise ValueError("project_root must be an absolute development-repository path.")
    project = project.resolve(strict=True)
    if not project.is_dir():
        raise NotADirectoryError(f"project_root must be a directory: {project}")

    discovery = connect_repo_discovery(
        _from_project(manifest_path, project),
        workflow_id=workflow_id,
        scope_id=scope_id,
        paper_ids=paper_ids,
        dataset_ids=dataset_ids,
        description=description,
    )
    license_gate = connect_license_gate(
        _from_project(license_decision_path, project),
    )
    _check_manifest_binding(discovery, license_gate)

    if not passes_license_filter(license_gate.license_decision):
        return SkippedTriageInput(
            discovery=discovery,
            license_gate=license_gate,
            reason=license_gate.license_decision.reason_summary,
        )

    triage_input = TriageInput(
        manifest_ref=discovery.manifest_ref,
        manifest_sha256=discovery.manifest_sha256,
        license_decision_ref=license_gate.license_decision_ref,
        license_decision_sha256=license_gate.license_decision_sha256,
        source_id=discovery.manifest.repo_identity.source_id,
        commit_sha=discovery.manifest.commit_sha,
        snapshot_ref=discovery.manifest.snapshot_ref,
        scope=discovery.scope.model_copy(deep=True),
        policy=policy.model_copy(deep=True),
    )

    supplied_pdfs = {} if local_pdfs is None else dict(local_pdfs)
    selected_ids = set(discovery.scope.paper_ids)
    unexpected = [paper_id for paper_id in supplied_pdfs if paper_id not in selected_ids]
    if unexpected:
        raise ValueError(f"local_pdfs contains IDs outside the selected scope: {unexpected!r}")
    pdf_paths = {
        paper_id: _from_project(path, project)
        for paper_id, path in supplied_pdfs.items()
    }

    # Allow PaperClient to write the paper cache only after configuration and location checks; unresolved budgets trigger no download.
    budget_profile = _load_budget_profile(policy.budget_profile_ref, budget_loader)
    workspace = connect_ale_workspace(
        discovery.manifest,
        project_root=project,
        snapshot_root=snapshot_root,
        create_papers_dir=False,
    )

    def prepare_papers(client: PaperClient) -> tuple[PaperMaterial, ...]:
        return tuple(
            client.prepare_paper(
                paper,
                manifest_sha256=discovery.manifest_sha256,
                cache_root=workspace.papers_dir,
                local_pdf=pdf_paths.get(paper.paper_id),
            )
            for paper in discovery.papers
        )

    if paper_client is None:
        from src.integrations.papers import PaperClient

        with PaperClient() as owned_client:
            paper_materials = prepare_papers(owned_client)
    else:
        paper_materials = prepare_papers(paper_client)

    return PreparedTriageInput(
        triage_input=triage_input,
        discovery=discovery,
        license_gate=license_gate,
        workspace=workspace,
        budget_profile=budget_profile,
        paper_materials=paper_materials,
    )


def write_paper_materials(
    prepared: PreparedTriageInput,
    output_path: str | Path,
) -> Path:
    """Atomically write this workflow's material index to the specified file and return its absolute path.

    output_path must be absolute, typically
    paper_materials.json under the stage's independent run_dir. Different workflows / scopes use separate output directories;
    do not write inside the source snapshot; the candidate's papers/ remains managed only by PaperClient.
    This function does not modify TriageInput, manifest, license decision, or paper-material status.
    """

    target = Path(output_path).expanduser()
    if not target.is_absolute():
        raise ValueError("output_path must be absolute; use this workflow's run directory.")
    target = target.resolve()
    if target.is_relative_to(prepared.workspace.source_dir):
        raise ValueError("paper_materials.json must be outside the source snapshot.")
    if target.is_relative_to(prepared.workspace.papers_dir):
        raise ValueError("Save the workflow material index in its run directory, outside papers/.")

    triage_input = prepared.triage_input
    payload = {
        "manifest_ref": triage_input.manifest_ref,
        "manifest_sha256": triage_input.manifest_sha256,
        "license_decision_ref": triage_input.license_decision_ref,
        "license_decision_sha256": triage_input.license_decision_sha256,
        "source_id": triage_input.source_id,
        "commit_sha": triage_input.commit_sha,
        "snapshot_ref": triage_input.snapshot_ref,
        "scope": triage_input.scope.model_dump(mode="json"),
        "source_dir": str(prepared.workspace.source_dir),
        "papers_dir": str(prepared.workspace.papers_dir),
        "paper_materials": [material.to_dict() for material in prepared.paper_materials],
    }
    content = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent,
            prefix=".paper-materials-", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


__all__ = [
    "BudgetProfileLoader",
    "PreparedTriageInput",
    "SkippedTriageInput",
    "collect_triage_input",
    "write_paper_materials",
]
