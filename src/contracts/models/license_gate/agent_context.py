"""Stage 2 仅在组装模型输入时使用的许可核查上下文。"""

from __future__ import annotations

from typing import Literal

from ..repo_discovery.common import ResolutionStatus
from ..repo_discovery.repo_discovery_analysis import CandidateDataset, CandidatePaper, RepoManifest, WorkflowCandidate
from .common import ContractModel, LicenseGatePolicy, LicenseInfo, LicenseUseRequirement


class WorkflowContext(ContractModel):
    workflow_id: str
    name: str
    summary: str
    entrypoint: str | None
    paper_refs: list[str]
    dataset_refs: list[str]
    inputs: list[str]
    expected_outputs: list[str]
    preparation_notes: list[str]
    pending_checks: list[str]


class PaperRelationContext(ContractModel):
    relation_type: str
    implementation_origin: str
    status: ResolutionStatus
    implementation_scope: str | None
    pending_checks: list[str]


class PaperContext(ContractModel):
    paper_id: str
    identity_status: ResolutionStatus
    repo_relation: PaperRelationContext
    pending_checks: list[str]


class DatasetContext(ContractModel):
    dataset_id: str
    identity_status: ResolutionStatus
    usage_summary: str | None
    paper_refs: list[str]
    access_notes: list[str]
    pending_checks: list[str]


class LicenseManifestContext(ContractModel):
    """只提供核查线索。身份、版本和材料清单以初始 LicenseInfo 为准。"""

    license_files: list[str]
    readme_files: list[str]
    dependency_files: list[str]
    collection_status: Literal["partial", "complete"]
    collection_pending_checks: list[str]
    workflows: list[WorkflowContext]
    papers: list[PaperContext]
    datasets: list[DatasetContext]

    @classmethod
    def from_inputs(cls, manifest: RepoManifest, info: LicenseInfo) -> LicenseManifestContext:
        """独立调用没有 connector 的选择结果，按固定清单解析。"""
        analysis = manifest.analysis
        workflows = {w.workflow_info.workflow_id: w.workflow_info for w in analysis.candidate_workflows}
        papers = {p.paper_id: p for p in analysis.paper_hints}
        datasets = {d.dataset_id: d for d in analysis.dataset_hints}
        return cls.from_selection(
            manifest, workflows=[workflows[wid] for wid in info.workflow_ids],
            papers=[papers[p.paper_id] for p in info.papers],
            datasets=[datasets[d.dataset_id] for d in info.datasets],
        )

    @classmethod
    def from_selection(
        cls, manifest: RepoManifest, *, workflows: list[WorkflowCandidate],
        papers: list[CandidatePaper], datasets: list[CandidateDataset],
    ) -> LicenseManifestContext:
        paper_ids = {p.paper_id for p in papers}

        # 共用数据集还可能关联未选中的论文，不能据此扩大 connector 绑定的清单。
        selected_datasets = []
        for item in datasets:
            dataset = DatasetContext.model_validate(item, from_attributes=True)
            dataset.paper_refs = [ref for ref in dataset.paper_refs if ref in paper_ids]
            selected_datasets.append(dataset)

        return cls(
            license_files=manifest.license_files,
            readme_files=manifest.readme_files,
            dependency_files=manifest.dependency_files,
            collection_status=manifest.collection_status,
            collection_pending_checks=manifest.collection_pending_checks,
            workflows=[WorkflowContext.model_validate(w, from_attributes=True) for w in workflows],
            papers=[PaperContext.model_validate(p, from_attributes=True) for p in papers],
            datasets=selected_datasets,
        )


class LicenseRequirements(ContractModel):
    required_uses: list[LicenseUseRequirement]


class LicenseAgentContext(ContractModel):
    """沿用 connector 选定的顺序和身份。完整策略由 evaluator 单独读取。"""

    license_info: LicenseInfo
    manifest: LicenseManifestContext
    policy: LicenseRequirements

    @classmethod
    def from_inputs(
        cls, license_info: LicenseInfo, manifest: RepoManifest | LicenseManifestContext, policy: LicenseGatePolicy,
    ) -> LicenseAgentContext:
        return cls(
            license_info=license_info,
            manifest=(manifest if isinstance(manifest, LicenseManifestContext)
                      else LicenseManifestContext.from_inputs(manifest, license_info)),
            policy=LicenseRequirements(required_uses=policy.required_uses),
        ).model_copy(deep=True)
