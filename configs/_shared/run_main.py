"""Run one paper's seven stages with the artifacts produced by this invocation."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from tempfile import mkdtemp

import yaml

from scripts.manual_checks import manual_check_first_five_stages as first_five
from src.config.config_loader import load_integration_config, load_license_gate_config, read_config_mapping
from src.config.task_construction import load_task_construction_batch_config
from src.integrations.taskspaces import resolve_taskspaces_root
from src.runtime.codex_runner import CodexRunCancelled
from src.stages.quality_suitability_triage.batch import load_batch_config as load_triage_batch_config
from src.stages.task_construction.batch import run_task_construction_batch


ROOT = first_five.PROJECT_ROOT
STAGES = (*first_five.STAGE_CONFIG_ARGS, "task_construction", "harbor_export")
CHECK_REFS = ("discovery_run", "license_batch", "triage_batch", "analysis_batch", "baseline_batch")


def status(number, value, detail=""):
    print(f"[{number}/7] {STAGES[number - 1]} status={value} {detail}".rstrip(), flush=True)


def read_json(path):
    return json.loads(Path(path).read_bytes())


def write_config(path, data):
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return path


def show_record(number, path, workflow_names=None):
    record = read_json(path)
    status(number, record["status"], path)
    for item in record.get("items", record.get("candidates", [])):
        name = (item.get("workflow_id") or item.get("workflow_ids") or item.get("input_id")
                or item.get("repo_url") or item.get("job_id"))
        if workflow_names and item.get("input_id") in workflow_names:
            name = workflow_names[item["input_id"]]
        fields = ("task_id", "decision", "can_proceed", "reason", "stop_reason", "skip_reason",
                  "plan_completion", "sequence_assessments")
        details = {key: item[key] for key in fields if item.get(key) is not None}
        if error := item.get("error"):
            details["error"] = error.get("message", error) if isinstance(error, dict) else error
        suffix = " " + json.dumps(details, ensure_ascii=False) if details else ""
        print(f"  {name} status={item['status']}{suffix}", flush=True)


def run_first_five(preset, directory):
    # The native driver checkpoints the references before announcing its next stage.
    # A private output root also identifies this invocation if several papers run concurrently.
    args = [sys.executable, "-u", str(Path(first_five.__file__)), "--config", str(preset),
            "--no-reuse", "--output-root", str(directory)]
    check = checkpoint = active_stage = None
    shown = set()

    def publish(summary):
        workflow_names = {row["input_id"]: f"{row['source_id']} {row['workflow_id']}"
                          for row in summary.get("baseline_selection", {}).get("selected", []) if row.get("input_id")}
        for number, key in enumerate(CHECK_REFS, 1):
            if key in summary and number not in shown:
                show_record(number, summary[key], workflow_names)
                shown.add(number)

    with subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE, text=True) as child:
        try:
            for line in child.stdout:
                if marker := re.match(r"^\[([1-5])/5\] ", line):
                    active_stage = int(marker[1])
                if check is None:
                    check = next(directory.glob("check-*"), None)
                if check is not None:
                    latest = max((check / "progress").glob("check-*.json"), default=None)
                    if latest != checkpoint and latest is not None:
                        publish(read_json(latest))
                        checkpoint = latest
                print(line, end="", flush=True)
            code = child.wait()
        except KeyboardInterrupt:
            child.send_signal(signal.SIGINT)
            child.communicate()
            raise
        except Exception:
            child.terminate()
            raise

    summary = {}
    if check is not None and (check / "manual_check.json").is_file():
        summary = read_json(check / "manual_check.json")
        publish(summary)
    if code in (130, -signal.SIGINT):
        if active_stage and active_stage not in shown:
            status(active_stage, "cancelled")
        raise KeyboardInterrupt
    for gap in summary.get("incomplete", []):
        if isinstance(gap, str) or "item" not in gap:
            print(f"S1–S5 status=incomplete {gap}", flush=True)
    for error in summary.get("errors", []):
        if "item" not in error:
            detail = error.get("error", error)
            print(f"S1–S5 status=failed {detail.get('message') or detail.get('reason') or detail}", flush=True)
    for number in range(1, 6):
        if number not in shown:
            value = "failed" if number == active_stage and code not in (0, 2) else "blocked"
            status(number, value, "No result recorded for this stage in this run")
    return summary, code


def construction_inputs(summary):
    check = Path(summary["check_dir"])
    items = read_json(summary["baseline_batch"])["items"]
    # Local workflow IDs can repeat across source repositories in the same discovery batch.
    counts = Counter(item["workflow_id"] for item in items)
    selections = {}
    for path in (check / "handoffs").glob("*/selection.json"):
        selection = read_json(path)
        selections[selection["stage_input_id"]] = selection

    inputs = []
    for item in items:
        workflow = item["workflow_id"]
        selection = selections.get(item["stage_input_id"])
        if selection is None:
            status(6, "blocked", f"{workflow} is missing the Stage 5 repository binding for this run")
            continue
        report = selection["source_report_ref"]["ref"]
        result = (item.get("result_ref") or {}).get("ref")
        if result and not Path(result).is_file():
            status(5, "incomplete", f"{workflow} is missing the optional baseline result {result}")
            result = None
        repositories = []
        missing_paths = [] if Path(report).is_file() else [report]
        for repo in selection["repositories"]:
            snapshot = Path(repo["snapshot_ref"])
            reference = Path(item["workspace_ref"]) / repo["repo_path"]
            if not snapshot.exists():
                missing_paths.append(str(snapshot))
            if not reference.is_dir():
                missing_paths.append(str(reference))
            repositories.append(dict(repo_id=repo["repo_id"], snapshot_path=str(snapshot),
                                     reference_repository_path=str(reference), reference_source_ref=result))
        if missing_paths:
            status(6, "blocked", f"{workflow} is missing required inputs {' '.join(missing_paths)}")
            continue
        env = Path(item["run_dir"]) / "environment"
        inspection = env / "workflow_env_inspection_result.json"
        build = env / "workflow_env_build_result.json"
        task_id = "eval-task-001" if counts[workflow] == 1 else f"eval-task-001-{item['workspace_id']}"
        inputs.append(dict(
            workflow_id=workflow, task_id=task_id, report_path=report, sequence_ids=selection["sequence_ids"],
            repositories=repositories, baseline_result_path=result,
            env_inspection_path=str(inspection) if inspection.is_file() else None,
            env_build_path=str(build) if inspection.is_file() and build.is_file() else None,
        ))
    reports = {item["source_report_ref"]["ref"] for item in items}
    missing = len(inputs) < len(items)
    for plan in summary.get("baseline_selection", {}).get("selected", []):
        if plan["report_ref"] not in reports:
            status(5, "blocked", f"{plan['source_id']} {plan['workflow_id']} has no executable Stage 5 task")
            missing = True
    for key, report_key, number in (("triage_batch", "report_ref", 4), ("analysis_batch", "report_path", 5)):
        for item in read_json(summary[key])["items"]:
            if not item.get(report_key):
                name = item.get("workflow_id") or item.get("input_id") or item["job_id"]
                status(number, "blocked", f"{name} is missing the upstream report")
                missing = True
    return inputs, missing


def run(paper, preset, config, construction, export):
    base = config["manual_check"]["output_root"]
    base.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix=f"{paper.name}-", dir=base))
    print(f"Run directory: {directory}", flush=True)
    summary, first_code = run_first_five(preset, directory)
    inputs, missing = construction_inputs(summary) if summary.get("baseline_batch") else ([], True)
    if not inputs:
        status(6, "blocked", "No workflow has both a Stage 4 report and a Stage 5 reference repository for this run")
        status(7, "blocked", "No Stage 6 manifest for this run")
        return 2 if first_code in (0, 2) else 1

    runtime = dict(construction.get("runtime", {}))
    taskspaces = resolve_taskspaces_root(runtime.get("taskspaces_root"), project_root=ROOT)
    runtime.update(taskspaces_root=str(taskspaces / directory.name), output_root=str(directory / "construction"))
    stage6 = write_config(directory / "task_construction.yaml", dict(inputs=inputs, runtime=runtime))
    status(6, "running", stage6)
    try:
        batch = run_task_construction_batch(**load_task_construction_batch_config(stage6))
    except CodexRunCancelled:
        raise
    except Exception as exc:
        status(6, "failed", f"{type(exc).__name__}: {exc}")
        status(7, "blocked", "No Stage 6 batch result for this run")
        return 1
    show_record(6, batch.batch_path)
    if batch.status == "cancelled":
        raise KeyboardInterrupt
    manifests = []
    for item in batch.items:
        manifest = item.get("manifest_path")
        if manifest and Path(manifest).is_file():
            manifests.append(manifest)
        else:
            status(7, "blocked", f"{item['workflow_id']} is missing the Stage 6 manifest for this run")
    failed = first_code not in (0, 2) or any(item["status"] == "failed" for item in batch.items)
    if not manifests:
        status(7, "blocked", "No Stage 6 manifest for this run")
        return 1 if failed else 2

    # Pass draft manifests too. The exporter records its own decision for every task.
    export = dict(export)
    export.pop("taskspaces_root", None)
    stage7 = write_config(directory / "harbor_export.yaml", {**export, "manifests": manifests})
    status(7, "running", stage7)
    harbor_python = os.environ.get("ALE_HARBOR_PYTHON")
    if not harbor_python:
        venv = ROOT / ".venv-harbor/bin/python"
        harbor_python = str(venv) if venv.is_file() else sys.executable
    try:
        code = subprocess.run([harbor_python, "-m", "src.stages.harbor_export.batch",
                               "--config", str(stage7)], cwd=ROOT).returncode
    except OSError as exc:
        status(7, "failed", str(exc))
        return 1
    if code in (130, -signal.SIGINT):
        status(7, "cancelled")
        raise KeyboardInterrupt
    status(7, "completed" if code == 0 else "failed", f"exit={code}")
    if code or failed:
        return 1
    return 2 if missing or len(manifests) < len(inputs) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paper", type=Path)
    parser.add_argument("--check-only", action="store_true", help="Only read the paper configuration and display the seven stage entry points")
    args = parser.parse_args()
    paper = args.paper.resolve()
    preset = paper / "_presets/first_five_stages.yaml"
    config = load_integration_config(preset, required_stages=STAGES)
    paths = {stage: config["stages"][stage]["config"] for stage in STAGES}
    construction = read_config_mapping(paths["task_construction"])
    export = read_config_mapping(paths["harbor_export"])
    if args.check_only:
        settings = first_five.parser().parse_args(["--config", str(preset), "--no-reuse"])
        first_five.apply_integration_config(settings)
        first_five.preflight(settings)
        load_license_gate_config(settings.license_config)
        load_triage_batch_config(settings.triage_config)
        for number, name in enumerate(STAGES, 1):
            status(number, "configured", paths[name])
        return 0
    return run(paper, preset, config, construction, export)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, CodexRunCancelled):
        sys.exit(130)
    except Exception as exc:
        print(f"Main experiment status=failed {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
