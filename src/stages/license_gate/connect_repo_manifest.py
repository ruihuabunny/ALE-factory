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
    validate_repo_identity_semantics,
)


@dataclass
class PreparedLicenseInput:
    """Stage 内部的返回值容器，不是新的 JSON contract。"""

    manifest: RepoManifest
    license_info: LicenseInfo


def _load_manifest(path: Path) -> tuple[RepoManifest, str]:
    """读取、校验 manifest，并返回其内容哈希。"""

    # 同一份字节用于解析和计算哈希。
    raw = path.read_bytes()

    # 校验字段、类型和模型约束。
    manifest = RepoManifest.model_validate_json(raw)

    # 复用已有的 ID 唯一性和引用存在性检查。
    validate_repo_identity_semantics(manifest.repo_identity)
    validate_analysis_semantics(manifest.analysis)

    digest = sha256(raw).hexdigest()
    return manifest, digest


# workflow 选择函数。选择由调用方决定，这个函数负责检查和查找。
def _select_workflows(
    manifest: RepoManifest,
    workflow_ids: list[str],
) -> list[WorkflowCandidate]:
    """按调用方指定的顺序返回 workflows。"""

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


# 组装 LicenseInfo。这一部分做的是按引用取材料、去重和初始化
def _build_license_info(
    manifest: RepoManifest,
    workflows: list[WorkflowCandidate],
    *,
    manifest_ref: str,
    manifest_sha256: str,
) -> LicenseInfo:
    """根据选中的 workflows 创建待评估的许可信息。"""

    analysis = manifest.analysis

    papers_by_id = {
        paper.paper_id: paper
        for paper in analysis.paper_hints
    }
    datasets_by_id = {
        dataset.dataset_id: dataset
        for dataset in analysis.dataset_hints
    }

    # 多个 workflow 共用同一材料时，只保留一次。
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
            "尚未核验所选 workflows 的材料覆盖、材料版本及许可情况。"
        ],
    )

    # 后续修改 info 时，避免连带修改 manifest 中共享的身份对象。
    return info.model_copy(deep=True)



def connect_repo_manifest(
    manifest_path: str | Path,
    *,
    workflow_ids: list[str],
) -> PreparedLicenseInput:
    """将 repo discovery 产物转换为 license gate 的待评估输入。"""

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