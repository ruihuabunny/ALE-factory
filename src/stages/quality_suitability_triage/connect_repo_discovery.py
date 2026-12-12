"""Prepare one workflow from an existing repo-discovery manifest.

Input is an upstream-validated RepoManifest file. This module reads raw bytes,
computes a hash, selects one workflow and its associated materials, and assembles
TriageScope. Preserve complete WorkflowAnalysis / CandidatePaper / CandidateDataset
objects so later agents can use probes, evidence, and pending checks.

This independent implementation does not depend on the license_gate connector,
repeat upstream semantic validators, or rerun discovery screening. It checks only
selection parameters introduced by this call. Other preparation steps handle license
results, local snapshot, and budget; collection assembles TriageInput.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.quality_suitability_triage.triage import TriageScope
from src.contracts.models.repo_discovery.repo_discovery_analysis import (
    CandidateDataset,
    CandidatePaper,
    RepoManifest,
    WorkflowAnalysis,
)


@dataclass(frozen=True)
class PreparedRepoDiscoveryInput:
    """Stage-internal preparation result, not a new JSON contract.

    manifest retains complete upstream context; workflow / papers / datasets refer
    to original objects in this independently loaded manifest. Later use them as
    read-only input; frozen prevents rebinding this container's fields but does not
    freeze inner Pydantic models.

    manifest_ref is the absolute path to the manifest actually read. manifest_sha256
    comes from the raw bytes read in the same operation, not reserialized models.
    """

    manifest_ref: str
    manifest_sha256: str
    manifest: RepoManifest
    scope: TriageScope
    workflow: WorkflowAnalysis
    papers: tuple[CandidatePaper, ...]
    datasets: tuple[CandidateDataset, ...]


def _load_manifest(path: Path) -> tuple[RepoManifest, str]:
    """Restore the model and compute its hash from the same bytes without rerunning upstream semantic validation."""

    raw = path.read_bytes()
    manifest = RepoManifest.model_validate_json(raw)
    return manifest, sha256(raw).hexdigest()


def _select_material_ids(
    requested_ids: Sequence[str] | None,
    *,
    linked_ids: list[str],
    field_name: str,
    required: bool,
) -> list[str]:
    """None uses all linked IDs; an explicit list selects a linked subset in caller order."""

    if requested_ids is None:
        selected = list(linked_ids)
    else:
        if isinstance(requested_ids, (str, bytes)):
            raise TypeError(f"{field_name} must be a sequence of IDs, not a string.")
        selected = list(requested_ids)
        if any(not isinstance(item, str) or not item.strip() for item in selected):
            raise ValueError(f"{field_name} must contain non-empty string IDs.")
        if len(selected) != len(set(selected)):
            raise ValueError(f"{field_name} must not contain duplicate IDs.")

        linked = set(linked_ids)
        unlinked = [item for item in selected if item not in linked]
        if unlinked:
            raise ValueError(
                f"{field_name} contains IDs not linked to the selected workflow: "
                f"{unlinked!r}"
            )

    if required and not selected:
        raise ValueError(
            f"{field_name} must select at least one ID for the current TriageScope."
        )
    return selected


def connect_repo_discovery(
    manifest_path: str | Path,
    *,
    workflow_id: str,
    scope_id: str,
    paper_ids: Sequence[str] | None = None,
    dataset_ids: Sequence[str] | None = None,
    description: str | None = None,
) -> PreparedRepoDiscoveryInput:
    """Convert a validated discovery artifact into triage preparation for one workflow.

    workflow_id / paper_ids / dataset_ids retain IDs from the fixed manifest;
    the caller supplies scope_id. Select one workflow per call; the stage batch
    entry point handles batch expansion.

    When paper_ids / dataset_ids are None, use all IDs linked to the workflow in
    original order; explicit lists select a subset in caller order. paper_ids=[]
    violates the current contract. dataset_ids=[] means the selected scope currently
    lists no datasets, not that data dependencies do not exist. Narrowing either
    material set requires an explicit nonempty description of the actual inspection
    boundary. For full scope without description, use workflow.summary.

    The result does not establish license admission or completed TriageInput
    preparation. Preserve manifest.snapshot_ref unchanged; this function does not
    resolve snapshot paths, download materials, or create run directories.

    File read and Pydantic parsing errors propagate unchanged; invalid selection
    arguments raise ValueError or TypeError, not business review/reject.
    """

    path = Path(manifest_path).expanduser().resolve(strict=True)
    manifest, digest = _load_manifest(path)

    workflows_by_id = {
        item.workflow_info.workflow_id: item
        for item in manifest.analysis.candidate_workflows
    }
    if not isinstance(workflow_id, str) or workflow_id not in workflows_by_id:
        raise ValueError(f"Unknown workflow_id: {workflow_id!r}")
    workflow = workflows_by_id[workflow_id]
    info = workflow.workflow_info

    selected_papers = _select_material_ids(
        paper_ids,
        linked_ids=info.paper_refs,
        field_name="paper_ids",
        required=True,
    )
    selected_datasets = _select_material_ids(
        dataset_ids,
        linked_ids=info.dataset_refs,
        field_name="dataset_ids",
        required=False,
    )

    narrowed = (
        set(selected_papers) != set(info.paper_refs)
        or set(selected_datasets) != set(info.dataset_refs)
    )
    if narrowed and (description is None or not description.strip()):
        raise ValueError(
            "description is required when selecting a subset of workflow materials."
        )

    scope = TriageScope(
        scope_id=scope_id,
        workflow_id=info.workflow_id,
        paper_ids=selected_papers,
        dataset_ids=selected_datasets,
        description=info.summary if description is None else description,
    )

    papers_by_id = {
        item.paper_id: item for item in manifest.analysis.paper_hints
    }
    datasets_by_id = {
        item.dataset_id: item for item in manifest.analysis.dataset_hints
    }
    # Retrieve original objects directly using upstream-validated references; do not refilter probes or rewrite upstream conclusions.
    papers = tuple(papers_by_id[paper_id] for paper_id in selected_papers)
    datasets = tuple(datasets_by_id[dataset_id] for dataset_id in selected_datasets)

    return PreparedRepoDiscoveryInput(
        manifest_ref=str(path),
        manifest_sha256=digest,
        manifest=manifest,
        scope=scope,
        workflow=workflow,
        papers=papers,
        datasets=datasets,
    )


__all__ = ["PreparedRepoDiscoveryInput", "connect_repo_discovery"]