"""Run quality and suitability from collection's prepared workflow input.


run_quality_suitability_triage(prepared, runtime_config=...) 直接接收
collect_triage_input() 的返回值。stage 拆出两个现有 agent 各自需要的参数：
逐篇 quality -> 绑定 paper_id -> 整个 scope 的 suitability -> evaluator
-> 按现有 TriageReport contract 聚合、校验并保存 triage_report.json。

main 只做 loader -> collection -> run 的衔接。配置沿用 policy/runtime 分离：
runtime.collection 放 manifest_path、license_decision_path、workflow_id、
scope_id 及 collection 的可选材料参数；runtime.budget_profile 放预算文件路径。
其他 runtime 字段见 RUNTIME_DEFAULTS。CLI 只接收配置和运行参数。
预算文件仍由 config_loader.load_budget_profile 读取；run 不重新加载材料或预算。
默认预算格式为 profile_ref + limits，limit 使用 phase/resource/unit/maximum。

上游许可 reject 沿用 collection 的 skipped；allow/review 继续分析。
新增 policy、scope、analysis 和 report 分别校验，不重跑上游筛选。
许可 review 不会通过 can_proceed 放行。运行异常保留日志并原样抛出。
timeout_s 是每次 agent 调用的时限；每次 stage 调用生成独立运行目录。
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from typing import Any, Literal
from uuid import uuid4

from src.agents.quality_suitability_triage import (
    analyze_ale_suitability,
    analyze_research_quality,
)
from src.config.config_loader import (
    load_budget_profile,
    load_quality_suitability_triage_config,
)
from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.models.quality_suitability_triage.ALE_suitability import SuitabilityAnalysis
from src.contracts.models.quality_suitability_triage.report import (
    PaperQualityAnalysis,
    TriageReport,
)
from src.contracts.validation.quality_suitability_triage.report import validate_triage_report_semantics
from src.contracts.validation.quality_suitability_triage.research_quality import validate_quality_analysis_semantics
from src.contracts.validation.quality_suitability_triage.suitability import validate_suitability_analysis_semantics
from src.contracts.validation.quality_suitability_triage.triage import (
    validate_triage_policy_semantics,
    validate_triage_scope_semantics,
)

from .collection import (
    PreparedTriageInput,
    SkippedTriageInput,
    collect_triage_input,
    write_paper_materials,
)
from .connect_ale_workspace import PROJECT_ROOT
from .evaluator import ResolvedBudget, ResourceLimit, evaluate_triage


BudgetResolver = Callable[[str, Mapping[str, Any]], ResolvedBudget]
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
WEB_SEARCH_MODES = ("disabled", "cached", "live")
RUNTIME_DEFAULTS = {
    "output_root": "runs/quality_suitability_triage",
    "workspace": None,
    "timeout_s": 1800,
    "model": "gpt-6-astra",
    "reasoning_effort": "max",
    "web_search": "live",
}


@dataclass(frozen=True)
class TriageStageResult:
    """运行记录与报告分开；completed 包括 allow/review/reject。"""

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
    """将 collection 已加载的规范单位预算转换成 evaluator 的参数。

    不读文件、不填默认额度。其他预算布局可注入 resolver；解析出的上限、
    单位和适用范围须对应传给 suitability 的同一份原始 budget_profile。
    """
    if profile.get("profile_ref") != ref:
        raise ValueError("Budget profile_ref must match policy.budget_profile_ref.")
    raw_limits = profile.get("limits")
    if not isinstance(raw_limits, list) or not raw_limits:
        raise ValueError("Budget profile requires a non-empty limits list.")
    limits = []
    for index, item in enumerate(raw_limits):
        if not isinstance(item, Mapping) or set(item) != {"phase", "resource", "unit", "maximum"}:
            raise ValueError(f"Budget limits[{index}] requires phase, resource, unit, maximum only.")
        limits.append(ResourceLimit(**dict(item)))
    return ResolvedBudget(profile_ref=ref, limits=tuple(limits))


def _path(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def _runtime(config: Mapping[str, Any] | None) -> dict[str, Any]:
    if config is not None and not isinstance(config, Mapping):
        raise TypeError("runtime_config must be a mapping.")
    settings = {**RUNTIME_DEFAULTS, **({} if config is None else config)}
    unknown = set(settings) - set(RUNTIME_DEFAULTS)
    if unknown:
        raise ValueError(f"Unknown runtime keys: {sorted(unknown)!r}")
    timeout = settings["timeout_s"]
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout_s must be a finite positive number.")
    model = settings["model"]
    if model is not None and (not isinstance(model, str) or not model.strip()):
        raise ValueError("model must be a non-empty string or None.")
    if settings["reasoning_effort"] is not None and settings["reasoning_effort"] not in EFFORTS:
        raise ValueError(f"reasoning_effort must be one of {EFFORTS} or None.")
    if settings["web_search"] not in WEB_SEARCH_MODES:
        raise ValueError(f"web_search must be one of {WEB_SEARCH_MODES}.")
    settings["output_root"] = _path(settings["output_root"])
    workspace = settings["workspace"]
    settings["workspace"] = PROJECT_ROOT if workspace is None else _path(workspace)
    if not settings["workspace"].is_dir():
        raise NotADirectoryError(settings["workspace"])
    return settings


def _write_json(path: Path, value: Any) -> None:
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


def _agent_inputs(prepared: PreparedTriageInput, settings: Mapping[str, Any]) -> dict[str, Any]:
    """从 collection 对象展开现有 agent 的公共参数，不新增 agent 接口。

    返回独立副本，避免 agent 修改 stage 用于最终校验的输入快照。
    source_dir 是目标源码；workspace 是运行目录，两者分别传递。
    """
    return {
        "triage_input": prepared.triage_input.model_copy(deep=True),
        "manifest": prepared.discovery.manifest.model_copy(deep=True),
        "license_decision": prepared.license_gate.license_decision.model_copy(deep=True),
        "paper_materials": deepcopy(prepared.paper_materials),
        "source_dir": prepared.workspace.source_dir,
        **{key: settings[key] for key in (
            "workspace", "timeout_s", "model", "reasoning_effort", "web_search",
        )},
    }


def _run_quality(
    prepared: PreparedTriageInput, settings: Mapping[str, Any], run_dir: Path,
) -> list[PaperQualityAnalysis]:
    """逐篇调用 quality；每份输出校验成功后，才纳入 suitability 的输入。"""
    analyses: list[PaperQualityAnalysis] = []
    _write_json(run_dir / "quality_analyses.json", [])
    for index, paper_id in enumerate(prepared.triage_input.scope.paper_ids, start=1):
        # 外部 ID 只写入 JSON；目录使用序号，保留 paper_id 与输出的明确映射。
        paper_dir = run_dir / "quality" / f"{index:04d}"
        _write_json(paper_dir / "paper.json", {"paper_id": paper_id})
        analysis = analyze_research_quality(
            **_agent_inputs(prepared, settings),
            paper_id=paper_id,
            run_dir=paper_dir / "agent",
        )
        _write_json(paper_dir / "analysis.raw.json", analysis.model_dump(mode="json"))
        validate_quality_analysis_semantics(
            analysis, paper_id=paper_id,
            expected_input=prepared.triage_input, manifest=prepared.discovery.manifest,
        )
        analyses.append(PaperQualityAnalysis(paper_id=paper_id, analysis=analysis))
        _write_json(run_dir / "quality_analyses.json", [item.model_dump(mode="json") for item in analyses])
    return analyses


def _run_suitability(
    prepared: PreparedTriageInput, quality_analyses: list[PaperQualityAnalysis],
    settings: Mapping[str, Any], run_dir: Path,
) -> SuitabilityAnalysis:
    """整个 scope 调用一次 suitability，传入完整的逐篇质量结果和原预算。"""
    analysis = analyze_ale_suitability(
        **_agent_inputs(prepared, settings),
        quality_analyses=[item.model_copy(deep=True) for item in quality_analyses],
        budget_profile=deepcopy(prepared.budget_profile),
        run_dir=run_dir / "suitability" / "agent",
    )
    _write_json(run_dir / "suitability_analysis.raw.json", analysis.model_dump(mode="json"))
    validate_suitability_analysis_semantics(
        analysis, expected_input=prepared.triage_input, quality_analyses=quality_analyses,
    )
    _write_json(run_dir / "suitability_analysis.json", analysis.model_dump(mode="json"))
    return analysis


def run_quality_suitability_triage(
    prepared: PreparedTriageInput | SkippedTriageInput,
    *,
    runtime_config: Mapping[str, Any] | None = None,
    budget_resolver: BudgetResolver = resolve_budget_profile,
) -> TriageStageResult:
    """消费 collection 返回值，执行两个 substage 并输出现有 TriageReport。

    prepared 是业务输入的唯一来源。上游文件不重新加载，所有选定论文均保留。
    模型、语义校验或 evaluator 失败时记录并抛错，不生成替代性的准入报告。
    """
    if not isinstance(prepared, (PreparedTriageInput, SkippedTriageInput)):
        raise TypeError("prepared must be the result of collect_triage_input().")
    prepared = deepcopy(prepared)
    settings = _runtime(runtime_config)
    output = settings["output_root"]
    if isinstance(prepared, PreparedTriageInput):
        protected_paths = (prepared.workspace.snapshot_root, prepared.workspace.source_dir,
                           prepared.workspace.papers_dir)
    else:
        protected_paths = (_path(prepared.discovery.manifest.snapshot_ref),)
    if any(output.is_relative_to(path.resolve()) for path in protected_paths):
        raise ValueError("output_root must be outside the source snapshot and paper cache.")
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="quality-suitability-", dir=output)).resolve()
    license_decision = prepared.license_gate.license_decision
    record: dict[str, Any] = {
        "status": "running", "phase": "preparation", "can_proceed": False,
        "started_at": datetime.now(timezone.utc).isoformat(), "run_dir": str(run_dir),
        "workflow_id": prepared.discovery.scope.workflow_id,
        "scope_id": prepared.discovery.scope.scope_id,
        "manifest_ref": prepared.discovery.manifest_ref,
        "manifest_sha256": prepared.discovery.manifest_sha256,
        "license_decision_ref": prepared.license_gate.license_decision_ref,
        "license_decision_sha256": prepared.license_gate.license_decision_sha256,
        "license_decision": license_decision.decision,
        "runtime": {key: str(value) if isinstance(value, Path) else value
                    for key, value in settings.items()},
    }

    def update_record(**changes: Any) -> None:
        record.update(changes)
        _write_json(run_dir / "run.json", record)

    try:
        update_record()
        _write_json(run_dir / "upstream_license_decision.json", license_decision.model_dump(mode="json"))
        if isinstance(prepared, SkippedTriageInput):
            update_record(status="skipped", phase="done", skip_reason=prepared.reason,
                          finished_at=datetime.now(timezone.utc).isoformat())
            return TriageStageResult("skipped", run_dir, license_decision, skip_reason=prepared.reason)

        expected_input = prepared.triage_input.model_copy(deep=True)
        validate_triage_policy_semantics(expected_input.policy)
        validate_triage_scope_semantics(expected_input.scope, manifest=prepared.discovery.manifest)
        budget = budget_resolver(expected_input.policy.budget_profile_ref, deepcopy(prepared.budget_profile))
        if not isinstance(budget, ResolvedBudget) or budget.profile_ref != expected_input.policy.budget_profile_ref:
            raise ValueError("budget_resolver must return a ResolvedBudget for this input.")
        _write_json(run_dir / "triage_input.json", expected_input.model_dump(mode="json"))
        _write_json(run_dir / "upstream_manifest.json", prepared.discovery.manifest.model_dump(mode="json"))
        _write_json(run_dir / "budget_profile.json", prepared.budget_profile)
        _write_json(run_dir / "resolved_budget.json", asdict(budget))
        write_paper_materials(prepared, run_dir / "paper_materials.json")

        update_record(phase="research_quality")
        quality_analyses = _run_quality(prepared, settings, run_dir)
        update_record(phase="ale_suitability")
        suitability_analysis = _run_suitability(prepared, quality_analyses, settings, run_dir)

        update_record(phase="evaluation")
        evaluation = evaluate_triage(
            triage_input=expected_input.model_copy(deep=True),
            quality_analyses=[item.model_copy(deep=True) for item in quality_analyses],
            suitability_analysis=suitability_analysis.model_copy(deep=True),
            budget=budget,
        )
        summary = (
            f"Triage {evaluation.decision}: {len(evaluation.viable_sequence_ids)}/"
            f"{len(evaluation.sequence_decisions)} candidate sequences allowed; "
            f"{len(evaluation.deferred_checks)} checks deferred. "
            f"Upstream license decision remains {license_decision.decision}."
        )
        if evaluation.decision_reasons:
            summary += " " + "; ".join(item.reason for item in evaluation.decision_reasons)
        report = TriageReport(
            report_id=f"triage-{uuid4().hex}", created_at=datetime.now(timezone.utc),
            triage_input=expected_input.model_copy(deep=True),
            quality_analyses=[item.model_copy(deep=True) for item in quality_analyses],
            suitability_analysis=suitability_analysis.model_copy(deep=True),
            sequence_decisions=[item.model_copy(deep=True) for item in evaluation.sequence_decisions],
            viable_sequence_ids=list(evaluation.viable_sequence_ids),
            decision=evaluation.decision, reason_summary=summary,
            decision_reasons=[item.model_copy(deep=True) for item in evaluation.decision_reasons],
            deferred_checks=[item.model_copy(deep=True) for item in evaluation.deferred_checks],
        )
        update_record(phase="report_validation")
        validate_triage_report_semantics(
            report, expected_input=expected_input, expected_evaluation=evaluation,
        )
        _write_json(run_dir / "triage_report.json", report.model_dump(mode="json"))
        result = TriageStageResult("completed", run_dir, license_decision, report=report)
        update_record(status="completed", phase="done", decision=report.decision,
                      report_id=report.report_id, report_path=str(result.report_path),
                      can_proceed=result.can_proceed, finished_at=datetime.now(timezone.utc).isoformat())
        return result
    except BaseException as exc:
        try:
            update_record(
                status="cancelled" if isinstance(exc, (KeyboardInterrupt, SystemExit)) else "failed",
                can_proceed=False, finished_at=datetime.now(timezone.utc).isoformat(),
                error={"type": type(exc).__name__, "message": str(exc)},
            )
        except Exception as log_error:
            exc.add_note(f"Could not update run.json: {log_error}")
        exc.add_note(f"Triage run artifacts: {run_dir}")
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run quality/suitability triage from config.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/quality_suitability_triage.yaml")
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--timeout-s", type=float)
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort", choices=EFFORTS)
    parser.add_argument("--web-search", choices=WEB_SEARCH_MODES)
    args = parser.parse_args(argv)
    try:
        policy, runtime = load_quality_suitability_triage_config(_path(args.config))
        runtime = dict(runtime)
        collection_config = runtime.pop("collection", None)
        if not isinstance(collection_config, dict) or not collection_config:
            raise ValueError("runtime.collection must contain collection's input paths and scope IDs.")
        budget_path = runtime.pop("budget_profile", "configs/budgets.yaml")
        runtime.update({key: getattr(args, key) for key in RUNTIME_DEFAULTS
                        if getattr(args, key) is not None})
        settings = _runtime(runtime)

        def load_budget(ref: str) -> Mapping[str, Any]:
            return load_budget_profile(_path(budget_path), expected_ref=ref)

        prepared = collect_triage_input(
            **collection_config, policy=policy, budget_loader=load_budget, project_root=PROJECT_ROOT,
        )
        result = run_quality_suitability_triage(prepared, runtime_config=settings)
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
    # 0: 可继续；1: 运行异常；2: review；3: reject；4: skipped。
    if result.status == "skipped":
        return 4
    if result.can_proceed:
        return 0
    return 3 if result.report is not None and result.report.decision == "reject" else 2


__all__ = [
    "BudgetResolver", "TriageStageResult", "resolve_budget_profile",
    "run_quality_suitability_triage", "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
