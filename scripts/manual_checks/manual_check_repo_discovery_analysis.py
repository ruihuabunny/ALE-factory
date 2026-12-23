"""Run scripts in scripts/manual_checks/ from the project root to check one repository's search -> analysis handoff.

Search again and analyze:
    python scripts/manual_checks/manual_check_repo_discovery_analysis.py

Reuse an existing search result and perform only collection and analysis:
    python scripts/manual_checks/manual_check_repo_discovery_analysis.py --search-result <result.json>

Source archives default to paper2ale-anon-workspaces/repo-discovery/ beside the Git repository.
Use --snapshot-root to specify a directory outside the repository; relative paths use the launch working directory.
Each run creates a separate directory retained on success or failure; logs and results remain in runs/.

Requires configured Codex CLI and uses the revised analyze_repository interface.
GitHubClient can obtain optional authentication from GITHUB_TOKEN or GH_TOKEN environment variables.
"""

import argparse
import json
import os
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlparse


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# The script lives in scripts/manual_checks/ and can import the project's src package when run directly.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agents.repo_discovery import analyze_repository, search_repository
from src.config.config_loader import load_discovery_spec
from src.contracts.models.repo_discovery import (
    RepoDiscoveryAnalysis,
    RepoDiscoverySearchResult,
    RepoIdentity,
)
from src.contracts.models.repo_discovery.run import export_schemas
from src.integrations.github import GitHubClient
from src.contracts.validation.repo_discovery import (
    validate_analysis_semantics,
)


def resolve_snapshot_root(path: Path) -> Path:
    """Resolve user paths and symlinks and reject source archives inside the paper2ale-anon repository."""
    snapshot_root = path.expanduser().resolve()
    if snapshot_root.is_relative_to(PROJECT_ROOT.resolve()):
        raise ValueError(
            f"--snapshot-root must be outside the paper2ale-anon Git repository; received: {snapshot_root}"
        )
    return snapshot_root


def parse_github_repository(repo_url: str) -> tuple[str, str]:
    """Split a GitHub repository homepage URL into owner and repo for the existing client."""
    parsed = urlparse(repo_url)
    parts = parsed.path.strip("/").split("/")
    if parsed.hostname != "github.com" or len(parts) != 2 or not all(parts):
        raise ValueError(f"Expected a GitHub repository homepage URL: https://github.com/owner/repo; received {repo_url}")
    return parts[0], parts[1].removesuffix(".git")


def extract_snapshot(archive_path: Path, destination: Path) -> Path:
    """Extract a GitHub tarball and return the root directory actually containing source."""
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive_path, mode="r:gz") as archive:
        # Python 3.12 supports the data filter, rejecting archive members that escape the destination.
        archive.extractall(path=destination, filter="data")

    # A GitHub tarball has an owner-repo-sha/ directory; its parent cannot be used as the workspace.
    entries = list(destination.iterdir())
    if len(entries) != 1 or not entries[0].is_dir():
        raise ValueError(f"Expected one source root directory in the GitHub snapshot; inspect: {destination}")
    return entries[0].resolve()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--search-result",
        type=Path,
        help="Existing RepoDiscoverySearchResult JSON; if omitted, call search_repository again.",
    )
    parser.add_argument(
        "--snapshot-root",
        type=Path,
        default=PROJECT_ROOT.parent / "paper2ale-anon-workspaces" / "repo-discovery",
        help="Source archive root (must be outside the Git repository); defaults to ../paper2ale-anon-workspaces/repo-discovery.",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=900,
        help="Timeout in seconds per Codex call, default 1200; excludes GitHub collection time.",
    )
    args = parser.parse_args(argv)
    try:
        snapshot_root = resolve_snapshot_root(args.snapshot_root)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))

    # 1. Keep logs and results in runs/; place source archives and extracted directories in a separate location outside the repository.
    root = PROJECT_ROOT
    run_root = root / "runs/analysis_smoke"
    run_root.mkdir(parents=True, exist_ok=True)
    check_dir = Path(tempfile.mkdtemp(prefix="check-", dir=run_root))
    print(f"Check directory: {check_dir}", flush=True)

    snapshot_root.mkdir(parents=True, exist_ok=True)
    snapshot_run_dir = Path(tempfile.mkdtemp(prefix=f"{check_dir.name}-", dir=snapshot_root))
    archive_destination = snapshot_run_dir / "snapshot.tar.gz"
    print(f"Snapshot working directory: {snapshot_run_dir}", flush=True)
    snapshot_metadata_path = check_dir / "snapshot.json"
    snapshot_metadata = {
        "snapshot_root": str(snapshot_root),
        "snapshot_run_dir": str(snapshot_run_dir),
        "archive_path": str(archive_destination),
        "workspace": None,
    }
    snapshot_metadata_path.write_text(
        json.dumps(snapshot_metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    schema_root = check_dir / "schemas"
    export_schemas(output_dir=schema_root)
    prompt_root = root / "src/agents/prompts/repo_discovery"
    spec = load_discovery_spec(root / "configs/osqp/repo_discovery.yaml")

    # 2. Obtain search results. A new search selects one candidate; reuse reads candidates from the file.
    if args.search_result is None:
        spec.max_candidates = 1
        print("Searching for one candidate repository…", flush=True)
        search_result = search_repository(
            spec=spec,
            workspace=root,
            run_dir=check_dir / "search",
            timeout_s=args.timeout_s,
            prompt_path=prompt_root / "repo_discovery_search.md",
            schema_path=schema_root / "repo_discovery/repo_discovery_search.schema.json",
            model=None,
        )
    else:
        search_path = args.search_result.expanduser().resolve(strict=True)
        print(f"Reusing search result: {search_path}", flush=True)
        search_result = RepoDiscoverySearchResult.model_validate_json(
            search_path.read_text(encoding="utf-8")
        )

    search_result_path = check_dir / "search_result.json"
    search_result_path.write_text(
        search_result.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    if not search_result.candidates:
        raise SystemExit(f"Search returned no candidates; analysis cannot start. Inspect: {search_result_path}")

    # This script smoke-tests only the first candidate; production batch traversal is handled later by discover.py.
    candidate = search_result.candidates[0]
    print(f"Analyzing first candidate: {candidate.repo_url}", flush=True)

    # 3. Use the existing GitHubClient to verify identity, resolve the commit, and download that source version.
    owner, repo = parse_github_repository(str(candidate.repo_url))
    client = GitHubClient(token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    try:
        metadata = client.get_repository(owner, repo)
        # Use the canonical identity returned by GitHub to support redirects after renames or transfers.
        repo_identity = RepoIdentity(
            source_id=f"github:{metadata['id']}",
            repo_url=metadata["html_url"],
            owner=metadata["owner"]["login"],
            name=metadata["name"],
        )
        commit_sha = client.resolve_commit(
            repo_identity.owner,
            repo_identity.name,
            ref=f"heads/{metadata['default_branch']}",
        )
        print(f"Pinned commit: {commit_sha}", flush=True)
        archive_path = client.download_snapshot(
            repo_identity.owner,
            repo_identity.name,
            commit_sha=commit_sha,
            destination=archive_destination,
        )
    finally:
        client.close()

    # 4. download_snapshot returns the archive path; it must be extracted before use as the analysis workspace.
    snapshot_dir = extract_snapshot(archive_path, snapshot_run_dir / "snapshot")
    snapshot_metadata.update(
        archive_path=str(archive_path),
        workspace=str(snapshot_dir),
        commit_sha=commit_sha,
        repo_url=str(repo_identity.repo_url),
    )
    snapshot_metadata_path.write_text(
        json.dumps(snapshot_metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Source snapshot directory: {snapshot_dir}", flush=True)
    print("Starting analysis…", flush=True)

    # 5. Pass the current candidate, verified identity, and pinned source snapshot to analysis automatically.
    result = analyze_repository(
        spec=spec,
        repo_identity=repo_identity,
        commit_sha=commit_sha,
        workspace=snapshot_dir,
        search_candidate=candidate,
        run_dir=check_dir / "analysis",
        timeout_s=args.timeout_s,
        prompt_path=prompt_root / "repo_discovery_analysis.md",
        schema_path=schema_root / "repo_discovery/repo_discovery_analysis.schema.json",
        model="gpt-6-astra",
        reasoning_effort="medium"
    )
    # Check consistency across objects.
    validate_analysis_semantics(result)

    # 6. Check the output type and save results; analysis has no search candidates field.
    assert isinstance(result, RepoDiscoveryAnalysis)
    result_json = result.model_dump_json(indent=2)
    result_path = check_dir / "analysis_result.json"
    result_path.write_text(result_json + "\n", encoding="utf-8")
    print(f"Analysis result: {result_path}")
    print(f"Candidate papers: {len(result.paper_hints)}; candidate workflows: {len(result.candidate_workflows)}")
    print(result_json)
    # A valid schema only verifies structure; review content with scan_scope, evidence, and pending_checks.


if __name__ == "__main__":
    main()
