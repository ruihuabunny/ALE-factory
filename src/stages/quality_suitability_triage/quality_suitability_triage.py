"""Run quality-suitability triage for one fixed workflow scope.


collection -> 逐篇 quality agent + validation -> suitability agent + validation
-> deterministic evaluator -> report validation -> triage_report.json。

上游 manifest / license decision 是已验证产物。collection 负责本次文件配对；
本模块校验新增 policy、scope 和两类 analysis，不重跑上游筛选。尤其不调用
validation/run.py 的全量入口：它当前仍拒绝许可 pending_checks，与 collection
的 allow/review 入口规则不一致。reject 记录为 skipped，不伪造 TriageReport。

预算布局通过 budget_loader(ref) / budget_resolver(ref, profile) 两个接口适配。
默认 resolver 只接受显式规范化的 profile_ref + limits；不猜预算、不换算硬件。
规范单位为 cores / GiB / GiB / seconds；每条上限覆盖一个 phase 的整个 scope。
CLI 的 --budget-profile 使用此格式（JSON 或 YAML），例如：
    {"profile_ref": "cpu-demo-v1", "limits": [
        {"phase": "experiment", "resource": "memory", "unit": "GiB", "maximum": 8}
    ]}
示例只演示格式；实际运行应列出需要约束的全部阶段/资源并填写真实额度。

CLI 的 --config 使用 TriagePolicy 的顶层字段，可附加独立 runtime 字段。
配置及预算文件的读取统一由 src/config/config_loader.py 提供。
runtime 支持 output_root、workspace、timeout_s、model、reasoning_effort、web_search；
CLI 参数 > runtime 配置 > 函数默认值。其他选择参数由 CLI 显式提供。
当前仓库的 configs/quality_suitability_triage.yaml 和 budgets.yaml 仍为空占位；
填好配置并导出 schema 后才能实际调用 Codex。配置不在本模块内补造。

所有相对路径均以 project_root（内层开发仓库）为基准。默认 runtime workspace
是开发仓库；待分析源码仍使用 prepared.workspace.source_dir，保持独立。
每次调用使用新目录，不实现恢复/自动重试。模型或校验异常记录后原样抛出。
本模块不执行目标实验；timeout_s 是单次 agent 调用的时限。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid4

from src.agents.quality_suitability_triage import (
    analyze_ale_suitability,
    analyze_research_quality,
)
from src.config.config_loader import (
    load_budget_profile,
    load_quality_suitability_triage_config,
    read_config_mapping,
)
from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.models.quality_suitability_triage.report import (
    PaperQualityAnalysis,
    TriageReport,
)
from src.contracts.models.quality_suitability_triage.triage import TriagePolicy
from src.contracts.validation.quality_suitability_triage.report import (
    validate_triage_report_semantics,
)
from src.contracts.validation.quality_suitability_triage.research_quality import (
    validate_quality_analysis_semantics,
)
from src.contracts.validation.quality_suitability_triage.suitability import (
    validate_suitability_analysis_semantics,
)
from src.contracts.validation.quality_suitability_triage.triage import (
    validate_triage_policy_semantics,
    validate_triage_scope_semantics,
)

from .collection import (
    BudgetProfileLoader,
    SkippedTriageInput,
    collect_triage_input,
    write_paper_materials,
)
from .connect_ale_workspace import PROJECT_ROOT
from .evaluator import ResolvedBudget, ResourceLimit, evaluate_triage

if TYPE_CHECKING:
    from src.integrations.papers import PaperClient


BudgetResolver = Callable[[str, Mapping[str, Any]], ResolvedBudget]
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
WEB_SEARCH_MODES = ("disabled", "cached", "live")
RUNTIME_KEYS = {"output_root", "workspace", "timeout_s", "model", "reasoning_effort", "web_search"}


@dataclass(frozen=True)
class TriageStageResult:
    """Stage 内部返回值；运行失败抛异常，不返回假的 review 报告。

    completed 包括 triage 的 allow/review/reject；skipped 表示上游许可 reject。
    下游调度使用 can_proceed，不能只看运行状态或局部 viable_sequence_ids。
    本阶段仍可分析许可 review，但不会把它升级为获准进入下游。
    """

    status: Literal["completed", "skipped"]
    run_dir: Path
    license_decision: LicenseGateDecision
    report: TriageReport | None = None
    skip_reason: str | None = None

    @property
    def report_path(self) -> Path | None:
        return self.run_dir / "triage_report.json" if self.report is not None else None

    @property
    def can_proceed(self) -> bool:
        return (
            self.status == "completed"
            and self.license_decision.decision == "allow"
            and self.report is not None
            and self.report.decision == "allow"
        )


def resolve_budget_profile(ref: str, profile: Mapping[str, Any]) -> ResolvedBudget:
    """将明确的规范单位预算转换为 evaluator 的运行时对象。

    顶层其他字段可保留硬件/适用范围等上下文；limits 每项恰有以下四个键。
    其他配置格式请注入自己的 resolver，并从同一份 profile 解析真实上限。
    """
    if profile.get("profile_ref") != ref:
        raise ValueError("Budget profile_ref must exactly match policy.budget_profile_ref.")
    raw_limits = profile.get("limits")
    if not isinstance(raw_limits, list) or not raw_limits:
        raise ValueError("Budget profile requires a non-empty limits list.")
    limits = []
    for i, item in enumerate(raw_limits):
        if not isinstance(item, Mapping) or set(item) != {"phase", "resource", "unit", "maximum"}:
            raise ValueError(f"Budget limits[{i}] requires phase, resource, unit, maximum only.")
        limits.append(ResourceLimit(**dict(item)))
    return ResolvedBudget(profile_ref=ref, limits=tuple(limits))


def _path(value: str | Path, project: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else project / path).resolve()


def _write_json(path: Path, value: Any) -> None:
    """原子安装一份 JSON，避免半份产物被后续 stage 误读。"""
    content = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=f".{path.name}-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def run_quality_suitability_triage(
    manifest_path: str | Path,
    license_decision_path: str | Path,
    *,
    workflow_id: str,
    scope_id: str,
    policy: TriagePolicy,
    budget_loader: BudgetProfileLoader,
    budget_resolver: BudgetResolver = resolve_budget_profile,
    paper_ids: Sequence[str] | None = None,
    dataset_ids: Sequence[str] | None = None,
    description: str | None = None,
    local_pdfs: Mapping[str, str | Path] | None = None,
    paper_client: PaperClient | None = None,
    project_root: str | Path = PROJECT_ROOT,
    snapshot_root: str | Path | None = None,
    output_root: str | Path = "runs/quality_suitability_triage",
    workspace: str | Path | None = None,
    timeout_s: float = 1800,
    model: str | None = "gpt-6-astra",
    reasoning_effort: str | None = "max",
    web_search: str = "live",
) -> TriageStageResult:
    """分析一个 workflow；批次循环可复用此函数和外部管理的 PaperClient。

    budget_loader / resolver 异常在准备阶段抛出，不降级为资源 unknown。
    每份质量分析通过语义校验后才送入 suitability；异常立即结束本次 run，
    保留已经成功的分析及 agent 原始输出。论文获取 failed/needs_resolution
    是材料状态，仍随全部输入送入 agent，不据此伪造或丢弃分析。

    输入 policy、上游模型和已校验分析以独立副本传给 agent/evaluator；
    report validator 使用调用前保留的 expected_input 和刚算出的 evaluation。
    reason_summary 由结构化结果确定性生成，无第三次 LLM 调用。
    """
    project = Path(project_root).expanduser()
    if not project.is_absolute() or not project.is_dir():
        raise ValueError("project_root must be an existing absolute development-repository path.")
    project = project.resolve()
    runtime_workspace = project if workspace is None else _path(workspace, project)
    if not runtime_workspace.is_dir():
        raise NotADirectoryError(runtime_workspace)
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
        raise ValueError("timeout_s must be a finite positive number.")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a finite positive number.")
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise ValueError("model must be a non-empty string or None.")
    if reasoning_effort is not None and reasoning_effort not in EFFORTS:
        raise ValueError(f"reasoning_effort must be one of {EFFORTS} or None.")
    if web_search not in WEB_SEARCH_MODES:
        raise ValueError(f"web_search must be one of {WEB_SEARCH_MODES}.")

    snapshots = (_path(snapshot_root, project) if snapshot_root is not None else
                 (project.parent / "ALE-factory-workspaces/repo-discovery").resolve())
    output = _path(output_root, project)
    if output.is_relative_to(snapshots):
        raise ValueError("output_root must be outside the discovery snapshot/cache tree.")
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="quality-suitability-", dir=output)).resolve()
    record: dict[str, Any] = {
        "status": "running", "phase": "collection", "started_at": _utc_now(),
        "run_dir": str(run_dir), "workflow_id": workflow_id, "scope_id": scope_id,
        "manifest_path": str(_path(manifest_path, project)),
        "license_decision_path": str(_path(license_decision_path, project)),
        "runtime": {"workspace": str(runtime_workspace), "timeout_s": timeout_s,
                    "model": model, "reasoning_effort": reasoning_effort, "web_search": web_search},
        "can_proceed": False,
    }
    _write_json(run_dir / "run.json", record)

    def phase(name: str) -> None:
        record["phase"] = name
        _write_json(run_dir / "run.json", record)

    resolved_budget: ResolvedBudget | None = None

    def load_and_resolve_budget(ref: str) -> Mapping[str, Any]:
        # collection 先调用 loader 再下载论文；预算错误因此不会消耗 agent 调用。
        nonlocal resolved_budget
        loaded = budget_loader(ref)
        if not isinstance(loaded, Mapping) or not loaded:
            raise ValueError("budget_loader must return a non-empty budget mapping.")
        profile = json.loads(json.dumps(dict(loaded), ensure_ascii=False, allow_nan=False))
        resolved_budget = budget_resolver(ref, deepcopy(profile))
        if not isinstance(resolved_budget, ResolvedBudget) or resolved_budget.profile_ref != ref:
            raise ValueError("budget_resolver must return a ResolvedBudget bound to the requested ref.")
        return profile

    try:
        # 仅验证本次配置，不再调用 repo-discovery / license-gate validators。
        selected_policy = policy.model_copy(deep=True)
        validate_triage_policy_semantics(selected_policy)
        _write_json(run_dir / "policy.json", selected_policy.model_dump(mode="json"))
        prepared = collect_triage_input(
            manifest_path, license_decision_path,
            workflow_id=workflow_id, scope_id=scope_id, policy=selected_policy,
            budget_loader=load_and_resolve_budget, paper_ids=paper_ids,
            dataset_ids=dataset_ids, description=description, project_root=project,
            snapshot_root=snapshot_root, local_pdfs=local_pdfs, paper_client=paper_client,
        )
        license_decision = prepared.license_gate.license_decision.model_copy(deep=True)
        record.update(license_decision=license_decision.decision,
                      manifest_sha256=prepared.discovery.manifest_sha256,
                      license_decision_sha256=prepared.license_gate.license_decision_sha256)
        _write_json(run_dir / "upstream_license_decision.json", license_decision.model_dump(mode="json"))
        if isinstance(prepared, SkippedTriageInput):
            record.update(status="skipped", phase="done", skip_reason=prepared.reason,
                          finished_at=_utc_now())
            _write_json(run_dir / "run.json", record)
            return TriageStageResult("skipped", run_dir, license_decision, skip_reason=prepared.reason)

        source = prepared.workspace.source_dir
        for protected in (source, prepared.workspace.papers_dir):
            if run_dir.is_relative_to(protected.resolve()):
                raise ValueError("run_dir must be outside the source snapshot and paper cache.")
        expected_input = prepared.triage_input.model_copy(deep=True)
        manifest = prepared.discovery.manifest.model_copy(deep=True)
        validate_triage_scope_semantics(expected_input.scope, manifest=manifest)
        if resolved_budget is None or resolved_budget.profile_ref != expected_input.policy.budget_profile_ref:
            raise ValueError("Collection did not load the fixed budget for this input.")
        record.update(source_dir=str(source), commit_sha=expected_input.commit_sha,
                      paper_ids=list(expected_input.scope.paper_ids))
        _write_json(run_dir / "triage_input.json", expected_input.model_dump(mode="json"))
        _write_json(run_dir / "upstream_manifest.json", manifest.model_dump(mode="json"))
        _write_json(run_dir / "budget_profile.json", prepared.budget_profile)
        _write_json(run_dir / "resolved_budget.json", asdict(resolved_budget))
        write_paper_materials(prepared, run_dir / "paper_materials.json")

        prompts = project / "src/agents/prompts/quality_suitability_triage"
        schemas = project / "schemas/quality_suitability_triage"
        for path in (prompts / "research_quality.md", prompts / "ALE_suitability.md",
                     schemas / "quality_analysis.schema.json", schemas / "suitability_analysis.schema.json"):
            if not path.is_file() or not path.read_text(encoding="utf-8").strip():
                raise ValueError(f"Missing/empty prompt or schema: {path}. "
                                 "Export schemas with python -m src.contracts.models.quality_suitability_triage.run")
        runtime = {"source_dir": source, "workspace": runtime_workspace,
                   "timeout_s": timeout_s, "model": model,
                   "reasoning_effort": reasoning_effort, "web_search": web_search}
        quality_analyses: list[PaperQualityAnalysis] = []
        _write_json(run_dir / "quality_analyses.json", [])
        for index, paper_id in enumerate(expected_input.scope.paper_ids, start=1):
            phase(f"research_quality:{paper_id}")
            # ID 仅写入内容；不让外部 paper_id 成为文件路径。
            paper_dir = run_dir / "quality" / f"{index:04d}"
            _write_json(paper_dir / "paper.json", {"paper_id": paper_id})
            analysis = analyze_research_quality(
                expected_input.model_copy(deep=True), manifest.model_copy(deep=True),
                license_decision.model_copy(deep=True), paper_id=paper_id,
                paper_materials=deepcopy(prepared.paper_materials),
                run_dir=paper_dir / "agent", prompt_path=prompts / "research_quality.md",
                schema_path=schemas / "quality_analysis.schema.json", **runtime,
            )
            _write_json(paper_dir / "analysis.raw.json", analysis.model_dump(mode="json"))
            validate_quality_analysis_semantics(
                analysis, paper_id=paper_id, expected_input=expected_input, manifest=manifest,
            )
            quality_analyses.append(PaperQualityAnalysis(paper_id=paper_id, analysis=analysis))
            _write_json(run_dir / "quality_analyses.json",
                        [item.model_dump(mode="json") for item in quality_analyses])

        phase("ale_suitability")
        # 同时提供原预算和本次 evaluator 实际使用的上限，明确估计的单位与范围。
        budget_context = {
            "profile_ref": resolved_budget.profile_ref,
            "source_profile": deepcopy(prepared.budget_profile),
            "resolved_budget": asdict(resolved_budget),
            "resource_estimate_convention": (
                "Each limit applies to the entire selected scope within its phase. "
                "An estimate with component_refs=[] covers that phase's whole scope; "
                "non-empty component_refs cover only those components. Units: "
                "cpu_cores=cores, memory=GiB, disk=GiB, wall_time=seconds. "
                "Use the profile's hardware assumptions; do not invent cross-hardware conversions."
            ),
        }
        suitability = analyze_ale_suitability(
            expected_input.model_copy(deep=True), manifest.model_copy(deep=True),
            license_decision.model_copy(deep=True),
            quality_analyses=[item.model_copy(deep=True) for item in quality_analyses],
            budget_profile=budget_context, paper_materials=deepcopy(prepared.paper_materials),
            run_dir=run_dir / "suitability" / "agent", prompt_path=prompts / "ALE_suitability.md",
            schema_path=schemas / "suitability_analysis.schema.json", **runtime,
        )
        _write_json(run_dir / "suitability_analysis.raw.json", suitability.model_dump(mode="json"))
        validate_suitability_analysis_semantics(
            suitability, expected_input=expected_input, quality_analyses=quality_analyses,
        )
        _write_json(run_dir / "suitability_analysis.json", suitability.model_dump(mode="json"))

        phase("evaluation")
        evaluation = evaluate_triage(
            triage_input=expected_input.model_copy(deep=True),
            quality_analyses=[item.model_copy(deep=True) for item in quality_analyses],
            suitability_analysis=suitability.model_copy(deep=True), budget=resolved_budget,
        )
        reasons = "; ".join(item.reason for item in evaluation.decision_reasons)
        summary = (f"Triage {evaluation.decision}: {len(evaluation.viable_sequence_ids)}/"
                   f"{len(evaluation.sequence_decisions)} candidate sequences allowed; "
                   f"{len(evaluation.deferred_checks)} checks deferred.")
        if reasons:
            summary += " " + reasons
        summary += f" Upstream license decision remains {license_decision.decision}."
        report = TriageReport(
            report_id=f"triage-{uuid4().hex}", created_at=datetime.now(timezone.utc),
            triage_input=expected_input.model_copy(deep=True),
            quality_analyses=[item.model_copy(deep=True) for item in quality_analyses],
            suitability_analysis=suitability.model_copy(deep=True),
            sequence_decisions=[item.model_copy(deep=True) for item in evaluation.sequence_decisions],
            viable_sequence_ids=list(evaluation.viable_sequence_ids), decision=evaluation.decision,
            reason_summary=summary,
            decision_reasons=[item.model_copy(deep=True) for item in evaluation.decision_reasons],
            deferred_checks=[item.model_copy(deep=True) for item in evaluation.deferred_checks],
        )
        phase("report_validation")
        validate_triage_report_semantics(
            report, expected_input=expected_input, expected_evaluation=evaluation,
        )
        _write_json(run_dir / "triage_report.json", report.model_dump(mode="json"))
        result = TriageStageResult("completed", run_dir, license_decision, report=report)
        record.update(status="completed", phase="done", decision=report.decision,
                      report_id=report.report_id, report_path=str(result.report_path),
                      can_proceed=result.can_proceed, finished_at=_utc_now())
        _write_json(run_dir / "run.json", record)
        return result
    except BaseException as exc:
        # 仅记录，再抛出；不会将失败、Ctrl-C 或程序错误包装成普通准入决定。
        record.update(status="cancelled" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed",
                      can_proceed=False, finished_at=_utc_now(),
                      error={"type": type(exc).__name__, "message": str(exc)})
        try:
            _write_json(run_dir / "run.json", record)
        except Exception as log_error:
            exc.add_note(f"Could not update run.json: {log_error}")
        exc.add_note(f"Triage run artifacts: {run_dir}")
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Triage one workflow scope using validated upstream files.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/quality_suitability_triage.yaml")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--license-decision", type=Path, required=True)
    parser.add_argument("--workflow-id", required=True)
    parser.add_argument("--scope-id", required=True)
    parser.add_argument("--budget-profile", type=Path, required=True,
                        help="One normalized profile with profile_ref and limits; JSON/YAML.")
    parser.add_argument("--paper-id", action="append", dest="paper_ids")
    parser.add_argument("--dataset-id", action="append", dest="dataset_ids")
    parser.add_argument("--description")
    parser.add_argument("--local-pdfs", type=Path, help="JSON/YAML paper_id -> local PDF path mapping.")
    parser.add_argument("--snapshot-root", type=Path)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--timeout-s", type=float)
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort", choices=EFFORTS)
    parser.add_argument("--web-search", choices=WEB_SEARCH_MODES)
    args = parser.parse_args(argv)
    try:
        policy, runtime = load_quality_suitability_triage_config(
            _path(args.config, PROJECT_ROOT)
        )
        if set(runtime) - RUNTIME_KEYS:
            raise ValueError(f"runtime must be a mapping with keys from {sorted(RUNTIME_KEYS)}.")
        runtime.update({key: getattr(args, key) for key in RUNTIME_KEYS if getattr(args, key) is not None})

        def load_budget(ref: str) -> Mapping[str, Any]:
            # collect 的 reject 分支不会调用 loader；无需读取无关的预算文件。
            return load_budget_profile(
                _path(args.budget_profile, PROJECT_ROOT), expected_ref=ref,
            )

        result = run_quality_suitability_triage(
            args.manifest, args.license_decision,
            workflow_id=args.workflow_id, scope_id=args.scope_id, policy=policy,
            budget_loader=load_budget, paper_ids=args.paper_ids, dataset_ids=args.dataset_ids,
            description=args.description, snapshot_root=args.snapshot_root,
            local_pdfs=read_config_mapping(_path(args.local_pdfs, PROJECT_ROOT)) if args.local_pdfs else None,
            **runtime,
        )
    except Exception as exc:
        notes = "\n".join(getattr(exc, "__notes__", ()))
        parser.exit(1, f"Triage failed: {exc}\n{notes}\n")
    print(json.dumps({
        "status": result.status, "run_dir": str(result.run_dir),
        "report_path": str(result.report_path) if result.report_path else None,
        "decision": result.report.decision if result.report else None,
        "license_decision": result.license_decision.decision,
        "can_proceed": result.can_proceed, "skip_reason": result.skip_reason,
    }, ensure_ascii=False, indent=2))
    # 0: 可继续；1: 配置/运行/校验异常；2: review；3: reject；4: skipped。
    if result.status == "skipped":
        return 4
    if result.can_proceed:
        return 0
    return 3 if result.report is not None and result.report.decision == "reject" else 2


__all__ = ["BudgetResolver", "TriageStageResult", "resolve_budget_profile",
           "run_quality_suitability_triage", "main"]


if __name__ == "__main__":
    raise SystemExit(main())