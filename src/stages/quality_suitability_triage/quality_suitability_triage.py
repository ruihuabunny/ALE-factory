"""Run quality and suitability from collection's prepared workflow input.


run_quality_suitability_triage(prepared, runtime_config=...) directly receives
the result of collect_triage_input(). The stage prepares arguments needed by the two existing agents:
per-paper quality and scope suitability drafts concurrently -> bind component references -> evaluator
-> aggregate, validate, and save triage_report.json under the existing TriageReport contract.

main only connects loader -> collection -> run. Configuration separates policy/runtime:
runtime.collection contains manifest_path, license_decision_path, workflow_id,
scope_id, and optional collection material arguments; runtime.budget_profile holds the budget file path.
See RUNTIME_DEFAULTS for other runtime fields. CLI accepts only configuration and runtime arguments.
config_loader.load_budget_profile still reads the budget file; run does not reload materials or budget.
The default budget format is profile_ref + limits, with phase/resource/unit/maximum per limit.

Upstream license reject uses collection's skipped result; allow/review continue analysis.
Validate new policy, scope, analysis, and report separately; do not rerun upstream screening.
License allow/review both pass can_proceed; triage's own decision remains independent.
Preserve logs and propagate runtime exceptions unchanged.
timeout_s limits each agent call; each stage invocation creates an independent run directory.
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor, as_completed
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
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl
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
from .connect_license_gate import passes_license_filter
from .evidence import normalize_evidence_ids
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
    "parallel_analyses": True,
    "max_workflow_workers": 2,
    "max_quality_workers": 2,
    "max_codex_processes": 4,
}


@dataclass(frozen=True)
class TriageStageResult:
    """Runtime records are separate from reports; completed includes allow/review/reject."""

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
            and passes_license_filter(self.license_decision)
            and self.report is not None
            and self.report.decision == "allow"
        )


def resolve_budget_profile(ref: str, profile: Mapping[str, Any]) -> ResolvedBudget:
    """Convert collection's loaded budget in normalized units to evaluator arguments.

    Do not read files or fill default budgets. Other layouts can inject a resolver; resolved limits,
    units, and scope must correspond to the same original budget_profile passed to suitability.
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
    if not isinstance(settings["parallel_analyses"], bool):
        raise ValueError("parallel_analyses must be a boolean.")
    for key in ("max_workflow_workers", "max_quality_workers", "max_codex_processes"):
        value = settings[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive integer.")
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


def _agent_inputs(
    prepared: PreparedTriageInput, settings: Mapping[str, Any], control: CodexRunControl,
) -> dict[str, Any]:
    """Expand agent business arguments from collection and pass shared runtime control.

    Return an independent copy so agents cannot modify the stage input snapshot used in final validation.
    source_dir is target source; workspace is the run directory. Pass both separately.
    """
    return {
        "triage_input": prepared.triage_input.model_copy(deep=True),
        "manifest": prepared.discovery.manifest.model_copy(deep=True),
        "license_decision": prepared.license_gate.license_decision.model_copy(deep=True),
        "paper_materials": deepcopy(prepared.paper_materials),
        "source_dir": prepared.workspace.source_dir,
        "run_control": control,
        **{key: settings[key] for key in (
            "workspace", "timeout_s", "model", "reasoning_effort", "web_search",
        )},
    }


def _evidence_namespace(
    prepared: PreparedTriageInput, kind: str, paper_id: str | None = None,
) -> str:
    """The caller binds the evidence namespace; suitability draft/final use the same namespace."""
    return json.dumps([
        prepared.discovery.manifest.repo_identity.source_id,
        prepared.discovery.manifest.commit_sha,
        prepared.triage_input.scope.scope_id,
        kind, paper_id,
    ], ensure_ascii=False, separators=(",", ":"))


def _run_quality(
    prepared: PreparedTriageInput, settings: Mapping[str, Any], run_dir: Path,
    control: CodexRunControl,
) -> list[PaperQualityAnalysis]:
    """Run per-paper quality with bounded concurrency; only the coordinator saves the aggregate in original scope order."""
    analyses: dict[int, PaperQualityAnalysis] = {}
    _write_json(run_dir / "quality_analyses.json", [])

    def analyze(index: int, paper_id: str) -> PaperQualityAnalysis:
        control.raise_if_cancelled()
        # Write external IDs only in JSON; use ordinal directory names and retain explicit paper_id-to-output mapping.
        paper_dir = run_dir / "quality" / f"{index:04d}"
        _write_json(paper_dir / "paper.json", {"paper_id": paper_id})
        analysis = analyze_research_quality(
            **_agent_inputs(prepared, settings, control),
            paper_id=paper_id,
            run_dir=paper_dir / "agent",
        )
        _write_json(paper_dir / "analysis.raw.json", analysis.model_dump(mode="json"))
        namespace = _evidence_namespace(prepared, "quality", paper_id)
        analysis, evidence_audit = normalize_evidence_ids(analysis, namespace=namespace)
        _write_json(paper_dir / "evidence_normalization.json", {
            "namespace": namespace, "occurrences": [asdict(item) for item in evidence_audit],
        })
        validate_quality_analysis_semantics(
            analysis, paper_id=paper_id,
            expected_input=prepared.triage_input, manifest=prepared.discovery.manifest,
        )
        return PaperQualityAnalysis(paper_id=paper_id, analysis=analysis)

    pool = ThreadPoolExecutor(max_workers=settings["max_quality_workers"], thread_name_prefix="triage-quality")
    futures = {}
    try:
        for index, paper_id in enumerate(prepared.triage_input.scope.paper_ids, start=1):
            futures[pool.submit(analyze, index, paper_id)] = index
        for future in as_completed(futures):
            analyses[futures[future]] = future.result()
            _write_json(run_dir / "quality_analyses.json", [
                analyses[index].model_dump(mode="json") for index in sorted(analyses)
            ])
    except BaseException:
        control.cancel()
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return [analyses[index] for index in sorted(analyses)]


def _run_suitability(
    prepared: PreparedTriageInput, quality_analyses: list[PaperQualityAnalysis] | None,
    settings: Mapping[str, Any], run_dir: Path,
    control: CodexRunControl, *, draft: SuitabilityAnalysis | None = None,
) -> SuitabilityAnalysis:
    """Drafts check scope and fabricated references only; final analysis must pass existing cross-component semantic validation."""
    control.raise_if_cancelled()
    name = "suitability_draft" if quality_analyses is None else "suitability_analysis"
    analysis = analyze_ale_suitability(
        **_agent_inputs(prepared, settings, control),
        quality_analyses=None if quality_analyses is None else [
            item.model_copy(deep=True) for item in quality_analyses
        ],
        draft_analysis=None if draft is None else draft.model_copy(deep=True),
        budget_profile=deepcopy(prepared.budget_profile),
        run_dir=run_dir / ("suitability_draft" if quality_analyses is None else "suitability") / "agent",
    )
    _write_json(run_dir / f"{name}.raw.json", analysis.model_dump(mode="json"))
    namespace = _evidence_namespace(prepared, "suitability")
    analysis, evidence_audit = normalize_evidence_ids(analysis, namespace=namespace)
    _write_json(run_dir / f"{name}.evidence_normalization.json", {
        "namespace": namespace, "occurrences": [asdict(item) for item in evidence_audit],
    })
    if quality_analyses is None:
        if analysis.scope_id != prepared.triage_input.scope.scope_id:
            raise ValueError("Suitability draft belongs to a different scope.")

        def check_draft(value: Any) -> None:
            if isinstance(value, dict):
                if value.get("component_refs"):
                    raise ValueError("Suitability draft must not invent quality component references.")
                for child in value.values():
                    check_draft(child)
            elif isinstance(value, list):
                for child in value:
                    check_draft(child)

        check_draft(analysis.model_dump(mode="json"))
        return analysis
    validate_suitability_analysis_semantics(
        analysis, expected_input=prepared.triage_input, quality_analyses=quality_analyses,
    )
    _write_json(run_dir / "suitability_analysis.json", analysis.model_dump(mode="json"))
    return analysis


def _run_analyses(
    prepared: PreparedTriageInput, settings: Mapping[str, Any], run_dir: Path,
    control: CodexRunControl, update_record: Callable[..., None],
) -> tuple[list[PaperQualityAnalysis], SuitabilityAnalysis]:
    if not settings["parallel_analyses"]:
        update_record(phase="research_quality")
        quality = _run_quality(prepared, settings, run_dir, control)
        update_record(phase="ale_suitability")
        return quality, _run_suitability(prepared, quality, settings, run_dir, control)

    update_record(phase="parallel_analysis")
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="triage-analysis")
    futures = []
    try:
        # Start quality for each paper and suitability research for the entire workflow concurrently.
        quality_future = pool.submit(_run_quality, prepared, settings, run_dir, control)
        futures.append(quality_future)
        draft_future = pool.submit(_run_suitability, prepared, None, settings, run_dir, control)
        futures.append(draft_future)
        for future in as_completed(futures):
            future.result()  # If either path fails, immediately cancel the other path for this workflow.
        quality, draft = quality_future.result(), draft_future.result()
    except BaseException as exc:
        control.cancel()
        pool.shutdown(wait=True, cancel_futures=True)
        # Quality validation failure cancels the other path; preserve the original failure instead of letting a sibling
        # cancelled completion race mask it as an ordinary cancellation.
        if isinstance(exc, CodexRunCancelled):
            for future in futures:
                if future.done() and not future.cancelled():
                    failure = future.exception()
                    if failure is not None and not isinstance(failure, CodexRunCancelled):
                        raise failure from exc
        raise
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    update_record(phase="suitability_finalization")
    return quality, _run_suitability(prepared, quality, settings, run_dir, control, draft=draft)


def run_quality_suitability_triage(
    prepared: PreparedTriageInput | SkippedTriageInput,
    *,
    runtime_config: Mapping[str, Any] | None = None,
    budget_resolver: BudgetResolver = resolve_budget_profile,
    run_control: CodexRunControl | None = None,
) -> TriageStageResult:
    """Consume collection's result, run two substages, and output the existing TriageReport.

    prepared is the sole business-input source. Do not reload upstream files; retain all selected papers.
    Log and raise model, semantic-validation, or evaluator failures; do not generate substitute admission reports.
    """
    if not isinstance(prepared, (PreparedTriageInput, SkippedTriageInput)):
        raise TypeError("prepared must be the result of collect_triage_input().")
    prepared = deepcopy(prepared)
    settings = _runtime(runtime_config)
    control = (run_control if run_control is not None else
               CodexRunControl(settings["max_codex_processes"])).child()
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
        control.raise_if_cancelled()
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

        quality_analyses, suitability_analysis = _run_analyses(
            prepared, settings, run_dir, control, update_record,
        )
        control.raise_if_cancelled()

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
        control.cancel()
        try:
            update_record(
                status="cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit)) else "failed",
                can_proceed=False, finished_at=datetime.now(timezone.utc).isoformat(),
                error={"type": type(exc).__name__, "message": str(exc)},
            )
        except Exception as log_error:
            exc.add_note(f"Could not update run.json: {log_error}")
        exc.add_note(f"Triage run artifacts: {run_dir}")
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run quality/suitability triage from config.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/_shared/quality_suitability_triage.yaml")
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--timeout-s", type=float)
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort", choices=EFFORTS)
    parser.add_argument("--web-search", choices=WEB_SEARCH_MODES)
    parser.add_argument("--parallel-analyses", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--max-workflow-workers", type=int)
    parser.add_argument("--max-quality-workers", type=int)
    parser.add_argument("--max-codex-processes", type=int)
    args = parser.parse_args(argv)
    try:
        policy, runtime = load_quality_suitability_triage_config(_path(args.config))
        runtime = dict(runtime)
        collection_config = runtime.pop("collection", None)
        if not isinstance(collection_config, dict) or not collection_config:
            raise ValueError("runtime.collection must contain collection's input paths and scope IDs.")
        budget_path = runtime.pop("budget_profile", "configs/_shared/budgets.yaml")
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
    # 0: may proceed; 1: runtime error; 2: review; 3: reject; 4: skipped.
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
