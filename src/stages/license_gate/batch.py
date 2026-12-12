"""Batch calls to the single license gate. Target:src/stages/license_gate/batch.py。

One job = a fixed manifest + a set of workflow IDs from it.
None selects all candidate workflows in that manifest; an explicit empty list is an error.
Analyze and decide each job independently; one failure does not stop others. Jobs run concurrently and the main thread aggregates.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ...config.config_loader import load_license_gate_config
from ...runtime.codex_runner import CodexRunCancelled, CodexRunControl
from ...contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest
from . import license_gate as single


@dataclass(frozen=True)
class LicenseGateJob:
    """Internal batch job description; does not change existing LicenseInfo/Decision contracts."""

    manifest_path: str | Path
    workflow_ids: tuple[str, ...] | None = None


def jobs_from_discovery_run(run_path: str | Path) -> list[LicenseGateJob]:
    """Read successfully written manifest references from the specified discovery run.json.

    Do not scan the entire historical runs directory; completed only means discovery succeeded,
    not that repo assessment passed. The caller may filter jobs and workflow IDs first.
    """
    record = json.loads(single._path(run_path, exists=True).read_text(encoding="utf-8"))
    if not isinstance(record, dict) or not isinstance(record.get("candidates"), list):
        raise ValueError("Expected a repo discovery run.json with a candidates list")
    jobs = []
    for candidate in record["candidates"]:
        if not isinstance(candidate, dict):
            raise ValueError("Discovery candidates must be objects")
        if candidate.get("status") != "completed":
            continue
        ref = candidate.get("manifest_ref")
        if not isinstance(ref, str) or not ref.strip():
            raise ValueError("Completed discovery candidate is missing manifest_ref")
        jobs.append(LicenseGateJob(manifest_path=ref))
    return jobs


def _error(exc: Exception) -> dict[str, str]:
    return {"type": type(exc).__name__, "message": str(exc)}


def run_license_gate_batch(
    config_path: str | Path,
    jobs: Sequence[LicenseGateJob],
    *,
    output_root: str | Path | None = None,
    timeout_s: float | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    verification_provider: single.VerificationProvider | None = None,
    max_job_workers: int | None = None,
    max_codex_processes: int | None = None,
    run_control: CodexRunControl | None = None,
) -> dict[str, Any]:
    """Call run_license_gate for each job and save batch.json incrementally.

    Reuse single-stage path, runtime, and JSON writing tools in the same package.
    Argument and global configuration errors raise before agent calls; record individual input/runtime errors and continue.
    timeout_s is per job, not the total batch time budget.
    """
    config_path = single._path(config_path, exists=True)
    policy, raw_runtime = load_license_gate_config(config_path)
    raw_runtime.pop("discovery_run", None)
    runtime = single._runtime(raw_runtime, {
        "output_root": output_root, "timeout_s": timeout_s,
        "model": model, "reasoning_effort": reasoning_effort,
        "max_job_workers": max_job_workers, "max_codex_processes": max_codex_processes,
    })
    root = Path(runtime["output_root"])
    control = (run_control if run_control is not None else
               CodexRunControl(runtime["max_codex_processes"])).child()
    control.raise_if_cancelled()

    # First read job scopes. Keep corrupt manifests as individual errors; before writing anything,
    # check that batch output is not inside any resolvable target snapshot.
    prepared = []
    for job in jobs:
        control.raise_if_cancelled()
        ref = str(job.manifest_path)
        ids = None if job.workflow_ids is None else list(job.workflow_ids)
        error = None
        snapshot = None
        try:
            ref = str(single._path(job.manifest_path, exists=True))
            manifest = RepoManifest.model_validate_json(Path(ref).read_bytes())
            if "://" not in manifest.snapshot_ref:
                snapshot = single._path(manifest.snapshot_ref)
            if ids is None:
                ids = [w.workflow_info.workflow_id for w in manifest.analysis.candidate_workflows]
            if not ids:
                raise ValueError("No workflows selected for this manifest")
        except Exception as exc:
            error = _error(exc)
        if snapshot is not None and root.is_relative_to(snapshot):
            raise ValueError("Batch output_root must be outside every target snapshot")
        prepared.append((ref, ids, error))

    root.mkdir(parents=True, exist_ok=True)
    batch_dir = Path(tempfile.mkdtemp(prefix="license-gate-batch-", dir=root))
    # All jobs use the same configuration snapshot to avoid YAML changes during the batch.
    config_snapshot = batch_dir / "config.yaml"
    config_snapshot.write_text(yaml.safe_dump(
        {**policy.model_dump(mode="json"), "runtime": runtime},
        allow_unicode=True, sort_keys=False,
    ), encoding="utf-8")
    report: dict[str, Any] = {
        "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
        "batch_dir": str(batch_dir), "source_config_ref": str(config_path),
        "config_ref": str(config_snapshot), "total": len(prepared),
        "counts": {"allow": 0, "review": 0, "reject": 0, "failed": 0},
        "items": [],
    }
    report_path = batch_dir / "batch.json"
    single._write_json(report_path, report)
    # Shared custom verification callbacks are still called serially; models and independent stages can run concurrently.
    provider_lock = Lock()

    def verify(info, policy):
        assert verification_provider is not None
        with provider_lock:
            control.raise_if_cancelled()
            return verification_provider(info, policy)

    def process(item):
        item = {**item, "status": "running"}  # The worker exclusively owns this copy and job_dir.
        job_dir = Path(item["output_root"])
        if item["error"] is None:
            try:
                control.raise_if_cancelled()
                decision = single.run_license_gate(
                    config_snapshot, item["manifest_ref"], workflow_ids=item["workflow_ids"],
                    output_root=job_dir,
                    verification_provider=verify if verification_provider is not None else None,
                    run_control=control.child(),
                )
                result_path = job_dir / "decision.json"
                single._write_json(result_path, decision.model_dump(mode="json"))
                item.update(status="completed", decision=decision.decision, decision_ref=str(result_path))
            except CodexRunCancelled as exc:
                item.update(status="cancelled", error=_error(exc))
                return item
            except Exception as exc:
                item["error"] = _error(exc)
        if item["error"] is not None:
            item["status"] = "failed"
            single._write_json(job_dir / "error.json", item["error"])
        return item

    def refresh_counts():
        report["counts"] = {key: 0 for key in ("allow", "review", "reject", "failed")}
        for item in report["items"]:
            if item["status"] == "completed":
                report["counts"][item["decision"]] += 1
            elif item["status"] == "failed":
                report["counts"]["failed"] += 1

    futures = {}
    pool = None
    try:
        for index, (ref, ids, error) in enumerate(prepared, start=1):
            job_dir = batch_dir / f"job-{index:04d}"
            job_dir.mkdir()
            report["items"].append({
                "job_id": f"job-{index:04d}", "manifest_ref": ref,
                "workflow_ids": ids, "status": "queued", "decision": None,
                "output_root": str(job_dir), "decision_ref": None, "error": error,
            })
        single._write_json(report_path, report)
        pool = ThreadPoolExecutor(max_workers=runtime["max_job_workers"], thread_name_prefix="license-job")
        for index, item in enumerate(report["items"]):
            control.raise_if_cancelled()
            futures[pool.submit(process, item)] = index
        for future in as_completed(futures):
            report["items"][futures[future]] = future.result()
            refresh_counts()
            single._write_json(report_path, report)
            control.raise_if_cancelled()
        failures = report["counts"]["failed"]
        report["status"] = ("failed" if failures == len(prepared) else "partial") if failures else "completed"
        return report
    except (CodexRunCancelled, KeyboardInterrupt, SystemExit):
        control.cancel()
        report["status"] = "cancelled"
        raise
    except BaseException:
        control.cancel()
        report["status"] = "failed"
        raise
    finally:
        # Cancel before shutdown; otherwise Ctrl+C waits for model timeout.
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
        for future, index in futures.items():
            if future.cancelled():
                report["items"][index]["status"] = "cancelled"
            elif future.exception() is None:
                report["items"][index] = future.result()
        for item in report["items"]:
            if item["status"] in {"queued", "running"}:
                item["status"] = "cancelled"
        refresh_counts()
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        single._write_json(report_path, report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run license gate for manifests from one discovery run.")
    parser.add_argument("--config", type=Path, default=single.PROJECT_ROOT / "configs/_shared/license_gate.yaml")
    parser.add_argument("--discovery-run", type=Path, default=None, help="Path to repo discovery run.json")
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument("--max-job-workers", type=int, default=None)
    parser.add_argument("--max-codex-processes", type=int, default=None)
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--reasoning-effort", choices=single.EFFORTS, default=None)
    args = parser.parse_args(argv)

    config_path = single._path(args.config, exists=True)
    _, runtime_config = load_license_gate_config(config_path)

    discovery_run = (
        args.discovery_run
        if args.discovery_run is not None
        else runtime_config.get("discovery_run")
    )

    if discovery_run is None:
        parser.error(
            "Specify input using --discovery-run or runtime.discovery_run"
        )
    try:
        report = run_license_gate_batch(
            config_path, jobs_from_discovery_run(discovery_run),
            output_root=args.output_root, timeout_s=args.timeout_s,
            model=args.model, reasoning_effort=args.reasoning_effort,
            max_job_workers=args.max_job_workers, max_codex_processes=args.max_codex_processes,
        )
    except Exception as exc:
        parser.exit(1, f"License gate batch failed: {exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    counts = report["counts"]
    return 1 if counts["failed"] else 3 if counts["reject"] else 0


if __name__ == "__main__":
    raise SystemExit(main())