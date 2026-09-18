# Agent prompt assets

This directory holds prompt templates for factory agents. Discovery currently provides two templates:

- [`repo_discovery_search.md`](repo_discovery/repo_discovery_search.md) consumes `DiscoverySpec` (0.2) and emits `RepoDiscoverySearchResult` (0.1). Repository reading is limited to `README` and license files; paper metadata pages can supply identity and publication clues.
- [`repo_discovery_analysis.md`](repo_discovery/repo_discovery_analysis.md) consumes the discovery scope, a pinned repository snapshot, and optional search clues, and emits `RepoDiscoveryAnalysis` (0.2). It rechecks snapshot-dependent conclusions at that revision. `RepoManifest` and `RepoAssessment` remain stage-assembled artifacts.

The discovery agent function and stage orchestration remain scaffolds. From the project root, `python -m src.contracts.models.repo_discovery.run` exports all five discovery schemas; `validate-search PATH` and `validate-analysis PATH` on the same module validate JSON structure without invoking an agent. Cross-object consistency and policy checks remain the responsibility of `src/contracts/validation/` and the stages.

Each template should identify its owning agent, required input contracts, expected structured output, evidence requirements, and permitted context. Prompt versions belong in stage and rollout provenance. Candidate-facing prompts must contain only public task information; reference solutions and hidden verifier assets remain evaluator-only.

Runtime invocation adapters belong to `src/runtime/`; the existing Codex adapter is `src/runtime/codex_runner.py`. Stages validate outputs and own retries and acceptance. The evaluated candidate harness remains in `src/agents/candidate_rollouts.py`.
