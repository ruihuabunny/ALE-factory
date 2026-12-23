"""Generate native C configs from one target's effective D presets. Run at the repo root."""
import argparse
import math
import re
import tempfile
from pathlib import Path

import yaml


def read(path):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def seconds(value, field, minimum=0):
    if type(value) not in (int, float) or not math.isfinite(value) or value < minimum:
        raise ValueError(f"{field} requires finite seconds >= {minimum}")
    return value


def allocation(rows, name):
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"Fill in all D attempt time limits for {name}")
    total = 0
    for row in rows:
        count, timeout = 1, row
        if isinstance(row, dict):
            if set(row) != {"count", "timeout_s"}:
                raise ValueError(f"{name} group format is {{count: positive integer, timeout_s: seconds}}")
            count, timeout = row["count"], row["timeout_s"]
        if type(count) is not int or count < 1 or seconds(timeout, name) == 0:
            raise ValueError(f"{name} count and per-attempt timeout must both be positive")
        total += count * timeout
    return total


def outer(spec, key, runtime, field, attempt_window, overhead):
    override = spec[key]
    value = seconds(runtime[field] if override is None else override, key)
    required = attempt_window + overhead
    if value < required or value == attempt_window:
        raise ValueError(f"{field}={value:g}s; combined time limits and reserves total {required:g}s. "
                         f"If the experiment budget permits, explicitly set a sufficient {key}, or check D allocations.")
    runtime[field] = value


def prepare(directory):
    spec = read(directory / "c.yaml")
    target = read(directory / "target.yaml")["target_experiment"]["target_id"]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", target) or ".." in target or "FILL_" in target:
        raise ValueError("Fill in target_id in target.yaml")
    entry = read(spec["d_first_five_config"])
    stages = entry["stages"]
    discovery = read(stages["repo_discovery"]["config"])
    s4 = read(stages["reproducibility_analysis"]["config"])
    s5 = read(stages["env_building_and_baseline_reproduction"]["config"])
    analysis, baseline = s4["runtime"], s5["runtime"]

    rows = spec["d_s4_attempt_timeouts_s"]
    if rows is None:
        rows = [{"count": analysis["max_attempts"], "timeout_s": analysis["timeout_s"]}]
    planner_s = allocation(rows, "d_s4_attempt_timeouts_s")
    worker_s = spec.get("c_s5_worker_timeout_s")
    if worker_s is None:
        worker_s = allocation(spec["d_s5_worker_attempt_timeouts_s"], "d_s5_worker_attempt_timeouts_s")
    elif seconds(worker_s, "c_s5_worker_timeout_s") == 0:
        raise ValueError("c_s5_worker_timeout_s must be greater than 0")
    reserve = spec["c_s5_finalise_reserve_s"]
    if reserve is not None:
        baseline["finalise_reserve_s"] = seconds(reserve, "c_s5_finalise_reserve_s")
    reserve = baseline["finalise_reserve_s"]
    outer(spec, "c_s4_max_seconds", analysis, "max_seconds",
          planner_s, seconds(spec["s4_other_work_s"], "s4_other_work_s", 0))
    outer(spec, "c_s5_total_timeout_s", baseline, "total_timeout_s",
          worker_s + reserve, seconds(spec["s5_other_work_s"], "s5_other_work_s", 0))
    analysis.update(max_attempts=1, timeout_s=planner_s)
    baseline["attempt_limit"] = 1
    for role in baseline["workers"].values():
        role["timeout_s"] = worker_s

    out = directory / "C-generated"
    if out.exists():
        raise FileExistsError(f"{out} already exists; use a new target configuration directory for another version")
    workspaces = Path("../paper2ale-anon-workspaces")
    discovery.setdefault("runtime", {})["snapshot_root"] = str(workspaces / "repo-discovery_ablation" / target / "C")
    entry["manual_check"].update(output_root=f"runs/ablation/{target}/C",
        workspaces_dir=str(workspaces / "workspaces_ablation" / target / "C"))
    entry["reuse"] = {key: None for key in entry.get("reuse", {})}
    for stage, filename in (("repo_discovery", "repo_discovery.yaml"),
                            ("reproducibility_analysis", "reproducibility_analysis.yaml"),
                            ("env_building_and_baseline_reproduction", "baseline_reproduction.yaml")):
        stages[stage]["config"] = str(out / filename)
    # S6/S7 use separate C handoffs. Never leave an inherited D handoff in the C preset.
    for stage in list(stages):
        if stage not in {"repo_discovery", "license_gate", "quality_suitability_triage",
                         "reproducibility_analysis", "env_building_and_baseline_reproduction"}:
            del stages[stage]
    docs = {"first_five_stages.yaml": entry, "repo_discovery.yaml": discovery,
            "reproducibility_analysis.yaml": s4, "baseline_reproduction.yaml": s5}
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        staging = Path(tmp) / "generated"
        staging.mkdir()
        for name, doc in docs.items():
            (staging / name).write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        for launcher in ("run_c.sh", "c_task_construction.sh"):
            (staging / launcher).symlink_to(Path("../..") / launcher)
        staging.rename(out)
    print(f"C S4: max_attempts=1, timeout_s={planner_s:g}, max_seconds={analysis['max_seconds']:g}")
    print(f"C S5: attempt_limit=1, worker timeout_s={worker_s:g}, "
          f"total_timeout_s={baseline['total_timeout_s']:g}, finalise_reserve_s={reserve:g}")
    print(out / "first_five_stages.yaml")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target_directory", type=Path)
    args = parser.parse_args()
    prepare(args.target_directory.resolve())