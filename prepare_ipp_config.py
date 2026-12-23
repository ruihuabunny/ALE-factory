#!/usr/bin/env python3
"""Generate the seven InformativePathPlanning synthesis stage configs.

Run from the paper2ale-anon repository:
    python prepare_ipp_config.py

Copies the server's CURRENT stage settings, preserving model, reasoning effort,
sandbox image, executable paths, network policy, and license policy.
Original configuration files are never edited.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
import sys

import yaml

STAGES = {
    "repo_discovery": "repo_discovery.yaml",
    "license_gate": "license_gate.yaml",
    "quality_suitability_triage": "quality_suitability_triage.yaml",
    "reproducibility_analysis": "reproducibility_analysis.yaml",
    "env_building_and_baseline_reproduction": "baseline_reproduction.yaml",
}
PROFILE = "ale-ipp-cpu24-mem32-v1"


def read_mapping(path: Path) -> dict:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a YAML mapping: {path}")
    return deepcopy(value)


def project_path(root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else root / path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--base-config", default="configs/osqp/_presets/first_five_stages.yaml",
                        help="Existing integration config, relative to repository root.")
    args = parser.parse_args()
    root = args.repo_root.expanduser().resolve()
    runner = root / "scripts/manual_checks/manual_check_first_five_stages.py"
    if not runner.is_file():
        parser.error("Run from paper2ale-anon, or pass --repo-root /path/to/paper2ale-anon.")

    integration = read_mapping(project_path(root, args.base_config))
    originals = {}
    for stage, filename in STAGES.items():
        declaration = integration.get("stages", {}).get(stage, {})
        default_directory = "osqp" if stage == "repo_discovery" else "_shared"
        source = declaration.get("config", f"configs/{default_directory}/{filename}")
        originals[stage] = read_mapping(project_path(root, source))

    analysis = originals["reproducibility_analysis"]
    triage = originals["quality_suitability_triage"]
    budget_source = analysis.get("budget_path")
    if not budget_source:
        parser.error("Base reproducibility_analysis config has no budget_path.")
    budget = read_mapping(project_path(root, budget_source))
    required_limits = {(p, r) for p in ("setup", "experiment", "grading")
                       for r in ("cpu_cores", "memory", "wall_time")}
    seen = set()
    for limit in budget.get("limits", []):
        phase, resource = limit.get("phase"), limit.get("resource")
        seen.add((phase, resource))
        if resource == "cpu_cores":
            if limit.get("unit") != "cores":
                parser.error("Expected CPU budget unit: cores.")
            limit["maximum"] = 24
        elif resource == "memory":
            if limit.get("unit") != "GiB":
                parser.error("Expected memory budget unit: GiB.")
            limit["maximum"] = 32
        elif phase == "setup" and resource == "wall_time":
            if limit.get("unit") != "seconds":
                parser.error("Expected setup wall_time unit: seconds.")
            limit["maximum"] = max(limit["maximum"], 3600)
    if required_limits - seen:
        parser.error(f"Budget is missing required limits: {sorted(required_limits - seen)}")
    # Experiment and grading wall-time limits, disk budgets, and other limits
    # remain inherited. The usual experiment budget is 36000 seconds (10 hours).
    budget["profile_ref"] = PROFILE

    prefix = "configs/ipp/"
    discovery = originals["repo_discovery"]
    discovery.update(
        subjects=["informative path planning", "sequential optimization"],
        seed_repositories=["https://github.com/sisl/InformativePathPlanning"],
        venues=["Robotics and Autonomous Systems"],
        publication_years=[2024],
        max_candidates=1,
    )
    discovery_runtime = discovery.setdefault("runtime", {})
    discovery_runtime.update(search_result=None, max_repo_workers=1,
                             max_codex_processes=2)
    # Retain this legacy runtime field only if the local template contains it.
    if "max_candidates" in discovery_runtime:
        discovery_runtime["max_candidates"] = 1

    triage["budget_profile_ref"] = PROFILE
    triage.setdefault("execution_constraints", {})["require_cpu_only"] = True
    triage.setdefault("runtime", {})["budget_profile"] = prefix + "_presets/budgets.yaml"
    collection = triage["runtime"].get("collection", {})
    for key in ("manifest_path", "license_decision_path", "workflow_id", "scope_id",
                "paper_ids", "dataset_ids", "description", "snapshot_root"):
        if key in collection:
            collection[key] = None

    analysis["budget_path"] = prefix + "_presets/budgets.yaml"
    analysis["inputs"] = []  # The first-five runner supplies this run's inputs.

    baseline = originals["env_building_and_baseline_reproduction"]
    runtime = baseline.setdefault("runtime", {})
    sandbox = runtime.setdefault("sandbox", {})
    if not sandbox.get("template"):
        parser.error("No sandbox template in the base Stage 5 configuration.")
    sandbox.update(cpus=24, memory_mib=32768)
    runtime["max_codex_per_workflow"] = 1
    # Allow long paper experiments without changing their per-solve 120s budget.
    runtime["total_timeout_s"] = max(runtime.get("total_timeout_s", 0), 50400)
    runtime.setdefault("build", {})["timeout_s"] = max(
        runtime.get("build", {}).get("timeout_s", 0), 3600)
    for worker in runtime.get("workers", {}).values():
        worker["timeout_s"] = max(worker.get("timeout_s", 0), 36000)

    stage_files = {**STAGES, "task_construction": "task_construction.yaml",
                   "harbor_export": "harbor_export.yaml"}
    integration["stages"] = {
        stage: {"config": prefix + filename} for stage, filename in stage_files.items()
    }
    integration.setdefault("manual_check", {}).update(
        output_root="runs/integration_ipp",
        max_candidates=1,
        max_job_workers=1,
        max_codex_processes=2,
        source_repo_only=True,
        baseline_bindings=None,
    )
    integration["reuse"] = {
        key: None for key in ("first_three_check", "discovery_run", "license_batch",
                              "triage_batch", "analysis_batch")
    }

    outputs = {filename: originals[stage] for stage, filename in STAGES.items()}
    construction = read_mapping(root / "configs/_shared/task_construction.example.yaml")
    construction["inputs"] = []
    export = read_mapping(root / "configs/_shared/harbor_export.yaml")
    del export["taskspaces_root"]
    export["manifests"] = []
    outputs.update({
        "task_construction.yaml": construction,
        "harbor_export.yaml": export,
        "_presets/first_five_stages.yaml": integration,
        "_presets/budgets.yaml": budget,
    })
    destination = root / "configs/ipp"
    if destination.exists():
        parser.error(f"{destination} already exists; move it aside before regenerating.")
    # Validate serialization before creating the destination.
    serialized = {name: yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
                  for name, data in outputs.items()}
    destination.mkdir(parents=True)
    notes = {
        "task_construction.yaml": "# Supply the selected IPP Stage 4/5 artifacts before running.\n",
        "harbor_export.yaml": "# List the IPP construction manifests produced by Stage 6.\n",
    }
    for name, content in serialized.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "# Generated for InformativePathPlanning; paths use the repository root.\n"
            + notes.get(name, "") + content, encoding="utf-8")

    print(f"Created {len(outputs)} YAML files in {destination}")
    print(f"Sandbox image: {sandbox['template']}")
    print("Per sandbox: 24 CPU / 32768 MiB; 1 workflow at a time; CPU-only.")
    for limit in budget["limits"]:
        if limit.get("phase") == "experiment" and limit.get("resource") == "wall_time":
            print(f"Experiment budget per workflow: {limit['maximum']} {limit['unit']}")
    print("Stage 5 workflow timeout: " + str(runtime["total_timeout_s"]) + " seconds")
    print("Models, reasoning effort, credentials, and license policy: inherited.")
    print("\nCheck:")
    print("python scripts/manual_checks/manual_check_first_five_stages.py "
          "--config configs/ipp/_presets/first_five_stages.yaml --check-only")
    print("\nRun:")
    print("python scripts/manual_checks/manual_check_first_five_stages.py "
          "--config configs/ipp/_presets/first_five_stages.yaml --no-reuse")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        print(f"Configuration generation failed: {exc}", file=sys.stderr)
        sys.exit(1)

