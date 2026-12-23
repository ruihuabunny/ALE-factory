"""Live continuity check: discovery -> license batch -> collection -> triage.


Run from the project root:
    python scripts/manual_checks/manual_check_first_three_stages.py
    python scripts/manual_checks/manual_check_first_three_stages.py --check-only
    python scripts/manual_checks/manual_check_first_three_stages.py \
        --discovery-run runs/.../run.json
    python scripts/manual_checks/manual_check_first_three_stages.py \
        --discovery-run runs/.../run.json --license-batch runs/.../batch.json

By default run three stages from scratch for one candidate repository and all its workflows; --max-candidates
can expand new discovery. Reuse paths must point to actual artifacts from the same batch; historical directories are not scanned.
Model, effort, timeout, and policy come from each stage YAML; concurrency can be overridden via CLI:
--max-repo-workers is discovery-only, --max-job-workers is license-gate-only,
--max-codex-processes overrides all three stages; absent overrides, each YAML applies.
Manual-check outputs are stored under
separate check-* directories. Stage 3 invokes a shared concurrent batch and runs check_triage per item to check artifacts;
each workflow's triage_config.yaml can be used to rerun Stage 3 independently.

Exit codes: 0 = at least one complete report and no execution/handoff errors; 1 = execution or validation failed;
2 = incomplete three-stage coverage (no candidates, no workflow, or all license-rejected).
review/reject are business conclusions; a valid report does not require can_proceed=True. A
--check-only exit code 0 only means configuration, entry points, and static files are available; it does not prove model calls or full pipeline success.
"""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import importlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config.config_loader import (
    load_budget_profile,
    load_license_gate_config,
    load_quality_suitability_triage_config,
    load_repo_discovery_config,
)
from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.repo_discovery import DiscoverySpec, RepoManifest
from src.contracts.validation.quality_suitability_triage.triage import (
    validate_triage_policy_semantics,
)
from src.stages.license_gate.batch import LicenseGateJob, run_license_gate_batch
from src.stages.quality_suitability_triage.batch import run_quality_suitability_triage_batch
from src.stages.quality_suitability_triage.quality_suitability_triage import (
    _runtime as triage_runtime,
    resolve_budget_profile,
)


def path_from_project(value: str | Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object: {path}")
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def preflight(args: argparse.Namespace):
    """First check configuration and genuinely required entry points; do not download materials or call models."""
    discovery = importlib.import_module("src.stages.repo_discovery.discover")
    single = importlib.import_module("src.stages.license_gate.license_gate")
    spec, discovery_runtime = load_repo_discovery_config(args.discovery_config)
    _, license_runtime = load_license_gate_config(args.license_config)
    policy, raw_runtime = load_quality_suitability_triage_config(args.triage_config)
    # CLI > each stage YAML; None means no override, preventing defaults from masking YAML.
    if args.max_repo_workers is not None:
        discovery_runtime["max_repo_workers"] = args.max_repo_workers
    if args.max_job_workers is not None:
        license_runtime["max_job_workers"] = args.max_job_workers
    if args.max_codex_processes is not None:
        for settings in (discovery_runtime, license_runtime, raw_runtime):
            settings["max_codex_processes"] = args.max_codex_processes
    validate_triage_policy_semantics(policy)
    raw_runtime.pop("license_batch", None)  # This check binds the current upstream batch.
    collection = raw_runtime.pop("collection", {})
    require(isinstance(collection, dict), "runtime.collection must be a mapping")
    allowed = {"manifest_path", "license_decision_path", "workflow_id", "scope_id",
               "paper_ids", "dataset_ids", "description", "snapshot_root", "local_pdfs"}
    require(not set(collection) - allowed,
            f"Unknown collection keys: {sorted(set(collection) - allowed)}")
    budget_path = path_from_project(raw_runtime.pop("budget_profile", "configs/_shared/budgets.yaml"))
    budget = load_budget_profile(budget_path, expected_ref=policy.budget_profile_ref)
    resolve_budget_profile(policy.budget_profile_ref, budget)
    runtime = triage_runtime(raw_runtime)

    known_discovery = {"output_root", "snapshot_root", "search_result", "max_candidates",
                       "timeout_s", "search_model", "analysis_model",
                       "search_reasoning_effort", "analysis_reasoning_effort",
                       "max_repo_workers", "max_codex_processes"}
    require(not set(discovery_runtime) - known_discovery, "Unknown discovery runtime keys")
    spec = DiscoverySpec.model_validate({**spec.model_dump(), "max_candidates": args.max_candidates})
    static_files = [
        "src/agents/prompts/quality_suitability_triage/research_quality.md",
        "src/agents/prompts/quality_suitability_triage/ALE_suitability.md",
        "schemas/quality_suitability_triage/quality_analysis.schema.json",
        "schemas/quality_suitability_triage/suitability_analysis.schema.json",
    ]
    if args.discovery_run is None:
        static_files += ["src/agents/prompts/repo_discovery/repo_discovery_search.md",
                         "src/agents/prompts/repo_discovery/repo_discovery_analysis.md"]
    if args.license_batch is None:
        require(callable(getattr(single, "run_license_gate", None)),
                "src/stages/license_gate/license_gate.py is missing run_license_gate; "
                "first supply the completed license_gate_stage.py implementation.")
        license_runtime.pop("discovery_run", None)
        single._runtime(license_runtime, {})
        static_files += ["src/agents/prompts/license_gate/license_gate.md",
                         "schemas/license_gate/license_info.schema.json"]
    for relative in static_files:
        path = PROJECT_ROOT / relative
        require(path.is_file() and path.stat().st_size > 0, f"Required file missing/empty: {path}")
    for path in (args.discovery_run, args.license_batch):
        if path is not None:
            require(path.is_file(), f"Input file missing: {path}")
    snapshot_root = (read_json(args.discovery_run)["snapshot_root"] if args.discovery_run
                     else discovery_runtime.get("snapshot_root"))
    snapshot_root = path_from_project(snapshot_root) if snapshot_root is not None else (
        PROJECT_ROOT.parent / "paper2ale-anon-workspaces/repo-discovery"
    ).resolve()
    require(not args.output_root.is_relative_to(snapshot_root),
            "Manual check output_root must be outside snapshot_root")
    require(shutil.which("codex") is not None, "Codex CLI not found; run in an environment with Codex configured.")
    return discovery, spec, discovery_runtime, policy, runtime, collection, budget


def run_discovery(discovery, spec, runtime, run_dir: Path) -> Path:
    print("[1/3] Running repo discovery", flush=True)
    options = {key: runtime[key] for key in (
        "snapshot_root", "search_result", "timeout_s", "search_model", "analysis_model",
        "search_reasoning_effort", "analysis_reasoning_effort",
        "max_repo_workers", "max_codex_processes",
    ) if key in runtime}
    for key in ("snapshot_root", "search_result"):
        if options.get(key) is not None:
            options[key] = path_from_project(options[key])
    manifests = discovery.discover(spec, run_dir=run_dir, **options)
    record = read_json(run_dir / "run.json")
    require(len(manifests) == record["completed_count"], "Discovery return/count mismatch")
    return run_dir / "run.json"


def discovery_jobs(run_path: Path):
    """Check persisted handoff and retain all workflow IDs from each successful repository."""
    from scripts.manual_checks.manual_check_repo_discovery import check_artifacts

    record = read_json(run_path)
    require(record.get("status") in {"completed", "partial", "failed"},
            "Discovery run is unfinished/cancelled")
    check_artifacts(run_path.parent)
    jobs, empty_manifests, seen = [], [], set()
    for candidate in record["candidates"]:
        if candidate["status"] != "completed":
            continue
        path = path_from_project(candidate["manifest_ref"])
        require(path not in seen, f"Duplicate manifest: {path}")
        seen.add(path)
        manifest = RepoManifest.model_validate_json(path.read_bytes())
        ids = tuple(w.workflow_info.workflow_id for w in manifest.analysis.candidate_workflows)
        require(len(ids) == len(set(ids)), f"Duplicate workflow IDs: {path}")
        if ids:
            jobs.append(LicenseGateJob(path, ids))
        else:
            empty_manifests.append(str(path))
    return record, jobs, empty_manifests


def check_license_batch(batch: dict, jobs: list[LicenseGateJob]) -> None:
    require(batch.get("status") in {"completed", "partial", "failed"}, "License batch unfinished")
    expected = {str(path_from_project(job.manifest_path)): set(job.workflow_ids or ()) for job in jobs}
    seen, counts = set(), Counter()
    for item in batch["items"]:
        ref = str(path_from_project(item["manifest_ref"]))
        require(ref in expected and ref not in seen, f"License batch has unexpected/duplicate manifest: {ref}")
        seen.add(ref)
        ids = item["workflow_ids"]
        require(len(ids) == len(set(ids)) and set(ids) == expected[ref], f"Workflow scope mismatch: {ref}")
        if item["status"] == "failed":
            counts["failed"] += 1
            continue
        require(item["status"] == "completed", f"Unfinished license job: {item['job_id']}")
        decision = LicenseGateDecision.model_validate_json(path_from_project(item["decision_ref"]).read_bytes())
        manifest_bytes = Path(ref).read_bytes()
        manifest = RepoManifest.model_validate_json(manifest_bytes)
        info = decision.license_info
        require(info.manifest_sha256 == sha256(manifest_bytes).hexdigest(), "License/manifest hash mismatch")
        require(path_from_project(info.manifest_ref) == Path(ref), "License manifest reference mismatch")
        require(info.repo_identity == manifest.repo_identity and info.commit_sha == manifest.commit_sha,
                "License repository/commit mismatch")
        require(set(info.workflow_ids) == set(ids), "License decision workflow scope mismatch")
        require(decision.decision == item["decision"], "License batch/decision mismatch")
        counts[decision.decision] += 1
    require(seen == set(expected) and batch["total"] == len(jobs), "License batch does not cover this discovery run")
    require(all(batch["counts"][key] == counts[key] for key in ("allow", "review", "reject", "failed")),
            "License batch counts mismatch")


def check_triage(result, prepared) -> None:
    """Reread final artifacts and verify inputs, all papers, and license status remain consistent across stages."""
    record = read_json(result.run_dir / "run.json")
    require(record["status"] == result.status and record["can_proceed"] == result.can_proceed,
            "Triage return/run record mismatch")
    for field, expected in (
        ("manifest_sha256", prepared.discovery.manifest_sha256),
        ("license_decision_sha256", prepared.license_gate.license_decision_sha256),
        ("workflow_id", prepared.discovery.scope.workflow_id),
        ("scope_id", prepared.discovery.scope.scope_id),
    ):
        require(record[field] == expected, f"Triage run binding mismatch: {field}")
    license_decision = prepared.license_gate.license_decision
    require(result.license_decision == license_decision, "Triage altered upstream license decision")
    if license_decision.decision == "reject":
        require(result.status == "skipped" and result.report is None and not result.can_proceed,
                "Rejected license must produce a skipped triage")
        require(not (result.run_dir / "triage_report.json").exists(), "Skipped run contains a report")
        return
    require(result.status == "completed" and result.report is not None, "Expected a completed triage report")
    report = TriageReport.model_validate_json(result.report_path.read_bytes())
    require(report == result.report, "Saved triage report differs from return value")
    require(report.triage_input == prepared.triage_input, "Triage report input/scope/policy mismatch")
    require(read_json(result.run_dir / "triage_input.json") == prepared.triage_input.model_dump(mode="json"),
            "Saved triage input differs from collection output")
    materials = read_json(result.run_dir / "paper_materials.json")
    require(materials["manifest_sha256"] == prepared.discovery.manifest_sha256 and
            materials["license_decision_sha256"] == prepared.license_gate.license_decision_sha256,
            "Paper materials index has mismatched upstream hashes")
    require([p["paper_id"] for p in materials["paper_materials"]] == prepared.triage_input.scope.paper_ids,
            "Paper materials index does not cover every selected paper")
    require([item.paper_id for item in report.quality_analyses] == prepared.triage_input.scope.paper_ids,
            "Triage lost/reordered paper analyses")
    require(result.can_proceed == (license_decision.decision == "allow" and report.decision == "allow"),
            "can_proceed does not preserve both admission decisions")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--discovery-config", type=path_from_project, default=PROJECT_ROOT / "configs/osqp/repo_discovery.yaml")
    parser.add_argument("--license-config", type=path_from_project, default=PROJECT_ROOT / "configs/_shared/license_gate.yaml")
    parser.add_argument("--triage-config", type=path_from_project, default=PROJECT_ROOT / "configs/_shared/quality_suitability_triage.yaml")
    parser.add_argument("--discovery-run", type=path_from_project)
    parser.add_argument("--license-batch", type=path_from_project)
    parser.add_argument("--max-candidates", type=int, default=2)
    parser.add_argument("--max-repo-workers", type=int, default=None,
                        help="Override repo discovery worker count; otherwise use its YAML.")
    parser.add_argument("--max-job-workers", type=int, default=None,
                        help="Override license gate worker count; otherwise use its YAML.")
    parser.add_argument("--max-codex-processes", type=int, default=None,
                        help="Override Codex process limit for each of the three stages.")
    parser.add_argument("--output-root", type=path_from_project, default=PROJECT_ROOT / "runs/manual_check_first_three_stages")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args(argv)
    if args.license_batch is not None and args.discovery_run is None:
        parser.error("--license-batch requires its matching --discovery-run")
    if args.max_candidates < 1:
        parser.error("--max-candidates must be positive")
    for name in ("max_repo_workers", "max_job_workers", "max_codex_processes"):
        value = getattr(args, name)
        if value is not None and value < 1:
            parser.error(f"--{name.replace('_', '-')} must be positive")
    try:
        discovery, spec, druntime, policy, runtime, collection, budget = preflight(args)
    except Exception as exc:
        print(f"Preflight failed: {exc}", file=sys.stderr)
        return 1
    if args.check_only:
        print("Configuration, budget, entry-point, and static-file checks passed; no model has been called.")
        return 0

    args.output_root.mkdir(parents=True, exist_ok=True)
    check_dir = Path(tempfile.mkdtemp(prefix="check-", dir=args.output_root))
    summary_path = check_dir / "manual_check.json"
    summary = {"status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
               "check_dir": str(check_dir), "items": [], "errors": []}
    print(f"Check directory: {check_dir}", flush=True)
    write_json(summary_path, summary)
    try:
        import yaml

        write_json(check_dir / "budget_profile.json", budget)
        discovery_run = args.discovery_run or run_discovery(discovery, spec, druntime, check_dir / "repo_discovery")
        summary["discovery_run"] = str(discovery_run)
        record, jobs, empty = discovery_jobs(discovery_run)
        summary["empty_workflow_manifests"] = empty
        summary["discovery_status"] = record["status"]
        if record["status"] != "completed":
            summary["errors"].append("Discovery contains failed candidates; see discovery run.json")
        if not jobs:
            summary.update(status="failed" if summary["errors"] else "incomplete", exit_code=1 if summary["errors"] else 2)
            return summary["exit_code"]
        snapshot_root = path_from_project(record["snapshot_root"])
        require(not check_dir.is_relative_to(snapshot_root), "Check outputs must be outside snapshot_root")
        if collection.get("snapshot_root") is not None:
            require(path_from_project(collection["snapshot_root"]) == snapshot_root, "Triage/discovery snapshot_root mismatch")

        if args.license_batch is None:
            print("[2/3] Running license gate batch", flush=True)
            batch = run_license_gate_batch(
                args.license_config, jobs, output_root=check_dir / "license_gate",
                max_job_workers=args.max_job_workers,
                max_codex_processes=args.max_codex_processes,
            )
            batch_path = Path(batch["batch_dir"]) / "batch.json"
            require(read_json(batch_path) == batch, "License batch return/file mismatch")
        else:
            batch_path, batch = args.license_batch, read_json(args.license_batch)
        summary["license_batch"] = str(batch_path)
        check_license_batch(batch, jobs)

        print("[3/3] Running concurrent quality/suitability triage batch", flush=True)
        batch_collection = {key: value for key, value in collection.items()
                            if key not in {"manifest_path", "license_decision_path", "workflow_id", "scope_id"}}
        effective = {**policy.model_dump(mode="json"), "runtime": {
            **{key: str(value) if isinstance(value, Path) else value for key, value in runtime.items()},
            "output_root": str(check_dir / "triage"),
            "budget_profile": str(check_dir / "budget_profile.json"),
            "collection": {**batch_collection, "snapshot_root": str(snapshot_root)},
        }}
        triage_config = check_dir / "triage_batch_config.yaml"
        triage_config.write_text(yaml.safe_dump(effective, allow_unicode=True, sort_keys=False), encoding="utf-8")
        triage_batch = run_quality_suitability_triage_batch(
            triage_config, batch_path, result_validator=check_triage)
        triage_batch_path = Path(triage_batch["batch_dir"]) / "batch.json"
        require(read_json(triage_batch_path) == triage_batch, "Triage batch return/file mismatch")
        summary["triage_batch"] = str(triage_batch_path)
        summary["items"] = triage_batch["items"]
        summary["errors"].extend(item["error"] for item in triage_batch["items"]
                                 if item["status"] in {"failed", "cancelled"})
        summary["errors"].extend({"license_job": item["job_id"], "error": item.get("error")}
                                 for item in triage_batch["upstream_failures"])
        completed = sum(item["status"] == "completed" for item in summary["items"])
        summary["counts"] = dict(Counter(item["status"] for item in summary["items"]))
        summary["can_proceed_count"] = sum(item["can_proceed"] for item in summary["items"])
        code = 1 if summary["errors"] else 0 if completed else 2
        summary.update(status={0: "passed", 1: "failed", 2: "incomplete"}[code], exit_code=code)
        return code
    except KeyboardInterrupt:
        summary.update(status="cancelled", exit_code=130)
        return 130
    except Exception as exc:
        summary.update(status="failed", exit_code=1)
        summary["errors"].append({"type": type(exc).__name__, "message": str(exc)})
        (check_dir / "traceback.log").write_text(traceback.format_exc(), encoding="utf-8")
        return 1
    finally:
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_json(summary_path, summary)
        print(f"Check status: {summary['status']}; result: {summary_path}", flush=True)
        if summary["errors"]:
            print(json.dumps(summary["errors"], ensure_ascii=False, indent=2), file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
