# Agent prompt assets

The [discovery agents](../repo_discovery.py) use two templates.

- [Repository search](repo_discovery/repo_discovery_search.md) takes `DiscoverySpec` (0.2) and returns `RepoDiscoverySearchResult` (0.1). Search uses repository READMEs, licences and paper metadata to identify candidates.
- [Snapshot analysis](repo_discovery/repo_discovery_analysis.md) takes the discovery scope, a pinned repository snapshot and optional search clues. It checks conclusions against that revision and returns `RepoDiscoveryAnalysis` (0.2).

The [discovery stage](../../stages/repo_discovery/README.md) coordinates search, snapshot collection and analysis. It assembles a `RepoManifest` for each successful analysis. Discovery does not issue a `RepoAssessment` or decide admission.

## Schema checks

From the repository root, export all five discovery schemas or check a saved result without calling an agent. Replace the example paths with your own files.

```bash
python -m src.contracts.models.repo_discovery.run
python -m src.contracts.models.repo_discovery.run validate-search path/to/search_result.json
python -m src.contracts.models.repo_discovery.run validate-analysis path/to/analysis_result.json
```

These commands check structure. The [validators](../../contracts/validation/) and stages check consistency across objects and apply policy.

## Execution and visibility

Document each template’s agent, inputs, output contract, evidence requirements and permitted context. Record prompt versions with the run. The [Codex runner](../../runtime/codex_runner.py) handles invocation. Stages validate outputs and decide when to retry or accept them.

Stage 7 [exports tasks to Harbor](../../../docs/stage7_harbor_export.md). Harbor runs the candidate in the public workspace and passes the completed workspace to a separate verifier. Keep reference solutions, grading rubrics and private verifier assets out of candidate prompts.
