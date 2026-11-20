"""Collect fixed inputs and local materials for reproducibility analysis.

调用 connect_triage 读取 triage 的固定报告，组装 ReproducibilityInput，再由
triage_context.py 生成独立 TriageContext。discovery 结果的整合和 license
筛选由 triage 负责；这里不回读 manifest/license decision，也不重复准入。
返回的 materials 可直接交给现有六个 agent 入口，不重复内嵌完整 triage。

输入：已保存的 TriageReport、本轮 input_id/显式候选选择、实际预算文件。
源码路径直接使用报告内的 snapshot_ref；论文索引默认复用报告旁的
paper_materials.json。不重新推断 discovery 目录布局、下载或解析论文。
哈希/版本/范围错配抛准备错误；论文文件缺失等可修复材料问题保留为 gap。
triage 的 allow/review/reject 原样交接，不按 viable_sequence_ids 或 decision 过滤。

只准备静态材料，不调用 agent、不创建运行目录、不写快照或报告，不安排
router 请求、草稿恢复、重试或运行预算。源码目录与 runner workspace 分离。
路径存在不能证明快照内容未被修改；快照完整性仍由上游/执行环境保证。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

import yaml

from src.contracts.models.quality_suitability_triage.suitability_policy import ExecutionConstraints
from src.contracts.models.quality_suitability_triage.triage import TriageInput, TriageScope
from src.contracts.models.reproducibility_analysis.agent_context import ReproducibilityMaterials
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.context import PreparationGap, ReportRecordRef, TriageContext
from src.contracts.models.reproducibility_analysis.input import ReproducibilityInput
from src.stages.quality_suitability_triage.evaluator import ResolvedBudget, ResourceLimit
from .connect_triage import PreparedTriageInput, connect_triage
from .triage_context import build_triage_context


PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class PreparedReproducibilityInput:
    """Stage 内部容器；复用现有 JSON contracts，不额外导出 schema。

    triage 保留完整来源，供 stage 核验/溯源，不能再次整个拼入 prompt。
    materials.reproducibility_input 是输入的唯一存储位置，属性仅作便捷访问。
    materials.source_dir 是报告交接的源码目录；不重建 discovery workspace。
    所有 gap 保存在 triage_context.preparation_gaps，是否阻断调用由 stage
    决定。frozen 不冻结内部模型/字典；后续应将本次结果作为只读输入使用。
    """

    triage: PreparedTriageInput
    triage_context: TriageContext
    materials: ReproducibilityMaterials

    @property
    def reproducibility_input(self) -> ReproducibilityInput:
        return self.materials.reproducibility_input


def _path(value: str | Path, project: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else project / path).resolve()


def _json_snapshot(value: Any) -> Any:
    """严格复制 JSON 内容，不通过 default=str 掩盖未解析对象。"""
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("Material mappings must have string keys.")
        value = {key: _json_snapshot(item) for key, item in value.items()}
    elif isinstance(value, list):
        value = [_json_snapshot(item) for item in value]
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _read_mapping(path: Path) -> tuple[dict[str, Any], DocumentRef]:
    """内容解析和 SHA-256 来自同一次读取，避免两次读文件绑定不同版本。"""
    raw = path.read_bytes()
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
    elif path.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.safe_load(raw)
    else:
        raise ValueError(f"Expected a JSON/YAML mapping: {path}")
    if not isinstance(data, dict) or not data:
        raise ValueError(f"Expected a non-empty mapping: {path}")
    return _json_snapshot(data), DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())


def _read_budget(path: Path) -> tuple[dict[str, Any], DocumentRef]:
    """沿用 configs/_shared/budgets.yaml 的单 profile 格式，只复用预算类型校验。

    profile_ref 是文件内逻辑版本名；DocumentRef.ref 是本轮读取文件的位置，
    两者不混用。本轮可明确选择不同于 triage policy 的预算，不套用旧额度。
    不调用 evaluate_triage，也不把实验 wall_time 当作 Codex 调用时限。
    """
    profile, ref = _read_mapping(path)
    name = profile.get("profile_ref")
    if not isinstance(name, str) or not name.strip() or name != name.strip():
        raise ValueError("Budget profile_ref must be an explicit, trimmed string.")
    raw_limits = profile.get("limits")
    if not isinstance(raw_limits, list) or not raw_limits:
        raise ValueError("Budget profile requires a non-empty limits list.")
    limits = []
    for i, item in enumerate(raw_limits):
        if not isinstance(item, dict) or set(item) != {"phase", "resource", "unit", "maximum"}:
            raise ValueError(f"Budget limits[{i}] requires phase, resource, unit, maximum only.")
        limits.append(ResourceLimit(**item))
    ResolvedBudget(profile_ref=name, limits=tuple(limits))
    return profile, ref


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _paper_gap(index: int, description: str) -> PreparationGap:
    # source_refs 只能指向完整 triage report；外部索引及文件定位写入 description
    # 和 source_materials，不能制造指向外部 paper_materials.json 的 report pointer。
    return PreparationGap(kind="unresolved_reference", source_refs=[
        ReportRecordRef(result_pointer=f"/triage_input/scope/paper_ids/{index}")], description=description)


def _paper_materials(
    index_path: Path, *, explicit_path: bool, fixed: TriageInput, source_dir: Path, project: Path,
) -> tuple[DocumentRef | None, list[dict[str, Any]], list[dict[str, Any]], list[PreparationGap]]:
    """复用上游索引，分别保存原始准备状态和本次本地文件可访问状态。

    原 status=ready 不自动证明文件仍存在。缺文件/哈希变化生成 gap，不修改
    原 PaperMaterial.status。索引绑定错配或非法结构直接报错，不能串用 scope。
    """
    selected = fixed.scope.paper_ids
    if not index_path.exists() and not explicit_path:
        gaps = [_paper_gap(i, f"No upstream paper-material index is available at {index_path}; paper_id={pid!r}.")
                for i, pid in enumerate(selected)]
        return None, [], [{"paper_id": pid, "status": "missing_index", "local_path": None} for pid in selected], gaps
    index, ref = _read_mapping(index_path)
    # 只比较 triage 报告与其材料索引中已交接的绑定值，不打开这些来源引用。
    for name in ("manifest_ref", "manifest_sha256", "license_decision_ref", "license_decision_sha256",
                 "source_id", "commit_sha", "snapshot_ref"):
        if index.get(name) != getattr(fixed, name):
            raise ValueError(f"paper_materials.json has a different fixed binding: {name}.")
    if TriageScope.model_validate(index.get("scope")) != fixed.scope:
        raise ValueError("paper_materials.json scope differs from the fixed triage scope.")
    if not isinstance(index.get("source_dir"), str) or _path(index["source_dir"], project) != source_dir:
        raise ValueError("paper_materials.json source_dir differs from the triage snapshot_ref.")
    # 论文位置使用每条记录的 local_path；本阶段不创建或推断 papers 缓存目录。
    records = index.get("paper_materials")
    if not isinstance(records, list):
        raise TypeError("paper_materials.json must contain a paper_materials list.")
    by_id = {}
    for item in records:
        if not isinstance(item, dict):
            raise TypeError("Every paper_materials entry must be a mapping.")
        pid = item.get("paper_id")
        if not isinstance(pid, str) or pid not in selected or pid in by_id:
            raise ValueError(f"Unknown or duplicate paper_id in material index: {pid!r}.")
        if item.get("manifest_sha256") != fixed.manifest_sha256:
            raise ValueError(f"Paper material belongs to another manifest: {pid!r}.")
        if item.get("status") not in {"ready", "needs_resolution", "failed"}:
            raise ValueError(f"Invalid upstream paper-material status: {pid!r}.")
        by_id[pid] = item
    access: list[dict[str, Any]] = []
    gaps: list[PreparationGap] = []
    for i, pid in enumerate(selected):
        entry: dict[str, Any] = {"paper_id": pid, "status": "unavailable", "local_path": None}
        item = by_id.get(pid)
        if item is None:
            entry["status"] = "missing_record"
            gaps.append(_paper_gap(i, f"Material index {index_path} has no record for paper_id={pid!r}."))
        elif item["status"] != "ready":
            entry["status"] = "upstream_" + item["status"]
            gaps.append(_paper_gap(i, f"Upstream paper material {pid!r} has status={item['status']!r}; see its preserved error/pending_checks."))
        else:
            local, expected = item.get("local_path"), item.get("sha256")
            if not isinstance(local, str) or not local.strip() or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise ValueError(f"Ready paper material requires a local_path and SHA-256: {pid!r}.")
            path = _path(local, project)
            entry.update(local_path=str(path), expected_sha256=expected)
            try:
                actual = _file_hash(path)
            except OSError as exc:
                entry.update(status="unavailable", error=str(exc))
                gaps.append(_paper_gap(i, f"Paper file {pid!r} cannot be read at {path}: {exc}"))
            else:
                entry["actual_sha256"] = actual
                entry["status"] = "verified_local_file" if actual == expected else "hash_mismatch"
                if actual != expected:
                    gaps.append(_paper_gap(i, f"Paper file {pid!r} no longer matches its indexed SHA-256: {path}."))
        access.append(entry)
    return ref, records, access, gaps


def collect_reproducibility_input(
    triage_report_path: str | Path,
    *,
    input_id: str,
    selected_source_sequence_ids: Sequence[str],
    budget_path: str | Path,
    project_root: str | Path = PROJECT_ROOT,
    paper_materials_path: str | Path | None = None,
    execution_constraints: ExecutionConstraints | None = None,
    analysis_instructions: Sequence[str] = (),
    expected_input: ReproducibilityInput | None = None,
) -> PreparedReproducibilityInput:
    """为一次固定 scope 的分析准备材料；调用者负责 input_id 与候选选择。

    全部显式相对路径及报告内部相对引用以 project_root 为根；默认 project
    是内层开发仓库。源码目录由 triage_input.snapshot_ref 直接解析，不依赖
    discovery 的目录层级或原始 manifest/license decision 文件，不搜索 .git。
    未提供 paper_materials_path 时读取报告旁同名索引；默认索引缺失产生 gap，
    显式指定的索引无法读取则抛错。只复用现有文件，不启动 PaperClient。

    budget_path 必须是含 profile_ref/limits 的实际 JSON/YAML 文件，其字节
    SHA-256 绑定到 input.budget_profile；资源规则复用现有 ResourceLimit。
    execution_constraints=None 时沿用上游配置，显式值则绑定为本轮约束。
    selected_source_sequence_ids 必须显式提供；[] 保持空选择，不能自动全选。

    expected_input 用于复核已有的固定输入，包括原报告/预算的文件哈希、
    scope、选择及指令。它应来自本函数的上次输出；论文索引等额外材料的
    本次哈希另见 source_materials，不宣称 expected_input 绑定了这些字段。
    返回 materials 的 base_plan/base_plan_ref 均为 None；草稿加载及各轮状态
    由 stage 管理。这里不创建 router request，也不决定哪些 gap 可以继续。
    """
    project = Path(project_root).expanduser()
    if not project.is_absolute():
        raise ValueError("project_root must be an absolute development-repository path.")
    project = project.resolve(strict=True)
    if not project.is_dir():
        raise NotADirectoryError(project)
    if not isinstance(input_id, str) or not input_id.strip() or input_id != input_id.strip():
        raise ValueError("input_id must be an explicit, trimmed string.")
    for label, values in (("selected_source_sequence_ids", selected_source_sequence_ids),
                          ("analysis_instructions", analysis_instructions)):
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise TypeError(f"{label} must be a sequence of strings.")
        if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in values):
            raise ValueError(f"{label} must contain trimmed, non-empty strings.")
    if expected_input is not None and not isinstance(expected_input, ReproducibilityInput):
        raise TypeError("expected_input must be a ReproducibilityInput.")
    if execution_constraints is not None and not isinstance(execution_constraints, ExecutionConstraints):
        raise TypeError("execution_constraints must be an ExecutionConstraints.")

    report_path = _path(triage_report_path, project)
    triage = connect_triage(report_path, expected_ref=expected_input.upstream_triage if expected_input else None)
    upstream = triage.triage_report.triage_input
    budget, budget_ref = _read_budget(_path(budget_path, project))
    fixed = ReproducibilityInput(
        input_id=input_id, upstream_triage=triage.upstream_triage.model_copy(deep=True),
        source_id=upstream.source_id, commit_sha=upstream.commit_sha, snapshot_ref=upstream.snapshot_ref,
        scope=upstream.scope.model_copy(deep=True), selected_source_sequence_ids=list(selected_source_sequence_ids),
        execution_constraints=(execution_constraints if execution_constraints is not None
                               else upstream.policy.execution_constraints).model_copy(deep=True),
        budget_profile=budget_ref, analysis_instructions=list(analysis_instructions))
    if expected_input is not None and fixed != expected_input:
        raise ValueError("Prepared input differs from expected_input; create a new input binding for intentional changes.")
    context = build_triage_context(triage, reproducibility_input=fixed)

    source_dir = _path(upstream.snapshot_ref, project).resolve(strict=True)
    if not source_dir.is_dir():
        raise NotADirectoryError(source_dir)
    index_path = (_path(paper_materials_path, project) if paper_materials_path is not None
                  else report_path.parent / "paper_materials.json")
    index_ref, paper_records, paper_access, paper_gaps = _paper_materials(
        index_path, explicit_path=paper_materials_path is not None,
        fixed=upstream, source_dir=source_dir, project=project)
    context.preparation_gaps.extend(paper_gaps)
    source_materials = {
        "paper_materials_document": index_ref.model_dump(mode="json") if index_ref else None,
        "paper_materials": paper_records,
        "paper_access": paper_access,
        "access_notes": [
            "paper_materials preserves upstream records; paper_access describes this collection's local file checks.",
            "verified_local_file means readable bytes match the indexed hash, not that the PDF identity/content or license is verified.",
            "The source snapshot path is available; snapshot integrity and scientific semantics are not revalidated here.",
        ],
    }
    materials = ReproducibilityMaterials(
        reproducibility_input=fixed, budget_profile=budget, source_dir=source_dir,
        source_materials=_json_snapshot(source_materials))
    return PreparedReproducibilityInput(triage=triage, triage_context=context,
                                        materials=materials)


__all__ = ["PreparedReproducibilityInput", "collect_reproducibility_input"]
