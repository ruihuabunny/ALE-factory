"""Connect the existing search/analysis agents through pinned GitHub snapshots.

The stage uses the existing discovery contracts and prompts. It saves search and
analysis results, assembles RepoManifest objects, and records per-candidate errors.
Run from the project root with ``python -m src.stages.repo_discovery``.
"""

import argparse
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Literal

from ...agents.repo_discovery import analyze_repository, search_repository
from ...config.config_loader import load_discovery_spec
from ...contracts.models.repo_discovery import (
    DiscoverySpec, RepoDiscoverySearchResult, RepoIdentity, RepoManifest,
)
from ...contracts.models.repo_discovery.run import export_schemas
from ...integrations.github import GitHubClient
from .collection import (
    collect_snapshot_files, extract_snapshot, parse_github_repository,
    resolve_snapshot_root,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOGGER = logging.getLogger(__name__)
ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _error(exc: Exception) -> dict[str, str]:
    error = {"kind": getattr(exc, "kind", type(exc).__name__), "message": str(exc)}
    if getattr(exc, "attempt_dir", None) is not None:
        error["attempt_dir"] = str(exc.attempt_dir)
    return error


def discover(
    spec: DiscoverySpec,
    *,
    run_dir: Path,
    workspace: Path | None = None,
    snapshot_root: Path | None = None,
    search_result: RepoDiscoverySearchResult | Path | None = None,
    timeout_s: float = 900,
    search_model: str | None = "gpt-6-astra",
    analysis_model: str | None = "gpt-6-astra",
    search_reasoning_effort: ReasoningEffort | None = "xhigh",
    analysis_reasoning_effort: ReasoningEffort | None = "medium",
) -> list[RepoManifest]:
    """Search once and analyze up to max_candidates distinct GitHub repositories.

    ``run_dir`` must be new or empty. Snapshots stay outside the project and are
    retained after failures. ``timeout_s`` applies separately to each agent call.
    Pass a search result or its JSON path to skip search. Returns successful
    manifests; ``run_dir/run.json`` records successes, skips and failures.
    Search/setup errors raise; individual candidate errors do not stop the batch.
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a finite positive number")
    workspace = (workspace if workspace is not None else PROJECT_ROOT).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    snapshot_root = resolve_snapshot_root(
        snapshot_root if snapshot_root is not None else PROJECT_ROOT.parent / "ALE-factory-workspaces/repo-discovery",
        PROJECT_ROOT,
    )
    stage_dir = run_dir.expanduser().resolve()
    if stage_dir.exists() and any(stage_dir.iterdir()):
        raise FileExistsError(f"run_dir must be new or empty: {stage_dir}")
    stage_dir.mkdir(parents=True, exist_ok=True)
    run_path = stage_dir / "run.json"
    record: dict[str, Any] = {
        "stage": "repo_discovery", "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace), "snapshot_root": str(snapshot_root),
        "timeout_s": timeout_s, "search_model": search_model, "analysis_model": analysis_model,
        "search_reasoning_effort": search_reasoning_effort,
        "analysis_reasoning_effort": analysis_reasoning_effort,
        "candidates": [],
    }
    _write_json(run_path, record)
    LOGGER.info("Repo discovery run: %s", stage_dir)
    client = None
    manifests: list[RepoManifest] = []
    try:
        _write_json(stage_dir / "discovery_spec.json", spec.model_dump(mode="json"))
        schema_root = stage_dir / "schemas"
        export_schemas(schema_root)
        prompt_root = PROJECT_ROOT / "src/agents/prompts/repo_discovery"
        if search_result is None:
            LOGGER.info("Searching for up to %s repositories", spec.max_candidates)
            search_result = search_repository(
                spec=spec, workspace=workspace, run_dir=stage_dir / "search", timeout_s=timeout_s,
                prompt_path=prompt_root / "repo_discovery_search.md",
                schema_path=schema_root / "repo_discovery/repo_discovery_search.schema.json",
                model=search_model, reasoning_effort=search_reasoning_effort,
            )
        elif isinstance(search_result, Path):
            record["search_source"] = str(search_result.expanduser().resolve())
            search_result = RepoDiscoverySearchResult.model_validate_json(search_result.expanduser().read_bytes())
        _write_json(stage_dir / "search_result.json", search_result.model_dump(mode="json"))
        if search_result.candidates:
            snapshot_root.mkdir(parents=True, exist_ok=True)
            snapshot_run_dir = Path(tempfile.mkdtemp(prefix=f"{stage_dir.name}-", dir=snapshot_root))
            record["snapshot_run_dir"] = str(snapshot_run_dir)
            client = GitHubClient(token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
        seen_urls: set[tuple[str, str]] = set()
        seen_ids: set[str] = set()
        for index, candidate in enumerate(search_result.candidates, start=1):
            candidate_record: dict[str, Any] = {"repo_url": str(candidate.repo_url), "status": "running"}
            record["candidates"].append(candidate_record)
            if len(seen_ids) >= spec.max_candidates:
                candidate_record.update(status="skipped", reason="max_candidates")
                continue
            candidate_dir = stage_dir / "candidates" / f"{index:04d}"
            candidate_dir.mkdir(parents=True)
            candidate_record["artifact_dir"] = str(candidate_dir)
            _write_json(candidate_dir / "search_candidate.json", candidate.model_dump(mode="json"))
            step = "identity"
            try:
                _write_json(run_path, record)
                owner, repo = parse_github_repository(str(candidate.repo_url))
                normalized_url = (owner.lower(), repo.lower())
                if normalized_url in seen_urls:
                    candidate_record.update(status="skipped", reason="duplicate_url")
                    continue
                seen_urls.add(normalized_url)
                metadata = client.get_repository(owner, repo)
                _write_json(candidate_dir / "repository.json", metadata)
                identity = RepoIdentity(
                    source_id=f"github:{metadata['id']}", repo_url=metadata["html_url"],
                    owner=metadata["owner"]["login"], name=metadata["name"],
                )
                candidate_record["source_id"] = identity.source_id
                if identity.source_id in seen_ids:
                    candidate_record.update(status="skipped", reason="duplicate_source_id")
                    continue
                seen_ids.add(identity.source_id)
                step = "resolve_commit"
                commit_sha = client.resolve_commit(identity.owner, identity.name, ref=f"heads/{metadata['default_branch']}")
                candidate_record["commit_sha"] = commit_sha
                snapshot_dir = snapshot_run_dir / f"{index:04d}"
                snapshot_dir.mkdir()
                snapshot_record = {
                    "repo_identity": identity.model_dump(mode="json"), "commit_sha": commit_sha,
                    "snapshot_run_dir": str(snapshot_dir),
                    "archive_path": str(snapshot_dir / "snapshot.tar.gz"), "workspace": None,
                }
                _write_json(candidate_dir / "snapshot.json", snapshot_record)
                step = "download_snapshot"
                archive_path = client.download_snapshot(
                    identity.owner, identity.name, commit_sha=commit_sha,
                    destination=snapshot_dir / "snapshot.tar.gz",
                )
                step = "extract_snapshot"
                source_dir = extract_snapshot(archive_path, snapshot_dir / "snapshot")
                snapshot_record.update(archive_path=str(archive_path), workspace=str(source_dir))
                _write_json(candidate_dir / "snapshot.json", snapshot_record)
                step = "collect_snapshot"
                collection = collect_snapshot_files(source_dir)
                step = "analysis"
                LOGGER.info("[%s] Analyzing %s at %s", index, identity.repo_url, commit_sha)
                analysis = analyze_repository(
                    spec=spec, workspace=source_dir, run_dir=candidate_dir / "analysis", timeout_s=timeout_s,
                    repo_identity=identity, commit_sha=commit_sha, search_candidate=candidate,
                    prompt_path=prompt_root / "repo_discovery_analysis.md",
                    schema_path=schema_root / "repo_discovery/repo_discovery_analysis.schema.json",
                    model=analysis_model, reasoning_effort=analysis_reasoning_effort,
                )
                _write_json(candidate_dir / "analysis_result.json", analysis.model_dump(mode="json"))
                step = "manifest"
                manifest = RepoManifest(
                    repo_identity=identity, commit_sha=commit_sha, snapshot_ref=str(source_dir),
                    **collection, analysis=analysis, discovery_config=spec, stage_run_ref=str(run_path),
                )
                manifest_path = candidate_dir / "repo_manifest.json"
                _write_json(manifest_path, manifest.model_dump(mode="json"))
                manifests.append(manifest)
                candidate_record.update(status="completed", manifest_ref=str(manifest_path))
            except Exception as exc:
                failure = {"step": step, **_error(exc)}
                candidate_record.update(status="failed", error=failure)
                _write_json(candidate_dir / "error.json", failure)
                LOGGER.warning("[%s] %s failed: %s", index, step, exc)
            finally:
                _write_json(run_path, record)
        failed = sum(candidate["status"] == "failed" for candidate in record["candidates"])
        record.update(
            status=("partial" if manifests else "failed") if failed else "completed",
            completed_count=len(manifests), failed_count=failed,
        )
        return manifests
    except (KeyboardInterrupt, SystemExit):
        record["status"] = "cancelled"
        raise
    except Exception as exc:
        record.update(status="failed", error=_error(exc))
        raise
    finally:
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        try:
            _write_json(run_path, record)
        finally:
            if client is not None:
                client.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/repo_discovery.yaml")
    parser.add_argument("--run-dir", type=Path, default=PROJECT_ROOT / "runs/repo_discovery", help="Parent directory for unique stage runs.")
    parser.add_argument("--snapshot-root", type=Path, help="Archive root outside the project; default ../ALE-factory-workspaces/repo-discovery.")
    parser.add_argument("--search-result", type=Path, help="Reuse a RepoDiscoverySearchResult JSON file.")
    parser.add_argument("--max-candidates", type=int, help="Override the candidate limit for this run only.")
    parser.add_argument("--timeout-s", type=float, default=900, help="Timeout per agent call (default: 900 seconds).")
    parser.add_argument("--search-model", default="gpt-6-astra")
    parser.add_argument("--analysis-model", default="gpt-6-astra")
    efforts = ["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
    parser.add_argument("--search-reasoning-effort", choices=efforts, default="xhigh")
    parser.add_argument("--analysis-reasoning-effort", choices=efforts, default="medium")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        spec = load_discovery_spec(args.config.expanduser())
        if args.max_candidates is not None:
            spec = DiscoverySpec.model_validate({**spec.model_dump(), "max_candidates": args.max_candidates})
        output_root = args.run_dir.expanduser().resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix="discovery-", dir=output_root))
        discover(
            spec, run_dir=stage_dir, snapshot_root=args.snapshot_root, search_result=args.search_result,
            timeout_s=args.timeout_s, search_model=args.search_model, analysis_model=args.analysis_model,
            search_reasoning_effort=args.search_reasoning_effort, analysis_reasoning_effort=args.analysis_reasoning_effort,
        )
    except Exception as exc:
        parser.exit(1, f"Repo discovery failed: {exc}\n")
    record = json.loads((stage_dir / "run.json").read_text(encoding="utf-8"))
    print(f"Repo discovery {record['status']}: {record['completed_count']} completed, {record['failed_count']} failed.")
    print(f"Run index: {stage_dir / 'run.json'}")
    return 1 if record["failed_count"] else 0
