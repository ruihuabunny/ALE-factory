"""Construct and export one task from its recorded C run."""
import argparse
import fcntl
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import yaml

from src.config.config_loader import read_config_mapping
from src.config.task_construction import load_task_construction_batch_config
from src.stages.env_building_and_baseline_reproduction.stage_records import workspace_writer
from src.stages.task_construction.batch import run_task_construction_batch


def select_check(root, requested):
    # A separate checkout can link the live C input directory here and keep its own outputs.
    upstream = root / "upstream-checks"
    if requested is None:
        candidates = [path for base in (root, upstream) for path in base.glob("check-*") if path.is_dir()]
        if not candidates:
            raise ValueError(f"C run directory not found: {root}")
        # A resume updates the summary in place. Include unfinished newer checks.
        def updated(path):
            summary = path / "manual_check.json"
            return ((summary if summary.is_file() else path).stat().st_mtime_ns, path.name)
        return max(candidates, key=updated).resolve()
    path = requested.expanduser()
    if path.name == "manual_check.json":
        path = path.parent
    if len(path.parts) == 1 and path.name.startswith("check-"):
        path = (upstream if not (root / path).is_dir() and upstream.is_dir() else root) / path
    path = path.resolve(strict=True)
    # An explicit path can also point to the same target in a separate checkout.
    known = any(path == (base / path.name).resolve() for base in (root, upstream))
    if (not path.is_dir() or not path.name.startswith("check-")
            or (not known and path.parent.parts[-3:] != root.parts[-3:])):
        raise ValueError(f"--check-dir must refer to a C run directory for this task: {root}")
    return path


def bind_task(entry, check):
    target = read_config_mapping(entry.parent / "c.yaml").get("c_target", {})
    config = read_config_mapping(entry.parent / "c_task_construction.yaml")
    task, = config["inputs"]
    summary = json.loads((check / "manual_check.json").read_bytes())
    if not summary.get("baseline_batch"):
        raise ValueError(f"{check.name} has no Stage 5 batch yet (overall status {summary['status']})")
    batch = json.loads(Path(summary["baseline_batch"]).read_bytes())
    matches = []
    for item in batch["items"]:
        if target.get("workflow_id") and item["workflow_id"] != target["workflow_id"]:
            continue
        if target.get("source_id"):
            report = json.loads(Path(item["source_report_ref"]["ref"]).read_bytes())
            if report["input"]["source_id"] != target["source_id"]:
                continue
        matches.append(item)
    if len(matches) != 1:
        raise ValueError(f"{check.name} has Stage 5 records matching the target source and workflow: {len(matches)}")
    item = matches[0]
    result_ref = item.get("result_ref")
    if not result_ref:
        raise ValueError(f"{check.name}: {item['workflow_id']} has no Stage 5 final result yet ({item['status']})")
    result = json.loads(Path(result_ref["ref"]).read_bytes())
    workspace = result["workspace"]
    workspace_path = Path(workspace["workspace_ref"])
    build_path = result["env_build_ref"]["ref"]
    build = json.loads(Path(build_path).read_bytes())
    state = result.get("output_state_ref")
    source_ref = state["manifest_ref"] if state else result_ref["ref"]
    options = {repo["repo_id"]: repo for repo in task["repositories"]}
    repositories = []
    for repo in workspace["repositories"]:
        repo_id = repo["repo_id"]
        repositories.append({
            **options.get(repo_id, {}),
            "repo_id": repo_id,
            "snapshot_path": str(Path(repo["snapshot_ref"]).resolve()),
            "reference_repository_path": str((workspace_path / repo["repo_path"]).resolve()),
            "reference_source_ref": source_ref,
        })
    task.update(
        workflow_id=item["workflow_id"],
        sequence_ids=item["sequence_ids"],
        repositories=repositories,
        report_path=item["source_report_ref"]["ref"],
        baseline_result_path=result_ref["ref"],
        env_build_path=build_path,
        env_inspection_path=build["inspection_ref"]["ref"],
    )
    return config, workspace_path, item


def run(entry, preset, requested, check_only):
    project = entry.parents[3]
    settings = read_config_mapping(entry / "first_five_stages.yaml")["manual_check"]
    check = select_check(project / settings["output_root"], requested)
    print(f"C upstream record: {check}", flush=True)
    config, workspace_path, item = bind_task(entry, check)
    result_ref, report_ref = item["result_ref"], item["source_report_ref"]
    runtime = config["runtime"]
    task, = config["inputs"]
    # A different baseline or construction preset needs its own frozen reference copy.
    fingerprint = result_ref["sha256"] + report_ref["sha256"] + yaml.safe_dump(config)
    identity = sha256(fingerprint.encode()).hexdigest()[:16]
    scope = Path(check.name) / identity
    handoff = (project / Path(runtime["output_root"]).expanduser() / scope).resolve()
    taskspaces = (project / Path(runtime["taskspaces_root"]).expanduser() / scope).resolve()
    runtime.update(output_root=str(handoff), taskspaces_root=str(taskspaces))
    manifest = taskspaces / task["workflow_id"] / task["task_id"] / "construction_manifest.json"
    harbor = read_config_mapping(project / preset)
    harbor.pop("taskspaces_root", None)
    harbor["manifests"] = [str(manifest)]
    if check_only:
        print(yaml.safe_dump({"task_construction": config, "harbor_export": harbor},
                             sort_keys=False, allow_unicode=True), end="")
        return 0

    handoff.mkdir(parents=True, exist_ok=True)
    with (handoff / ".continuation.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        construction_config = handoff / "task_construction.yaml"
        construction_config.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")
        saved = json.loads(manifest.read_bytes()) if manifest.exists() else {}
        if saved.get("status") != "constructed":
            with workspace_writer(workspace_path):
                batch = run_task_construction_batch(**load_task_construction_batch_config(
                    construction_config, project_root=project))
            print(f"Stage 6 {batch.status}：{batch.batch_path}", flush=True)
            if batch.exit_code:
                return batch.exit_code
        else:
            print(f"Reusing constructed task: {manifest}", flush=True)
        export_config = handoff / "harbor_export.yaml"
        export_config.write_text(yaml.safe_dump(harbor, sort_keys=False, allow_unicode=True), encoding="utf-8")
        print(f"Stage 7 configuration: {export_config}", flush=True)
        python = project / ".venv-harbor/bin/python"
        return subprocess.run([str(python) if python.is_file() else sys.executable,
                               "-m", "src.stages.harbor_export.batch", "--config", str(export_config)],
                              cwd=project).returncode


def main(entry, preset, arguments):
    parser = argparse.ArgumentParser(description="Construct a task from this target’s final C result and export a Harbor dataset.")
    parser.add_argument("--check-dir", type=Path, help="Select a check-* directory or manual_check.json; defaults to the most recently updated run")
    parser.add_argument("--check-only", action="store_true", help="Show construction and export configuration for this run")
    args = parser.parse_args(arguments)
    try:
        return run(entry.resolve(), preset, args.check_dir, args.check_only)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"{type(error).__name__}: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2], sys.argv[3:]))
