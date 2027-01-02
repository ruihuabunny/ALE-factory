"""Prepare one workflow from an existing repo-discovery manifest.


输入是上游已经验证过的 RepoManifest 文件；本模块读取原始字节、计算哈希、
选择一个 workflow 及其关联材料，并组装 TriageScope。完整记录供 stage 核验，
质量分析、适用性分析与下游规划共用同一份 workflow 和数据索引。

本模块独立实现，不依赖 license_gate 的 connector，不重复调用上游 semantic
validators，也不重新执行 discovery 初筛。只检查本次调用新增的选择参数。
许可结果、本地快照与预算由其他准备步骤处理，TriageInput 由 collection 组装。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.quality_suitability_triage.agent_context import WorkflowContext
from src.contracts.models.quality_suitability_triage.triage import TriageScope
from src.contracts.models.repo_discovery.repo_discovery_analysis import (
    CandidateDataset,
    CandidatePaper,
    RepoManifest,
    WorkflowAnalysis,
)


@dataclass(frozen=True)
class PreparedRepoDiscoveryInput:
    """Stage 内部的准备结果，不增加新的 JSON contract。

    manifest 保留完整上游上下文；workflow / papers / datasets 指向本次独立
    加载的 manifest 中的原对象。后续将这些对象作为只读输入使用；frozen
    仅禁止重新赋值本容器的字段，不会冻结内部的 Pydantic 模型。

    manifest_ref 是实际读取的 manifest 文件绝对路径。manifest_sha256 来自
    同一次读取的原始字节，不从解析后的模型重新序列化计算。
    """

    manifest_ref: str
    manifest_sha256: str
    manifest: RepoManifest
    scope: TriageScope
    workflow: WorkflowAnalysis
    workflow_context: WorkflowContext
    papers: tuple[CandidatePaper, ...]
    datasets: tuple[CandidateDataset, ...]


def _load_manifest(path: Path) -> tuple[RepoManifest, str]:
    """从同一份字节恢复模型并计算哈希；不重跑上游语义验证。"""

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
    """None 沿用全部关联 ID；显式列表按调用方顺序选取已关联的子集。"""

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
    """将已验证的 discovery 产物转换为一个 workflow 的 triage 准备结果。

    workflow_id / paper_ids / dataset_ids 沿用固定 manifest 的 ID，scope_id
    由调用方提供。每次只选择一个 workflow，批量展开由 stage 的批量入口处理。

    paper_ids / dataset_ids 为 None 时使用 workflow 的全部关联 ID，保留原顺序；
    显式列表可选择子范围，保留调用方顺序。paper_ids=[] 不符合当前 contract；
    dataset_ids=[] 可以表示选定范围当前列出的数据集为空，不证明没有数据依赖。
    缩小任一材料集合时必须显式提供非空 description，说明实际检查边界。
    完整范围未提供 description 时使用 workflow.summary。

    返回值尚不表示许可准入或 TriageInput 准备完成。manifest.snapshot_ref
    原样保留，本函数不解析快照路径、不下载材料、不创建运行目录。

    文件读取和 Pydantic 解析错误原样抛出；非法选择参数抛出 ValueError
    或 TypeError，不将准备错误转换为业务上的 review / reject。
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
    # 直接按上游已验证的引用取回原对象，不重新筛选其 probe 或改写上游结论。
    papers = tuple(papers_by_id[paper_id] for paper_id in selected_papers)
    datasets = tuple(datasets_by_id[dataset_id] for dataset_id in selected_datasets)

    return PreparedRepoDiscoveryInput(
        manifest_ref=str(path),
        manifest_sha256=digest,
        manifest=manifest,
        scope=scope,
        workflow=workflow,
        workflow_context=WorkflowContext.from_selection(manifest, info, manifest_ref=str(path)),
        papers=papers,
        datasets=datasets,
    )


__all__ = ["PreparedRepoDiscoveryInput", "connect_repo_discovery"]
