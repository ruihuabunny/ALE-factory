# Repo discovery entry point

This stage composes the existing interfaces following
`manual_checks/manual_check_repo_discovery_search.py` and
`manual_checks/manual_check_repo_discovery_analysis.py`:

`DiscoverySpec → search_repository → GitHub pinned snapshot → analyze_repository → RepoManifest`

It reuses models and the schema export entry point in `src/contracts/models/repo_discovery/`,
as well as both prompts in `src/agents/prompts/repo_discovery/`. The stage handles batch
orchestration, repository deduplication, snapshot preparation, file inventories, and saving;
existing agents and prompts determine analysis content. This integration adds no admission policy
and does not generate the policy-dependent `RepoAssessment`.

## Command line

Run the complete stage from the repository root:

```bash
.venv/bin/python -m src.stages.repo_discovery
```

The default is `configs/osqp/repo_discovery.yaml`. Limit this run's candidate count and each agent-call timeout:

```bash
.venv/bin/python -m src.stages.repo_discovery --max-candidates 1 --timeout-s 900
```

Reuse existing search results and go directly to snapshot collection and analysis:

```bash
.venv/bin/python -m src.stages.repo_discovery \
  --search-result /path/to/search_result.json \
  --snapshot-root /tmp/ale-repo-discovery
```

Use `--config` for configuration and `--run-dir` for the log parent directory.
`--search-model` and `--analysis-model` both default to `gpt-6-astra`;
`--search-reasoning-effort` defaults to `xhigh` and `--analysis-reasoning-effort` to `medium`.
Per-call timeout excludes GitHub request time. Optional GitHub authentication uses
`GITHUB_TOKEN` or `GH_TOKEN`; Codex CLI configuration and authentication follow the two manual checks.

## Python

```python
from pathlib import Path
from src.config.config_loader import load_discovery_spec
from src.stages.repo_discovery import discover

manifests = discover(
    load_discovery_spec(Path("configs/osqp/repo_discovery.yaml")),
    run_dir=Path("runs/my_discovery"),
    snapshot_root=Path("/tmp/ale-repo-discovery"),
)
```

Returns `list[RepoManifest]`, with each manifest's `analysis` an existing `RepoDiscoveryAnalysis`.
Python `run_dir` is this run's directory and must not exist or must be empty; CLI `--run-dir`
is a parent directory under which a new independent child is created each time.
The Python API also accepts a `search_result` object or JSON `Path`.

## Artifacts and failure records

Default logs are under `runs/repo_discovery/discovery-*/`:

- `discovery_spec.json`, `search_result.json`, and `schemas/` hold inputs and search results.
- `search/` holds runner logs for a new search; no search is started when reusing results.
- `candidates/0001/` and similar directories hold repository metadata, search clues,
  `snapshot.json`, analysis logs, `analysis_result.json`, and `repo_manifest.json`.
- `run.json` summarizes processing status, manifest paths, deduplication/count-limit skip reasons,
  and failure details. Individual repository failures also have `error.json`; later candidates continue.

Source archives and extracted directories default to `paper2ale-anon-workspaces/repo-discovery/`
beside the project repository, saved separately per run and retained for both success and failure.
A custom `snapshot_root` must be outside the paper2ale-anon repository; relative paths use the launch directory.

Deduplication uses GitHub's stable repository ID; the canonical owner/name is used to resolve the default
branch commit and download it. At most `max_candidates` distinct identity-verified repositories are
processed, including failed attempts; different forks remain distinct. The stage does not force seeds
not retained by search back into candidates.

No candidates is a valid empty result. On individual repository failures, `run.json` is `partial`
or `failed` and the CLI exits nonzero; Python returns successful manifests, with failure details in
`run.json` in the same directory. Search or overall preparation failures are recorded and then raised.
