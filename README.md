# ALE-factory

> **Implementation update (2026-11-03):** The Stage 6 prompt → finder → rubrics chain and parallel environment collection, Stage 7 Harbor export, and separate judge entry point are wired. Current evaluation uses private Stage 5 GT and fixed rubrics; license and verifier-runtime failures remain under repair. Active entry points and status are below; the collapsed historical architecture notes do not define the current contract.

English | [Simplified Chinese](README.zh-CN.md)

**A scalable factory for producing Agent Last Exam (ALE)-style tasks from real research workflows.**

ALE-factory turns papers, research repositories, benchmark data, and professional software environments into long-horizon, executable, and automatically verifiable agent tasks.

> The core idea is not to manufacture isolated questions. It is to translate real expert work into reusable agent environments.

## Source code license

The original ALE-factory source code is available under the [Paper2ALE Research Use License](LICENSE). See [NOTICE](NOTICE) for attribution and third-party notices. For a separate commercial license, contact the project maintainers. Third-party material and separately distributed task packages are governed by the terms that accompany them.

## Motivation

High-quality agent tasks are expensive to write manually. A paper and its accompanying repository already contain much of the expert structure that task authors would otherwise need to create from scratch:

- a problem specification and domain context;
- a method or algorithm;
- an experimental protocol;
- code, configurations, and dependencies;
- datasets or benchmark instances;
- expected tables, figures, metrics, and scientific claims;
- a realistic software workflow.

ALE-factory treats each reproducible research project as a **seed environment**. It identifies and reproduces complete scientific workflows, then constructs a native task for each selected workflow, reusing the repository's existing datasets and test cases with private reference evidence and outcome-based verification.

Commercial or licensed software—such as Gurobi, MOSEK, CPLEX, MATLAB, COMSOL, ANSYS, or professional EDA tools—is especially valuable because it increases professional realism. It is not a strict requirement: open-source stacks can also produce strong tasks when the underlying workflow is executable, multi-step, domain-specific, and verifiable.

## Design principle

ALE-factory uses real scientific reproduction workflows as the source of **full-workflow, long-horizon agent tasks**. A task is not automatically bounded to one milestone, one table, or one isolated code change. Its primary unit is **one reproducible workflow and its complete required milestone dependency graph**, including the branches and integrations required to reach its scientific endpoint.

The current construction path produces **native full-workflow tasks** from successful source reproduction. Translate the entire workflow's milestones into an agent-facing objective and meaningful deliverables, while withholding reference implementation steps and private intermediate answers. The supplied starting workspace must genuinely require the agent to perform the work and must not expose completed results or private reference solutions.

Use the source repository's **existing datasets, benchmark instances, configurations and tests** to cover the selected workflow. One task may include multiple existing cases; cases provide evaluation coverage, not separate long-horizon tasks. Stage 6 freezes public goals, the candidate starting state and private reference rubrics; Stage 7 packages the environment and evaluation materials. The current path does not require hidden-test splitting.

**Variant construction is deferred:** synthetic numerical changes, deliberate code/component deletion and bug injection are outside the current Stage 6 scope. The initial focus is to turn successfully reproduced workflows and their existing cases into executable tasks.

**Long-horizon is a property of interdependent decisions, not just long runtime or a high milestone count.** The initial task should require planning, implementation, debugging, integration, experimental execution, and recovery across genuine producer–consumer dependencies. Preserve dependency branches as a DAG; do not invent sequential dependencies for unrelated operations.

## Current implementation

Current working branch: [`verifier`](https://github.com/ruihuabunny/ALE-factory/tree/verifier).

The active evaluation path uses the selected Stage 5 final reproduction results as private reference GT. Stage 6 freezes the public task and private rubrics; Stage 7 exports them to Harbor; Stage 8 runs a candidate and invokes the judge in a separate verifier environment. Stage 9 remains the difficulty and quality filtering target.

| Component | Implemented behavior | Entry point or output |
|---|---|---|
| Stage 6 agent chain | Task prompt writing → reproduction-result finder → rubrics writing | [task_construction.py](src/agents/task_construction.py), [eval_construction.py](src/stages/task_construction/eval/eval_construction.py) |
| Environment collection | Runs alongside the serial chain when `env_inspection_path` is supplied; reads inline inspection/build context and returns file contents without building an image or checking licenses | [collect_harbor_environment.py](src/stages/task_construction/collect_harbor_environment.py) |
| Taskspace outputs | Saves agent records, public `candidate/TASK.md`, private `verifier/find_reproduction_results.json` and `verifier/judge_rubrics.json`; writes proposed environment files and merges the TOML environment table | `taskspaces/<workflow_id>/<task_id>/construction_manifest.json` |
| Agent runtime logs | The stage supplies the run directory; the shared runner creates a codex-… directory per agent call for prompts, events, stderr, metadata and returned results | `calls/<agent>/codex-…/` under manifest.run_dir, normally in the source repository’s `runs/` tree |
| Stage 6 batch | Processes YAML inputs sequentially, retaining per-task results and failures | [batch.py](src/stages/task_construction/batch.py), [task_construction.yaml](configs/osqp/task_construction.yaml) |
| Stage 7 export | Packages constructed taskspaces with collected environments as Linux, single-step Dockerfile tasks for Harbor 0.25.0 | [harbor_export/batch.py](src/stages/harbor_export/batch.py), [export guide](docs/stage7_harbor_export.md) |
| Candidate and verifier separation | Exposes only the public starting workspace to the candidate; transfers final `/workspace/candidate` artifacts to a separate verifier holding private reference files | [package.py](src/stages/harbor_export/package.py) |
| License paths and verifier preflight | Includes project-specific Dockerfile ENV requirements, shared verifier policy and a model-free probe; the optional batch wrapper probes before calling Harbor | [environment prompt](src/agents/prompts/task_construction/collect_env_requirement_as_harbor.md), [verifier_runtime.py](src/stages/harbor_export/verifier_runtime.py) |
| Judge and scoring | Judge returns criterion verdicts, observations and evidence; Python checks coverage, recomputes tolerance comparisons and aggregates fixed rubric weights and protocol penalties | [verifier.py](src/stages/harbor_export/verifier.py), [scoring.py](src/stages/harbor_export/scoring.py) |

Candidate repositories start from independent copies of the original Discovery snapshots. Stage 5 reproduction code, results and private GT stay in the reference material. Each candidate repo uses `reproduction/` as the result entry point; source changes and outputs elsewhere remain inspectable. Current construction does not require hidden-case splitting, synthetic variants, a dedicated hard-verifier contract or a fixed numerical submission interface.

The environment result's `environment_config` is **TOML text**, not an arbitrary JSON object. The following paths are relative to `<taskspaces_root>/<workflow_id>/<task_id>/`: the stage writes `files` under `environment/`, saves a returned-result copy at `records/construction/<invocation_id>/environment/agent_result.json`, and records artifact paths in the manifest. These are taskspace outputs and construction receipts; Stage 7 packages the listed recipes into the candidate image build context. A collected environment recipe is not proof of a successful image build or usable solver license.

Agent runtime logs are stored separately under the stage's `run_dir`, not the taskspace output directory. A direct single-task call defaults to `<project>/runs/task_construction/<workflow_id>/<task_id>/<invocation_id>/`; an unoverridden batch job uses `<output_root>/batch-…/job-0001/run/`, with output_root defaulting to `<project>/runs/task_construction/`. Each call creates a `codex-…/` directory under `calls/task_prompt`, `calls/finder`, `calls/rubrics` or `calls/environment`, containing `prompt.txt`, `output_schema.json`, `events.jsonl`, `stderr.log`, runtime metadata `run.json` and, on success, `result.json`. Use the manifest's `run_dir` for the actual root; a taskspace file also named `run.json` is a construction receipt.

## Running Stage 6 and Harbor export

Run from the repository root with the relevant Python environments and private base images prepared. Each paper has seven stage YAMLs in `configs/<paper>/`, from `repo_discovery.yaml` through `harbor_export.yaml`. Its `_presets/` directory contains the Stage 1–5 entry point and any paper-specific budgets or retry presets. Shared policies and multi-paper presets live in `configs/_shared/`.

For a new run, bind the selected Stage 4/5 artifacts in the paper's `task_construction.yaml`, then list the resulting construction manifests in its `harbor_export.yaml`. Some paper configs retain bindings to existing runs. Relative paths resolve from the repository root and depend on the corresponding run artifacts and sibling `ALE-factory-workspaces` directory.

```bash
python scripts/manual_checks/manual_check_first_five_stages.py --config configs/osqp/_presets/first_five_stages.yaml --check-only
python -m src.stages.task_construction.batch --config configs/osqp/task_construction.yaml
uv venv --python 3.12 .venv-harbor
uv pip install --python .venv-harbor/bin/python -r requirements-harbor.txt
.venv-harbor/bin/python -m src.stages.harbor_export.batch --config configs/osqp/harbor_export.yaml
```

The exporter writes `batch.json`, `tasks/` and, when at least one task exports successfully, `rollout_job.yaml` and `run_rollout.sh`. It does not build images, initialize solver licenses or call a model. For the printed job path, inspect the resolved configuration and run a dry run first:

```bash
JOB='/replace/with/printed/batch-xxxx/rollout_job.yaml'
.venv-harbor/bin/harbor run -c "$JOB" --print-config
.venv-harbor/bin/harbor run -c "$JOB" --dry-run
```

Formal evaluation uses the current Harbor task/job integration. Once authentication and the environment are prepared, run `.venv-harbor/bin/harbor run -c "$JOB"`. The model-free verifier_runtime probe can be run first; the exporter-generated `<batch>/run_rollout.sh` is an optional probe-then-Harbor wrapper. The probe does not validate solver licenses; the internal pre-judge check writes `sandbox_preflight.log`. See the [export guide](docs/stage7_harbor_export.md) for existing-task updates, regrading and AppArmor configuration.

The repository-root [`run_candidate_rollout.sh`](run_candidate_rollout.sh) is an earlier candidate rollout smoke test: it copies public candidate inputs and runs Codex directly through sbx, without the full Harbor batch, artifact-transfer and separate-verifier scoring workflow. Successful smoke execution is confirmed, with less automation and isolation than the current Harbor integration; do not confuse its identity or execution status with the generated `<batch>/run_rollout.sh`. Smoke logs default to `ALE-factory-workspaces/rollouts/rollout-…/`, separate from Stage 6 runs and Harbor trial logs.

The current example sets rollout to `openai/gpt-6.1-sol` with `max` effort and judge to `gpt-6.1-sol` with `high` effort. Candidate authentication, verifier authentication and solver licensing are separate configuration concerns. The optional `ALE_JUDGE_AUTH_B64` supplies verifier-only Codex authentication; it does not configure candidate login or solver licenses. Never commit its value. See the [export guide](docs/stage7_harbor_export.md) for actual trial startup and reference attachments.

A valid evaluation writes `judge_result.json`, `score_breakdown.json`, `evaluation_status.json` and `reward.json` in the trial's verifier logs. Candidate failure may produce a valid zero score; an evaluation error or unassessable result must not be reported as a candidate zero. Numerical comparisons are checked in code; the scientific verdict still follows the fixed rubric's evaluation instructions.

## Current status

As of 2026-11-03, the earlier candidate rollout smoke test has passed. The current OSQP Harbor path has export, configuration inspection, dry-run and real-trial startup records. Track these paths separately: a complete Harbor `scored` status with a valid reward remains unconfirmed in the available records; smoke success is not formal evaluation success.

The `verifier` branch already includes the project-specific Gurobi/MOSEK license-path configuration, shared verifier runtime policy, preflight checks and `run_rollout.sh`; do not reapply the earlier two patches. These Harbor implementation updates and successful execution of the earlier smoke test are separate states; verify existing-export updates, actual Harbor scoring and new-server compatibility individually. Read-only judging that requires output files or scientific reruns still needs an explicit execution design.

Next steps are to confirm final scientific scoring evidence on one task, resolve any remaining license or evaluation issues, preserve valid results, and then expand the task pool. Server migration must include the selected workspaces, taskspaces, private reference artifacts and run records, with host paths reviewed; cloning the source repository alone does not migrate an experiment.

## Historical architecture reference

<details>
<summary>Expand earlier architecture notes and module catalog</summary>

> The following preserves earlier designs, module inventories and implementation snapshots, including superseded hidden-case and hard-verifier plans and old pending-work descriptions. The active status above and actual source define current behavior; these historical notes are not current execution requirements.

## Repository structure

The current branch implements the repo discovery Codex runner, GitHub client, typed models, configuration loading, and schema export; most stages and agents remain scaffolds. Paper matching is now part of discovery. The following catalog retains existing source paths while mapping their responsibilities to the nine-stage target design. It is not a fresh implementation audit. Diagram arrows describe intended calls and artifact flow, not an operational end-to-end pipeline.

### Implementation transition

This change is a **target architecture update**, not an assertion that code migration has already occurred. Until implementation is explicitly refactored, legacy folders, files and schema names such as `src/stages/task_mining/`, `src/stages/reference_reproduction/`, `src/agents/task_mining.py`, `src/agents/reference_reproduction.py`, `schemas/task_mining/`, and `schemas/reference_reproduction/` may remain in the repository. They are documented here as **existing legacy scaffolds / future migration targets**. Their current code is not an implementation of the merged Stage 6.

### Code module relationships

```mermaid
flowchart TD
    C["src/cli.py"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    S --> A["src/agents/"]
    S --> B["src/sandbox/"]
    S --> E["src/exporters/"]
    S --> I["src/integrations/"]
    A --> I
    A --> R["src/runtime/"]
    V --> B
```

`src/runtime/` is the shared execution adapter layer for stage agents, responsible for invoking Codex, Claude Code, and tools or services through MCP. `src/agents/` assembles task context, prompts, and expected outputs; `src/runtime/` manages backend invocation, timeouts, logs, failure states, and returned results; `src/integrations/` provides external-resource interfaces such as GitHub and papers; `src/pipeline/` orchestrates multiple stages.

The current branch implements `src/runtime/codex_runner.py`: it invokes `codex exec` as a subprocess, supplies the prompt, workspace, and output schema, saves event logs, stderr, run metadata, and final JSON, and supports timeout cleanup and an optional output-validation callback. This implementation uses the Codex CLI; Claude Code and direct MCP adapters are future extensions of this layer. The repo discovery agent and stage remain scaffolds, so the diagram's call paths are not yet connected end to end.

### Contract and artifact flow

```mermaid
flowchart TD
    CFG["configs/"] --> L["src/config/"]
    L --> P["src/pipeline/"]
    P --> S["src/stages/"]
    C["src/contracts/models/"] -.-> S
    C -.-> L
    C --> J["schemas/"]
    S --> ST["src/storage/"]
    S --> E["src/exporters/"]
    ST --> O["outputs/"]
    E --> O
```

### Current implementation and remaining work

The workflow now has **9 production stages**. Paper identification and repository–paper matching belong to `repo_discovery`; `RepoManifest` already models structured paper identities, relationships, and evidence. There is no independent paper-linking stage or planned standalone `PaperManifest` output. License approval remains stage 2.

| Component | Current implementation | Remaining work |
|---|---|---|
| `src/config/config_loader.py` | `read_yaml(...)` reads a mapping; `load_discovery_spec(...)` validates `DiscoverySpec`; the example uses version 0.2 and an integer year list | Stage orchestration remains unconnected |
| `src/contracts/models/repo_discovery/` | Shared types, six search models, and analysis of papers/datasets/workflows; stages assemble `RepoManifest` and `RepoAssessment` | Connect agents, stages, and cross-object semantic checks |
| `src/contracts/models/repo_discovery/run.py` and `models/cli.py` | Discovery owns its five-model registry and exporter; the global CLI dispatches to registered stage exporters | Implement and register exporters for other stages as their models become available |
| `src/integrations/github.py` | `GitHubClient.get_repository(...)`, `resolve_commit(...)`, and `download_snapshot(...)` retrieve metadata, a full commit SHA, and a `.tar.gz` archive | Repository search and snapshot extraction/inspection are not implemented by this client |
| `src/runtime/codex_runner.py` | Runs one Codex CLI invocation with timeout handling, logs, final-JSON parsing, and an optional validation callback | Connect it to the discovery agent; Claude Code and direct MCP adapters remain future work |
| `src/agents/repo_discovery.py` and its prompts | `search_repository()` and `analyze_repository(...)` are scaffolds; search and analysis prompts specify their own contracts and reading boundaries | Both function bodies are `...`; actual agent execution remains unconnected |
| `src/stages/` and `src/pipeline/` | Existing stage modules include separate legacy task-mining and reference-reproduction paths | Migrate the two legacy task-construction scaffolds into the planned Stage 6; complete orchestration and end-to-end validation |
| `src/contracts/validation/` | Offline regression tests cover discovery contracts, schema export, and JSON structure validation | Cross-object semantic checks and stage-boundary validation remain unimplemented |

`DiscoverySpec.venues` is required and non-empty; `publication_years` is an integer list, as already used in the version "0.2" example YAML. Venue and year constraints jointly apply to one publication version of one paper; hints alone cannot establish a match. Empty years impose no year restriction; empty subjects impose no explicit topic restriction:

```yaml
publication_years: [2020, 2021, 2022, 2023, 2024, 2025]
```

The independent paper-linking agent, stage, contract module, and output directory have been removed. `schemas/paper_linking/paper_manifest.schema.json` remains an **obsolete empty placeholder**, not an active stage. Some source scaffold docstrings and other documentation still use historical paths and stage numbers; this README defines the updated target workflow.

### File and directory reference

| File / directory | Purpose |
|---|---|
| [.gitignore](.gitignore) | Git exclusions for the root virtual environment, `__pycache__/`, and Python bytecode |
| [README.md](README.md) | English project design, structure diagrams, and file reference |
| [README.zh-CN.md](README.zh-CN.md) | Chinese project design, structure diagrams, and file reference |
| [configs/](configs/) | Paper-specific experiment configurations and shared policies |
| [requirement.lock](requirement.lock) | Pinned dependencies from a Python 3.12 environment, including pydantic, PyYAML, httpx, tenacity, and typer |
| [outputs/](outputs/) | Artifact-type directories reserved for production outputs |
| [schemas/](schemas/) | Stage-grouped exchange schemas: discovery files can be generated on demand; other stages have placeholders |
| [src/](src/) | Python package scaffolds and source architecture documentation |
| [task_examples/](task_examples/) | Reserved location for small, curated runnable task examples |
| [tests/](tests/) | Reserved for later pipeline and evaluation checks; discovery contract checks live in `src/contracts/validation/` |

<details>
<summary>Entry points, documentation, and source packages</summary>

| File / directory | Purpose |
|---|---|
| [src/README.md](src/README.md) | Source architecture guide and module reference; its historical stage numbering awaits a separate documentation migration |
| [src/__init__.py](src/__init__.py) | Declare the src package purpose: python package scaffolds and source architecture documentation; no runtime exports |
| [src/agents/](src/agents/) | Semantic analysis agents and the evaluated-agent adapter |
| [src/cli.py](src/cli.py) | provide the command-line entry point for ALE factory runs. |
| [src/config/](src/config/) | Configuration loading and typed input construction |
| [src/config/config_loader.py](src/config/config_loader.py) | Read YAML and validate it with `DiscoverySpec.model_validate(...)` |
| [src/contracts/](src/contracts/) | Authoritative model descriptions, shared records, and contract utilities |
| [src/exporters/](src/exporters/) | Accepted-task export and consumer-format adapters |
| [src/integrations/](src/integrations/) | Repository, paper, and model-service interfaces |
| [src/pipeline/](src/pipeline/) | Stage dependency declarations, scheduling, and recovery |
| [src/runtime/](src/runtime/) | Shared execution adapters for Codex, Claude Code, and MCP calls; the Codex CLI runner is currently implemented |
| [src/sandbox/](src/sandbox/) | Environment building, initial workspaces, isolated execution, and budgets |
| [src/stages/](src/stages/) | Stage modules and legacy scaffolds for the nine-stage target architecture |
| [src/storage/](src/storage/) | Artifact storage and versioned execution/dependency indexes |

</details>

<details>
<summary>agents: semantic agents, evaluated adapter, and prompts</summary>

| File / directory | Purpose |
|---|---|
| [src/agents/__init__.py](src/agents/__init__.py) | Declare the src/agents package purpose: semantic analysis agents and the evaluated-agent adapter; no runtime exports |
| [src/agents/candidate_rollouts.py](src/agents/candidate_rollouts.py) | Connect the selected evaluated agent to a versioned harness so repeated, isolated task attempts provide comparable empirical difficulty evidence. |
| [src/agents/difficulty_quality_filtering.py](src/agents/difficulty_quality_filtering.py) | Explain rollout failures and recommend evidence-based task revisions while distinguishing genuine difficulty from broken or underspecified tasks. |
| [src/agents/license_decision.py](src/agents/license_decision.py) | Empty placeholder; license admission rules remain owned by the license-gate stage |
| [src/agents/prompts/](src/agents/prompts/) | Agent prompt templates, including discovery search and analysis |
| [src/agents/prompts/README.md](src/agents/prompts/README.md) | Prompt versioning, input/output contracts, and context-visibility guidelines |
| [src/agents/prompts/repo_discovery/repo_discovery_search.md](src/agents/prompts/repo_discovery/repo_discovery_search.md) | Search prompt for `RepoDiscoverySearchResult` (0.1): README/license files and paper metadata only |
| [src/agents/prompts/repo_discovery/repo_discovery_analysis.md](src/agents/prompts/repo_discovery/repo_discovery_analysis.md) | Analysis prompt for `RepoDiscoveryAnalysis` (0.2): rechecks search clues at the pinned snapshot |
| [src/agents/quality_suitability_triage.py](src/agents/quality_suitability_triage.py) | Assess a repository-paper pair as a source of executable, meaningful, affordable, and automatically verifiable agent tasks. |
| [src/agents/reference_reproduction.py](src/agents/reference_reproduction.py) | Legacy scaffold / future Stage 6 migration target. Demonstrate that each proposed task is solvable in its fixed environment and produce private scientific reference results from an actual successful run. |
| [src/agents/repo_discovery.py](src/agents/repo_discovery.py) | Discovery agent entry with unimplemented `search_repository()` and `analyze_repository(...)` functions |
| [src/agents/repo_env_building.py](src/agents/repo_env_building.py) | Help construct the source environment and diagnose failures in the selected original experiment while retaining fixed dependencies and resource assumptions. |
| [src/agents/reproducibility_analysis.py](src/agents/reproducibility_analysis.py) | Identify worthwhile, bounded scientific results that can plausibly be reproduced from a repository and its corresponding paper. |
| [src/agents/task_mining.py](src/agents/task_mining.py) | Legacy scaffold / future Stage 6 migration target. Planned responsibility: construct complete-workflow tasks with explicit deliverables, dependencies, and scientific success conditions. |

</details>

<details>
<summary>contracts: data models and validation utilities</summary>

| File / directory | Purpose |
|---|---|
| [src/contracts/__init__.py](src/contracts/__init__.py) | Empty contracts package initializer; no runtime exports |
| [src/contracts/models/](src/contracts/models/) | Authoritative Pydantic models and model scaffolds for other stages |
| [src/contracts/models/__init__.py](src/contracts/models/__init__.py) | Model package documentation; no runtime exports |
| [src/contracts/models/candidate_rollouts.py](src/contracts/models/candidate_rollouts.py) | Specify the planned RolloutResult for one measured execution of the target candidate agent in an isolated task environment. |
| [src/contracts/models/common.py](src/contracts/models/common.py) | Scaffold for shared types across stages; discovery uses its own `repo_discovery/common.py` |
| [src/contracts/models/difficulty_quality_filtering.py](src/contracts/models/difficulty_quality_filtering.py) | Specify the planned DifficultyReport measuring empirical difficulty for a particular target agent and deciding whether to accept, revise, or reject a task after diagnosing evaluation failures. |
| [src/contracts/models/license_decision.py](src/contracts/models/license_decision.py) | Specify the planned LicenseDecision used to enforce the commercial-use gate for source code, data, models, and generated artifacts. |
| [src/contracts/models/quality_suitability_triage.py](src/contracts/models/quality_suitability_triage.py) | Specify the planned SuitabilityReport, keeping research quality separate from suitability for producing executable, verifiable ALE tasks. |
| [src/contracts/models/reference_reproduction.py](src/contracts/models/reference_reproduction.py) | Legacy scaffold / future Stage 6 migration target. Specify the planned ReferenceResult establishing at least one successful execution of a task under its pinned environment and acceptance criteria. |
| [src/contracts/models/repo_discovery/](src/contracts/models/repo_discovery/) | Discovery contracts package with explicit public exports |
| [src/contracts/models/repo_discovery/README.md](src/contracts/models/repo_discovery/README.md) | Explain the five schemas, their producers and consumers, and export/validation commands |
| [src/contracts/models/repo_discovery/common.py](src/contracts/models/repo_discovery/common.py) | Single definitions of the base model, DiscoverySpec, evidence, paper identity, statuses, and ProbeResult |
| [src/contracts/models/repo_discovery/repo_discovery_search.py](src/contracts/models/repo_discovery/repo_discovery_search.py) | Six search models with independently versioned 0.1 output |
| [src/contracts/models/repo_discovery/repo_discovery_analysis.py](src/contracts/models/repo_discovery/repo_discovery_analysis.py) | Analysis output and nested models; stage-assembled manifest and assessment |
| [src/contracts/models/repo_discovery/run.py](src/contracts/models/repo_discovery/run.py) | Own the discovery model-to-filename registry, independently export five schemas, and validate search/analysis JSON structure |
| [src/contracts/models/repo_env_building.py](src/contracts/models/repo_env_building.py) | Specify EnvironmentManifest for the source environment and SourceBaselineResult for the selected original experiment's successful scientific reproduction. |
| [src/contracts/models/reports.py](src/contracts/models/reports.py) | Specify the planned FactoryReport summarizing stage outcomes, source acceptance, task production, evaluation quality, and execution cost. This module describes a report artifact; it does not execute the pipeline. |
| [src/contracts/models/reproducibility_analysis.py](src/contracts/models/reproducibility_analysis.py) | Specify the planned ReproductionPlan connecting meaningful scientific targets to concrete execution steps and observable acceptance criteria. |
| [src/contracts/models/cli.py](src/contracts/models/cli.py) | Export schemas for all registered stages by calling their own exporters; currently registers discovery |
| [src/contracts/models/task_mining.py](src/contracts/models/task_mining.py) | Legacy scaffold / future Stage 6 migration target. Planned responsibility: TaskSpec and TaskGraph for complete-workflow tasks, and TaskWorkspaceManifest for each task's pre-solution initial state. |
| [src/contracts/models/task_packaging.py](src/contracts/models/task_packaging.py) | Specify the planned ALEInstance: a versioned, executable candidate environment, task, and verifier bundle with separate public and private resources; final admission follows rollout and quality review. |
| [src/contracts/validation/](src/contracts/validation/) | Contract regression tests; cross-field and cross-artifact semantic validation remains unimplemented |
| [src/contracts/validation/__init__.py](src/contracts/validation/__init__.py) | Empty validation package initializer |
| [src/contracts/validation/test_repo_discovery_contracts.py](src/contracts/validation/test_repo_discovery_contracts.py) | Offline tests for public exports, shared types, configuration loading, schema export, and structural validation CLI |
| [src/contracts/validation/test_schema_exports.py](src/contracts/validation/test_schema_exports.py) | Standalone discovery package export, global CLI, multiple-stage dispatch, default paths, and error handling |

</details>

<details>
<summary>stages: target responsibilities and legacy substeps</summary>

| File / directory | Purpose |
|---|---|
| [src/stages/__init__.py](src/stages/__init__.py) | Declare the src/stages package purpose: stage modules and legacy scaffolds; source docstrings may retain historical numbering; no runtime exports |
| [src/stages/candidate_rollouts/](src/stages/candidate_rollouts/) | Stage 8: run isolated evaluated-agent attempts and collect scores |
| [src/stages/candidate_rollouts/__init__.py](src/stages/candidate_rollouts/__init__.py) | Declare the src/stages/candidate_rollouts package purpose: stage 8: run isolated evaluated-agent attempts and collect scores; no runtime exports |
| [src/stages/candidate_rollouts/run_rollouts.py](src/stages/candidate_rollouts/run_rollouts.py) | measure target-agent performance through isolated trials (stage 8). |
| [src/stages/difficulty_quality_filtering/](src/stages/difficulty_quality_filtering/) | Stage 9: apply empirical difficulty and quality gates |
| [src/stages/difficulty_quality_filtering/__init__.py](src/stages/difficulty_quality_filtering/__init__.py) | Declare the src/stages/difficulty_quality_filtering package purpose: stage 9: apply empirical difficulty and quality gates; no runtime exports |
| [src/stages/difficulty_quality_filtering/filter_difficulty_quality.py](src/stages/difficulty_quality_filtering/filter_difficulty_quality.py) | decide whether a task meets empirical difficulty and quality (stage 9). |
| [src/stages/license_gate/](src/stages/license_gate/) | Stage 2: apply source and resource license admission rules |
| [src/stages/license_gate/__init__.py](src/stages/license_gate/__init__.py) | Declare the src/stages/license_gate package purpose: stage 2: apply source and resource license admission rules; no runtime exports |
| [src/stages/license_gate/hard_license_gate.py](src/stages/license_gate/hard_license_gate.py) | enforce source license eligibility before further processing (stage 2). |
| [src/stages/quality_suitability_triage/](src/stages/quality_suitability_triage/) | Stage 3: assess research quality and task-production suitability separately |
| [src/stages/quality_suitability_triage/__init__.py](src/stages/quality_suitability_triage/__init__.py) | Declare the src/stages/quality_suitability_triage package purpose: stage 3: assess research quality and task-production suitability separately; no runtime exports |
| [src/stages/quality_suitability_triage/check_quality_suitability.py](src/stages/quality_suitability_triage/check_quality_suitability.py) | assess research quality and ALE suitability separately (stage 3). |
| [src/stages/reference_reproduction/](src/stages/reference_reproduction/) | Legacy scaffold / future Stage 6 migration target. Stage 6: find and replay a valid solution for each task where needed |
| [src/stages/reference_reproduction/__init__.py](src/stages/reference_reproduction/__init__.py) | Legacy scaffold / future Stage 6 migration target. Declare the src/stages/reference_reproduction package purpose: stage 6: find and replay a valid solution for each task where needed; no runtime exports |
| [src/stages/reference_reproduction/ref_reproduction_trajectory.py](src/stages/reference_reproduction/ref_reproduction_trajectory.py) | Legacy scaffold / future Stage 6 migration target. produce a successful trusted solution and private evidence (stage 6). |
| [src/stages/repo_discovery/](src/stages/repo_discovery/) | Stage 1: repository discovery, version pinning, and paper matching; execution remains unimplemented |
| [src/stages/repo_discovery/__init__.py](src/stages/repo_discovery/__init__.py) | Discovery stage scaffold documentation identifying `RepoManifest` and `RepoAssessment` outputs; no runtime exports |
| [src/stages/repo_discovery/discover.py](src/stages/repo_discovery/discover.py) | Planned search, collection, analysis, paper matching, manifest assembly, and admission assessment; currently a goal scaffold |
| [src/stages/repo_env_building/](src/stages/repo_env_building/) | Stage 5: build source environments and validate original baselines |
| [src/stages/repo_env_building/__init__.py](src/stages/repo_env_building/__init__.py) | Declare the src/stages/repo_env_building package purpose: stage 5: build source environments and validate original baselines; no runtime exports |
| [src/stages/repo_env_building/build_repo_env.py](src/stages/repo_env_building/build_repo_env.py) | build the source environment and validate its selected baseline (stage 5). |
| [src/stages/repo_env_building/run_source_baseline.py](src/stages/repo_env_building/run_source_baseline.py) | Reproduce the selected original experiment as a substep of stage 5. |
| [src/stages/reproducibility_analysis/](src/stages/reproducibility_analysis/) | Stage 4: plan bounded scientific reproduction targets |
| [src/stages/reproducibility_analysis/__init__.py](src/stages/reproducibility_analysis/__init__.py) | Declare the src/stages/reproducibility_analysis package purpose: stage 4: plan bounded scientific reproduction targets; no runtime exports |
| [src/stages/reproducibility_analysis/reproducibility_analysis.py](src/stages/reproducibility_analysis/reproducibility_analysis.py) | select bounded reproduction targets and plan their execution (stage 4). |
| [src/stages/task_mining/](src/stages/task_mining/) | Legacy scaffold / future Stage 6 migration target. Stage 6: construct full-workflow tasks and materialize their initial workspaces |
| [src/stages/task_mining/__init__.py](src/stages/task_mining/__init__.py) | Legacy scaffold / future Stage 6 migration target. Declare the src/stages/task_mining package purpose: stage 6: construct full-workflow tasks and materialize their initial workspaces; no runtime exports |
| [src/stages/task_mining/build_task_workspace.py](src/stages/task_mining/build_task_workspace.py) | Legacy scaffold / future Stage 6 migration target. Turn an admitted task proposal into a materialized initial workspace within stage 6. |
| [src/stages/task_mining/propose_tasks.py](src/stages/task_mining/propose_tasks.py) | Legacy scaffold / future Stage 6 migration target. propose bounded ALE tasks and materialize their initial states (stage 6). |
| [src/stages/task_packaging/](src/stages/task_packaging/) | Stage 7: package validated candidate tasks for rollout with separate public and private assets |
| [src/stages/task_packaging/__init__.py](src/stages/task_packaging/__init__.py) | Declare the src/stages/task_packaging package purpose: stage 7: package validated candidate tasks for rollout with separate public and private assets; no runtime exports |
| [src/stages/task_packaging/package_instance.py](src/stages/task_packaging/package_instance.py) | assemble validated candidate tasks into versioned executable ALE instances (stage 7). |

</details>

<details>
<summary>Infrastructure: pipeline, runtime, integrations, sandbox, verification, storage, exporters</summary>

| File / directory | Purpose |
|---|---|
| [src/exporters/__init__.py](src/exporters/__init__.py) | Declare the src/exporters package purpose: accepted-task export and consumer-format adapters; no runtime exports |
| [src/exporters/ale.py](src/exporters/ale.py) | Adapt accepted factory instances to a supplied downstream ALE delivery contract. |
| [src/exporters/internal.py](src/exporters/internal.py) | Export accepted ALEInstance artifacts in the factory's versioned internal format. |
| [src/integrations/__init__.py](src/integrations/__init__.py) | Declare the src/integrations package purpose: repository, paper, and model-service interfaces; no runtime exports |
| [src/integrations/github.py](src/integrations/github.py) | Implemented repository metadata, commit resolution, and source-archive download interfaces |
| [src/integrations/model_client.py](src/integrations/model_client.py) | Provide a shared model-call boundary for the factory's semantic agents. |
| [src/integrations/papers.py](src/integrations/papers.py) | Scaffold for paper metadata and material retrieval, now intended for discovery; old linking-stage comments remain |
| [src/pipeline/__init__.py](src/pipeline/__init__.py) | Declare the src/pipeline package purpose: stage dependency declarations, scheduling, and recovery; no runtime exports |
| [src/pipeline/runner.py](src/pipeline/runner.py) | Orchestrate source preparation, task production, and independent task evaluation. |
| [src/pipeline/stages.py](src/pipeline/stages.py) | Scaffold for stage dependencies, inputs/outputs, and retry policy; its docstring still uses the old 12-stage numbering and needs the 9-stage mapping below |
| [src/pipeline/state.py](src/pipeline/state.py) | Track stage attempts and determine what must rerun after failures or revisions. |
| [src/runtime/codex_runner.py](src/runtime/codex_runner.py) | Run one Codex CLI task with timeout handling and logs; return the final JSON path or raise an error carrying the log location; support an optional output-validation callback |
| [src/runtime/__init__.py](src/runtime/__init__.py) | Empty runtime package initializer |
| [src/sandbox/__init__.py](src/sandbox/__init__.py) | Declare the src/sandbox package purpose: environment building, initial workspaces, isolated execution, and budgets; no runtime exports |
| [src/sandbox/builder.py](src/sandbox/builder.py) | Build reproducible source and task environments from explicit specifications. |
| [src/sandbox/resources.py](src/sandbox/resources.py) | Translate configured execution budgets and access policies into sandbox limits. |
| [src/sandbox/runner.py](src/sandbox/runner.py) | Execute bounded commands in isolated source, reference, candidate, or verifier contexts. |
| [src/sandbox/workspace.py](src/sandbox/workspace.py) | Materialize and restore the exact initial workspace for a task revision. |
| [src/storage/__init__.py](src/storage/__init__.py) | Declare the src/storage package purpose: artifact storage and versioned execution/dependency indexes; no runtime exports |
| [src/storage/artifacts.py](src/storage/artifacts.py) | Store and retrieve versioned production artifacts with explicit visibility boundaries. |
| [src/storage/registry.py](src/storage/registry.py) | Persist source, task, artifact, and execution identities for resumable production. |

</details>

<details>
<summary>configs: four configuration files</summary>

| File / directory | Purpose |
|---|---|
| [configs/_shared/budgets.yaml](configs/_shared/budgets.yaml) | Shared resource budget for CPU experiment checks |
| [configs/_shared/models.yaml](configs/_shared/models.yaml) | Empty placeholder for factory and evaluated-agent model/harness settings |
| [configs/_shared/pipeline.yaml](configs/_shared/pipeline.yaml) | Empty placeholder for source selection, enabled stages, and execution policy |
| [configs/osqp/repo_discovery.yaml](configs/osqp/repo_discovery.yaml) | DiscoverySpec 0.2 example: venues, integer publication years, subjects, optional seeds, and candidate limit |

</details>

<details>
<summary>schemas and outputs: each schema, output directory, and placeholder</summary>

The five discovery JSON Schemas can be generated from their models; mappings and commands appear under “One authoritative schema definition” below. The table lists export paths for these generated files, which may be absent until export runs. Other stages remain placeholders. Output directories contain only `.gitkeep`; the table describes intended artifacts. The obsolete paper-linking schema is excluded from active outputs.

| Schema file | Output directory and placeholder | Purpose of the record |
|---|---|---|
| [schemas/task_packaging/ale_instance.schema.json](schemas/task_packaging/ale_instance.schema.json) | [outputs/ale_instance/](outputs/ale_instance/); [outputs/ale_instance/.gitkeep](outputs/ale_instance/.gitkeep) | Reserved output directory for ALEInstance: executable candidate task bundle with separated public and private resources |
| [schemas/difficulty_quality_filtering/difficulty_report.schema.json](schemas/difficulty_quality_filtering/difficulty_report.schema.json) | [outputs/difficulty_report/](outputs/difficulty_report/); [outputs/difficulty_report/.gitkeep](outputs/difficulty_report/.gitkeep) | Reserved output directory for DifficultyReport: valid-rollout statistics and task acceptance decisions |
| [schemas/repo_env_building/environment_manifest.schema.json](schemas/repo_env_building/environment_manifest.schema.json) | [outputs/environment_manifest/](outputs/environment_manifest/); [outputs/environment_manifest/.gitkeep](outputs/environment_manifest/.gitkeep) | Reserved output directory for EnvironmentManifest: pinned environment, dependencies, setup, and resource policy |
| [schemas/license_gate/license_decision.schema.json](schemas/license_gate/license_decision.schema.json) | [outputs/license_decision/](outputs/license_decision/); [outputs/license_decision/.gitkeep](outputs/license_decision/.gitkeep) | Reserved output directory for LicenseDecision: resource-specific admission decisions and obligations |
| [schemas/reference_reproduction/reference_result.schema.json](schemas/reference_reproduction/reference_result.schema.json) | [outputs/reference_result/](outputs/reference_result/); [outputs/reference_result/.gitkeep](outputs/reference_result/.gitkeep) | Legacy scaffold / future Stage 6 migration target. Reserved output directory for ReferenceResult: successful task solution and private replay evidence |
| `schemas/repo_discovery/discovery_spec.schema.json` | Input configuration; no agent output directory | `DiscoverySpec` 0.2 input |
| `schemas/repo_discovery/repo_discovery_search.schema.json` | Search output; no separate output directory yet | `RepoDiscoverySearchResult` 0.1 preliminary clues |
| `schemas/repo_discovery/repo_assessment.schema.json` | Stage output; no separate output directory yet | `RepoAssessment` 0.2 policy decisions |
| `schemas/repo_discovery/repo_discovery_analysis.schema.json` | Agent-analysis output; no separate output directory yet | `RepoDiscoveryAnalysis` schema export; the stage incorporates agent analysis into the manifest |
| `schemas/repo_discovery/repo_manifest.schema.json` | [outputs/repo_manifest/](outputs/repo_manifest/); [outputs/repo_manifest/.gitkeep](outputs/repo_manifest/.gitkeep) | `RepoManifest`: pinned repository identity, analysis, and provenance; includes structured paper identities, relationships, and evidence in analysis |
| [schemas/reproducibility_analysis/reproduction_plan.schema.json](schemas/reproducibility_analysis/reproduction_plan.schema.json) | [outputs/reproduction_plan/](outputs/reproduction_plan/); [outputs/reproduction_plan/.gitkeep](outputs/reproduction_plan/.gitkeep) | Reserved output directory for ReproductionPlan: selected experiments, commands, metrics, and resource assumptions |
| [schemas/candidate_rollouts/rollout_result.schema.json](schemas/candidate_rollouts/rollout_result.schema.json) | [outputs/rollout_result/](outputs/rollout_result/); [outputs/rollout_result/.gitkeep](outputs/rollout_result/.gitkeep) | Reserved output directory for RolloutResult: one candidate attempt, its artifacts, score, failures, and cost |
| [schemas/repo_env_building/source_baseline_result.schema.json](schemas/repo_env_building/source_baseline_result.schema.json) | [outputs/source_baseline_result/](outputs/source_baseline_result/); [outputs/source_baseline_result/.gitkeep](outputs/source_baseline_result/.gitkeep) | Reserved output directory for SourceBaselineResult: original experiment results and scientific acceptance evidence |
| [schemas/quality_suitability_triage/suitability_report.schema.json](schemas/quality_suitability_triage/suitability_report.schema.json) | [outputs/suitability_report/](outputs/suitability_report/); [outputs/suitability_report/.gitkeep](outputs/suitability_report/.gitkeep) | Reserved output directory for SuitabilityReport: separate research-quality and ale-suitability assessments |
| [schemas/task_mining/task_spec.schema.json](schemas/task_mining/task_spec.schema.json) | [outputs/task_spec/](outputs/task_spec/); [outputs/task_spec/.gitkeep](outputs/task_spec/.gitkeep) | Legacy scaffold / future Stage 6 migration target. Reserved output directory for TaskSpec: task objective, public inputs, deliverables, and acceptance criteria |
| [schemas/task_mining/task_workspace_manifest.schema.json](schemas/task_mining/task_workspace_manifest.schema.json) | [outputs/task_workspace_manifest/](outputs/task_workspace_manifest/); [outputs/task_workspace_manifest/.gitkeep](outputs/task_workspace_manifest/.gitkeep) | Legacy scaffold / future Stage 6 migration target. Reserved output directory for TaskWorkspaceManifest: workspace preparation, effective environment, initial state, and reset |

</details>

<details>
<summary>task_examples and contract checks</summary>

| File / directory | Purpose |
|---|---|
| [task_examples/.gitkeep](task_examples/.gitkeep) | Track the empty example directory; no task example is included yet |
| [src/contracts/validation/test_repo_discovery_contracts.py](src/contracts/validation/test_repo_discovery_contracts.py) | Focused checks for imports, configuration, schema export, and search/analysis structural validation |
| [src/contracts/validation/test_schema_exports.py](src/contracts/validation/test_schema_exports.py) | Stage exporter independence and global export orchestration checks |

Run the focused checks from the project root with `.venv/bin/python -m unittest src.contracts.validation.test_repo_discovery_contracts src.contracts.validation.test_schema_exports -v`.

</details>

Use this README's stage table for the target boundaries. [src/README.md](src/README.md), other documentation, and source docstrings may retain historical stage ordering; they are outside this README-only update. The implementation inventory elsewhere in this README is historical and is not a fresh audit of the branch. The discovery package explicitly exports public contract types without execution side effects. Discovery has an example configuration, loader, and focused tests; other configurations and task examples remain placeholders.

## Proposed pipeline

```mermaid
flowchart TD
    A[Repository discovery and paper matching] --> B[License gate]
    B --> C[Quality and suitability triage]
    C --> D[Reproducibility analysis]
    D --> E[Environment building and source baseline]
    E --> F["Long-horizon task and verifier construction"]
    F --> G[Task packaging]
    G --> H[Candidate rollouts]
    H --> I[Difficulty and quality filtering]
```

The planned pipeline now has **9 production stages**. **Stage 6 jointly constructs the long-horizon task, its public submission interface, initial workspace and executable verifier.** Task design and verifier design iterate within the same stage; the public prompt is finalized against their agreed interface and checked evaluation behavior. Stage 7 packages the accepted task/verifier revision, Stage 8 runs candidates, and Stage 9 applies difficulty and quality filtering.

## Agent workflow and typed contracts

The scaling bottleneck is not merely reading papers faster. It is compiling heterogeneous research artifacts into reliable agent environments. ALE-factory therefore treats the production system as a **multi-stage compiler**, not a single monolithic agent that receives a repository URL and improvises until an ALE task appears.

The workflow has **9 planned production stages** with explicit responsibilities:

| Stage | Main responsibility | Planned typed output / evidence |
|---|---|---|
| **1. Repository discovery and paper matching** | Find and pin repositories and papers; verify relationships, scope and prerequisites | `RepoManifest`, `RepoAssessment` |
| **2. License gate** | Enforce usage and redistribution permissions for all required assets | `LicenseDecision` |
| **3. Quality and suitability triage** | Assess research quality separately from downstream task suitability | `SuitabilityReport` |
| **4. Reproducibility analysis** | Identify a complete reproducible scientific workflow and its milestone / sequence dependencies, scope, expected outcomes and evidence gaps | `ReproductionPlan` |
| **5. Environment building and source baseline** | Build per-repository environments and execute the source workflow, capturing successful milestone sequences, artifacts, states and actual results | `EnvironmentManifest`, `SourceBaselineResult` (and existing execution records) |
| **6. Long-Horizon Task and Verifier Construction** | Jointly build a full-workflow task, pre-solution workspace, public submission interface and audited outcome-based verifier; select existing public/hidden cases, reuse applicable Stage 5 references, and revise prompt and evaluation together | `TaskSpec` / `TaskGraph`, `TaskWorkspaceManifest`, `VerifierSpec`, case selection, construction lineage, private reference evidence and verifier audit results |
| **7. Task packaging** | Freeze the accepted public task / initial workspace and private evaluation assets into a versioned candidate bundle | `ALEInstance` |
| **8. Candidate rollouts** | Run independent evaluated-agent attempts from the same frozen initial state; log end-to-end results, budgets and failures | `RolloutResult[]` |
| **9. Difficulty and quality filtering** | Use valid rollouts and verifier/reference evidence to accept, revise or reject a task revision | `DifficultyReport` |

The output names above describe **planned logical responsibilities**. The corresponding current source modules and existing schema versions have not been migrated by this README-only change.

### Repository discovery: search, analysis, and stage assembly

Stage 1 owns candidate search, repository pinning, paper identification, and evidence linking a selected paper version to the repository implementation. `PaperIdentity` records title, DOI/arXiv identifier, URL, version, authors, venue, and year. `CandidatePaper` records identity status, scope matches, and a `RepoPaperRelation` that separates implementation scope, origin, and verification status. These records and their evidence are already part of `RepoManifest.analysis.paper_hints`; unknowns and conflicts remain explicit.

The contracts separate search, analysis, and stage assembly. `RepoDiscoverySearchResult` contains preliminary clues from repository README/license files and paper metadata pages. `RepoDiscoveryAnalysis` analyzes a pinned snapshot and rechecks search claims. `RepoManifest` combines that analysis with deterministic repository identity, collection metadata, and a `DiscoverySpec` snapshot; `RepoAssessment` records repository/workflow checks and a policy-bound decision. Agent/stage orchestration and semantic assessment logic remain to be implemented.

`repo_discovery_search` and `repo_discovery_analysis` are two substeps within stage 1; the production workflow still has 9 stages. Between the two agent calls, the caller is responsible for verifying repository identity, deduplicating candidates, and preparing a pinned snapshot. Search clues provide leads for analysis; they do not establish facts about a different commit.

Known paper metadata and relationship evidence must travel in `RepoManifest` to the license gate, quality triage, and reproducibility analysis. Unknown or conflicting matches retain their evidence and pending checks within discovery; they are not passed to a removed stage. Discovery does not establish license approval, research quality, or successful execution. Stage 2 checks the relevant papers, code, data, weights, and other assets; stage 3 assesses quality and suitability; stage 4 selects and plans the scientific reproduction target.

### Deterministic code first, agents where judgment is needed

Any operation that can be made deterministic should be implemented as a parser, rule, or executable check. Repository metadata, commit SHAs, license files, dependency files, tests, Dockerfiles, paper identifiers, checksums, and benchmark outputs should not be repeatedly reinterpreted by language models.

Agents are most valuable where semantic judgment is unavoidable:

- deciding what a repository and paper actually contribute;
- distinguishing the official implementation from a third-party reproduction;
- separating research quality from ALE suitability;
- selecting meaningful reproduction targets;
- mining realistic task boundaries and task graphs;
- defining full-workflow task boundaries, starting materials and deliverables;
- diagnosing why a reference or candidate execution failed;
- designing verifier logic for domain-specific scientific outcomes.

This division reduces cost and variance while making agent decisions inspectable.

### Stage contract

Every stage consumes validated typed artifacts and emits a new artifact. Agents communicate through these contracts rather than through unstructured summaries. A stage reads all required upstream artifacts, not only the preceding stage's output.

Stage 4's `ReproductionPlan` and Stage 5's environment and source-baseline evidence feed Stage 6 construction of native full-workflow tasks. Each proposed task is materialized as a `TaskWorkspaceManifest` before task-specific feasibility replay. Held-out cases come from the source repository's existing datasets or instances. Applicable Stage 5 reference results may be reused; additional reference runs are needed only where the selected cases or starting state are not covered. Within Stage 6, public input/output and submission conventions are agreed with the verifier before the final prompt is written. Reference validation, verifier auditing and packaging use the same versioned task definition and initial workspace. Stage 7 assembles these validated resources into `ALEInstance`; stage 8 consumes that package, and stage 9 reviews the same package together with its reference evidence and rollout results. The stage table above defines the remaining artifact dependencies.

The schema layout below retains historical module names; it has not been migrated to match the nine-stage target design. `task_mining/`, `reference_reproduction/` and `verifier_building/` retain legacy names; their logical responsibilities now belong to the joint Stage 6. This README-only update does not change schema names or versions. The final legacy `paper_linking/` entry is obsolete and is not a production stage:

```text
schemas/
    repo_discovery/
        discovery_spec.schema.json
        repo_discovery_search.schema.json
        repo_discovery_analysis.schema.json
        repo_manifest.schema.json
        repo_assessment.schema.json
    license_gate/
        license_decision.schema.json
    quality_suitability_triage/
        suitability_report.schema.json
    reproducibility_analysis/
        reproduction_plan.schema.json
    repo_env_building/
        environment_manifest.schema.json
        source_baseline_result.schema.json
    task_mining/
        task_spec.schema.json
        task_workspace_manifest.schema.json
    reference_reproduction/
        reference_result.schema.json
    task_packaging/
        ale_instance.schema.json
    candidate_rollouts/
        rollout_result.schema.json
    difficulty_quality_filtering/
        difficulty_report.schema.json
    paper_linking/
        paper_manifest.schema.json
```

Each stage must:

1. validate all required inputs before execution;
2. emit schema-valid output or a typed failure record;
3. preserve source identifiers and upstream artifact versions;
4. record the agent, prompt, toolchain, and pipeline version used;
5. expose confidence, evidence, and unresolved assumptions where judgment is involved;
6. support independent retries without restarting the entire workflow;
7. stop downstream execution when a mandatory gate fails.

This makes failures local and auditable. A broken environment should be distinguishable from a bad source, an invalid license decision, a weak task specification, a faulty verifier, and a genuinely difficult task.

### Admission policy and evidence by stage

The first production profile admits **CPU-only, fully computational, bounded, automatically verifiable tasks**. This is ALE-factory's initial policy, not a claim about the official ALE benchmark's requirements or domain coverage. Discovery already has some requirement and assessment fields; the complete gates, policy execution, and measured evidence chain below remain to be implemented.

Admission has three scopes: the **source repository**, a **selected experiment or workflow**, and a **generated task revision**. Stages 1, 4, and 9 are the main screening, feasibility-planning, and final difficulty decision points. Stage 2 retains license approval; Stage 5 produces source execution evidence, and Stage 6 jointly constructs the task, interface, reference materials and audited verifier. Stage 7 freezes the candidate package before Stage 8 rollouts. A failure blocks the affected scope and its dependent artifacts, while other usable experiments and sibling tasks may continue.

#### Initial production criteria

| Criterion | Required condition for the initial profile | Information needed to verify it |
|---|---|---|
| Computational execution | The selected workflow can be completed through code in a sandbox, without new physical sampling, instrument operation, wet-lab work, or other manual experimental steps. | Workflow steps; external inputs and how they are obtained; any hardware or human intervention required. |
| CPU-only execution | The selected source experiment, task solution replay, candidate experiment code, and verifier run without a GPU. GPU-optional code elsewhere in the repository does not disqualify an eligible experiment. | CPU entry points and dependency configuration; accelerator requirements; execution logs from the selected CPU environment. |
| Bounded resources | Setup, source baseline, task execution, and verification have explicit resource budgets. CPU-only execution must still fit the production budget. | CPU cores, peak RAM, disk and asset sizes, wall time, timeouts, and measured costs for the applicable phases. |
| Rebuildable environment | Required software runs in the supported Linux container environment with pinned dependencies and a repeatable setup and reset procedure. | OS and architecture, dependency versions, installation commands, image/environment references, setup logs, and reset checks. |
| Available inputs and services | Required data and weights can be acquired and versioned during preparation; task execution and verification need no human login, ad hoc access request, paid API call, or changing live service. | Asset inventory, versions and sizes, access conditions, download/setup steps, and a feasible execution path without live services. |
| Permitted use | Code, papers, data, weights, dependencies, and packaged artifacts satisfy the configured intended-use and distribution policy. | Per-asset provenance and license evidence plus an applicable `LicenseDecision`; a repository license does not approve every external asset. |
| Observable and stable success | A bounded goal, expected artifacts, and executable success criteria exist; repeated evaluation is sufficiently stable. | Metrics, justified numerical tolerances or exact checks, scientific invariants, seeds/repeat policy, verifier checks, and repeat-run results. |
| Demonstrated solvability | The selected workflow has a validated baseline or repair, and the constructed task has reference evidence applicable to its initial state, scientific requirements, and execution limits. Unchanged native tasks may reuse applicable Stage 5 evidence; changed capabilities or requirements require task-specific evidence in Stage 6. | Source failure/repair evidence, `SourceBaselineResult`, initial-state provenance, and task-specific reference evidence where needed. |
| Substantive work and calibrated difficulty | The native full-workflow task requires meaningful expert work and meets the configured difficulty band for the specified target agent. | Public workspace and shortcut checks; required reasoning/implementation/debugging steps; valid rollout counts, successes, failure diagnoses, and cost. |

Physics, chemistry, and biology remain eligible domains: numerical simulation or analysis of supplied experimental data can qualify. A target requiring a new material synthesis or cell-culture experiment does not qualify for this profile. Eligibility follows the selected execution path rather than the field name.

The GPU restriction covers experiment execution and evaluation. Model inference for the factory or candidate agent has a separate budget. Required assets may be prepared once, but their acquisition, rights, size, and preparation cost must be recorded; hidden per-rollout setup costs must not disappear from the budget. A GPU-intensive training repo may yield a CPU inference or algorithm task if that target independently satisfies these conditions. Record the exact reproduced claim, configuration, and scale; validate any reduced-scale result without describing it as full reproduction of the original training experiment.

Resource limits belong in a versioned budget. `configs/_shared/budgets.yaml` provides the shared CPU experiment budget, and paper-specific budgets live in their paper directories. Set limits for the experiment being run.

#### Stage ownership and required evidence

| Stage / artifact | Information the stage must collect or consume | Gate decision and handoff |
|---|---|---|
| 1. `repo_discovery` / `RepoManifest` + `RepoAssessment` | Repository identity and pinned commit; paper identifiers, version, venue/year, supplementary materials, and implementation-relationship evidence; relevant README, code, dependency and license files; available workflows; stated CPU/GPU, physical-experiment, data, service and platform requirements, each with source evidence. | Exclude clearly incompatible candidates at the narrowest supported scope. Preserve unknowns for later verification. This is a static screen, not proof of execution or license approval. |
| 2. `license_gate` / `LicenseDecision` | The relevant asset inventory, per-asset terms, intended use/distribution, and unresolved permissions. | Apply the mandatory license policy. Newly discovered or substituted assets return to this gate; unresolved required permissions block their use. |
| 3. `quality_suitability_triage` / `SuitabilityReport` | Repository and paper evidence, method clarity, workflow relevance, likely verifiability, and obvious feasibility or cost risks. | Rank research quality separately from production suitability. Carry unresolved runtime claims to stage 4; paper reputation is not an empirical difficulty result. |
| 4. `reproducibility_analysis` / `ReproductionPlan` | A selected experiment/workflow ID and exact target; paper-to-code mapping; task-type possibilities; required data and dependencies; ordered commands; expected outputs, metrics and tolerances; seeds; resource estimates; known failures and repair hypotheses; unresolved checks. | Decide whether there is an actionable plan within the profile, a repair investigation, or a confirmed blocker. Attach concrete checks for stage 5. Estimates and README claims remain unverified until execution provides evidence. |
| 5. `repo_env_building` / `EnvironmentManifest` + `SourceBaselineResult` | Stage 4's plan and unresolved checks; actual CPU-only installation, input access, reset/smoke results, bounded source execution, scientific metrics, resource measurements, and failure/repair logs. | Confirm or overturn feasibility using measured evidence. Installation or a smoke test alone cannot pass scientific reproduction. A failed source can enter the bounded repair path below. |
| 6. Long-Horizon Task and Verifier Construction / `TaskSpec`, `TaskGraph`, `TaskWorkspaceManifest`, `VerifierSpec`, private reference and audit evidence | Selected workflow and DAG, pre-solution state, applicable baseline or task-specific replay evidence, existing public/hidden cases, scientific objectives, public submission contract, private comparison criteria, repeatability and valid alternative implementations. | Jointly establish solvability and executable verification. Agree the public interface before finalizing the prompt; validate hidden-case references, run known-good and meaningful faulty controls, and revise task/interface/verifier together. Emit the matching task, workspace, verifier and evidence for packaging. |
| 7. `task_packaging` / `ALEInstance` | Accepted task definition, initial workspace, environment, reference result, verifier, resource boundaries, and their matching versions. | Assemble and freeze an executable candidate package for evaluation. Final difficulty and quality admission remains pending. |
| 8. `candidate_rollouts` / `RolloutResult[]` | Stage 7's packaged `ALEInstance` and fixed task/workspace/environment/verifier versions; model and harness configuration; tool/network policy; trial seeds and limits; outcomes, logs, costs and failure categories. | Produce valid empirical observations. Distinguish infrastructure/verifier failures from valid candidate failures; retain invalid attempts for diagnosis and cost accounting. |
| 9. `difficulty_quality_filtering` / `DifficultyReport` | The evaluated `ALEInstance` revision, current eligibility decisions, source/task reference evidence, verifier health, all rollout outcomes, valid trial count, success rate, failure diagnoses, execution costs, and acceptance policy. | Make final task-level quality and difficulty admission using the matching package and rollout evidence; accept, request revision/revalidation, assign another band or reject for the current pool. |

`DifficultyReport` is the output of stage 9, after task generation and stage 8 rollouts. Any difficulty estimate made during discovery, triage, or reproducibility analysis is provisional. Computational expense and repository complexity do not establish agent difficulty.

#### Reproduction and repair require different evidence

| Task type | Permitted initial state | Required evidence before task release |
|---|---|---|
| Native full-workflow task | A reproducible pre-solution workspace supplies enough information to complete the selected workflow without exposed answers. | Applicable Stage 5 baseline evidence may be reused when the task boundary is unchanged; removing essential capabilities or changing solution requirements requires new task-specific feasibility evidence in Stage 6. Stage 6 also builds and audits the verifier against the same public task and submission interface. |
| Repair / diagnose | The selected initial implementation, configuration, dependency integration, or environment may fail. | A reproducible initial failure, externally specified expected behavior, a validated repair, and a verifier that distinguishes the broken and repaired states. Preserve the broken state for the candidate and the repair as private reference evidence. |
| Experimental extensions / distribution shifts / solver migrations | Deferred from the first production profile. | Independently establish the new scientific ground truth through execution and appropriate evidence before considering admission. |

For a naturally broken source, stage 4 records the failure hypothesis and a bounded repair plan; stage 5 preserves the original failure and validates a repaired baseline. Stage 6 can then construct a full-workflow repair task from the recorded broken snapshot and replay a successful repair from that same snapshot under task limits. The agent environment must still start and provide the tools needed to attempt the repair. If a working outcome cannot be established, keep the candidate pending or reject it; do not publish the unresolved failure as a difficult task.

#### Keep observations, policy, and decisions separate

The table describes information required across the workflow. Discovery already implements part of this model; complete records for other stages, policy computation, and semantic validation remain planned. It does not introduce another production stage.

| Information | Planned contents |
|---|---|
| Subject and lineage | `source_id`, pinned commit, `experiment_id` or workflow ID, `task_id` and `task_revision` when applicable; `scope = repo / experiment / task`. |
| Observed facts | `requires_gpu`, `requires_physical_experiment`, `requires_login_at_runtime`, `requires_live_service_at_runtime`, environment/data requirements, and estimated or measured resource usage. Discovery requirement flags support `true / false / null`, with `null` meaning unknown; absence of a README warning is not evidence of `false`. |
| Evidence | Repository path/URL and revision, paper section, artifact/log/measurement references, collection time, and discovery's `observed / declared / inferred` basis. `observed` means directly observed material, not a successfully executed experiment; measured evidence belongs to later execution artifacts. Keep unresolved assumptions and confidence where relevant. |
| Applied policy | Policy ID/version, allowed execution profile, resource limits, required checks, and target-agent difficulty band. Preserve source facts when the policy changes. |
| Check and decision | Current `ProbeResult.status`: `pass / fail / unknown / not_applicable`. `WorkflowAssessment.decision` and `RepoAssessment.decision`: `proceed / reject / needs_review`, with reasons, evidence, and policy references. Stage 9's final task decision has its own contract. |
| Follow-up | Missing evidence, next check and responsible stage, or a bounded revision/repair request. |
| Evidence freshness | Upstream artifact and environment/verifier versions. Changed inputs invalidate affected decisions and downstream evidence. |

`pass` means an individual check succeeds; `proceed` means a subject can proceed under the current policy. Neither grants release approval. `unknown` and `needs_review` retain unresolved checks and cannot satisfy mandatory gates. `reject` blocks the named subject and its dependent artifacts under the current policy, retaining the reason. Elsewhere in this document, `needs_validation` denotes a conceptual pending state for later workflow stages; it is not a valid enum value in the current discovery contract.

A task that misses the current difficulty band need not invalidate its mother repository. It can be revised or routed to another configured pool, while other experiments and tasks remain independently eligible.

### Source baseline and task reference

Source reproduction and task construction retain different evidence:

| Record | Evidence | Reuse boundary |
|---|---|---|
| Stage 5 `SourceBaselineResult` and execution records | The selected original workflow runs and meets its scientific success conditions | The same source revision, workflow, data, and per-repository environments; usable for a native task only when its starting state and requirements remain covered |
| Stage 6 private construction/reference evidence (legacy `ReferenceResult` scaffold) | A task-specific reconstruction, repair, or replay establishes feasibility from the constructed initial state | One task revision, initial workspace, environment, and execution policy |

Stage 5 owns source reproduction after installation and smoke checks; a smoke check alone does not establish scientific reproduction. Stage 6 owns construction of native full-workflow tasks, including any task-specific reference execution. The selected workflow need not cover every claim in the paper, but the task must retain every required milestone and dependency of that workflow.

A native task may reuse applicable Stage 5 evidence when its task boundary is unchanged. If the initial-state construction removes essential capabilities or changes solution requirements, Stage 6 must obtain new feasibility evidence. Any required task-specific reference replay starts from the same initial state supplied to candidates. Reference-only resources must not be required to execute the resulting solution under the task's tools, network policy, and resource limits.

Reference execution establishes a possible solution. Within Stage 6, verifier building and auditing remain distinct internal responsibilities coordinated with task/interface design; a successful replay alone does not establish verifier validity or empirical difficulty.

### Stage 6 — Long-Horizon Task and Verifier Construction

The [earlier Stage 6 construction plan](docs/stage6_task_construction_plan.md) (Chinese) records snapshot, case-splitting and reference-collection details. Its former Stage 6/7 separation has not been updated; this README defines the merged ownership. The candidate starts from the original Repo Discovery snapshot with selected held-out data removed; the successful Stage 5 repo remains private reference material.

#### Purpose and unit of construction

The central product of Stage 6 is **one task per selected complete workflow**, not one task per milestone. The workflow is the bounded reproducible target selected and executed by Stages 4–5; it need not include every experiment or claim in an entire paper. Its task graph covers **all required milestones and sequences of that workflow**, including necessary dependency branches, intermediate products and final scientific deliverables.

A milestone is normally an **internal node** of the full-workflow task. Single-milestone exercises may exist for debugging or curriculum research, but they are not the primary benchmark instance and must not replace the end-to-end task.

Use Stage 4's milestone/sequence DAG and Stage 5's measured execution records as source evidence. Retain the exact IDs, dependency edges, associated repositories/environments, relevant paper versions, inputs, outputs, execution artifacts, and checkpoint lineage. Do not infer that a merely planned or failed milestone is successfully reproduced.

#### Construct a native full-workflow task

Construct the task and verifier together from a verified source workflow:

1. Select the complete eligible workflow and its scientific endpoint using Stage 4's plan and Stage 5's successful execution evidence.
2. Prepare the pre-solution candidate workspace from independent Discovery snapshot copies, organize existing public/hidden cases and preserve the successful reference implementation privately.
3. Draft the public objective, scientific requirements and observable deliverables. Keep source-level file roles, code mappings and implementation planning available for the candidate to discover in the repository; do not publish reference repair steps or private intermediate answers.
4. Jointly define the public submission interface and the private evaluation adapter: how case inputs reach the candidate implementation, how it is invoked and how outputs are collected. Preserve implementation freedom; a required fixed entry point or a candidate-declared entry point must have an explicit public discovery contract.
5. Build the verifier against that interface using applicable reference evidence and scientifically justified comparison rules. Hidden cases must stay within the declared input domain; internal references, grading weights and private matching margins stay on the evaluator side.
6. Finalize the public prompt from the agreed task and submission contract. Publish necessary output/API requirements and any externally imposed constraints; do not require the reference milestone order or provide a per-file resource guide.
7. Check the reference submission through the actual interface and verifier, reusing applicable Stage 5 evidence and adding only the runs needed for uncovered cases or interface behavior. Audit meaningful faulty controls and valid alternative behavior. Revise the task, interface, prompt or verifier together when evidence exposes a mismatch.

Record initial-state provenance, reset procedure, environment limits, public/private boundaries and private mappings to Stage 4–5 evidence. Changes to scientific requirements or essential capabilities need applicable task-specific feasibility evidence. The stage retains separate task-design, reference-execution and verifier-building roles within one construction loop.

#### Existing datasets, test cases and reference evidence

Stage 6 selects and organizes cases already provided by the source repository for the declared workflow. Numerical computing and optimization repositories often contain multiple datasets, problem sizes, configurations and tests; these provide the initial evaluation coverage without a new case-generation process. **One full-workflow task can include multiple existing cases.** Its public statement must describe the required inputs and behavior; evaluation must not silently add generalization requirements beyond that scope.

1. Identify the relevant existing datasets, benchmark instances, configurations and tests, preserving their source references and required input/output interface.
2. Map selected cases to Stage 5 execution records and scientific outcomes. Reuse applicable successful results; an unexecuted or failed case does not become verified ground truth merely because it exists in the repository.
3. Where a selected case lacks sufficient evidence, retain the gap and obtain a reference execution if needed before relying on it for grading. Preserve actual outputs, logs, measured metrics and relevant scientific checks, including feasibility, residuals and objective values.
4. Split the selected existing datasets or instances into candidate-visible development cases and held-out hidden tests. Remove the held-out inputs and their answers from the candidate workspace and image, and keep them with the evaluator's reference implementation and results. Supply hidden inputs to the submitted solution only during evaluation; the task's access policy must preserve this separation.
5. Within Stage 6, assess the selected cases and reference limitations, define assertions, justified numerical tolerances and scoring, and audit the resulting verifier. Finalize the matching public interface and prompt before Stage 7 freezes the accepted evaluation assets with the task package.

Organizing existing cases does not require synthetic numerical perturbations, new case generators, deliberate component deletion or bug injection. Removing generated answers and separating private reference material are initial-workspace preparation. Any additional task-specific replay is needed only where applicable Stage 5 evidence does not establish feasibility from the chosen starting state.

Stage 6 owns construction checks, any necessary task-specific reference execution, and **verifier building and auditing**. Its output is a coordinated task/workspace/verifier revision with supporting evidence.

#### Task boundaries and confidentiality

Each task revision must identify:

- a full workflow ID and the complete included milestone / sequence graph;
- paper, repository, pinned commit, per-repository environment and data references;
- its precise pre-solution initial workspace, reset procedure, allowed resources and tool/network policy;
- public objectives / deliverables / constraints, with no oracle solution leakage;
- private source or task-specific reference records and expected scientific outcomes;
- selected source datasets/cases, their public/hidden split, supported input domain, reference provenance and unresolved validity limitations;
- task construction lineage and the source references for workspace preparation and case selection;
- known construction limitations and any unresolved feasibility obligations.

**Tasks and cases from the same workflow must be grouped for dataset splitting**, together with their source datasets and reference outputs, so reference patches, checkpoint outputs and other near-duplicate answers cannot leak across training and evaluation.

#### Joint interface, prompt and verifier construction

Stage 6 produces the task specification, initial-state manifest, executable verifier and its `VerifierSpec`, public/hidden case selection, private reference materials and audit evidence as one matching revision. Its internal roles jointly own:

- the public submission contract: supported input domain, invocation or artifact-delivery convention, and output schemas;
- the private evaluation adapter, scientific outcome checks and valid hidden-case references;
- justified tolerances, repeatability and partial-versus-full-pass policy;
- known-good checks, meaningful faulty controls, shortcut resistance and acceptance of valid alternatives;
- prompt finalization and targeted revision when task requirements, interface or grading behavior disagree.

The public interface must be settled before the final prompt. Candidate exploration includes reading the repository, understanding file roles, planning, debugging and repeated attempts within the budget. Public submission rules enable evaluation without prescribing the reference solution.

The [hidden-test acceptance and verifier audit](#hidden-test-acceptance-and-verifier-audit) policy defines the comparison and audit requirements. Stage 7 receives the coordinated task/workspace/verifier revision and its public/private assets for packaging.

A source baseline or reference replay is evidence of a possible solution; verifier auditing establishes whether the declared outcomes can be checked reliably. Empirical difficulty is measured in Stages 8–9.

### Sequential milestone mining and reproduction

**Design status:** these are target responsibilities within the nine-stage design, not a claim that the Stage 6 code migration or trajectory export is implemented. Source-level execution evidence comes from Stages 4–5; task construction and any task-specific replay belong to Stage 6.

#### Mine a conclusion and its dependencies

Discovery, quality triage, and reproducibility analysis identify one bounded scientific conclusion and trace backward to the evidence needed to establish it. Stage 6 turns the complete validated source workflow into a native full-workflow task, preserving all required milestone dependencies. For example:

| Milestone | Required artifact | Dependency and acceptance evidence |
|---|---|---|
| M1: define the experiment | Prepared inputs, mathematical formulation, fixed evaluation protocol | Validate dimensions, assumptions, data splits, and input provenance |
| M2: implement the method | Executable algorithm or repaired component | Consume M1's inputs and satisfy its specification and scientific invariants |
| M3: reproduce the main experiment | Computed metrics, result tables, and execution records | Run the actual M2 implementation under M1's protocol |
| M4: establish the selected conclusion | Baseline/ablation comparison and supported conclusion | Derive the comparison from the recorded experiments; run required controls |

Prefer real producer–consumer dependencies. A list of unrelated tasks, or a longer sequence of downloads and existing scripts, is not sufficient. Preserve genuine branches as a DAG and execute them in dependency order; do not invent serial dependencies between independent experiments. The endpoint is the selected conclusion, not necessarily every claim in the paper. If available evidence does not support that claim, revise the target or reject it rather than manufacture agreement.

One end-to-end parent `TaskSpec` owns the milestone graph and final deliverable. Its milestones are internal work units, not automatically independent benchmark tasks. Separately derived curriculum tasks may start from an explicitly supplied predecessor checkpoint; each has its own task identity, initial workspace, and evaluation conditions. Public instructions specify goals, required deliverables, and relevant constraints. The factory's detailed solution plan and private intermediate answers remain withheld.

#### Reproduce in sequence, then validate the complete execution

Stage 5 follows the planned milestones using the original source workflow to establish `SourceBaselineResult`. Stage 6 performs task-specific reconstruction/replay for native tasks whose constructed initial state or requirements are not covered by source evidence; the original baseline alone cannot prove that removed or altered components are recoverable.

1. Start from the frozen task workspace and pinned environment. Before each milestone, check its declared inputs and acceptance conditions.
2. Execute it using the actual validated artifacts from its predecessors. Save commands, patches, observations, outputs, input/output artifact references, seeds, checks, elapsed time, and resource use.
3. Save a checkpoint only with its originating task revision, environment, predecessor versions, and validation status. Construction may retry a failed milestone from a compatible checkpoint; record failed attempts, extra hints, manual repairs, and reference-only access.
4. When an upstream artifact or rule changes, invalidate affected downstream checkpoints and results. Recompute those descendants before reusing the chain.
5. After the final milestone, replay the complete solution from the original initial state under the task's allowed tools and execution resources. Regenerate intermediate artifacts; do not import private reference checkpoints into this replay. Stage 6 audits this evidence with the final verifier and routes failures back to the relevant internal construction role.

The whole task has a cumulative execution budget; reaching a milestone does not reset its time, token, or tool-call limits where configured. Reference search and construction costs are recorded separately from final replay and candidate rollout costs. Within Stage 6, reference execution uses milestone observations and construction checks, while verifier building establishes executable grading checks, tolerances and full-task acceptance policy against the agreed public contract. Full pass requires the declared mandatory deliverables, scientific constraints, and final-result criteria; a high average milestone score alone does not suffice. Accept alternative implementations and execution orders that satisfy those requirements.

#### Reference workflow and agent trajectory are different artifacts

Sequential construction produces a useful **reference workflow**, including checkpoints and repair history. Merging milestone logs is allowed as an indexed construction record, but does not by itself create a successful autonomous rollout.

A combined execution record must have compatible boundary states, actual predecessor artifacts, and all interventions recorded. A scripted replay can establish execution feasibility; it does not establish that an agent discovered the solution. Exporting an agent training trajectory additionally requires authentic prompts, observations, actions, and context handoffs using only the declared information and tool policy. Do not insert fabricated transitions or silently remove oracle hints. If these conditions cannot be established, retain the segments as reference evidence or run a fresh complete agent rollout. Label assisted curriculum traces separately.

#### Screen cheaply and calibrate the whole task

After reference and verifier validation and stage 7 packaging, stages 8–9 use two levels of evaluation:

- **Milestone probes:** use explicitly declared starting checkpoints, hints, and small budgets to locate understanding, implementation, and integration bottlenecks. These are screening or curriculum measurements; a local failure or short-budget timeout is not an end-to-end difficulty claim.
- **Complete rollouts:** evaluate promising parent tasks repeatedly from their clean initial state under a fixed, sufficient total budget. Retain model/version, harness, reasoning effort, context/tool policy, valid trial counts, full-pass rate, partial score, milestone progress, failures, and cost. Do not supply reference checkpoints between milestones.

Local pass rates cannot be multiplied into a whole-task pass rate: mistakes, recovery, and context accumulate across the chain. Diagnose broken inputs and verifiers separately from valid agent failures. Dependency depth and longer runtime are useful descriptors, but neither proves ALE-level difficulty. Any comparison to an ALE evaluation must identify the benchmark version, task scope, and budget used.

#### Carry milestone evidence through existing contracts

These are planned extensions to existing records, not new schema implementations or additional production stages.

| Existing record | Milestone information to carry |
|---|---|
| `ReproductionPlan` | Selected conclusion, paper evidence, milestone IDs and dependencies, required inputs/outputs, acceptance criteria, feasibility gaps, and estimated cumulative budget |
| `SourceBaselineResult` | Original milestone execution evidence, intermediate artifacts, validation status, and measured costs |
| `TaskSpec` / `TaskGraph` + `TaskWorkspaceManifest` | Parent task and milestone ownership, task dependencies, public visibility, frozen start/reset policy, and any separately declared curriculum checkpoint |
| `ReferenceResult` | Per-milestone attempts and checkpoint lineage, interventions, complete replay evidence, and whether a record is a reference workflow or an actual agent rollout |
| `VerifierSpec` | Milestone checks, cross-step consistency, final-result conditions, and separate partial-credit/full-pass rules |
| `RolloutResult` / `DifficultyReport` | Probe versus complete-run mode, supplied assistance, configuration and total budget, milestone progress, end-to-end outcomes, failure diagnosis, and costs |
| `ALEInstance` | Candidate parent task prepared for evaluation, milestone graph, matched verifier/evidence versions, and separate public inputs, private reference evidence, and labeled optional curriculum/trajectory exports |

Stage 7 packages the full task as one evaluation unit. Reference checkpoints are private unless explicitly exposed in a separate curriculum exercise. Keep tasks, cases and any curriculum exercises from the same workflow in the same dataset split to prevent a training checkpoint or intermediate answer leaking into the corresponding evaluation task.

### Materializing a task workspace

Stage 6 owns deterministic materialization of a pre-solution workspace for each native full-workflow task. The legacy `src/stages/task_mining/build_task_workspace.py`, `src/sandbox/workspace.py`, and `builder.py` are existing scaffolds / future migration targets, not an implemented new Stage 6. The construction agent specifies initial-state requirements and public/private resource boundaries; stage code applies them, checks construction integrity, and emits a `TaskWorkspaceManifest`. This is an internal construction operation, not an additional production stage.

The manifest records the task ID and revision, base source/environment references, workspace preparation and case selection, effective task environment, frozen initial workspace, public asset list, and reset procedure. Withheld reference resources remain in evaluator storage and are not included in the candidate's workspace or image.

Solver migrations and experimental extensions are deferred from the first production profile. Any admitted task that changes required dependencies needs a separately validated environment and task-specific feasibility evidence. Each rollout starts from the same initial state; successful reference output must never become the next candidate's starting state. Stage 7 packaging reuses the initial workspace and environment validated by reference reproduction. Stage 8 restores each rollout from that packaged initial state; stage 9 ties its decision to the exact evaluated package revision.

### One authoritative schema definition

| Location | Planned responsibility |
|---|---|
| `src/contracts/models/` | Authoritative typed data models, split into stage modules and the `repo_discovery/` subpackage |
| `schemas/<stage>/*.schema.json` | Exchange schemas generated from those models and grouped by production stage |
| `src/contracts/models/common.py` | Scaffold for types shared across stages; discovery uses `repo_discovery/common.py` |
| `src/contracts/validation/` | Cross-field and cross-artifact consistency checks |
| `src/contracts/models/repo_discovery/run.py` | Own the discovery model-to-filename mapping and schema export logic within the stage package |
| `src/contracts/models/cli.py` | Maintain the stage-exporter registry and export all registered stages with one command |

Do not independently maintain Python field definitions and JSON Schemas. A second monolithic `schema.py` is unnecessary with the existing contract split. Keep `schema_version` separate from `task_revision`: changing task content or acceptance criteria invalidates affected downstream evidence even when the data format is unchanged.

`repo_discovery/run.py` owns its `SCHEMA_MODELS` registry and `export_schemas(...)` implementation, using only models from its own package. The global `models/cli.py` keeps a `STAGE_EXPORTERS` registry and calls each stage's exporter; it does not duplicate model mappings. Future stages can register their own exporters there. Run these commands from the repository root using the existing Python environment:

```bash
source .venv/bin/activate
python -m src.contracts.models.cli
python -m src.contracts.models.cli --output-dir /tmp/ale-schemas
python -m src.contracts.models.repo_discovery.run
python -m src.contracts.models.repo_discovery.run export --output-dir /tmp/ale-schemas
python -m src.contracts.models.repo_discovery.run validate-search /path/to/search.json
python -m src.contracts.models.repo_discovery.run validate-analysis /path/to/analysis.json
```

The global CLI exports all registered stages; discovery is currently the only implemented exporter, producing the five schemas below. The discovery entry point exports these five files independently, with no subcommand required. Both exporters default to the repository's `schemas/` directory; `--output-dir` selects another schema root and retains the `repo_discovery/` subdirectory. The stage entry point takes this option after `export`.

| Model | Export path | schema_version |
|---|---|---|
| `DiscoverySpec` | `schemas/repo_discovery/discovery_spec.schema.json` | 0.2 |
| `RepoDiscoverySearchResult` | `schemas/repo_discovery/repo_discovery_search.schema.json` | 0.1 |
| `RepoDiscoveryAnalysis` | `schemas/repo_discovery/repo_discovery_analysis.schema.json` | 0.2 |
| `RepoManifest` | `schemas/repo_discovery/repo_manifest.schema.json` | 0.2 |
| `RepoAssessment` | `schemas/repo_discovery/repo_assessment.schema.json` | 0.2 |

Shared submodels are referenced through generated `$defs`, without separate schema files. Search reads README/license files and paper metadata to produce preliminary clues; analysis rechecks snapshot-dependent conclusions at the pinned revision. `RepoDiscoveryAnalysis` is the agent output; stages assemble `RepoManifest` and `RepoAssessment`.

The two validate commands call the respective model’s `model_validate_json()` for structural validation and return nonzero on failure. They do not invoke agents, access the network, or load configuration. Semantic checks for cross-object IDs, deduplication and candidate limits, evidence consistency, input-scope matching, and policy decisions remain for `src/contracts/validation/` and the stages. `load_discovery_spec(...)` loads the example YAML independently. Other stages’ schemas remain placeholders; the legacy paper-linking placeholder is not registered for export.

Run the existing offline contract regression tests from the repository root:

```bash
.venv/bin/python -m unittest src.contracts.validation.test_repo_discovery_contracts src.contracts.validation.test_schema_exports -v
```

### Batch identity, retries, and artifact storage

| Scope | Unit of execution |
|---|---|
| Stages 1–5 | Source revision and selected reproduction targets |
| Stage 6 | Each selected complete workflow produces a coordinated task, public submission interface, initial workspace, audited verifier, existing public/held-out cases and private reference evidence |
| Stages 7–9 | Each accepted task/verifier revision progresses independently through packaging, rollouts and final filtering |
| Stage 8 trials | Each target-agent configuration and rollout attempt |

Execution records must identify `source_id`, `task_id` (absent for source-only stages), `task_revision`, `stage_name`, and `attempt_id`, together with input artifact versions and relevant configuration. Rollout records additionally identify the evaluated model and harness. Typed execution-record models remain to be implemented.

Persist dependencies between artifacts so that a failed task blocks its descendants, while sibling tasks and successful source preparation remain reusable. Changing a task, environment, or verifier invalidates the affected downstream reference, evaluation, or packaging evidence; recovery starts at the earliest affected stage. Stage 7 packages only resources with current reference and verifier evidence. Stage 9 makes the final admission decision using that exact package revision and its matching rollout evidence; changed task contents must be repackaged and reevaluated.

The existing artifact-type directories under `outputs/` can remain. Paths or registry entries must distinguish sources, tasks, revisions, and attempts, and keep internal reference artifacts inaccessible to candidates. Large downloads, logs, images, and reference outputs belong in runtime storage; only small curated examples should be committed under `task_examples/`.

### Quality is not the same as task suitability

Paper quality and ALE suitability must be represented by separate fields. A scientifically important paper may be unsuitable because it requires proprietary data, extreme compute, subjective evaluation, or an unstable month-long experiment. A more modest paper with a complete repository, objective metrics, and a reproducible execution path may be excellent raw material.

A suitability report should therefore include structured evidence such as:

```yaml
research_quality:
  venue_quality: 0.9
  method_clarity: 0.8
  experimental_completeness: 0.9

ale_suitability:
  reproducible: true
  objective_metrics: true
  machine_checkable_outputs: true
  proprietary_data_required: false
  proprietary_api_required: false
  extreme_compute_required: false
  implementation_alignment: 0.95
```

The factory primarily filters on `ale_suitability`, while retaining research-quality signals for ranking and dataset analysis.

### Reference and verifier separation

Stage 6's trusted reference reproducer may use a stronger model, longer context, more tools, network access, and human fallback during solution search, with all interventions recorded; the resulting solution must execute under the task's declared limits. Its purpose is to establish that the task is solvable and to generate reference outputs, metrics, logs, and a successful patch.

The verifier must not require:

```text
candidate_patch == reference_patch
```

Within the joint Stage 6, verifier building uses the public submission interface to execute the candidate and check tests, scientific invariants, numerical metrics, artifacts, hidden inputs, resource constraints and repeated-run statistics. Multiple valid implementations must be accepted when they satisfy the same observable contract.

### Empirical difficulty calibration

Difficulty is measured against specified target agents rather than inferred from paper reputation or code size. For each candidate task, the factory records the model, harness, tool policy, rollout count, successes, failure categories, and execution cost.

Stage 9 applies the [stage-specific admission requirements](#admission-policy-and-evidence-by-stage) to the current task revision. Success-rate denominators use valid candidate evaluations; infrastructure outages and verifier faults require diagnosis and replacement trials, not counting as evidence of task difficulty. The report retains total, valid, and invalid attempt counts and their costs. A candidate-caused timeout under a healthy, correctly configured environment can be a valid failure. Enough valid trials must satisfy the configured policy before admission.

For an acceptance policy such as 4–8 rollouts with at most one success, a result can be recorded as:

```yaml
difficulty:
  evaluated_model: target-model
  harness_version: v0.1
  rollouts: 8
  successes: 1
  pass_rate: 0.125
  accepted: true
```

A task solved in every rollout is too easy for the target band. A task solved in zero rollouts is not automatically good: it may be genuinely difficult, but it may also be broken, underspecified, or impossible. Zero-success tasks require a successful trusted reference run and additional environment and verifier checks before acceptance.

### ALE instance packaging contract

Stage 7 creates the executable candidate package before rollout or final quality admission. The packaged unit keeps public task resources separate from private truth:

```yaml
task_id: ale_example_000173
schema_version: "0.1"
task_revision: 1
source_baseline_ref: "<validated-source-baseline>"
task_workspace_ref: "<reference-validated-task-workspace-manifest>"

source:
  repository:
    url: https://github.com/owner/project
    commit: "<frozen-commit>"
    license: Apache-2.0
  paper:
    title: "<paper-title>"
    identifier: "<doi-or-arxiv-id>"

environment:
  image: "<immutable-image-reference>"
  setup: "<versioned-setup-spec>"
  network: disabled
  resource_limits:
    cpu: 16
    memory_gb: 32
    time_seconds: 1800

task:
  instruction: "<full-workflow-task>"
  workspace: /workspace/project
  allowed_tools: [shell, python, git]

private:
  reference_result: "<private-reference>"
  hidden_tests: "<private-tests>"

verifier:
  type: compound
  checks:
    - unit_tests
    - numerical_metric
    - scientific_invariant
    - artifact_check

provenance:
  pipeline_version: v0.1
  task_miner_version: v0.1
  verifier_builder_version: v0.1
  generated_at: "<timestamp>"
```

Rollout statistics and the final `DifficultyReport` are produced in stages 8–9 and linked to this frozen package revision. They are not prerequisites for stage 7 packaging. A package is a candidate until the applicable quality and difficulty policy accepts it.

Provenance is mandatory because changes to discovery rules, prompts, models, environment builders, task miners, and verifiers can all change dataset quality.

### Development strategy

Begin with one manually selected repository–paper pair and one complete-workflow native task. Reuse the source repository's existing cases and hold out a subset for evaluation. Implement the contracts, source baseline, task workspace, reference replay, verifier, task packaging, candidate rollout, and quality review end to end. Then expand to a curated development set of roughly 20–30 high-quality pairs to exercise stage validation, failures, retries, and recovery. Only after the factory is stable should discovery expand to hundreds or thousands of projects. Collecting a very large raw repository pool before the downstream contracts are reliable creates inventory, not usable ALE data.

Keep separate responsibilities for `agents/`, `stages/`, `contracts/models/`, `contracts/validation/`, `runtime/`, and `integrations/`. The current layout retains the `src/` package, with `requirement.lock`, an example discovery configuration, and a loader already present. `.gitignore` excludes the root virtual environment and Python caches. Adding `pyproject.toml`, any package-layout migration, and exclusions for generated runtime artifacts remain later work.

The core research questions are therefore:

1. **Workflow:** how can research artifacts be compiled into executable agent tasks?
2. **Contracts:** how can specialized agents collaborate reliably, recover from failure, and remain auditable?
3. **Verification and calibration:** how can the factory prove that a task is valid, solvable, non-trivial, and in the intended difficulty band?

The workflow and contracts determine whether ALE data can be produced at scale; verifier quality and empirical calibration determine whether the resulting data is valuable.


The next seven subsections explain production activities; they are not an alternative stage numbering. The 9-stage table defines the pipeline.

### 1. Source discovery

Candidate sources may include:

- papers with public or internally accessible repositories;
- reproducibility packages and artifact-evaluation bundles;
- benchmark suites with executable baselines;
- projects that use professional or licensed software;
- open-source scientific and engineering stacks;
- versioned datasets, configs, and reported experimental outputs.

The licensed-software filter is useful for discovering realistic professional workflows, but it should be a ranking signal rather than a hard eligibility rule.

### 2. Source eligibility

Use the [admission policy and evidence by stage](#admission-policy-and-evidence-by-stage) to distinguish discovery candidates from validated experiments and releasable tasks. All mandatory conditions for the selected profile must pass before release; they are not a majority-vote checklist applied to the entire repository.

- **Discovery candidate:** pinned provenance, a plausible computational workflow, requirement evidence, and explicit unknowns; license approval remains stage 2's responsibility.
- **Validated experiment:** permitted and available assets, CPU-only execution, a rebuildable Linux environment, measured resource compliance, explicit scientific outcomes, and a working baseline or validated repair.
- **Releasable task:** a frozen initial workspace, sufficient public information, substantive work without an exposed answer shortcut, applicable source or task-specific feasibility evidence, stable private verification, and empirical difficulty within the configured target band.

A one-command source baseline can still provide useful raw material for task construction. An initially broken repository can enter a bounded repair investigation; unresolved source failures cannot enter the released task pool. Admission and rejection apply to the identified repository, experiment, or task scope.

### 3. Raw research bundle

Each accepted source is frozen into a versioned bundle:

```text
raw_bundle/
├── paper/
├── repository/
├── data_or_instances/
├── environment_spec/
├── software_and_license_metadata/
├── reference_commit.json
└── provenance.json
```

Commits, datasets, dependencies, seeds, hardware assumptions, and software versions must be recorded. This makes task generation auditable and prevents silent changes in upstream projects.

### 4. Source baseline reproduction

A trusted executor runs the selected original workflow in stage 5, before task construction, and produces `SourceBaselineResult`. It records:

- successful commands and intermediate states;
- output files and schemas;
- numerical metrics and tolerances;
- feasibility and constraint checks;
- runtime and resource usage;
- tables, figures, logs, and checkpoints;
- environment and dependency information.

These artifacts form source-level **private reference evidence** and must remain inaccessible to the evaluated agent. Stage 6 may reuse this evidence for an unchanged native task; altered capabilities or requirements require task-specific feasibility evidence from the constructed initial state.

### 5. Full-workflow task construction

Stage 6 uses Stage 4's complete milestone/sequence DAG and Stage 5's measured executions to construct one native task per selected workflow. The workflow is bounded by a scientific endpoint, not by one isolated code change or milestone. Preserve every required producer–consumer dependency and branch, along with repositories, environments, inputs, outputs, and checkpoint lineage.

The final public task states the scientific objective, deliverables, agreed submission interface and relevant constraints. Repository understanding and implementation planning remain candidate work; reference implementation steps and private intermediate answers stay private. See [Stage 6 — Long-Horizon Task and Verifier Construction](#stage-6--long-horizon-task-and-verifier-construction) and [sequential milestone mining and reproduction](#sequential-milestone-mining-and-reproduction).

### 6. Initial workspace and reference separation

Each task starts from a reproducible pre-solution workspace with the necessary source code, data and environment. Remove completed experimental outputs and keep private reference implementations and answers outside the candidate workspace. Record the starting snapshot, public resources and reset procedure. Reuse applicable Stage 5 evidence, adding task-specific replay only when the chosen starting state or requirements are not covered.

### 7. Reuse existing evaluation cases

Select datasets, benchmark instances, configurations and tests already present in the source repository. Map them to the selected workflow and available successful reference results, following [existing datasets, test cases and reference evidence](#existing-datasets-test-cases-and-reference-evidence). Expose the development subset to the candidate and keep the held-out inputs and answers on the evaluator side until evaluation. Multiple cases provide coverage within one task rather than creating additional tasks.

Stage 6 jointly constructs the task, public interface, reference materials and audited verifier; Stage 7 packages them, and Stages 8–9 measure empirical difficulty. Keep tasks, cases and reference evidence from the same workflow in the same dataset split.

## Task unit

The target unit is an **environment + task + verifier**, rather than a prompt-answer pair.

```yaml
id: example-task-id

source:
  paper: paper.pdf
  repository: owner/project
  commit: "<frozen-commit>"
  provenance: provenance.json

environment:
  os: ubuntu
  cpu: 16
  memory_gb: 32
  software:
    - python
    - gurobi
  network: disabled
  time_limit_seconds: 1800

task:
  instruction: >
    Implement the algorithm described in Section 4.2 and reproduce
    the requested results for benchmark family X.
  resources:
    - paper.pdf
    - starter_repo/
    - instances/

private:
  - complete_reference_implementation/
  - reference_outputs/
  - expected_metrics.json
  - verifier/

grading:
  output_schema: exact
  feasibility: required
  relative_objective_error: 1.0e-4
  runtime_limit_seconds: 600
```

The exact schema is provisional. It should eventually support deterministic grading, judge-based grading where unavoidable, provenance, resource limits, and multiple workflow tasks and existing evaluation cases from one seed project.

## Sandbox design

A generated sandbox may expose:

```text
sandbox/
├── TASK.md
├── paper.pdf
├── starter_repo/
│   ├── model.py
│   ├── solver.py          # incomplete or faulty
│   └── configs/
├── data_or_instances/
└── allowed_tools/
```

The evaluator side retains:

```text
private/
├── complete_repo/
├── reference_outputs/
├── expected_metrics.json
├── hidden_tests/
└── verifier/
```

The agent should receive everything needed to solve the task, but not the completed implementation, answer-producing scripts, hidden cases, or reference outputs.

## Verification

Stage 6 selects existing repository datasets/instances, holds out a subset as hidden tests, organizes [case and reference evidence](#existing-datasets-test-cases-and-reference-evidence), and jointly builds the public task/interface and operational verifier. Stage 7 freezes their matching versions and private assets with the task package.

Verification should focus on observable outcomes rather than whether the submitted code resembles the paper or reference implementation.

Preferred hard checks include:

- required files and output schema;
- unit and integration tests;
- numerical outputs within justified tolerances;
- solution feasibility and constraint satisfaction;
- objective value or optimality gap;
- predictive or scientific metrics;
- artifact validity;
- successful execution on hidden inputs;
- runtime and memory limits;
- robustness across multiple seeds when stochasticity is unavoidable.

### Hidden-test acceptance and verifier audit

Before admitting a hidden case, Stage 6 checks its supported input domain, reference provenance, scientific validity, repeatability and evaluation cost. Unsupported or unreliable cases return for revision or are excluded; a process exiting successfully is insufficient ground-truth evidence. Cases supplement the declared full-workflow deliverables and do not replace end-to-end acceptance.

- **Deterministic numerical results:** use justified absolute and relative tolerances, with appropriate shape, validity and finite-value checks. Do not require exact floating-point equality by default.
- **Non-unique valid results:** compare feasibility, objective values, residuals or justified equivalence classes; accept alternate valid solutions instead of requiring the reference array, patch or execution trajectory.
- **Stochastic results:** use recorded multi-seed/repeated-run evidence and predefined statistical acceptance criteria. A fixed seed helps replay but does not establish correctness. Set comparison criteria before evaluating candidate submissions.
- **Known-good and faulty implementations:** verify that the reference passes repeatably and that relevant alternate correct implementations remain admissible. Challenge the verifier with deliberate faults such as returning fixed baseline outputs, ignoring an input parameter, dropping a required constraint, or reusing stale upstream artifacts. The suite must distinguish these meaningful faults from valid behavior; a reference-only pass does not demonstrate that ability.

The verifier consumes private expected results and runs the candidate on case inputs through the declared interface. It recomputes scientific metrics from candidate artifacts where possible, rather than trusting self-reported success, and keeps reference solutions and expected outputs inaccessible to the candidate.

Verifier design is the central bottleneck. Domains with strong executable semantics and deterministic or tolerance-based checks should be prioritized.

## Difficulty curriculum

The primary benchmark instance is the complete-workflow task. Optional debugging or curriculum exercises may expose a predecessor checkpoint or isolate a milestone, but they have separate task identities and do not replace full-workflow evaluation.

| Task form | Work required | Role |
|---|---|---|
| Native full-workflow task | Plan, implement, integrate, execute, and recover from an authentic pre-solution state | Default construction path |
| Assisted milestone or suffix exercise | Solve a declared subset from an explicitly supplied checkpoint | Separate debugging or curriculum research |
| Distribution shift, new scientific requirements, or solver migration | Establish and solve a changed scientific problem | Deferred until new ground truth is independently supported |

These forms are not assumed difficulty levels. Stages 8–9 calibrate difficulty using valid repeated rollouts, full-task success, failure modes, and execution cost. Longer runtime, more milestones, or less assistance does not establish ALE-level difficulty. Keep native tasks, cases, and curriculum exercises from the same workflow in the same dataset split.

## Quality gates

A task enters the released pool only if it passes all applicable gates:

1. **Provenance:** the source, commit, assets, and licenses are recorded.
2. **Reference validity:** the trusted implementation runs successfully.
3. **Isolation:** private truth and hidden tests are inaccessible.
4. **Solvability:** all required information exists in the sandbox.
5. **Non-triviality:** the task cannot be completed by invoking an exposed answer script.
6. **Verification:** success and important failure modes are machine-checkable.
7. **Stability:** reruns are reliable under the pinned environment.
8. **Execution profile and cost:** the selected workflow is fully computational, runs in the supported CPU-only Linux environment without runtime manual access or live-service dependencies, and fits explicit preparation, execution, and verification budgets.
9. **Difficulty:** repeated model rollouts place the task in the intended band.
10. **Realism:** the constructed task remains representative of expert work.

These gates are closed progressively using the [stage-owned evidence](#admission-policy-and-evidence-by-stage). Stage 7 packages a validated candidate before evaluation. Stage 9's `DifficultyReport` must reference that exact package revision, current decisions, and execution evidence; only accepted revisions enter the released pool. Missing mandatory evidence remains `needs_validation`, not a pass.

## Leakage and contamination controls

Public repositories create shortcut and benchmark-contamination risks. Evaluation tasks may require:

- network-disabled sandboxes;
- frozen pre-solution repository snapshots;
- removal of answer-producing scripts and generated artifacts;
- held-out projects, commits, instances, or private extensions;
- similarity and provenance checks;
- train/evaluation separation at the project-family level;
- held-out source datasets/instances and private reference results.

Public-project tasks may still be useful for training, prototyping, and verifier development. High-stakes evaluation should rely on stronger held-out and privacy controls.

## Failure modes

The factory must explicitly handle:

### Reproducibility failure

Missing data, unreported seeds, dependency rot, hardware assumptions, and incomplete instructions are common. Failed reference reproduction triggers rejection or a separate repair process—not automatic task publication.

### Solution leakage

A repository may already contain the complete solution or a one-command reproduction path. The factory must prepare an appropriate pre-solution workspace and verify that the intended work cannot be bypassed.

### Weak verification

Matching prose, code style, or superficial artifacts is insufficient. Whenever possible, evaluation should use executable semantics and hidden cases.

### Uncontrolled stochasticity

Randomness can make both ground truth and difficulty unstable. Pinning seeds, using repeated trials, and grading confidence intervals or robust aggregates may be necessary.

### Licensing constraints

Papers, code, data, models, and commercial software have distinct usage rights. License and redistribution metadata must be tracked per source and per generated task.

## Initial domain focus: optimization

Optimization is a strong starting point because it combines executable mathematical specifications, established benchmark instances, professional software, and hard numerical verification.

Potential seed stack:

```text
OR / optimization paper
        +
GitHub implementation
        +
Gurobi / MOSEK / COPT / CPLEX / OSQP / SCS
        +
benchmark instances
        ↓
reference run and private truth
        ↓
native full workflow + existing benchmark cases
        ↓
feasibility + objective + gap + runtime verifier
```

Initial tasks cover complete optimization workflows using the repository's existing datasets, benchmark instances and test configurations, with a subset held out for evaluation. Solver migration, new scales, and changed scientific requirements are deferred until their new ground truth can be independently reproduced.

The same factory can later expand to ML systems, scientific computing, control, communications, EDA, computational biology, geospatial analysis, and other fields with executable expert workflows.

## Relationship to synthetic task generation

A future extension could combine two complementary data sources; the current construction scope uses existing research workflows and repository cases:

| Source | Main advantage | Main limitation |
|---|---|---|
| Synthetic generators | Large scale, precise controls, cheap mutations, exact private truth | May lack realistic workflows |
| Real research projects | Professional realism, long horizons, authentic dependencies and failure modes | Higher reproduction and licensing cost |

A mixed curriculum can use synthetic tasks for scale and controlled coverage, while research-reproduction environments supply realistic expert workflows.

## Development roadmap

### Phase 1 — Optimization MVP

- define the task, environment, provenance, and verifier schemas;
- select a small set of reproducible optimization projects;
- freeze source bundles and establish reference execution;
- construct one native full-workflow task per selected workflow and hold out part of the existing source datasets/instances for hidden tests;
- build deterministic numerical verifiers;
- validate sandbox isolation and leakage controls.

### Phase 2 — Semi-automated factory

- extract experimental targets from papers and repositories;
- mine workflow graphs from reference traces;
- preserve complete-workflow task boundaries and select existing public/hidden evaluation cases;
- automate sandbox packaging;
- run model-based difficulty calibration;
- store rejection reasons and generation lineage.

### Phase 3 — Multi-domain scaling

- add domain-specific task construction support and verifiers;
- support professional licensed software where deployment permits;
- expand project coverage and held-out source dataset/instance pools;
- benchmark scaling behavior across model sizes and agent harnesses;
- produce training mixtures and contamination-resistant evaluation sets.

## Historical status snapshot

The target architecture has **9 production stages**, with paper matching folded into `repo_discovery` and task construction, task-specific reference work and verifier building/auditing consolidated into **Stage 6 — Long-Horizon Task and Verifier Construction**. Stages 7–9 handle packaging, candidate rollouts and final difficulty/quality filtering. This README change does not migrate implementation paths, contracts, schemas, prompts, validators, agents, or runtime code. The historical implementation inventory records the Codex CLI runner, GitHub metadata/commit/snapshot interfaces, separate search/analysis contracts, shared types, both corresponding prompts, the DiscoverySpec 0.2 YAML loader, and unified export and JSON structure validation for five schemas. Analysis models structured papers, datasets, workflows, and evidence; stages remain responsible for assembling the manifest and assessment.

The implementation inventory elsewhere in this README may lag branch development and should be checked against the source before planning code changes. Legacy `task_mining`, `reference_reproduction` and `verifier_building` modules remain future Stage 6 migration targets; their existence does not establish implementation of the merged stage. Other READMEs and source docstrings may retain historical numbering. The ALE exporter's compatibility depends on the actual downstream delivery specification.

</details>
