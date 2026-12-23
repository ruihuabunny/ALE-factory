"""Concurrent triage batch: one completed license job -> its workflow scopes.


    python -m src.stages.quality_suitability_triage.batch --license-batch runs/.../batch.json

Consume only the specified license batch; do not scan historical directories. Each workflow reuses collection
and the existing single stage; collection returns skipped for license reject and preserves review unchanged.
Raise global configuration errors before execution; persist individual preparation/run errors and continue.
collection prepares shared paper materials sequentially, then workflows run with bounded concurrency; only the main thread saves the index.
batch.json is the run index; the actual business results remain each workflow's TriageReport.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import mkdtemp
import traceback
from typing import Any

import yaml

from src.config.config_loader import load_budget_profile, load_quality_suitability_triage_config
from src.contracts.models.quality_suitability_triage.triage import TriagePolicy
from src.contracts.models.repo_discovery import RepoManifest
from src.contracts.validation.quality_suitability_triage.triage import validate_triage_policy_semantics
from . import quality_suitability_triage as single
from .collection import PreparedTriageInput, SkippedTriageInput, collect_triage_input
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl
from .connect_license_gate import connect_license_gate


@dataclass(frozen=True)
class TriageBatchConfig:
    """Resolved batch configuration; no new business contract."""

    config_path: Path
    policy: TriagePolicy
    runtime: dict[str, Any]
    collection: dict[str, Any]
    budget_profile: dict[str, Any]
    license_batch: Path | None


@dataclass(frozen=True)
class TriageJob:
    license_job_id: str
    manifest_path: Path
    license_decision_path: Path
    workflow_id: str
    license_workflow_ids: tuple[str, ...]
    license_decision: str


def load_batch_config(
    config_path: str | Path,
    *,
    runtime_overrides: Mapping[str, Any] | None = None,
    snapshot_root: str | Path | None = None,
) -> TriageBatchConfig:
    """Shared by batch and manual check; read configuration only, without preparing papers or calling agents.

    The batch entry first extracts license_batch, collection, and budget_profile; only
    execution parameters supported by the single stage enter single._runtime. Budgets use the existing loader.
    Optional collection material parameters apply to each workflow; by default use all associated materials.
    """
    config_path = single._path(config_path)
    policy, raw_runtime = load_quality_suitability_triage_config(config_path)
    validate_triage_policy_semantics(policy)
    raw_runtime = dict(raw_runtime)
    license_batch = raw_runtime.pop("license_batch", None)
    collection = deepcopy(raw_runtime.pop("collection", {}))
    if not isinstance(collection, dict):
        raise TypeError("runtime.collection must be a mapping.")
    # Support null placeholders in old templates; expand batch sources and scope from upstream.
    for key in ("manifest_path", "license_decision_path", "workflow_id", "scope_id"):
        if collection.pop(key, None) is not None:
            raise ValueError(f"runtime.collection.{key} is assigned by the batch; remove it.")
    allowed = {"paper_ids", "dataset_ids", "description", "snapshot_root", "local_pdfs"}
    if unknown := set(collection) - allowed:
        raise ValueError(f"Unknown collection keys: {sorted(unknown)!r}")
    if snapshot_root is not None:
        collection["snapshot_root"] = str(single._path(snapshot_root))
    if collection.get("snapshot_root") is not None:
        collection["snapshot_root"] = str(single._path(collection["snapshot_root"]))
    budget_path = single._path(raw_runtime.pop("budget_profile", "configs/_shared/budgets.yaml"))
    budget = load_budget_profile(budget_path, expected_ref=policy.budget_profile_ref)
    single.resolve_budget_profile(policy.budget_profile_ref, budget)
    overrides = {} if runtime_overrides is None else dict(runtime_overrides)
    if unknown := set(overrides) - set(single.RUNTIME_DEFAULTS):
        raise ValueError(f"Unknown runtime override keys: {sorted(unknown)!r}")
    runtime = single._runtime({**raw_runtime, **overrides})
    return TriageBatchConfig(config_path, policy, runtime, collection, budget,
                             None if license_batch is None else single._path(license_batch))


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    return value


def _expand_jobs(record: dict[str, Any]) -> tuple[list[TriageJob], list[dict[str, Any]]]:
    """Parse only the batch index and its new bindings; do not repeat upstream semantic validation."""
    if record.get("status") not in {"completed", "partial", "failed"}:
        raise ValueError("License batch must be finished (completed/partial/failed).")
    items = record.get("items")
    if not isinstance(items, list) or record.get("total") != len(items):
        raise ValueError("License batch requires items and a matching total.")
    jobs, failures, seen = [], [], set()
    for item in items:
        if not isinstance(item, dict):
            raise TypeError("License batch items must be objects.")
        job_id = _text(item.get("job_id"), "license job_id")
        if job_id in seen:
            raise ValueError(f"Duplicate license job_id: {job_id}")
        seen.add(job_id)
        if item.get("status") == "failed":
            failures.append(deepcopy(item))
            continue
        if item.get("status") != "completed":
            raise ValueError(f"Unfinished license job: {job_id}")
        manifest = single._path(_text(item.get("manifest_ref"), "manifest_ref"))
        decision = single._path(_text(item.get("decision_ref"), "decision_ref"))
        ids = item.get("workflow_ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError(f"License job {job_id} requires a non-empty workflow_ids list.")
        ids = tuple(_text(value, "workflow_id") for value in ids)
        if len(ids) != len(set(ids)):
            raise ValueError(f"Duplicate workflow IDs in license job: {job_id}")
        if item.get("decision") not in {"allow", "review", "reject"}:
            raise ValueError(f"Invalid decision in license job: {job_id}")
        jobs.extend(TriageJob(job_id, manifest, decision, wid, ids, item["decision"]) for wid in ids)
    return jobs, failures


def jobs_from_license_batch(batch_path: str | Path) -> list[TriageJob]:
    """Expand completed upstream tasks; run also retains upstream_failures from the index."""
    record = json.loads(single._path(batch_path).read_bytes())
    if not isinstance(record, dict):
        raise ValueError("Expected a license batch JSON object.")
    return _expand_jobs(record)[0]


def _protect_snapshots(root: Path, jobs: list[TriageJob], collection: dict[str, Any]) -> None:
    snapshot_root = collection.get("snapshot_root")
    protected = {single._path(snapshot_root) if snapshot_root is not None else
                 (single.PROJECT_ROOT.parent / "paper2ale-anon-workspaces/repo-discovery").resolve()}
    for path in {job.manifest_path for job in jobs}:
        try:
            manifest = RepoManifest.model_validate_json(path.read_bytes())
        except (OSError, ValueError):
            continue  # Record invalid inputs later as individual preparation errors.
        protected.add(single._path(manifest.snapshot_ref))
    if any(root.is_relative_to(path) for path in protected):
        raise ValueError("Batch output_root must be outside every source snapshot and snapshot_root.")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _error(exc: BaseException) -> dict[str, Any]:
    return {"type": type(exc).__name__, "message": str(exc),
            "notes": list(getattr(exc, "__notes__", ()))}


def run_quality_suitability_triage_batch(
    config_path: str | Path,
    license_batch_path: str | Path | None = None,
    *,
    runtime_overrides: Mapping[str, Any] | None = None,
    snapshot_root: str | Path | None = None,
    result_validator: Callable[[single.TriageStageResult, PreparedTriageInput | SkippedTriageInput], None] | None = None,
) -> dict[str, Any]:
    """Read one license batch, run workflows with bounded concurrency, and save batch.json in input order.

    Explicit license_batch_path takes precedence over runtime.license_batch. Output, model, and other parameters
    override YAML through runtime_overrides; timeout_s remains the per-agent-call limit.
    Each task saves triage_config.yaml without batch parameters, usable directly by single main.
    result_validator lets manual check reuse the same scheduler and verify artifacts before each successful return.
    """
    config = load_batch_config(config_path, runtime_overrides=runtime_overrides,
                               snapshot_root=snapshot_root)
    source = config.license_batch if license_batch_path is None else single._path(license_batch_path)
    if source is None:
        raise ValueError("Specify --license-batch or runtime.license_batch.")
    raw = source.read_bytes()
    upstream = json.loads(raw)
    if not isinstance(upstream, dict):
        raise ValueError("Expected a license batch JSON object.")
    jobs, upstream_failures = _expand_jobs(upstream)
    root = config.runtime["output_root"]
    _protect_snapshots(root, jobs, config.collection)
    root.mkdir(parents=True, exist_ok=True)
    batch_dir = Path(mkdtemp(prefix="quality-suitability-batch-", dir=root)).resolve()
    budget_path = batch_dir / "budget_profile.json"
    single._write_json(budget_path, config.budget_profile)
    (batch_dir / "upstream_license_batch.json").write_bytes(raw)
    effective_config = {**config.policy.model_dump(mode="json"), "runtime": {
        **_jsonable(config.runtime), "license_batch": str(source),
        "budget_profile": str(budget_path), "collection": config.collection}}
    config_ref = batch_dir / "config.yaml"
    config_ref.write_text(yaml.safe_dump(effective_config, allow_unicode=True, sort_keys=False), encoding="utf-8")
    report: dict[str, Any] = {
        "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
        "batch_dir": str(batch_dir), "source_config_ref": str(config.config_path),
        "config_ref": str(config_ref), "license_batch_ref": str(source),
        "license_batch_sha256": sha256(raw).hexdigest(), "total": len(jobs),
        "upstream_failures": upstream_failures, "items": [],
    }
    report_path = batch_dir / "batch.json"

    def save() -> None:
        statuses = Counter(item["status"] for item in report["items"])
        decisions = Counter(item["decision"] for item in report["items"] if item["status"] == "completed")
        report["counts"] = {key: statuses[key] for key in ("preparing", "queued", "running", "completed", "skipped", "failed", "cancelled")}
        report["decision_counts"] = {key: decisions[key] for key in ("allow", "review", "reject")}
        report["can_proceed_count"] = sum(item["can_proceed"] for item in report["items"])
        report["upstream_failed_count"] = len(upstream_failures)
        single._write_json(report_path, report)

    control = CodexRunControl(config.runtime["max_codex_processes"])
    ready: list[tuple[dict[str, Any], PreparedTriageInput | SkippedTriageInput, dict[str, Any]]] = []
    active: dict[Future, dict[str, Any]] = {}
    pool: ThreadPoolExecutor | None = None

    def fail(item: dict[str, Any], exc: BaseException) -> None:
        item.update(status="cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit))
                    else "failed", error=_error(exc), can_proceed=False)
        job_dir = Path(item["output_root"])
        single._write_json(job_dir / "error.json", item["error"])
        (job_dir / "traceback.log").write_text(
            "".join(traceback.format_exception(exc)), encoding="utf-8")

    def complete(future: Future, item: dict[str, Any]) -> None:
        try:
            result = future.result()
            item.update(status=result.status, run_dir=str(result.run_dir),
                        report_ref=str(result.report_path) if result.report_path else None,
                        decision=result.report.decision if result.report else None,
                        can_proceed=result.can_proceed, skip_reason=result.skip_reason)
        except Exception as exc:
            fail(item, exc)

    def execute(prepared, runtime):
        control.raise_if_cancelled()
        result = single.run_quality_suitability_triage(
            prepared, runtime_config=runtime, run_control=control)
        if result_validator is not None:
            result_validator(result, prepared)
        return result

    save()
    try:
        # Preparation precedes model concurrency: one candidate's PaperClient cache has no concurrent-write protocol.
        # Do not add an evidence cache or reuse analysis conclusions across workflows here.
        for index, job in enumerate(jobs, 1):
            job_id = f"job-{index:04d}"
            job_dir = batch_dir / job_id
            job_dir.mkdir()
            scope_id = f"{batch_dir.name}-{index:04d}"
            item: dict[str, Any] = {
                "job_id": job_id, "license_job_id": job.license_job_id,
                "manifest_ref": str(job.manifest_path), "license_decision_ref": str(job.license_decision_path),
                "workflow_id": job.workflow_id, "scope_id": scope_id,
                "license_decision": job.license_decision, "status": "queued",
                "output_root": str(job_dir), "config_ref": str(job_dir / "triage_config.yaml"),
                "run_dir": None, "report_ref": None, "decision": None,
                "can_proceed": False, "skip_reason": None, "error": None,
            }
            report["items"].append(item)
        save()
        for item, job in zip(report["items"], jobs):
            job_dir = Path(item["output_root"])
            scope_id = item["scope_id"]
            item["status"] = "preparing"
            save()
            try:
                inputs = {**deepcopy(config.collection), "manifest_path": str(job.manifest_path),
                          "license_decision_path": str(job.license_decision_path),
                          "workflow_id": job.workflow_id, "scope_id": scope_id}
                runtime = {**config.runtime, "output_root": job_dir}
                per_job = {**config.policy.model_dump(mode="json"), "runtime": {
                    **_jsonable(runtime), "budget_profile": str(budget_path), "collection": inputs}}
                Path(item["config_ref"]).write_text(yaml.safe_dump(per_job, allow_unicode=True,
                                                    sort_keys=False), encoding="utf-8")
                license_input = connect_license_gate(job.license_decision_path)
                decision = license_input.license_decision
                if (decision.decision != job.license_decision or
                        set(decision.license_info.workflow_ids) != set(job.license_workflow_ids)):
                    raise ValueError("License batch entry does not match its decision file.")
                prepared = collect_triage_input(
                    **inputs, policy=config.policy.model_copy(deep=True),
                    budget_loader=lambda ref: load_budget_profile(budget_path, expected_ref=ref),
                    project_root=single.PROJECT_ROOT,
                )
                if prepared.license_gate.license_decision_sha256 != license_input.license_decision_sha256:
                    raise ValueError("License decision changed while preparing this workflow.")
                item["status"] = "queued"
                ready.append((item, prepared, runtime))
            except BaseException as exc:
                fail(item, exc)
                if not isinstance(exc, Exception):
                    raise
            finally:
                save()

        pool = ThreadPoolExecutor(max_workers=config.runtime["max_workflow_workers"],
                                  thread_name_prefix="triage-workflow")
        pending = iter(ready)

        def submit_next() -> bool:
            job_data = next(pending, None)
            if job_data is None:
                return False
            item, prepared, runtime = job_data
            control.raise_if_cancelled()
            item["status"] = "running"
            active[pool.submit(execute, prepared, runtime)] = item
            print(f"[triage {item['job_id']}/{len(jobs)}] {item['workflow_id']} "
                  f"(license={item['license_decision']})", flush=True)
            save()
            return True

        for _ in range(config.runtime["max_workflow_workers"]):
            if not submit_next():
                break
        while active:
            completed, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in sorted(completed, key=lambda value: active[value]["job_id"]):
                item = active.pop(future)
                complete(future, item)
                save()
                submit_next()
        failures = report["counts"]["failed"] + report["counts"]["cancelled"] + len(upstream_failures)
        successes = report["counts"]["completed"] + report["counts"]["skipped"]
        report["status"] = ("partial" if successes else "failed") if failures else (
            "completed" if jobs else "empty")
        return report
    except BaseException as exc:
        control.cancel()  # First notify the runner to clean process groups, then wait for workers to avoid Ctrl-C hangs.
        report.update(status="cancelled" if isinstance(exc, (KeyboardInterrupt, SystemExit, CodexRunCancelled))
                      else "failed", error=_error(exc))
        raise
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
        for future, item in active.items():
            if future.done() and not future.cancelled():
                complete(future, item)
        for item in report["items"]:
            if item["status"] in {"preparing", "queued", "running"}:
                item.update(status="cancelled", can_proceed=False,
                            error={"type": "CodexRunCancelled", "message": "Batch stopped before completion"})
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        save()


def batch_exit_code(report: Mapping[str, Any]) -> int:
    """0=all can proceed; 1=execution error; 2=review; 3=reject; 4=empty batch/has skips."""
    if report["status"] == "cancelled":
        return 130
    if report["status"] in {"failed", "partial"} or report["upstream_failed_count"] or report["counts"]["failed"]:
        return 1
    if report["decision_counts"]["reject"]:
        return 3
    if any(item["status"] == "completed" and not item["can_proceed"] for item in report["items"]):
        return 2
    return 4 if not report["total"] or report["counts"]["skipped"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=single.PROJECT_ROOT / "configs/_shared/quality_suitability_triage.yaml")
    parser.add_argument("--license-batch", type=Path)
    parser.add_argument("--snapshot-root", type=Path)
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--timeout-s", type=float)
    parser.add_argument("--model")
    parser.add_argument("--reasoning-effort", choices=single.EFFORTS)
    parser.add_argument("--web-search", choices=single.WEB_SEARCH_MODES)
    parser.add_argument("--parallel-analyses", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--max-workflow-workers", type=int)
    parser.add_argument("--max-quality-workers", type=int)
    parser.add_argument("--max-codex-processes", type=int)
    args = parser.parse_args(argv)
    try:
        report = run_quality_suitability_triage_batch(
            args.config, args.license_batch, snapshot_root=args.snapshot_root,
            runtime_overrides={key: getattr(args, key) for key in single.RUNTIME_DEFAULTS
                               if getattr(args, key) is not None},
        )
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        parser.exit(1, f"Triage batch failed: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return batch_exit_code(report)


__all__ = ["TriageBatchConfig", "TriageJob", "load_batch_config", "jobs_from_license_batch",
           "run_quality_suitability_triage_batch", "batch_exit_code", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
