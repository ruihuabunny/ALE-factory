import json
import logging
import sys
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Add the project root to the import path when running this script directly.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config.config_loader import load_discovery_spec
from src.contracts.models.repo_discovery import (
    DiscoverySpec,
    RepoDiscoveryAnalysis,
    RepoDiscoverySearchResult,
    RepoManifest,
)
from src.stages.repo_discovery import discover


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_artifacts(run_dir: Path) -> int:
    """Check saved artifacts and return the number of successful manifests."""
    RepoDiscoverySearchResult.model_validate_json(
        (run_dir / "search_result.json").read_bytes()
    )

    record = read_json(run_dir / "run.json")
    checked = 0

    for item in record["candidates"]:
        print(f"[{item['status']}] {item['repo_url']}")

        if item["status"] == "failed":
            print("  Failure details: ", item["error"])
            continue

        if item["status"] == "skipped":
            print("  Skip reason: ", item["reason"])
            continue

        if item["status"] != "completed":
            raise RuntimeError(f"Candidate has not finished: {item}")

        candidate_dir = Path(item["artifact_dir"])
        manifest = RepoManifest.model_validate_json(
            Path(item["manifest_ref"]).read_bytes()
        )
        analysis = RepoDiscoveryAnalysis.model_validate_json(
            (candidate_dir / "analysis_result.json").read_bytes()
        )
        snapshot = read_json(candidate_dir / "snapshot.json")

        if not Path(manifest.snapshot_ref).is_dir():
            raise RuntimeError("The source snapshot referenced by the manifest does not exist")

        if manifest.commit_sha != snapshot["commit_sha"]:
            raise RuntimeError("The manifest and snapshot commits do not match")

        if (
            manifest.repo_identity.model_dump(mode="json")
            != snapshot["repo_identity"]
        ):
            raise RuntimeError("The manifest and snapshot repository identities do not match")

        if manifest.analysis != analysis:
            raise RuntimeError("The manifest did not correctly save the analysis result")

        print("  Manifest:", item["manifest_ref"])
        print("  Source snapshot: ", manifest.snapshot_ref)
        checked += 1

    if checked != record["completed_count"]:
        raise RuntimeError("The number of successful artifacts does not match run.json")

    return checked


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # 1. Load configuration, overriding only the candidate count for this check.
    spec = load_discovery_spec(
        PROJECT_ROOT / "configs/osqp/repo_discovery.yaml"
    )
    spec = DiscoverySpec.model_validate({
        **spec.model_dump(),
        "max_candidates": 2,
    })

    # 2. Use a separate directory for each run and retain logs and intermediate artifacts.
    output_root = PROJECT_ROOT / "runs/manual_check_repo_discovery"
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="check-", dir=output_root))
    print(f"Check directory: {run_dir}", flush=True)

    # 3. Call the production stage and retain exception tracebacks for diagnosis.
    manifests = discover(
        spec,
        run_dir=run_dir,
        timeout_s=900,
        search_reasoning_effort="medium",
        analysis_reasoning_effort="medium",
    )

    # 4. Reload and check the artifacts from disk.
    checked = check_artifacts(run_dir)
    record = read_json(run_dir / "run.json")

    if checked != len(manifests):
        raise RuntimeError("The number of returned results does not match the number of saved manifests")

    print(f"Stage status: {record['status']}; valid manifests: {checked}")

    if record["status"] != "completed":
        print("This run had failures; inspect run.json and the corresponding error.json.")
        return 1

    if checked == 0:
        print("No candidates succeeded; the full analysis → manifest path was not covered.")
        return 2

    print("Pipeline and artifact checks passed; review the analysis evidence manually.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())