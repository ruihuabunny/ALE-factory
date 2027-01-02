"""将已采集的 manifest 绑定到本次许可核查选中的 workflows。"""

from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TypeVar

from src.contracts.models.license_gate.agent_context import LicenseManifestContext
from src.contracts.models.license_gate.common import (
    DatasetLicenseInfo,
    LicenseInfo,
    PaperLicenseInfo,
)
from src.contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest


@dataclass
class PreparedLicenseInput:
    """Stage 内部的返回值容器，不是新的 JSON contract。"""

    manifest: RepoManifest
    license_info: LicenseInfo
    manifest_context: LicenseManifestContext


T = TypeVar("T")


def _select(records: Iterable[tuple[str, T]], ids: list[str], kind: str) -> list[T]:
    """下游按完整 manifest 的唯一 ID 建索引。只解析本次选中的引用。"""
    index = {}
    for key, record in records:
        if key in index:
            raise ValueError(f"Duplicate {kind} ID: {key!r}")
        index[key] = record
    missing = set(ids) - index.keys()
    if missing:
        raise ValueError(f"Unknown {kind} IDs: {sorted(missing)}")
    return [index[key] for key in ids]


def connect_repo_manifest(
    manifest_path: str | Path,
    *,
    workflow_ids: list[str],
) -> PreparedLicenseInput:
    """按调用方顺序选择 workflow，共用论文和数据集按 ID 去重、排序。"""
    path = Path(manifest_path).expanduser().resolve(strict=True)
    raw = path.read_bytes()
    manifest = RepoManifest.model_validate_json(raw)
    analysis = manifest.analysis

    if len(workflow_ids) != len(set(workflow_ids)):
        raise ValueError("workflow_ids must not contain duplicates.")
    workflows = _select(
        ((w.workflow_info.workflow_id, w.workflow_info) for w in analysis.candidate_workflows),
        workflow_ids, "workflow",
    )
    papers = _select(
        ((p.paper_id, p) for p in analysis.paper_hints),
        sorted({ref for w in workflows for ref in w.paper_refs}), "paper",
    )
    datasets = _select(
        ((d.dataset_id, d) for d in analysis.dataset_hints),
        sorted({ref for w in workflows for ref in w.dataset_refs}), "dataset",
    )

    info = LicenseInfo(
        schema_version="0.2",
        manifest_ref=str(path),
        manifest_sha256=sha256(raw).hexdigest(),
        workflow_ids=workflow_ids,
        repo_identity=manifest.repo_identity,
        commit_sha=manifest.commit_sha,
        repo_licenses=[],
        papers=[
            PaperLicenseInfo(paper_id=p.paper_id, paper_identity=p.paper_identity, paper_licenses=[])
            for p in papers
        ],
        datasets=[
            DatasetLicenseInfo(dataset_id=d.dataset_id, dataset_identity=d.dataset_identity, dataset_licenses=[])
            for d in datasets
        ],
        coverage_status="incomplete",
        checked_scope=[],
        pending_checks=["尚未核验所选 workflows 的材料覆盖、材料版本及许可情况。"],
    )
    return PreparedLicenseInput(
        manifest=manifest, license_info=info.model_copy(deep=True),
        manifest_context=LicenseManifestContext.from_selection(
            manifest, workflows=workflows, papers=papers, datasets=datasets,
        ),
    )
