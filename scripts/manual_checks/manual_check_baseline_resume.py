"""Continuation mode for manual_check_first_five_stages; no upstream reruns."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import shutil
from time import monotonic
from uuid import uuid4

from src.config.config_loader import baseline_runtime_snapshot, load_baseline_reproduction_config
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.stages.env_building_and_baseline_reproduction.batch import BaselineBatchJob, run_baseline_reproduction_batch
from src.stages.env_building_and_baseline_reproduction.resume import load_resume_source, publish_json_index
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader, write_json
from src.runtime.codex_runner import CodexRunCancelled


def resume_manual_check(args) -> int:
    from scripts.manual_checks import manual_check_first_five_stages as manual

    prior = {} if args.resume_check is None else manual.first.read_json(args.resume_check)
    if args.resume_run is not None:
        directory = args.resume_run.parent if args.resume_run.name == "run.json" else args.resume_run
        meta = manual.first.read_json(directory / "run.json")
        fixed = manual.first.read_json(manual.path(meta["stage_input_ref"]["ref"]))
        context = manual.first.read_json(manual.path(fixed["context_ref"]["ref"]))
        rows = [dict(run_dir=str(directory), source_report_ref=context["source"]["report_ref"])]
    else:
        batch_path = prior.get("baseline_batch")
        if batch_path is None and prior.get("check_dir"):
            batch_path = str(manual.path(prior["check_dir"]) / "baseline" / "batch.json")
        manual.require(batch_path is not None, "Saved check has no Stage 5 batch; use --resume-run for an explicit run directory")
        rows = manual.first.read_json(manual.path(batch_path))["items"]
    plans = [(manual.path(row["run_dir"]), ReproducibilityReport.model_validate_json(
        manual.path(row["source_report_ref"]["ref"]).read_bytes())) for row in rows]
    selected = manual.select_baseline_plans(plans, workflow_ids=args.workflow_ids, source_id=args.source_id)
    manual.require(bool(selected), "No workflow selected for continuation")
    reader = local_reader(manual.PROJECT_ROOT)
    if args.list_workflows:
        print("source_id\tworkflow_id\trun_dir")
        for directory, report in selected:
            print(f"{report.input.source_id}\t{report.input.scope.workflow_id}\t{directory}")
        return 0
    options = load_baseline_reproduction_config(args.baseline_config)
    sources = [load_resume_source(directory, read_document=reader) for directory, _ in selected]
    if args.check_only:
        for source in sources:
            print(f"可续跑：{source.workspace.workflow.workflow_id}；workspace={source.workspace.workspace_ref}")
        print("续跑输入检查通过；未调用模型、网络或创建运行目录。")
        return 0
    manual.require(shutil.which("git") is not None, "git is unavailable")
    if options.sandbox is None:
        manual.require(all(shutil.which(role.codex_bin) for role in [options.router, options.finalise, *options.workers.values()]),
            "Required Codex executable is unavailable")
    if args.resume_check is not None:
        check_dir = (manual.path(prior["check_dir"]) if prior.get("check_dir") else
            args.resume_check.parent.parent if args.resume_check.parent.name == "progress" else args.resume_check.parent)
    else:
        check_dir = next((parent for parent in sources[0].directory.parents
            if (parent / "baseline" / "workflows").is_dir()), sources[0].directory)
    manual.require(check_dir.is_relative_to(manual.PROJECT_ROOT / "runs"), "Original check must be inside PROJECT_ROOT/runs")
    if (check_dir / "manual_check.json").is_file():
        prior = manual.first.read_json(check_dir / "manual_check.json")
    (check_dir / "progress").mkdir(exist_ok=True)
    progress = 1 + max((int(file.stem.removeprefix("check-")) for file in (check_dir / "progress").glob("check-*.json")
        if file.stem.removeprefix("check-").isdigit()), default=-1)
    if prior:
        write_json(check_dir / "progress" / f"check-{progress:04d}.json", prior, record_root=check_dir)
        progress += 1
    batch_path = check_dir / "baseline" / "batch.json"
    old_batch = manual.first.read_json(batch_path) if batch_path.is_file() else {}
    batch_dir = check_dir / "baseline" / "resume-batches" / uuid4().hex
    selected_ids = {source.prepared.fixed_parameters["stage_input_id"] for source in sources}
    summary = dict(status="running", check_dir=str(check_dir), mode="resume", errors=[], incomplete=[], baseline_checks=[],
        started_at=prior.get("started_at", datetime.now(timezone.utc).isoformat()),
        resumed_at=datetime.now(timezone.utc).isoformat(),
        resume_sources=[str(source.directory) for source in sources],
        **{key: prior[key] for key in ("discovery_run", "license_batch", "triage_batch", "analysis_batch") if key in prior})
    summary["baseline_checks"] = [row for row in prior.get("baseline_checks", []) if row["stage_input_id"] not in selected_ids]
    for key in ("errors", "incomplete"):
        summary[key] = [row for row in prior.get(key, []) if row.get("stage_input_id")
                        and row["stage_input_id"] not in selected_ids]
    summary["resume_count"] = prior.get("resume_count", 0) + 1
    started = monotonic()
    print(f"沿用原检查目录：{check_dir}", flush=True)
    for source in sources:
        print(f"续跑原 run：{source.directory}；workspace={source.workspace.workspace_ref}", flush=True)
    try:
        jobs = [BaselineBatchJob(prepared=source.prepared, workspace_requests=[], verification_requirements={},
            read_document=reader, resume_from=source.directory, resume_in_place=True,
            runtime_context=dict(manual_check_dir=str(check_dir), continuation_source=str(source.directory))) for source in sources]
        summary.update(baseline_batch=str(batch_path), resume_batch=str(batch_dir / "batch.json"))
        write_json(check_dir / "progress" / f"check-{progress:04d}.json", summary, record_root=check_dir)
        write_json(check_dir / "progress" / f"resume-{progress:04d}-config.json", dict(
            source_config_ref=manual.reference(args.config), baseline_config_ref=manual.reference(args.baseline_config),
            runtime=baseline_runtime_snapshot(options),
            arguments={key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()}), record_root=check_dir)
        if old_batch:
            write_json(check_dir / "progress" / f"resume-{progress:04d}-previous-batch.json", old_batch, record_root=check_dir)
        def no_github():
            raise RuntimeError("Continuation must not create a GitHub client")
        result = run_baseline_reproduction_batch(jobs, run_dir=batch_dir, options=options,
            github_factory=no_github, workspaces_dir=args.workspaces_dir,
            max_job_workers=args.max_job_workers or 2, max_codex_processes=args.max_codex_processes or 2)
        updates = {row["stage_input_id"]: row for row in result.items}
        merged = [updates.pop(row["stage_input_id"], row) for row in old_batch.get("items", [])]
        merged.extend(updates.values())
        current_batch = manual.first.read_json(result.batch_path)
        counts = dict(Counter(row["status"] for row in merged))
        current_batch.update(run_dir=str(batch_path.parent), items=merged, total=len(merged), counts=counts,
            published_results=sum(row.get("result_ref") is not None for row in merged),
            status=("cancelled" if "cancelled" in counts else "completed" if set(counts) == {"completed"}
                    else "partial" if "completed" in counts else "failed"),
            resume_batches=[*old_batch.get("resume_batches", []), str(result.batch_path)])
        publish_json_index(batch_path, current_batch, record_root=check_dir)
        for item, job in zip(result.items, jobs):
            checked = manual.check_baseline_item(item, job)
            summary["baseline_checks"].append(checked)
            if item["status"] == "cancelled":
                raise CodexRunCancelled(item["stop_reason"] or "Continuation cancelled")
            if item["status"] == "failed":
                summary["errors"].append(item)
            elif not checked["checked"] or item["status"] != "completed":
                summary["incomplete"].append(item)
        summary["reproduction_counts"] = dict(Counter(seq["reproduction"] for item in summary["baseline_checks"] for seq in item.get("sequences", [])))
        summary["status"] = "failed" if summary["errors"] else "incomplete" if summary["incomplete"] else "passed"
    except (KeyboardInterrupt, SystemExit, CodexRunCancelled) as exc:
        summary.update(status="cancelled", cancellation=str(exc))
    except Exception as exc:
        summary["status"] = "failed"
        summary["errors"].append(manual.failure(exc))
    finally:
        summary["exit_code"] = {"passed": 0, "failed": 1, "incomplete": 2, "cancelled": 130}[summary["status"]]
        summary["resume_elapsed_seconds"] = monotonic() - started
        summary["elapsed_seconds"] = prior.get("elapsed_seconds", 0) + summary["resume_elapsed_seconds"]
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        publish_json_index(check_dir / "manual_check.json", summary, record_root=check_dir)
        print(f"检查状态：{summary['status']}；结果：{check_dir / 'manual_check.json'}", flush=True)
    return summary["exit_code"]
