"""Official repo discovery orchestration entry point for use with the existing package.

Based on repo-discovery-design@e1f85ad at src/stages/repo_discovery/discover.py.
This replacement retains collection.py and existing agent/runtime/contracts. Use the project's
existing environment: Linux/WSL, Python 3.12, Pydantic 2, httpx, PyYAML, Codex CLI.

Integration:
1. Keep __init__.py importing from .discover import discover.
2. Keep __main__.py importing this file's main and executing raise SystemExit(main()).
3. From the project root run:
       python -m src.stages.repo_discovery --max-candidates 1
   --output-root runs/repo_discovery may be specified; legacy --run-dir remains an alias.
4. Python:
       spec = load_discovery_spec(Path("configs/osqp/repo_discovery.yaml"))
       manifests = discover(spec, run_dir=Path("runs/my_discovery"))
   run_dir is one run's directory and must not exist or be empty; CLI output-root is a parent.

Responsibilities:
main parses CLI, loads configuration, creates this run directory, and calls discover.
discover searches once, verifies identities and deduplicates serially, processes candidates
concurrently, and returns successful list[RepoManifest].
_identify_candidate serially verifies identity and deduplicates; _process_candidate processes admitted candidates concurrently.
agents assemble prompts, call runtime, and parse JSON into existing contracts.
integrations gets objective GitHub facts; collection handles URL parsing, extraction, and inventories.
contracts define structures; contracts/.../run.py only exports schema / validates JSON.

Arguments:
spec is what to find; model / reasoning_effort / timeout_s govern agent invocation.
Stage defaults are centralized in constants below, passed explicitly to agents, and reused by CLI.
Direct calls to other modules retain their own defaults; this file does not modify them.
timeout_s is per agent call, not a batch-wide budget and excludes GitHub request time.
max_candidates limits attempts of distinct identity-verified repositories, including later failures.

Further deduplication:
manual_check_repo_discovery_analysis.py should import URL parsing, extraction, and snapshot directory
validation from collection.py; resolve_snapshot_root also requires PROJECT_ROOT.
For the whole flow, manual check calls discover directly; to check one agent it calls that agent directly.
No configuration class or business contract is added here; cross-module reasoning types can be unified separately.

Outputs and exceptions:
Retain the existing run.json, search_result.json, candidate, and snapshot layouts.
Single-repository failures record error.json and continue; search/overall preparation failures are recorded and raised.
Successful manifest return does not imply admission: RepoAssessment still requires the designed admission policy.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Literal, get_args

from ...agents.repo_discovery import analyze_repository, search_repository
from ...config.config_loader import load_repo_discovery_config
from ...contracts.models.repo_discovery import (
    DiscoverySpec, RepoDiscoverySearchResult, RepoIdentity, RepoManifest,
    RepoSearchCandidate,
)
from ...contracts.models.repo_discovery.run import export_schemas
from ...integrations.github import GitHubClient
from ...runtime.codex_runner import CodexRunCancelled, CodexRunControl
from .collection import (
    collect_snapshot_files, extract_snapshot, parse_github_repository,
    resolve_snapshot_root,
)
from ...contracts.validation.repo_discovery import (
    validate_analysis_semantics,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOGGER = logging.getLogger(__name__)
PROMPT_ROOT = PROJECT_ROOT / "src/agents/prompts/repo_discovery"

# Only sets this stage's default calling policy; passed arguments override agent / runner defaults.
ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
DEFAULT_MODEL = "gpt-6-sol"
DEFAULT_TIMEOUT_S = 900
DEFAULT_REPO_WORKERS = 2
DEFAULT_CODEX_PROCESSES = 4
DEFAULT_SEARCH_EFFORT: ReasoningEffort = "medium"
DEFAULT_ANALYSIS_EFFORT: ReasoningEffort = "xhigh"


def _write_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _error(exc: Exception) -> dict[str, str]:
    error = {"kind": getattr(exc, "kind", type(exc).__name__), "message": str(exc)}
    if getattr(exc, "attempt_dir", None) is not None:
        error["attempt_dir"] = str(getattr(exc, "attempt_dir"))
    return error


def _identify_candidate(
    candidate: RepoSearchCandidate, *, client: GitHubClient,
    candidate_dir: Path, record: dict[str, Any],
    seen_urls: set[tuple[str, str]], seen_ids: set[str],
) -> tuple[RepoIdentity, str] | None:
    """Call only on the scheduling thread; preserve candidate order, deduplication, and max_candidates counting semantics."""
    record["step"] = "identity"
    owner, repo = parse_github_repository(str(candidate.repo_url))
    normalized_url = (owner.lower(), repo.lower())
    if normalized_url in seen_urls:
        record.update(status="skipped", reason="duplicate_url")
        return None
    seen_urls.add(normalized_url)

    # 1. GitHubClient supplies facts; RepoIdentity structures them.
    metadata = client.get_repository(owner, repo)
    _write_json(candidate_dir / "repository.json", metadata)
    identity = RepoIdentity(
        source_id=f"github:{metadata['id']}", repo_url=metadata["html_url"],
        owner=metadata["owner"]["login"], name=metadata["name"],
    )
    record["source_id"] = identity.source_id
    if identity.source_id in seen_ids:
        record.update(status="skipped", reason="duplicate_source_id")
        return None
    seen_ids.add(identity.source_id)

    return identity, metadata["default_branch"]


def _process_candidate(
    candidate: RepoSearchCandidate,
    *,
    spec: DiscoverySpec,
    client: GitHubClient,
    identity: RepoIdentity,
    default_branch: str,
    stage_dir: Path,
    snapshot_dir: Path,
    candidate_dir: Path,
    record: dict[str, Any],
    timeout_s: float,
    model: str | None,
    reasoning_effort: ReasoningEffort | None,
    run_control: CodexRunControl,
) -> RepoManifest:
    """Process an identity-verified candidate; record is worker-private and directories are isolated per candidate."""
    run_control.raise_if_cancelled()
    # 2. Pin the version and download it; reuse collection.py for extraction.
    record["step"] = "resolve_commit"
    commit_sha = client.resolve_commit(
        identity.owner, identity.name, ref=f"heads/{default_branch}",
    )
    record["commit_sha"] = commit_sha
    snapshot_dir.mkdir()
    snapshot = {
        "repo_identity": identity.model_dump(mode="json"), "commit_sha": commit_sha,
        "snapshot_run_dir": str(snapshot_dir),
        "archive_path": str(snapshot_dir / "snapshot.tar.gz"), "workspace": None,
    }
    _write_json(candidate_dir / "snapshot.json", snapshot)
    record["step"] = "download_snapshot"
    archive = client.download_snapshot(
        identity.owner, identity.name, commit_sha=commit_sha,
        destination=snapshot_dir / "snapshot.tar.gz",
    )
    run_control.raise_if_cancelled()
    record["step"] = "extract_snapshot"
    source_dir = extract_snapshot(archive, snapshot_dir / "snapshot")
    snapshot.update(archive_path=str(archive), workspace=str(source_dir))
    _write_json(candidate_dir / "snapshot.json", snapshot)

    # 3. Deterministic collection lists filenames only; source and paper interpretation belong to the existing analysis agent.
    record["step"] = "collect_snapshot"
    collection = collect_snapshot_files(source_dir)
    run_control.raise_if_cancelled()
    record["step"] = "analysis"
    LOGGER.info("Analyzing %s at %s", identity.repo_url, commit_sha)
    analysis = analyze_repository(
        spec=spec, workspace=source_dir, run_dir=candidate_dir / "analysis",
        timeout_s=timeout_s, repo_identity=identity, commit_sha=commit_sha,
        search_candidate=candidate,
        prompt_path=PROMPT_ROOT / "repo_discovery_analysis.md",
        schema_path=stage_dir / "schemas/repo_discovery/repo_discovery_analysis.schema.json",
        model=model, reasoning_effort=reasoning_effort, run_control=run_control,
    )
    # Check cross-object consistency.
    validate_analysis_semantics(analysis)
    _write_json(candidate_dir / "analysis_result.json", analysis.model_dump(mode="json"))

    # 4. Assemble existing contracts; do not redefine manifest fields or business judgments.
    record["step"] = "manifest"
    manifest = RepoManifest(
        repo_identity=identity, commit_sha=commit_sha, snapshot_ref=str(source_dir),
        **collection, analysis=analysis, discovery_config=spec,
        stage_run_ref=str(stage_dir / "run.json"),
    )
    manifest_path = candidate_dir / "repo_manifest.json"
    _write_json(manifest_path, manifest.model_dump(mode="json"))
    record.update(status="completed", manifest_ref=str(manifest_path))
    return manifest


def discover(
    spec: DiscoverySpec,
    *,
    run_dir: Path,
    workspace: Path | None = None,
    snapshot_root: Path | None = None,
    search_result: RepoDiscoverySearchResult | Path | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    search_model: str | None = DEFAULT_MODEL,
    analysis_model: str | None = DEFAULT_MODEL,
    search_reasoning_effort: ReasoningEffort | None = DEFAULT_SEARCH_EFFORT,
    analysis_reasoning_effort: ReasoningEffort | None = DEFAULT_ANALYSIS_EFFORT,
    max_repo_workers: int = DEFAULT_REPO_WORKERS,
    max_codex_processes: int = DEFAULT_CODEX_PROCESSES,
    run_control: CodexRunControl | None = None,
) -> list[RepoManifest]:
    """Public Python interface: compose existing packages and return successful repository records.

    spec is positional; arguments after * must be named to avoid confusing multiple Path / str values.
    workspace is used for search only; analysis always uses the downloaded pinned source snapshot.
    Search when search_result is None; reuse candidates when it is an object/JSON Path.
    run_dir/run.json records failures and skips; an empty list does not necessarily mean this run had no failures.
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a finite positive number")
    for name, value in (("max_repo_workers", max_repo_workers), ("max_codex_processes", max_codex_processes)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer")
    control = (run_control if run_control is not None else CodexRunControl(max_codex_processes)).child()
    control.raise_if_cancelled()
    allowed_efforts = get_args(ReasoningEffort)
    for effort in (search_reasoning_effort, analysis_reasoning_effort):
        if effort is not None and effort not in allowed_efforts:
            raise ValueError(f"Unsupported reasoning_effort: {effort}")
    workspace = (workspace if workspace is not None else PROJECT_ROOT).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    snapshot_root = resolve_snapshot_root(
        snapshot_root if snapshot_root is not None else PROJECT_ROOT.parent / "paper2ale-anon-workspaces/repo-discovery",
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
        "analysis_reasoning_effort": analysis_reasoning_effort, "candidates": [],
        "max_repo_workers": max_repo_workers, "max_codex_processes": max_codex_processes,
    }
    _write_json(run_path, record)
    LOGGER.info("Repo discovery run: %s", stage_dir)
    client = None
    manifests: list[RepoManifest] = []
    try:
        # A. Initialize inputs and schema; call the existing exporter instead of writing schemas by hand.
        _write_json(stage_dir / "discovery_spec.json", spec.model_dump(mode="json"))
        export_schemas(stage_dir / "schemas")

        # B. Call search once; it returns the existing RepoDiscoverySearchResult object.
        if search_result is None:
            search_result = search_repository(
                spec=spec, workspace=workspace, run_dir=stage_dir / "search", timeout_s=timeout_s,
                prompt_path=PROMPT_ROOT / "repo_discovery_search.md",
                schema_path=stage_dir / "schemas/repo_discovery/repo_discovery_search.schema.json",
                model=search_model, reasoning_effort=search_reasoning_effort, run_control=control.child(),
            )
        elif isinstance(search_result, Path):
            search_path = search_result.expanduser().resolve(strict=True)
            record["search_source"] = str(search_path)
            search_result = RepoDiscoverySearchResult.model_validate_json(search_path.read_bytes())
        _write_json(stage_dir / "search_result.json", search_result.model_dump(mode="json"))

        # C1. Identity verification, deduplication, and quota allocation happen only on the main thread.
        if search_result.candidates:
            snapshot_root.mkdir(parents=True, exist_ok=True)
            snapshot_run_dir = Path(tempfile.mkdtemp(prefix=f"{stage_dir.name}-", dir=snapshot_root))
            record["snapshot_run_dir"] = str(snapshot_run_dir)
            # The underlying httpx.Client is thread-shareable; close only after all workers exit.
            client = GitHubClient(token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
            seen_urls: set[tuple[str, str]] = set()
            seen_ids: set[str] = set()
            prepared = []
            for index, candidate in enumerate(search_result.candidates, start=1):
                control.raise_if_cancelled()
                item: dict[str, Any] = {"repo_url": str(candidate.repo_url), "status": "running"}
                record["candidates"].append(item)
                if len(seen_ids) >= spec.max_candidates:
                    item.update(status="skipped", reason="max_candidates")
                    continue
                candidate_dir = stage_dir / "candidates" / f"{index:04d}"
                item.update(artifact_dir=str(candidate_dir), step="prepare_candidate")
                try:
                    _write_json(run_path, record)
                    candidate_dir.mkdir(parents=True)
                    _write_json(candidate_dir / "search_candidate.json", candidate.model_dump(mode="json"))
                    identified = _identify_candidate(
                        candidate, client=client, candidate_dir=candidate_dir, record=item,
                        seen_urls=seen_urls, seen_ids=seen_ids,
                    )
                    if identified is not None:
                        identity, default_branch = identified
                        item["status"] = "queued"
                        prepared.append((index, candidate, identity, default_branch, candidate_dir, item))
                except Exception as exc:
                    failure = {"step": item["step"], **_error(exc)}
                    item.update(status="failed", error=failure)
                    if candidate_dir.is_dir():
                        _write_json(candidate_dir / "error.json", failure)
                    LOGGER.warning("[%s] %s failed: %s", index, failure["step"], exc)
                finally:
                    item.pop("step", None)
                    _write_json(run_path, record)

            # C2. Download, extraction, analysis, and manifest run concurrently; workers do not write batch run.json.
            def process(job):
                index, candidate, identity, default_branch, candidate_dir, item = job
                local_record = {**item, "status": "running", "step": "queued"}
                manifest = None
                try:
                    manifest = _process_candidate(
                        candidate, spec=spec, client=client, identity=identity,
                        default_branch=default_branch, stage_dir=stage_dir,
                        snapshot_dir=snapshot_run_dir / f"{index:04d}", candidate_dir=candidate_dir,
                        record=local_record, timeout_s=timeout_s, model=analysis_model,
                        reasoning_effort=analysis_reasoning_effort, run_control=control.child(),
                    )
                except CodexRunCancelled as exc:
                    local_record.update(status="cancelled", error=_error(exc))
                except Exception as exc:
                    failure = {"step": local_record["step"], **_error(exc)}
                    local_record.update(status="failed", error=failure)
                    _write_json(candidate_dir / "error.json", failure)
                    LOGGER.warning("[%s] %s failed: %s", index, failure["step"], exc)
                finally:
                    local_record.pop("step", None)
                return manifest, local_record

            by_index: dict[int, RepoManifest] = {}
            futures = {}
            pool = ThreadPoolExecutor(max_workers=max_repo_workers, thread_name_prefix="discovery-repo")

            def collect_result(future):
                index, item = futures[future]
                if future.cancelled():
                    item["status"] = "cancelled"
                    return
                manifest, update = future.result()
                item.update(update)
                if manifest is not None:
                    by_index[index] = manifest

            try:
                for job in prepared:
                    control.raise_if_cancelled()
                    future = pool.submit(process, job)
                    futures[future] = (job[0], job[-1])
                for future in as_completed(futures):
                    collect_result(future)
                    _write_json(run_path, record)
                    control.raise_if_cancelled()
            except BaseException:
                control.cancel()
                raise
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
                for future in futures:
                    # Repeated assignment of normal results is idempotent; retain completed artifacts on cancellation.
                    if future.cancelled() or future.exception() is None:
                        collect_result(future)
                manifests = [by_index[index] for index in sorted(by_index)]

        # D. Record batch status separately from individual Codex status: one search plus multiple analyses can partially succeed.
        failed = sum(item["status"] == "failed" for item in record["candidates"])
        record.update(
            status=("partial" if manifests else "failed") if failed else "completed",
            completed_count=len(manifests), failed_count=failed,
        )
        return manifests
    except (CodexRunCancelled, KeyboardInterrupt, SystemExit):
        control.cancel()
        record["status"] = "cancelled"
        for item in record["candidates"]:
            if item["status"] in {"running", "queued"}:
                item["status"] = "cancelled"
                item.pop("step", None)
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
    """CLI adapter: convert string arguments into Python objects required by discover."""
    parser = argparse.ArgumentParser(description="Search repositories, pin snapshots and run analysis.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/osqp/repo_discovery.yaml")
    parser.add_argument(
        "--output-root", "--run-dir", dest="output_root", type=Path,
        default=PROJECT_ROOT / "runs/repo_discovery", help="Parent directory for unique stage runs.",
    )
    parser.add_argument("--snapshot-root", type=Path, help="Snapshot parent directory outside this project.", default=None)
    parser.add_argument("--search-result", type=Path, help="Reuse existing search-result JSON.", default=None)
    parser.add_argument("--max-candidates", type=int, help="Override this run's candidate limit.", default=None)
    parser.add_argument("--max-repo-workers", type=int, default=None)
    parser.add_argument("--max-codex-processes", type=int, default=None)
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--search-model", default=None)
    parser.add_argument("--analysis-model", default=None)
    parser.add_argument("--search-reasoning-effort", choices=get_args(ReasoningEffort), default=None)
    parser.add_argument("--analysis-reasoning-effort", choices=get_args(ReasoningEffort), default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        spec, runtime_config = load_repo_discovery_config(
            args.config.expanduser()
        )
        # Lowest priority: code defaults.
        runtime_defaults = {
            "output_root": PROJECT_ROOT / "runs/repo_discovery",
            "snapshot_root": None,
            "search_result": None,
            "max_candidates": 3,
            "max_repo_workers": DEFAULT_REPO_WORKERS,
            "max_codex_processes": DEFAULT_CODEX_PROCESSES,
            "timeout_s": DEFAULT_TIMEOUT_S,
            "search_model": DEFAULT_MODEL,
            "analysis_model": DEFAULT_MODEL,
            "search_reasoning_effort": DEFAULT_SEARCH_EFFORT,
            "analysis_reasoning_effort": DEFAULT_ANALYSIS_EFFORT,
        }

        # Prevent misspelled YAML fields from being silently ignored.
        unknown_keys = runtime_config.keys() - runtime_defaults.keys()
        if unknown_keys:
            raise ValueError(f"Unknown runtime configuration fields: {unknown_keys}")

        for name, default in runtime_defaults.items():
            cli_value = getattr(args, name)

            if cli_value is None:
                # If not specified by CLI, read YAML; if not configured there, use defaults.
                value = runtime_config.get(name, default)
                setattr(args, name, value)

        # Convention: YAML and CLI relative paths are both based on the project root.
        for name in ("output_root", "snapshot_root", "search_result"):
            value = getattr(args, name)

            if value is None:
                continue

            path = Path(value).expanduser()
            if not path.is_absolute():
                path = PROJECT_ROOT / path

            setattr(args, name, path.resolve())

        # Convert YAML numbers explicitly; use discover() checks for positive, finite values.
        args.timeout_s = float(args.timeout_s)

        if args.max_candidates is not None:
            spec = DiscoverySpec.model_validate({**spec.model_dump(), "max_candidates": args.max_candidates})
        output_root = args.output_root.expanduser().resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix="discovery-", dir=output_root))
        discover(
            spec, run_dir=stage_dir, snapshot_root=args.snapshot_root, search_result=args.search_result,
            timeout_s=args.timeout_s, search_model=args.search_model, analysis_model=args.analysis_model,
            max_repo_workers=args.max_repo_workers, max_codex_processes=args.max_codex_processes,
            search_reasoning_effort=args.search_reasoning_effort, analysis_reasoning_effort=args.analysis_reasoning_effort,
        )
    except Exception as exc:
        parser.exit(1, f"Repo discovery failed: {exc}\n")
    record = json.loads((stage_dir / "run.json").read_text(encoding="utf-8"))
    print(f"Repo discovery {record['status']}: {record['completed_count']} completed, {record['failed_count']} failed.")
    print(f"Run index: {stage_dir / 'run.json'}")
    return 1 if record["failed_count"] else 0
