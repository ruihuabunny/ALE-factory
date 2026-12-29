"""Collect one workflow's inputs for quality-suitability triage.


调用 manifest、工作区和可选的许可 connector，解析预算，并用 PaperClient 准备全部选定论文。
上游结果按已经验证的产物消费；本模块只核对本次文件配对，不重跑上游
semantic validators / evaluator，不拼 prompt、不调用 agent、不生成报告。

未提供许可决定时直接准备工作流。提供时沿用 passes_license_filter：allow / review 继续，reject 返回明确的
SkippedTriageInput。许可 review 及其 pending_checks 原样保留。
论文 ready / needs_resolution / failed 也原样保留，交给后续分析处理。

预算的 YAML/JSON 布局尚未固定，因此由调用方提供 budget_loader(ref)。
它须返回该固定版本引用对应的实际预算内容，解析失败应抛错；不能用空字典
或引用字符串代替预算。这里不预设资源阈值，也不修改现有 contract。

示意用法（policy 和 load_budget_profile 由 stage 配置入口提供）：
    result = collect_triage_input(
        manifest_path, license_decision_path,
        workflow_id=workflow_id, scope_id=scope_id,
        policy=policy, budget_loader=load_budget_profile,
    )
    if isinstance(result, SkippedTriageInput):
        # 批量入口记录 result.reason 和原始许可决定。
        ...
    else:
        # run_dir 是调用方创建的、本 workflow 独立的绝对路径。
        write_paper_materials(result, run_dir / "paper_materials.json")
        # agent 随后消费 result.triage_input 及其上下文和材料。

注意：ALEWorkspace.source_dir 是待分析源码的访问路径，不自动等于 Codex
runtime 的工作目录。本模块不搜索或创建 .git，不调整运行器的 sandbox。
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
from src.contracts.validation.repo_discovery import is_local_git_source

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
    """一次 workflow 分析的完整准备结果；stage 内部容器，不新增 contract。

    triage_input：固定来源、范围和 policy，供 analyses / report 绑定。
    discovery：完整 manifest 及选定 workflow、papers、datasets，保留 probes。
    license_gate：可选的完整许可决定、文件路径及原始字节哈希。
    workspace：源码访问路径和该 candidate 共用的论文缓存目录。
    budget_profile：budget_loader 返回内容的独立 JSON 快照。
    paper_materials：与 discovery.papers 同序，每篇均有记录，包括获取失败。

    prepared 仅表示采集流程结束，不代表材料齐全、许可获准或最终 triage
    通过。frozen 不冻结内部模型和字典；后续组件须按只读上下文使用。
    """

    triage_input: TriageInput
    discovery: PreparedRepoDiscoveryInput
    workspace: ALEWorkspace
    budget_profile: dict[str, Any]
    paper_materials: tuple[PaperMaterial, ...]
    license_gate: PreparedLicenseGateInput | None = None


@dataclass(frozen=True)
class SkippedTriageInput:
    """上游许可 reject 的正常跳过结果；不是准备异常，也不是新的报告。"""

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
    """防止本次调用配错文件或 workflow；不重算许可、覆盖或准入结论。

    两个文件分别通过上游验证，并不能证明它们属于同一个输入版本。
    用原始 manifest 哈希绑定内容；许可中的原始 manifest_ref 原样保留。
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
    """加载实际预算并复制为 JSON 内容；固定版本及预算语义由 loader 负责。"""

    profile = loader(ref)
    if not isinstance(profile, Mapping) or not profile:
        raise ValueError(
            f"budget_loader({ref!r}) must return a non-empty budget mapping."
        )
    # 不用 default=str，以免将未解析对象或错误配置悄悄变成字符串。
    return json.loads(json.dumps(dict(profile), ensure_ascii=False, allow_nan=False))


def collect_triage_input(
    manifest_path: str | Path,
    license_decision_path: str | Path | None = None,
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
    """准备一个 workflow；批量选择和 agent/evaluator 调用由 stage 入口负责。

    policy 已由配置入口加载。budget_loader 必须解析固定版本引用并加载
    实际预算；预算读取/解析失败原样抛出，不能降级成无预算继续执行。

    project_root 必须为内层开发仓库的绝对路径。所有相对文件参数（含
    local_pdfs）以它为基准；snapshot_root 沿用 discovery 的目录配置。
    paper_ids / dataset_ids 的选择规则由 connect_repo_discovery 负责。
    local_pdfs 是本次选定 paper_id -> 本地 PDF 路径；未知 ID 直接报错。
    本地 Git 工作流只使用本地 PDF 或校验通过的缓存，不回退到 HTTP。
    本地 PDF 的论文身份和版本仍需后续核验，不改写 manifest。

    reject 在连接 workspace、加载预算及准备论文之前返回，无缓存写入。
    其他情况下，所有选定论文逐篇调用 prepare_paper；预期获取失败由它
    返回 failed / needs_resolution，保留在结果中，不丢掉该论文。

    外部传入 paper_client 时，由调用方管理其生命周期；否则在需要准备
    论文时创建并关闭 PaperClient。文件/结构/配置及程序错误原样抛出。
    此函数不写 stage run 产物；可另调 write_paper_materials 保存材料索引。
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
    license_gate = None
    if license_decision_path is not None:
        license_gate = connect_license_gate(_from_project(license_decision_path, project))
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
        license_decision_ref=license_gate.license_decision_ref if license_gate else None,
        license_decision_sha256=license_gate.license_decision_sha256 if license_gate else None,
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

    # 检查配置和位置后才让 PaperClient 写论文缓存；未解析预算不触发下载。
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
                allow_download=not is_local_git_source(discovery.manifest.repo_identity.source_id),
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
    """将本 workflow 的材料索引原子写入指定文件，返回绝对路径。

    output_path 必须为绝对路径，通常是 stage 的独立 run_dir 下的
    paper_materials.json。不同 workflow / scope 使用不同输出目录；源码
    快照内禁止写入，candidate 的 papers/ 继续仅由 PaperClient 管理。
    本函数不修改 TriageInput、manifest、许可决定或论文材料的状态。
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
        **triage_input.model_dump(include={"license_decision_ref", "license_decision_sha256"}),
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
