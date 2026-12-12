from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.repo_discovery.repo_discovery_analysis import (
    RepoManifest,
    WorkflowCandidate,
)
from src.contracts.models.license_gate.common import (
    DatasetLicenseInfo,
    LicenseInfo,
    PaperLicenseInfo,
)
from src.contracts.validation.repo_discovery import (
    validate_analysis_semantics,
)


@dataclass
class PreparedLicenseInput:
    """Stage-internal return container, not a new JSON contract."""

    manifest: RepoManifest
    license_info: LicenseInfo


def _load_manifest(path: Path) -> tuple[RepoManifest, str]:
    """Read and validate the manifest and return its content hash."""

    # Use the same bytes for parsing and hashing.
    raw = path.read_bytes()

    # Validate fields, types, and model constraints.
    manifest = RepoManifest.model_validate_json(raw)

    # Reuse existing checks for unique IDs and existing references.
    validate_analysis_semantics(manifest.analysis)

    digest = sha256(raw).hexdigest()
    return manifest, digest


# Workflow selection. The caller decides selection; this function checks and looks up entries.
def _select_workflows(
    manifest: RepoManifest,
    workflow_ids: list[str],
) -> list[WorkflowCandidate]:
    """Return workflows in caller-specified order."""

    if not workflow_ids:
        raise ValueError("At least one workflow_id is required.")

    if len(workflow_ids) != len(set(workflow_ids)):
        raise ValueError("workflow_ids must not contain duplicates.")

    workflows_by_id = {
        item.workflow_info.workflow_id: item.workflow_info
        for item in manifest.analysis.candidate_workflows
    }

    missing = [
        workflow_id
        for workflow_id in workflow_ids
        if workflow_id not in workflows_by_id
    ]
    if missing:
        raise ValueError(f"Unknown workflow IDs: {missing}")

    return [
        workflows_by_id[workflow_id]
        for workflow_id in workflow_ids
    ]


# Assemble LicenseInfo by resolving referenced materials, deduplicating, and initializing
def _build_license_info(
    manifest: RepoManifest,
    workflows: list[WorkflowCandidate],
    *,
    manifest_ref: str,
    manifest_sha256: str,
) -> LicenseInfo:
    """Create license information for assessment based on selected workflows."""

    analysis = manifest.analysis

    papers_by_id = {
        paper.paper_id: paper
        for paper in analysis.paper_hints
    }
    datasets_by_id = {
        dataset.dataset_id: dataset
        for dataset in analysis.dataset_hints
    }

    # Keep one copy when multiple workflows use the same material.
    paper_ids = sorted({
        paper_id
        for workflow in workflows
        for paper_id in workflow.paper_refs
    })
    dataset_ids = sorted({
        dataset_id
        for workflow in workflows
        for dataset_id in workflow.dataset_refs
    })

    info = LicenseInfo(
        schema_version="0.2",
        manifest_ref=manifest_ref,
        manifest_sha256=manifest_sha256,
        workflow_ids=[w.workflow_id for w in workflows],
        repo_identity=manifest.repo_identity,
        commit_sha=manifest.commit_sha,
        repo_licenses=[],
        papers=[
            PaperLicenseInfo(
                paper_id=paper_id,
                paper_identity=papers_by_id[paper_id].paper_identity,
                paper_licenses=[],
            )
            for paper_id in paper_ids
        ],
        datasets=[
            DatasetLicenseInfo(
                dataset_id=dataset_id,
                dataset_identity=datasets_by_id[dataset_id].dataset_identity,
                dataset_licenses=[],
            )
            for dataset_id in dataset_ids
        ],
        coverage_status="incomplete",
        checked_scope=[],
        pending_checks=[
            "Material coverage, versions, and licenses for selected workflows have not yet been verified."
        ],
    )

    # Avoid changing identity objects shared with the manifest when info is later modified.
    return info.model_copy(deep=True)



def connect_repo_manifest(
    manifest_path: str | Path,
    *,
    workflow_ids: list[str],
) -> PreparedLicenseInput:
    """Convert repo discovery artifacts into license gate assessment inputs."""

    path = Path(manifest_path).expanduser().resolve(strict=True)

    manifest, digest = _load_manifest(path)

    workflows = _select_workflows(
        manifest,
        workflow_ids,
    )

    license_info = _build_license_info(
        manifest,
        workflows,
        manifest_ref=str(path),
        manifest_sha256=digest,
    )

    return PreparedLicenseInput(
        manifest=manifest,
        license_info=license_info,
    )