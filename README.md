# ALE-factory

English | [简体中文](README.zh-CN.md)

**A scalable factory for producing Agent Last Exam (ALE)-style tasks from real research workflows.**

ALE-factory turns papers, research repositories, benchmark data, and professional software environments into long-horizon, executable, and automatically verifiable agent tasks.

> The core idea is not to manufacture isolated questions. It is to translate real expert work into reusable agent environments.

## Motivation

High-quality agent tasks are expensive to write manually. A paper and its accompanying repository already contain much of the expert structure that task authors would otherwise need to create from scratch:

- a problem specification and domain context;
- a method or algorithm;
- an experimental protocol;
- code, configurations, and dependencies;
- datasets or benchmark instances;
- expected tables, figures, metrics, and scientific claims;
- a realistic software workflow.

ALE-factory treats each reproducible research project as a **seed environment**. It mines the project's workflow, executes a trusted reference version, and transforms the workflow into one or more tasks with hidden ground truth and hard verification.

Commercial or licensed software—such as Gurobi, MOSEK, CPLEX, MATLAB, COMSOL, ANSYS, or professional EDA tools—is especially valuable because it increases professional realism. It is not a strict requirement: open-source stacks can also produce strong tasks when the underlying workflow is executable, multi-step, domain-specific, and verifiable.

## Design principle

A full-paper instruction such as “reproduce this paper” is usually too broad, expensive, and unstable to serve as one task.

ALE-factory instead uses **paper reproduction as a task generator**:

```text
paper + repository + data + software
                  ↓
        reproducible research workflow
                  ↓
       decomposition and transformation
                  ↓
     a family of bounded agent tasks
```

For example, one optimization paper may yield tasks that ask an agent to:

1. reproduce a selected table or scaling curve;
2. implement a method described in a particular section;
3. restore a missing preprocessing or solver-integration module;
4. repair an experiment broken by an API or dependency change;
5. reproduce an ablation;
6. port the workflow to a different solver;
7. evaluate the method on held-out benchmark instances;
8. extend the experiment to a new scale or out-of-distribution regime;
9. diagnose a correctness or performance regression.

Real projects provide **realism**; controlled transformations and mutations provide **scale**.

For long-horizon reproduction tasks, the preferred mining unit is **one selected scientific conclusion and the dependent milestones needed to establish it**. Preserve that chain as one end-to-end task; use individual milestones as optional curriculum variants. Independent tasks remain useful when the paper contains genuinely independent targets. See [sequential milestone mining and reproduction](#sequential-milestone-mining-and-reproduction): more steps alone do not establish ALE-level difficulty.

## Repository structure

The current branch has started implementing repo discovery infrastructure, including the Codex runner, GitHub client, and some contracts; most stages and agents remain goal-documented scaffolds. The diagrams show intended calls and artifact flow, not a fully implemented call chain. The catalog describes module responsibilities and related files, with runtime and schema paths updated to match this branch.

### Code module relationships

```mermaid
flowchart TD
    C["src/cli.py"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    S --> A["src/agents/"]
    S --> V["src/verification/"]
    S --> B["src/sandbox/"]
    S --> E["src/exporters/"]
    A --> I["src/integrations/"]
    A --> R["src/runtime/"]
    V --> B
```

`src/runtime/` is the shared execution adapter layer for stage agents, responsible for invoking Codex, Claude Code, and tools or services through MCP. `src/agents/` assembles task context, prompts, and expected outputs; `src/runtime/` manages backend invocation, timeouts, logs, failure states, and returned results; `src/integrations/` provides external-resource interfaces such as GitHub and papers; `src/pipeline/` orchestrates multiple stages.

The current branch implements `src/runtime/codex_runner.py`: it invokes `codex exec` as a subprocess, supplies the prompt, workspace, and output schema, saves event logs, stderr, run metadata, and final JSON, and supports timeout cleanup and an optional output-validation callback. This implementation uses the Codex CLI; Claude Code and direct MCP adapters are future extensions of this layer. The repo discovery agent and stage remain scaffolds, so the diagram's call paths are not yet connected end to end.

### Contract and artifact flow

```mermaid
flowchart TD
    CFG["configs/"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    C["src/contracts/"] -.-> S
    C --> J["schemas/"]
    S --> ST["src/storage/"]
    S --> E["src/exporters/"]
    ST --> O["outputs/"]
    E --> O
```

### File and directory reference

| File / directory | Purpose |
|---|---|
| [.gitignore](.gitignore) | Git exclusion rules; currently excludes only the root virtual environment |
| [README.md](README.md) | English project design, structure diagrams, and file reference |
| [README.zh-CN.md](README.zh-CN.md) | Chinese project design, structure diagrams, and file reference |
| [configs/](configs/) | Pipeline, model, and resource-budget configuration placeholders |
| [outputs/](outputs/) | Artifact-type directories reserved for production outputs |
| [schemas/](schemas/) | Exchange-schema placeholders grouped by production stage, to be generated from implemented models |
| [src/](src/) | Python package scaffolds and source architecture documentation |
| [task_examples/](task_examples/) | Reserved location for small, curated runnable task examples |
| [tests/](tests/) | Reserved location for later contract, pipeline, and evaluation checks |

<details>
<summary>Entry points, documentation, and source packages</summary>

| File / directory | Purpose |
|---|---|
| [src/README.md](src/README.md) | Detailed source responsibilities, stage mapping, and contract boundaries |
| [src/__init__.py](src/__init__.py) | Declare the src package purpose: python package scaffolds and source architecture documentation; no runtime exports |
| [src/agents/](src/agents/) | Semantic analysis agents and the evaluated-agent adapter |
| [src/cli.py](src/cli.py) | provide the command-line entry point for ALE factory runs. |
| [src/contracts/](src/contracts/) | Authoritative model descriptions, shared records, and contract utilities |
| [src/exporters/](src/exporters/) | Accepted-task export and consumer-format adapters |
| [src/integrations/](src/integrations/) | Repository, paper, and model-service interfaces |
| [src/pipeline/](src/pipeline/) | Stage dependency declarations, scheduling, and recovery |
| [src/runtime/](src/runtime/) | Shared execution adapters for Codex, Claude Code, and MCP calls; the Codex CLI runner is currently implemented |
| [src/sandbox/](src/sandbox/) | Environment building, initial workspaces, isolated execution, and budgets |
| [src/stages/](src/stages/) | Twelve production stages and their internal substeps |
| [src/storage/](src/storage/) | Artifact storage and versioned execution/dependency indexes |
| [src/verification/](src/verification/) | Scientific checks, verifier execution, and verifier audits |

</details>

<details>
<summary>agents: semantic agents, evaluated adapter, and prompts</summary>

| File / directory | Purpose |
|---|---|
| [src/agents/__init__.py](src/agents/__init__.py) | Declare the src/agents package purpose: semantic analysis agents and the evaluated-agent adapter; no runtime exports |
| [src/agents/candidate_rollouts.py](src/agents/candidate_rollouts.py) | Connect the selected evaluated agent to a versioned harness so repeated, isolated task attempts provide comparable empirical difficulty evidence. |
| [src/agents/difficulty_quality_filtering.py](src/agents/difficulty_quality_filtering.py) | Explain rollout failures and recommend evidence-based task revisions while distinguishing genuine difficulty from broken or underspecified tasks. |
| [src/agents/paper_linking.py](src/agents/paper_linking.py) | Establish the paper, version, supplementary material, and implementation relationship that explain an admitted repository's scientific workflow. |
| [src/agents/prompts/](src/agents/prompts/) | Reserved home for versioned agent prompt templates |
| [src/agents/prompts/README.md](src/agents/prompts/README.md) | Prompt versioning, input/output contracts, and context-visibility guidelines |
| [src/agents/quality_suitability_triage.py](src/agents/quality_suitability_triage.py) | Assess a repository-paper pair as a source of executable, meaningful, affordable, and automatically verifiable agent tasks. |
| [src/agents/reference_reproduction.py](src/agents/reference_reproduction.py) | Demonstrate that each proposed task is solvable in its fixed environment and produce private scientific reference results from an actual successful run. |
| [src/agents/repo_discovery.py](src/agents/repo_discovery.py) | Identify repositories in requested fields, subjects, journals, or conferences that contain meaningful scientific workflows and plausible task sources. |
| [src/agents/repo_env_building.py](src/agents/repo_env_building.py) | Help construct the source environment and diagnose failures in the selected original experiment while retaining fixed dependencies and resource assumptions. |
| [src/agents/reproducibility_analysis.py](src/agents/reproducibility_analysis.py) | Identify worthwhile, bounded scientific results that can plausibly be reproduced from a repository and its corresponding paper. |
| [src/agents/task_mining.py](src/agents/task_mining.py) | Turn reproducible scientific workflow segments into meaningful multi-step tasks with explicit deliverables, dependencies, and observable success criteria. |
| [src/agents/verifier_building.py](src/agents/verifier_building.py) | Define checks that accept valid alternative implementations and detect incorrect scientific results, missing deliverables, and resource violations. |

</details>

<details>
<summary>contracts: data models and validation utilities</summary>

| File / directory | Purpose |
|---|---|
| [src/contracts/__init__.py](src/contracts/__init__.py) | Declare the src/contracts package purpose: authoritative model descriptions, shared records, and contract utilities; no runtime exports |
| [src/contracts/candidate_rollouts.py](src/contracts/candidate_rollouts.py) | Specify the planned RolloutResult for one measured execution of the target candidate agent in an isolated task environment. |
| [src/contracts/common.py](src/contracts/common.py) | Define shared artifact, version, and evidence records used by all stage contracts. |
| [src/contracts/difficulty_quality_filtering.py](src/contracts/difficulty_quality_filtering.py) | Specify the planned DifficultyReport measuring empirical difficulty for a particular target agent and deciding whether to accept, revise, or reject a task after diagnosing evaluation failures. |
| [src/contracts/license_decision.py](src/contracts/license_decision.py) | Specify the planned LicenseDecision used to enforce the commercial-use gate for source code, data, models, and generated artifacts. |
| [src/contracts/paper_linking.py](src/contracts/paper_linking.py) | Specify the planned PaperManifest linking an approved repository version to its scientific paper and associated research materials. |
| [src/contracts/quality_suitability_triage.py](src/contracts/quality_suitability_triage.py) | Specify the planned SuitabilityReport, keeping research quality separate from suitability for producing executable, verifiable ALE tasks. |
| [src/contracts/reference_reproduction.py](src/contracts/reference_reproduction.py) | Specify the planned ReferenceResult establishing at least one successful execution of a task under its pinned environment and acceptance criteria. |
| [src/contracts/repo_discovery.py](src/contracts/repo_discovery.py) | Specify the planned RepoManifest describing a candidate source repository using objective, traceable metadata rather than an unstructured summary. |
| [src/contracts/repo_env_building.py](src/contracts/repo_env_building.py) | Specify EnvironmentManifest for the source environment and SourceBaselineResult for the selected original experiment's successful scientific reproduction. |
| [src/contracts/reports.py](src/contracts/reports.py) | Specify the planned FactoryReport summarizing stage outcomes, source acceptance, task production, evaluation quality, and execution cost. This module describes a report artifact; it does not execute the pipeline. |
| [src/contracts/reproducibility_analysis.py](src/contracts/reproducibility_analysis.py) | Specify the planned ReproductionPlan connecting meaningful scientific targets to concrete execution steps and observable acceptance criteria. |
| [src/contracts/run.py](src/contracts/run.py) | Specify planned RunContext, StageRun, StageFailure, and PipelineRun records for auditable orchestration, independent retries, and localized failures. This module describes execution data; it is not a script runner. |
| [src/contracts/models/schema_export.py](src/contracts/models/schema_export.py) | Generate JSON Schemas from the authoritative Python contract models. |
| [src/contracts/task_mining.py](src/contracts/task_mining.py) | Specify TaskSpec and TaskGraph for bounded research tasks, and TaskWorkspaceManifest for each task's materialized initial state. |
| [src/contracts/task_packaging.py](src/contracts/task_packaging.py) | Specify the planned ALEInstance: a versioned, publishable environment, task, and verifier bundle with strict public and private resource separation. |
| [src/contracts/validation.py](src/contracts/validation.py) | Validate structural and semantic consistency at stage boundaries. |
| [src/contracts/verifier_building.py](src/contracts/verifier_building.py) | Specify the planned VerifierSpec for checking observable scientific results while accepting different implementations that satisfy the same task. |

</details>

<details>
<summary>stages: twelve stages and their substeps</summary>

| File / directory | Purpose |
|---|---|
| [src/stages/__init__.py](src/stages/__init__.py) | Declare the src/stages package purpose: twelve production stages and their internal substeps; no runtime exports |
| [src/stages/candidate_rollouts/](src/stages/candidate_rollouts/) | Stage 10: run isolated evaluated-agent attempts and collect scores |
| [src/stages/candidate_rollouts/__init__.py](src/stages/candidate_rollouts/__init__.py) | Declare the src/stages/candidate_rollouts package purpose: stage 10: run isolated evaluated-agent attempts and collect scores; no runtime exports |
| [src/stages/candidate_rollouts/run_rollouts.py](src/stages/candidate_rollouts/run_rollouts.py) | measure target-agent performance through isolated trials (stage 10). |
| [src/stages/difficulty_quality_filtering/](src/stages/difficulty_quality_filtering/) | Stage 11: apply empirical difficulty and quality gates |
| [src/stages/difficulty_quality_filtering/__init__.py](src/stages/difficulty_quality_filtering/__init__.py) | Declare the src/stages/difficulty_quality_filtering package purpose: stage 11: apply empirical difficulty and quality gates; no runtime exports |
| [src/stages/difficulty_quality_filtering/filter_difficulty_quality.py](src/stages/difficulty_quality_filtering/filter_difficulty_quality.py) | decide whether a task meets empirical difficulty and quality (stage 11). |
| [src/stages/license_gate/](src/stages/license_gate/) | Stage 2: apply source and resource license admission rules |
| [src/stages/license_gate/__init__.py](src/stages/license_gate/__init__.py) | Declare the src/stages/license_gate package purpose: stage 2: apply source and resource license admission rules; no runtime exports |
| [src/stages/license_gate/hard_license_gate.py](src/stages/license_gate/hard_license_gate.py) | enforce source license eligibility before further processing (stage 02). |
| [src/stages/paper_linking/](src/stages/paper_linking/) | Stage 3: link repositories to versioned papers and materials |
| [src/stages/paper_linking/__init__.py](src/stages/paper_linking/__init__.py) | Declare the src/stages/paper_linking package purpose: stage 3: link repositories to versioned papers and materials; no runtime exports |
| [src/stages/paper_linking/link_paper.py](src/stages/paper_linking/link_paper.py) | associate an eligible repository with its research paper (stage 03). |
| [src/stages/quality_suitability_triage/](src/stages/quality_suitability_triage/) | Stage 4: assess research quality and task-production suitability separately |
| [src/stages/quality_suitability_triage/__init__.py](src/stages/quality_suitability_triage/__init__.py) | Declare the src/stages/quality_suitability_triage package purpose: stage 4: assess research quality and task-production suitability separately; no runtime exports |
| [src/stages/quality_suitability_triage/check_quality_suitability.py](src/stages/quality_suitability_triage/check_quality_suitability.py) | assess research quality and ALE suitability separately (stage 04). |
| [src/stages/reference_reproduction/](src/stages/reference_reproduction/) | Stage 8: find and replay a valid solution for each task variant |
| [src/stages/reference_reproduction/__init__.py](src/stages/reference_reproduction/__init__.py) | Declare the src/stages/reference_reproduction package purpose: stage 8: find and replay a valid solution for each task variant; no runtime exports |
| [src/stages/reference_reproduction/ref_reproduction_trajectory.py](src/stages/reference_reproduction/ref_reproduction_trajectory.py) | produce a successful trusted solution and private evidence (stage 08). |
| [src/stages/repo_discovery/](src/stages/repo_discovery/) | Stage 1: discover and pin candidate repositories |
| [src/stages/repo_discovery/__init__.py](src/stages/repo_discovery/__init__.py) | Declare the src/stages/repo_discovery package purpose: stage 1: discover and pin candidate repositories; no runtime exports |
| [src/stages/repo_discovery/discover.py](src/stages/repo_discovery/discover.py) | discover and freeze candidate research repositories (stage 01). |
| [src/stages/repo_env_building/](src/stages/repo_env_building/) | Stage 6: build source environments and validate original baselines |
| [src/stages/repo_env_building/__init__.py](src/stages/repo_env_building/__init__.py) | Declare the src/stages/repo_env_building package purpose: stage 6: build source environments and validate original baselines; no runtime exports |
| [src/stages/repo_env_building/build_repo_env.py](src/stages/repo_env_building/build_repo_env.py) | build the source environment and validate its selected baseline (stage 06). |
| [src/stages/repo_env_building/run_source_baseline.py](src/stages/repo_env_building/run_source_baseline.py) | Reproduce the selected original experiment as a substep of stage 6. |
| [src/stages/reproducibility_analysis/](src/stages/reproducibility_analysis/) | Stage 5: plan bounded scientific reproduction targets |
| [src/stages/reproducibility_analysis/__init__.py](src/stages/reproducibility_analysis/__init__.py) | Declare the src/stages/reproducibility_analysis package purpose: stage 5: plan bounded scientific reproduction targets; no runtime exports |
| [src/stages/reproducibility_analysis/reproducibility_analysis.py](src/stages/reproducibility_analysis/reproducibility_analysis.py) | select bounded reproduction targets and plan their execution (stage 05). |
| [src/stages/task_mining/](src/stages/task_mining/) | Stage 7: mine task variants and materialize their initial workspaces |
| [src/stages/task_mining/__init__.py](src/stages/task_mining/__init__.py) | Declare the src/stages/task_mining package purpose: stage 7: mine task variants and materialize their initial workspaces; no runtime exports |
| [src/stages/task_mining/build_task_workspace.py](src/stages/task_mining/build_task_workspace.py) | Turn an admitted task proposal into a materialized initial workspace within stage 7. |
| [src/stages/task_mining/propose_tasks.py](src/stages/task_mining/propose_tasks.py) | propose bounded ALE tasks and materialize their initial states (stage 07). |
| [src/stages/task_packaging/](src/stages/task_packaging/) | Stage 12: package accepted tasks with separate public and private assets |
| [src/stages/task_packaging/__init__.py](src/stages/task_packaging/__init__.py) | Declare the src/stages/task_packaging package purpose: stage 12: package accepted tasks with separate public and private assets; no runtime exports |
| [src/stages/task_packaging/package_instance.py](src/stages/task_packaging/package_instance.py) | assemble accepted tasks into versioned ALE instances (stage 12). |
| [src/stages/verifier_building/](src/stages/verifier_building/) | Stage 9: construct and audit scientific-result verifiers |
| [src/stages/verifier_building/__init__.py](src/stages/verifier_building/__init__.py) | Declare the src/stages/verifier_building package purpose: stage 9: construct and audit scientific-result verifiers; no runtime exports |
| [src/stages/verifier_building/build_verifier.py](src/stages/verifier_building/build_verifier.py) | build and calibrate an outcome-based task verifier (stage 09). |

</details>

<details>
<summary>Infrastructure: pipeline, runtime, integrations, sandbox, verification, storage, exporters</summary>

| File / directory | Purpose |
|---|---|
| [src/exporters/__init__.py](src/exporters/__init__.py) | Declare the src/exporters package purpose: accepted-task export and consumer-format adapters; no runtime exports |
| [src/exporters/ale.py](src/exporters/ale.py) | Adapt accepted factory instances to a supplied downstream ALE delivery contract. |
| [src/exporters/internal.py](src/exporters/internal.py) | Export accepted ALEInstance artifacts in the factory's versioned internal format. |
| [src/integrations/__init__.py](src/integrations/__init__.py) | Declare the src/integrations package purpose: repository, paper, and model-service interfaces; no runtime exports |
| [src/integrations/github.py](src/integrations/github.py) | Collect versioned repository metadata and source artifacts through a GitHub client. |
| [src/integrations/model_client.py](src/integrations/model_client.py) | Provide a shared model-call boundary for the factory's semantic agents. |
| [src/integrations/papers.py](src/integrations/papers.py) | Retrieve paper identifiers, versions, and available research materials. |
| [src/pipeline/__init__.py](src/pipeline/__init__.py) | Declare the src/pipeline package purpose: stage dependency declarations, scheduling, and recovery; no runtime exports |
| [src/pipeline/runner.py](src/pipeline/runner.py) | Orchestrate source preparation, task production, and independent task evaluation. |
| [src/pipeline/stages.py](src/pipeline/stages.py) | Describe the twelve production stages and their artifact dependencies. |
| [src/pipeline/state.py](src/pipeline/state.py) | Track stage attempts and determine what must rerun after failures or revisions. |
| [src/runtime/codex_runner.py](src/runtime/codex_runner.py) | Run one Codex CLI task with timeout handling and logs; return the final JSON path or raise an error carrying the log location; support an optional output-validation callback |
| [src/sandbox/__init__.py](src/sandbox/__init__.py) | Declare the src/sandbox package purpose: environment building, initial workspaces, isolated execution, and budgets; no runtime exports |
| [src/sandbox/builder.py](src/sandbox/builder.py) | Build reproducible source and task environments from explicit specifications. |
| [src/sandbox/resources.py](src/sandbox/resources.py) | Translate configured execution budgets and access policies into sandbox limits. |
| [src/sandbox/runner.py](src/sandbox/runner.py) | Execute bounded commands in isolated source, reference, candidate, or verifier contexts. |
| [src/sandbox/workspace.py](src/sandbox/workspace.py) | Materialize and restore the exact initial workspace for a task revision. |
| [src/storage/__init__.py](src/storage/__init__.py) | Declare the src/storage package purpose: artifact storage and versioned execution/dependency indexes; no runtime exports |
| [src/storage/artifacts.py](src/storage/artifacts.py) | Store and retrieve versioned production artifacts with explicit visibility boundaries. |
| [src/storage/registry.py](src/storage/registry.py) | Persist source, task, artifact, and execution identities for resumable production. |
| [src/verification/__init__.py](src/verification/__init__.py) | Declare the src/verification package purpose: scientific checks, verifier execution, and verifier audits; no runtime exports |
| [src/verification/audit.py](src/verification/audit.py) | Establish that a verifier and task environment provide trustworthy evaluation evidence. |
| [src/verification/checks.py](src/verification/checks.py) | Evaluate observable deliverables and scientific results under a task contract. |
| [src/verification/runner.py](src/verification/runner.py) | Run a task's private verifier against a specific submitted solution. |

</details>

<details>
<summary>configs: three configuration files</summary>

| File / directory | Purpose |
|---|---|
| [configs/budgets.yaml](configs/budgets.yaml) | Empty placeholder for model-call and sandbox resource budgets |
| [configs/models.yaml](configs/models.yaml) | Empty placeholder for factory and evaluated-agent model/harness settings |
| [configs/pipeline.yaml](configs/pipeline.yaml) | Empty placeholder for source selection, enabled stages, and execution policy |

</details>

<details>
<summary>schemas and outputs: each schema, output directory, and placeholder</summary>

All JSON Schema files are empty placeholders, to be generated by `src/contracts/models/schema_export.py` after the models are implemented. Each output directory currently contains only `.gitkeep`, which keeps the empty directory tracked by Git. The record descriptions below refer to intended artifacts; no production data is included.

| Schema file | Output directory and placeholder | Purpose of the record |
|---|---|---|
| [schemas/task_packaging/ale_instance.schema.json](schemas/task_packaging/ale_instance.schema.json) | [outputs/ale_instance/](outputs/ale_instance/); [outputs/ale_instance/.gitkeep](outputs/ale_instance/.gitkeep) | Reserved output directory for ALEInstance: accepted task bundle with separated public and private resources |
| [schemas/difficulty_quality_filtering/difficulty_report.schema.json](schemas/difficulty_quality_filtering/difficulty_report.schema.json) | [outputs/difficulty_report/](outputs/difficulty_report/); [outputs/difficulty_report/.gitkeep](outputs/difficulty_report/.gitkeep) | Reserved output directory for DifficultyReport: valid-rollout statistics and task acceptance decisions |
| [schemas/repo_env_building/environment_manifest.schema.json](schemas/repo_env_building/environment_manifest.schema.json) | [outputs/environment_manifest/](outputs/environment_manifest/); [outputs/environment_manifest/.gitkeep](outputs/environment_manifest/.gitkeep) | Reserved output directory for EnvironmentManifest: pinned environment, dependencies, setup, and resource policy |
| [schemas/license_gate/license_decision.schema.json](schemas/license_gate/license_decision.schema.json) | [outputs/license_decision/](outputs/license_decision/); [outputs/license_decision/.gitkeep](outputs/license_decision/.gitkeep) | Reserved output directory for LicenseDecision: resource-specific admission decisions and obligations |
| [schemas/paper_linking/paper_manifest.schema.json](schemas/paper_linking/paper_manifest.schema.json) | [outputs/paper_manifest/](outputs/paper_manifest/); [outputs/paper_manifest/.gitkeep](outputs/paper_manifest/.gitkeep) | Reserved output directory for PaperManifest: paper versions and repository-to-paper evidence |
| [schemas/reference_reproduction/reference_result.schema.json](schemas/reference_reproduction/reference_result.schema.json) | [outputs/reference_result/](outputs/reference_result/); [outputs/reference_result/.gitkeep](outputs/reference_result/.gitkeep) | Reserved output directory for ReferenceResult: successful task solution and private replay evidence |
| [schemas/repo_discovery/repo_discovery_analysis.schema.json](schemas/repo_discovery/repo_discovery_analysis.schema.json) | Agent-analysis output placeholder; no separate output directory yet | Planned structured analysis output from the repo discovery agent for the stage to incorporate into RepoManifest; currently an empty file |
| [schemas/repo_discovery/repo_manifest.schema.json](schemas/repo_discovery/repo_manifest.schema.json) | [outputs/repo_manifest/](outputs/repo_manifest/); [outputs/repo_manifest/.gitkeep](outputs/repo_manifest/.gitkeep) | Reserved output directory for RepoManifest: pinned repository identity, source metadata, and evidence |
| [schemas/reproducibility_analysis/reproduction_plan.schema.json](schemas/reproducibility_analysis/reproduction_plan.schema.json) | [outputs/reproduction_plan/](outputs/reproduction_plan/); [outputs/reproduction_plan/.gitkeep](outputs/reproduction_plan/.gitkeep) | Reserved output directory for ReproductionPlan: selected experiments, commands, metrics, and resource assumptions |
| [schemas/candidate_rollouts/rollout_result.schema.json](schemas/candidate_rollouts/rollout_result.schema.json) | [outputs/rollout_result/](outputs/rollout_result/); [outputs/rollout_result/.gitkeep](outputs/rollout_result/.gitkeep) | Reserved output directory for RolloutResult: one candidate attempt, its artifacts, score, failures, and cost |
| [schemas/repo_env_building/source_baseline_result.schema.json](schemas/repo_env_building/source_baseline_result.schema.json) | [outputs/source_baseline_result/](outputs/source_baseline_result/); [outputs/source_baseline_result/.gitkeep](outputs/source_baseline_result/.gitkeep) | Reserved output directory for SourceBaselineResult: original experiment results and scientific acceptance evidence |
| [schemas/quality_suitability_triage/suitability_report.schema.json](schemas/quality_suitability_triage/suitability_report.schema.json) | [outputs/suitability_report/](outputs/suitability_report/); [outputs/suitability_report/.gitkeep](outputs/suitability_report/.gitkeep) | Reserved output directory for SuitabilityReport: separate research-quality and ale-suitability assessments |
| [schemas/task_mining/task_spec.schema.json](schemas/task_mining/task_spec.schema.json) | [outputs/task_spec/](outputs/task_spec/); [outputs/task_spec/.gitkeep](outputs/task_spec/.gitkeep) | Reserved output directory for TaskSpec: task objective, public inputs, deliverables, and acceptance criteria |
| [schemas/task_mining/task_workspace_manifest.schema.json](schemas/task_mining/task_workspace_manifest.schema.json) | [outputs/task_workspace_manifest/](outputs/task_workspace_manifest/); [outputs/task_workspace_manifest/.gitkeep](outputs/task_workspace_manifest/.gitkeep) | Reserved output directory for TaskWorkspaceManifest: applied transformations, effective environment, initial state, and reset |
| [schemas/verifier_building/verifier_spec.schema.json](schemas/verifier_building/verifier_spec.schema.json) | [outputs/verifier_spec/](outputs/verifier_spec/); [outputs/verifier_spec/.gitkeep](outputs/verifier_spec/.gitkeep) | Reserved output directory for VerifierSpec: executable checks, hidden inputs, numerical criteria, and scoring policy |

</details>

<details>
<summary>task_examples and tests: example and test placeholders</summary>

| File / directory | Purpose |
|---|---|
| [task_examples/.gitkeep](task_examples/.gitkeep) | Track the empty example directory; no task example is included yet |
| [tests/.gitkeep](tests/.gitkeep) | Track the empty test directory; no runtime tests are included yet |

</details>

See [src/README.md](src/README.md) for stage inputs, outputs, and implementation boundaries. Package initializers declare responsibilities without runtime imports or exports. Configuration files are empty, and examples and tests remain placeholders.

## Proposed pipeline

```mermaid
flowchart TD
    A["Paper and repository discovery"] --> B["Raw research bundle"]
    B --> C["Source baseline execution"]
    C --> D{"Source baseline passes?"}
    D -- No --> X["Reject or repair source"]
    D -- Yes --> E["Workflow mining"]
    E --> F["Task decomposition"]
    F --> G["Task transformation and mutation"]
    G --> H["Task workspace construction"]
    H --> I["Task reference and verifier"]
    I --> J["Frontier-model rollouts"]
    J --> K{"Quality and difficulty gates pass?"}
    K -- No --> L["Revise or discard task"]
    K -- Yes --> M["ALE-style task family"]
```

## Agent workflow and typed contracts

The scaling bottleneck is not merely reading papers faster. It is compiling heterogeneous research artifacts into reliable agent environments. ALE-factory therefore treats the production system as a **multi-stage compiler**, not a single monolithic agent that receives a repository URL and improvises until an ALE task appears.

The workflow is divided into narrow stages with explicit responsibilities:

| Stage | Main responsibility | Typed output |
|---|---|---|
| 1. Repository discovery | Find and pin candidates, collect requirement evidence, and screen clear incompatibilities | `RepoManifest` |
| 2. License gate | Decide whether code, data, models, and generated artifacts may be used and redistributed | `LicenseDecision` |
| 3. Paper linking | Resolve and pin the official paper, version, venue, supplement, and implementation relationship; locate candidate claims and supporting experiments | `PaperManifest` |
| 4. Quality and suitability triage | Score research quality separately from production suitability; prioritize bounded claims with meaningful milestone dependencies and checkable outcomes | `SuitabilityReport` |
| 5. Reproducibility analysis | Assess profile feasibility; work backward from a selected conclusion to milestones, acceptance checks, cumulative resource estimates, and unresolved execution evidence | `ReproductionPlan` |
| 6. Environment building and source baseline | Pin dependencies, pass setup checks, and reproduce the original milestone chain, retaining private intermediate evidence and measured costs | `EnvironmentManifest` + `SourceBaselineResult` |
| 7. Task mining and workspace construction | Mine a bounded parent task with dependent milestones, apply transformations, and freeze its clean initial workspace; declare any curriculum variants separately | `TaskSpec[]` / `TaskGraph` + a `TaskWorkspaceManifest` per task |
| 8. Task reference reproduction | Reproduce each transformed task milestone by milestone, validate handoffs and checkpoints, then replay the complete solution from the initial state under task limits | `ReferenceResult` |
| 9. Verifier building | Check milestone artifacts, cross-step consistency, and the final scientific conclusion; separate partial credit from full pass and accept valid alternative implementations | `VerifierSpec` |
| 10. Candidate rollouts | Use labeled milestone probes for inexpensive screening; repeatedly evaluate promising complete tasks from the same initial state under a fixed total budget | `RolloutResult[]` |
| 11. Difficulty and quality filtering | Verify admission evidence and diagnose milestone failures; accept, revise, or reject using valid end-to-end evidence tied to model, harness, reasoning effort, and budget | `DifficultyReport` |
| 12. Packaging | Freeze the accepted whole task and milestone definitions; separate public inputs, private reference/checkpoints, and explicitly labeled curriculum or trajectory exports | `ALEInstance` |

```mermaid
flowchart TD
    A["Repository discovery"] --> B["License gate"]
    B --> C["Paper linking"]
    C --> D["Quality and suitability triage"]
    D --> E["Reproducibility analysis"]
    E --> F["Environment and source baseline"]
    F --> G["Task mining and workspace construction"]
    G --> H["Task reference reproduction"]
    H --> I["Verifier building"]
    I --> J["Candidate rollouts"]
    J --> K["Difficulty and quality filtering"]
    K --> L["Versioned ALE instance"]
```

### Deterministic code first, agents where judgment is needed

Any operation that can be made deterministic should be implemented as a parser, rule, or executable check. Repository metadata, commit SHAs, license files, dependency files, tests, Dockerfiles, paper identifiers, checksums, and benchmark outputs should not be repeatedly reinterpreted by language models.

Agents are most valuable where semantic judgment is unavoidable:

- deciding what a repository and paper actually contribute;
- distinguishing the official implementation from a third-party reproduction;
- separating research quality from ALE suitability;
- selecting meaningful reproduction targets;
- mining realistic task boundaries and task graphs;
- proposing semantic-preserving task transformations;
- diagnosing why a reference or candidate execution failed;
- designing verifier logic for domain-specific scientific outcomes.

This division reduces cost and variance while making agent decisions inspectable.

### Stage contract

Every stage consumes validated typed artifacts and emits a new artifact. Agents communicate through these contracts rather than through unstructured summaries. A stage reads all required upstream artifacts, not only the preceding stage's output.

The source-level `EnvironmentManifest` and `SourceBaselineResult` feed task mining. Each proposed task is materialized as a `TaskWorkspaceManifest` before reference execution. Reference validation, candidate rollouts, and packaging use the same versioned task definition and initial workspace. The stage table above defines the remaining artifact dependencies.

The current branch groups `schemas/` by the twelve production stages as follows (the JSON files remain empty placeholders):

```text
schemas/
    repo_discovery/
        repo_discovery_analysis.schema.json
        repo_manifest.schema.json
    license_gate/
        license_decision.schema.json
    paper_linking/
        paper_manifest.schema.json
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
    verifier_building/
        verifier_spec.schema.json
    candidate_rollouts/
        rollout_result.schema.json
    difficulty_quality_filtering/
        difficulty_report.schema.json
    task_packaging/
        ale_instance.schema.json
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

The first production profile admits **CPU-only, fully computational, bounded, automatically verifiable tasks**. This is ALE-factory's initial production policy, not a claim about the requirements or domain coverage of the official ALE benchmark. The following requirements are design specifications; the current scaffolds do not implement these gates or fields yet.

Admission has three scopes: the **source repository**, a **selected experiment or workflow**, and a **generated task revision**. Stages 1, 5, and 11 are the main screening, feasibility, and final difficulty decision points. Stage 2 retains license approval; stages 6, 8, and 9 produce the execution and verification evidence needed to close the corresponding gates. A failure blocks the affected scope and its dependent artifacts, while other usable experiments and sibling tasks may continue.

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
| Demonstrated solvability | The selected source workflow has a validated baseline or validated repair, and each resulting task has a successful reference solution replayed within its own limits. | Source failure/repair evidence where relevant, `SourceBaselineResult`, and task-specific `ReferenceResult`. |
| Substantive work and calibrated difficulty | The transformed task requires meaningful expert work and meets the configured difficulty band for the specified target agent. | Public workspace and shortcut checks; required reasoning/implementation/debugging steps; valid rollout counts, successes, failure diagnoses, and cost. |

Physics, chemistry, and biology remain eligible domains: numerical simulation or analysis of supplied experimental data can qualify. A target requiring a new material synthesis or cell-culture experiment does not qualify for this profile. Eligibility follows the selected execution path rather than the field name.

The GPU restriction covers experiment execution and evaluation. Model inference for the factory or candidate agent has a separate budget. Required assets may be prepared once, but their acquisition, rights, size, and preparation cost must be recorded; hidden per-rollout setup costs must not disappear from the budget. A GPU-intensive training repo may yield a CPU inference or algorithm task if that target independently satisfies these conditions. Record the exact reproduced claim, configuration, and scale; validate any reduced-scale result without describing it as full reproduction of the original training experiment.

Resource limits belong in a versioned policy, with later implementation in `configs/budgets.yaml` and `configs/pipeline.yaml`. These configuration files are currently placeholders. Numeric limits must be set for an actual production run; this design does not invent universal runtime, memory, or rollout thresholds.

#### Stage ownership and required evidence

| Stage / artifact | Information the stage must collect or consume | Gate decision and handoff |
|---|---|---|
| 1. `repo_discovery` / `RepoManifest` | Repository identity and pinned commit; relevant README, code, dependency and license files; available workflows; stated CPU/GPU, physical-experiment, data, service and platform requirements, each with source evidence. | Exclude clearly incompatible candidates at the narrowest supported scope. Preserve unknowns for later verification. This is a static screen, not proof of execution or license approval. |
| 2. `license_gate` / `LicenseDecision` | The relevant asset inventory, per-asset terms, intended use/distribution, and unresolved permissions. | Apply the mandatory license policy. Newly discovered or substituted assets return to this gate; unresolved required permissions block their use. |
| 4. `quality_suitability_triage` / `SuitabilityReport` | Repository and paper evidence, method clarity, workflow relevance, likely verifiability, and obvious feasibility or cost risks. | Rank research quality separately from production suitability. Carry unresolved runtime claims to stage 5; paper reputation is not an empirical difficulty result. |
| 5. `reproducibility_analysis` / `ReproductionPlan` | A selected experiment/workflow ID and exact target; paper-to-code mapping; task-type possibilities; required data and dependencies; ordered commands; expected outputs, metrics and tolerances; seeds; resource estimates; known failures and repair hypotheses; unresolved checks. | Decide whether there is an actionable plan within the profile, a repair investigation, or a confirmed blocker. Attach concrete checks for stage 6. Estimates and README claims remain unverified until execution provides evidence. |
| 6. `repo_env_building` / `EnvironmentManifest` + `SourceBaselineResult` | Stage 5's plan and unresolved checks; actual CPU-only installation, input access, reset/smoke results, bounded source execution, scientific metrics, resource measurements, and failure/repair logs. | Confirm or overturn feasibility using measured evidence. Installation or a smoke test alone cannot pass scientific reproduction. A failed source can enter the bounded repair path below. |
| 7–9. Task construction, reference reproduction, and verifier building / `TaskSpec`, `TaskWorkspaceManifest`, `ReferenceResult`, `VerifierSpec` | Exact transformed task and initial state; public inputs and allowed tools; private reference separation; task-specific budgets; successful reference replay; verifier acceptance of valid outputs and rejection of meaningful failures; reset and stability evidence. | Establish that this particular task is solvable and checkable within the profile. Recheck changed dependencies, assets and resources; inherited source evidence does not automatically validate a transformed task. |
| 10. `candidate_rollouts` / `RolloutResult[]` | Fixed task/workspace/environment/verifier versions; model and harness configuration; tool/network policy; trial seeds and limits; outcomes, logs, costs and failure categories. | Produce valid empirical observations. Distinguish infrastructure/verifier failures from valid candidate failures; retain invalid attempts for diagnosis and cost accounting. |
| 11. `difficulty_quality_filtering` / `DifficultyReport` | Current upstream eligibility decisions, source and task reference evidence, verifier health, all rollout outcomes, valid trial count, successes/pass rate, failure diagnoses, execution costs, and versioned acceptance policy. | Make final task-level quality and difficulty admission. Pass, request revision/revalidation, assign another difficulty band, or reject for the current pool. Missing mandatory evidence cannot be waived because the measured success rate is low. |

`DifficultyReport` is the output of stage 11, after task generation and stage 10 rollouts. Any difficulty estimate made during discovery, triage, or reproducibility analysis is provisional. Computational expense and repository complexity do not establish agent difficulty.

#### Reproduction and repair require different evidence

| Task type | Permitted initial state | Required evidence before task release |
|---|---|---|
| Reproduce | The source contains a bounded result with enough material to reconstruct it. | A successful source baseline and a successful task-specific reference replay, both checked against explicit outcomes. |
| Repair / diagnose | The selected initial implementation, configuration, dependency integration, or environment may fail. | A reproducible initial failure, externally specified expected behavior, a validated repair, and a verifier that distinguishes the broken and repaired states. Preserve the broken state for the candidate and the repair as private reference evidence. |
| Complete / port / extend / other transformations | The initial task can differ from the working source workflow and may not pass initially. | A task-specific goal, workspace and environment plus a new successful reference replay; the source baseline alone does not establish solvability. |

For a naturally broken source, stage 5 records the failure hypothesis and a bounded repair plan; stage 6 preserves the original failure and validates a repaired baseline. Stage 7 can then construct a repair task from the recorded broken snapshot, and stage 8 must replay a successful repair from that snapshot under task limits. The agent environment must still start and provide the tools needed to attempt the repair. If a working outcome cannot be established, keep the candidate pending or reject it; do not publish the unresolved failure as a difficult task.

#### Keep observations, policy, and decisions separate

The planned contracts should carry the following information in their relevant artifacts or shared stage records; these are design fields, not an additional implemented schema or top-level stage.

| Information | Planned contents |
|---|---|
| Subject and lineage | `source_id`, pinned commit, `experiment_id` or workflow ID, `task_id` and `task_revision` when applicable; `scope = repo / experiment / task`. |
| Observed facts | `requires_gpu`, `requires_physical_experiment`, `requires_external_service`, environment/data requirements, and estimated or measured resource usage. Requirement flags support `true / false / unknown`; absence of a README warning is not evidence of `false`. |
| Evidence | Repository path/URL and revision, paper section, artifact/log/measurement references, collection time, and whether a finding is declared, inferred, or measured. Keep unresolved assumptions and confidence where relevant. |
| Applied policy | Policy ID/version, allowed execution profile, resource limits, required checks, and target-agent difficulty band. Preserve source facts when the policy changes. |
| Check and decision | Stage and criterion, `pass / reject / needs_validation`, reason, supporting evidence, and affected scope. Stage 11's aggregate accept/revise/reject decision remains separate from individual check results. |
| Follow-up | Missing evidence, next check and responsible stage, or a bounded revision/repair request. |
| Evidence freshness | Upstream artifact and environment/verifier versions. Changed inputs invalidate affected decisions and downstream evidence. |

`pass` means the checks owned by that stage and scope are satisfied; it is not blanket approval for release. `needs_validation` permits only the preparation or diagnostic steps needed to resolve the uncertainty, subject to existing permission and resource gates. It cannot satisfy a mandatory release check. `reject` blocks the named subject and its dependent artifacts under the current policy, while retaining the reason for possible later reconsideration.

A task that misses the current difficulty band need not invalidate its mother repository. It can be revised or routed to another configured pool, while other experiments and task variants remain independently eligible.

### Source baseline and task reference

Two execution records serve different purposes:

| Record | Evidence | Reuse boundary |
|---|---|---|
| `SourceBaselineResult` | The selected original experiment runs and meets its scientific acceptance criteria | Tasks sharing the same source revision, experiment, data, and environment |
| `ReferenceResult` | A particular transformed task has a working solution | One task revision and its materialized workspace |

Stage 6 owns the source baseline after installation and smoke checks; a smoke check alone does not establish scientific reproduction. The baseline covers the selected bounded experiment, not necessarily the whole paper. Stage 7 uses this evidence to mine and construct tasks, and stage 8 validates every resulting variant. This separates the source reproduction before mining from the task reproduction after transformation.

The trusted agent may spend more effort finding a solution. Its final solution must still be replayed from the frozen task workspace under the task's allowed runtime tools, network policy, and execution resource limits. Reference-only access must not be necessary to execute that solution. Private tests and expected outputs remain on the evaluator side.

### Sequential milestone mining and reproduction

**Design status:** this method extends the existing 12 stages and their planned contracts. It is a documentation-level design; milestone execution, checkpoint handling, and trajectory export are not implemented.

#### Mine a conclusion and its dependencies

Stages 3–5 identify one bounded scientific conclusion and trace backward to the evidence needed to establish it. Stage 7 turns the validated source workflow into a transformed task with explicit milestone dependencies. For example:

| Milestone | Required artifact | Dependency and acceptance evidence |
|---|---|---|
| M1: define the experiment | Prepared inputs, mathematical formulation, fixed evaluation protocol | Validate dimensions, assumptions, data splits, and input provenance |
| M2: implement the method | Executable algorithm or repaired component | Consume M1's inputs and satisfy its specification and scientific invariants |
| M3: reproduce the main experiment | Computed metrics, result tables, and execution records | Run the actual M2 implementation under M1's protocol |
| M4: establish the selected conclusion | Baseline/ablation comparison and supported conclusion | Derive the comparison from the recorded experiments; run required controls |

Prefer real producer–consumer dependencies. A list of unrelated tasks, or a longer sequence of downloads and existing scripts, is not sufficient. Preserve genuine branches as a DAG and execute them in dependency order; do not invent serial dependencies between independent experiments. The endpoint is the selected conclusion, not necessarily every claim in the paper. If available evidence does not support that claim, revise the target or reject it rather than manufacture agreement.

One end-to-end parent `TaskSpec` owns the milestone graph and final deliverable. Its milestones are internal work units, not automatically independent benchmark tasks. Separately derived curriculum tasks may start from an explicitly supplied predecessor checkpoint; each has its own task identity, initial workspace, and evaluation conditions. Public instructions specify goals, required deliverables, and relevant constraints. The factory's detailed solution plan and private intermediate answers remain withheld.

#### Reproduce in sequence, then validate the complete execution

Stage 6 follows the planned milestones using the original source workflow to establish `SourceBaselineResult`. Stage 8 repeats this process for each transformed task; the original baseline alone cannot prove that a task with removed or repaired components is solvable.

1. Start from the frozen task workspace and pinned environment. Before each milestone, check its declared inputs and acceptance conditions.
2. Execute it using the actual validated artifacts from its predecessors. Save commands, patches, observations, outputs, input/output artifact references, seeds, checks, elapsed time, and resource use.
3. Save a checkpoint only with its originating task revision, environment, predecessor versions, and validation status. Construction may retry a failed milestone from a compatible checkpoint; record failed attempts, extra hints, manual repairs, and reference-only access.
4. When an upstream artifact or rule changes, invalidate affected downstream checkpoints and results. Recompute those descendants before reusing the chain.
5. After the final milestone, replay the complete solution from the original initial state under the task's allowed tools and execution resources. Regenerate intermediate artifacts; do not import private reference checkpoints into this replay. Stage 9 audits this evidence with the final verifier and routes failures back for repair.

The whole task has a cumulative execution budget; reaching a milestone does not reset its time, token, or tool-call limits where configured. Reference search and construction costs are recorded separately from final replay and candidate rollout costs. Milestone checks guide construction, while the final verifier establishes full-task acceptance. Full pass requires the declared mandatory deliverables, scientific constraints, and final-result criteria; a high average milestone score alone does not suffice. Accept alternative implementations and execution orders that satisfy those requirements.

#### Reference workflow and agent trajectory are different artifacts

Sequential construction produces a useful **reference workflow**, including checkpoints and repair history. Merging milestone logs is allowed as an indexed construction record, but does not by itself create a successful autonomous rollout.

A combined execution record must have compatible boundary states, actual predecessor artifacts, and all interventions recorded. A scripted replay can establish execution feasibility; it does not establish that an agent discovered the solution. Exporting an agent training trajectory additionally requires authentic prompts, observations, actions, and context handoffs using only the declared information and tool policy. Do not insert fabricated transitions or silently remove oracle hints. If these conditions cannot be established, retain the segments as reference evidence or run a fresh complete agent rollout. Label assisted curriculum traces separately.

#### Screen cheaply and calibrate the whole task

After reference and verifier validation, stages 10–11 use two levels of evaluation:

- **Milestone probes:** use explicitly declared starting checkpoints, hints, and small budgets to locate understanding, implementation, and integration bottlenecks. These are screening or curriculum measurements; a local failure or short-budget timeout is not an end-to-end difficulty claim.
- **Complete rollouts:** evaluate promising parent tasks repeatedly from their clean initial state under a fixed, sufficient total budget. Retain model/version, harness, reasoning effort, context/tool policy, valid trial counts, full-pass rate, partial score, milestone progress, failures, and cost. Do not supply reference checkpoints between milestones.

Local pass rates cannot be multiplied into a whole-task pass rate: mistakes, recovery, and context accumulate across the chain. Diagnose broken inputs and verifiers separately from valid agent failures. Dependency depth and longer runtime are useful descriptors, but neither proves ALE-level difficulty. Any comparison to an ALE evaluation must identify the benchmark version, task scope, and budget used.

#### Carry milestone evidence through existing contracts

These are planned extensions to existing records, not new schema implementations or additional production stages.

| Existing record | Milestone information to carry |
|---|---|
| `ReproductionPlan` | Selected conclusion, paper evidence, milestone IDs and dependencies, required inputs/outputs, acceptance criteria, feasibility gaps, and estimated cumulative budget |
| `SourceBaselineResult` | Original milestone execution evidence, intermediate artifacts, validation status, and measured costs |
| `TaskSpec` / `TaskGraph` + `TaskWorkspaceManifest` | Parent task and milestone ownership, transformed dependencies, public visibility, frozen start/reset policy, and any separately declared curriculum checkpoint |
| `ReferenceResult` | Per-milestone attempts and checkpoint lineage, interventions, complete replay evidence, and whether a record is a reference workflow or an actual agent rollout |
| `VerifierSpec` | Milestone checks, cross-step consistency, final-result conditions, and separate partial-credit/full-pass rules |
| `RolloutResult` / `DifficultyReport` | Probe versus complete-run mode, supplied assistance, configuration and total budget, milestone progress, end-to-end outcomes, failure diagnosis, and costs |
| `ALEInstance` | Accepted parent task, milestone graph, matched verifier/evidence versions, and separate public inputs, private reference evidence, and labeled optional curriculum/trajectory exports |

Stage 12 packages the full task as one evaluation unit. Reference checkpoints are private unless explicitly exposed in a separate curriculum variant. Keep the parent, its milestone variants, and related mutations in the same dataset split to prevent a training checkpoint or intermediate answer leaking into the corresponding evaluation task.

### Materializing a task workspace

Stage 7 owns the deterministic `build_task_workspace(...)` operation through its `build_task_workspace.py` substep, delegated to `src/sandbox/workspace.py` and `builder.py`. The mining agent proposes transformations; the stage applies them, checks the resulting files and environment, and emits a `TaskWorkspaceManifest`. These modules currently contain goal documentation only. This is a substep of stage 7, not an additional top-level stage.

The manifest records the task ID and revision, base source/environment references, applied transformations and parameters, effective task environment, frozen initial workspace, public asset list, and reset procedure. Withheld reference resources remain in evaluator storage and are not included in the candidate's workspace or image.

Porting and migration tasks may require different dependencies from the source baseline. Construct and validate a task-specific environment when needed. Each rollout starts from the same initial state; successful reference output must never become the next candidate's starting state. Packaging reuses the evaluated workspace and environment without rebuilding them into a different task.

### One authoritative schema definition

| Location | Planned responsibility |
|---|---|
| `src/contracts/models/*.py` | Authoritative typed data models, retaining the existing per-stage split |
| `schemas/<stage>/*.schema.json` | Exchange schemas generated from those models and grouped by production stage |
| `src/contracts/models/common.py` | Shared artifact references, version metadata, and evidence references |
| `src/contracts/validation/` | Cross-field and cross-artifact consistency checks |
| `src/contracts/models/schema_export.py` | Generate exchange schemas and maintain the model-to-filename mapping |
| `src/verification/` | Execute submissions and evaluate scientific outcomes |

Do not independently maintain Python field definitions and JSON Schemas. A second monolithic `schema.py` is unnecessary with the existing contract split. Keep `schema_version` separate from `task_revision`: changing task content or acceptance criteria invalidates affected downstream evidence even when the data format is unchanged.

`schemas/` currently contains twelve stage directories and fifteen empty schema placeholders; `outputs/` remains organized by artifact type. `repo_discovery/repo_discovery_analysis.schema.json` is reserved for structured agent analysis, while `repo_discovery/repo_manifest.schema.json` is reserved for the repository record assembled by the stage. Currently, `src/contracts/models/schema_export.py` only exports `DiscoverySpec` to `schemas/discovery_spec.schema.json`; export mappings for the stage-grouped artifact schemas and full validation are not yet connected, and the empty placeholders cannot be used directly as runner output schemas.

### Batch identity, retries, and artifact storage

| Scope | Unit of execution |
|---|---|
| Stages 1–6 | Source revision and selected reproduction targets |
| Stage 7 | One source produces one or more task definitions and initial workspaces |
| Stages 8–12 | Each task revision progresses independently |
| Stage 10 trials | Each target-agent configuration and rollout attempt |

Execution records must identify `source_id`, `task_id` (absent for source-only stages), `task_revision`, `stage_name`, and `attempt_id`, together with input artifact versions and relevant configuration. Rollout records additionally identify the evaluated model and harness. The existing `RunContext`, `StageRun`, `StageFailure`, and `PipelineRun` design carries these records.

Persist dependencies between artifacts so that a failed variant blocks its descendants, while sibling tasks and successful source preparation remain reusable. Changing a task, environment, or verifier invalidates the affected downstream reference, evaluation, or packaging evidence; recovery starts at the earliest affected stage. Stage 12 uses only accepted evidence bound to the current artifact versions.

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

The trusted reference reproducer may use a stronger model, longer context, more tools, network access, and human fallback. Its purpose is to establish that the task is solvable and to generate reference outputs, metrics, logs, and a successful patch.

The verifier must not require:

```text
candidate_patch == reference_patch
```

It should instead execute the candidate and check tests, scientific invariants, numerical metrics, artifacts, hidden inputs, resource constraints, and repeated-run statistics. Multiple valid implementations must be accepted when they satisfy the same observable contract.

### Empirical difficulty calibration

Difficulty is measured against specified target agents rather than inferred from paper reputation or code size. For each candidate task, the factory records the model, harness, tool policy, rollout count, successes, failure categories, and execution cost.

Stage 11 applies the [stage-specific admission requirements](#admission-policy-and-evidence-by-stage) to the current task revision. Success-rate denominators use valid candidate evaluations; infrastructure outages and verifier faults require diagnosis and replacement trials, not counting as evidence of task difficulty. The report retains total, valid, and invalid attempt counts and their costs. A candidate-caused timeout under a healthy, correctly configured environment can be a valid failure. Enough valid trials must satisfy the configured policy before admission.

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

### Final ALE instance contract

The packaged unit keeps public task resources separate from private truth:

```yaml
task_id: ale_example_000173
schema_version: "0.1"
task_revision: 1
source_baseline_ref: "<validated-source-baseline>"
task_workspace_ref: "<evaluated-task-workspace-manifest>"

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
  instruction: "<bounded-research-task>"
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

difficulty:
  evaluated_model: "<model-id>"
  rollouts: 8
  successes: 1

provenance:
  pipeline_version: v0.1
  task_miner_version: v0.1
  verifier_builder_version: v0.1
  generated_at: "<timestamp>"
```

Provenance is mandatory because changes to discovery rules, prompts, models, environment builders, task miners, and verifiers can all change dataset quality.

### Development strategy

Begin with one manually selected repository–paper pair and one bounded task. Implement the contracts, source baseline, task workspace, reference replay, verifier, candidate rollout, and packaging end to end. Then expand to a curated development set of roughly 20–30 high-quality pairs to exercise stage validation, failures, retries, and recovery. Only after the factory is stable should discovery expand to hundreds or thousands of projects. Collecting a very large raw repository pool before the downstream contracts are reliable creates inventory, not usable ALE data.

Keep the `agents/`, `stages/`, and `contracts/` separation described in [the source architecture guide](src/README.md). The current scaffold retains the existing `src/` package layout. Adding `pyproject.toml`, migrating to `src/ale_factory/`, and excluding generated runtime artifacts through `.gitignore` remain later implementation tasks; no dependencies or executable configuration have been added at this stage.

The core research questions are therefore:

1. **Workflow:** how can research artifacts be compiled into executable agent tasks?
2. **Contracts:** how can specialized agents collaborate reliably, recover from failure, and remain auditable?
3. **Verification and calibration:** how can the factory prove that a task is valid, solvable, non-trivial, and in the intended difficulty band?

The workflow and contracts determine whether ALE data can be produced at scale; verifier quality and empirical calibration determine whether the resulting data is valuable.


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
- **Releasable task:** a frozen initial workspace, sufficient public information, substantive work without an exposed answer shortcut, a successful task-specific reference replay, stable private verification, and empirical difficulty within the configured target band.

A one-command source baseline can still provide useful raw material for a transformed task. An initially broken repository can enter a bounded repair investigation; unresolved source failures cannot enter the released task pool. Admission and rejection apply to the identified repository, experiment, or task scope.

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

A trusted executor runs the selected original workflow in stage 6, before task transformation, and produces `SourceBaselineResult`. It records:

- successful commands and intermediate states;
- output files and schemas;
- numerical metrics and tolerances;
- feasibility and constraint checks;
- runtime and resource usage;
- tables, figures, logs, and checkpoints;
- environment and dependency information.

These artifacts form source-level **private reference evidence** and must remain inaccessible to the evaluated agent. They do not replace the task-specific `ReferenceResult` produced after each transformation in stage 8.

### 5. Workflow mining and task decomposition

The factory extracts a workflow graph from the paper, repository, and reference run:

```text
environment setup
      ↓
data preparation
      ↓
model / algorithm implementation
      ↓
software or solver integration
      ↓
experiment execution
      ↓
analysis and artifact generation
```

A bounded subgraph supporting a selected conclusion becomes one candidate parent task. Preserve its producer–consumer dependencies as internal milestones; do not flatten the chain into unrelated tasks. Stage 8 reproduces those milestones in sequence and validates the full execution. Standalone milestone tasks are optional, explicitly assisted curriculum variants. See [sequential milestone mining and reproduction](#sequential-milestone-mining-and-reproduction) for checkpoint, trajectory, and evaluation rules.

### 6. Task transformation

The complete repository should not normally be exposed unchanged. Otherwise, many tasks collapse into installing dependencies and running the authors' reproduction script.

Candidate transformations include:

| Transformation | Example |
|---|---|
| Reproduce | Reproduce one table, figure, or benchmark result |
| Repair | Fix a broken implementation, config, environment, or API integration |
| Complete | Implement a removed module from the paper specification |
| Port | Replace one solver, library, backend, or file format |
| Extend | Run on new data, instances, scales, or parameter regimes |
| Diagnose | Identify and correct a numerical or performance regression |
| Ablate | Remove or replace a component and reproduce the comparison |
| Generalize | Apply the method to held-out or out-of-distribution cases |

Transformations must preserve the semantics of the original expert workflow. They should not introduce artificial complexity that a real practitioner would never encounter.

### 7. Mutation for scalable task families

After a seed task has been validated, controlled mutations can create a family of related tasks:

- replace a dataset or benchmark family;
- change problem scale or sparsity;
- move to an out-of-distribution parameter regime;
- remove a preprocessing, modeling, or algorithmic component;
- change a solver or software backend;
- migrate across API or dependency versions;
- inject a realistic correctness or performance failure;
- alter resource limits;
- hold out configurations, instances, or experiment branches.

Each mutation requires a fresh reference execution and verifier calibration. A mutation is not accepted merely because it is syntactically valid.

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

The exact schema is provisional. It should eventually support deterministic grading, judge-based grading where unavoidable, provenance, resource limits, and multiple task variants derived from one seed project.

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

Verifier design is the central bottleneck. Domains with strong executable semantics and deterministic or tolerance-based checks should be prioritized.

## Difficulty curriculum

| Level | Environment transformation | Primary capability |
|---|---|---|
| 1 | Complete repository; reproduce a bounded experiment | Environment setup and execution |
| 2 | Experiment script or configuration missing | Paper understanding and workflow reconstruction |
| 3 | Core module partially removed | Algorithm implementation and integration |
| 4 | New dataset, instance family, backend, or OOD regime | Generalization and debugging |
| 5 | Partial repository; agent builds most of the pipeline from the paper | Long-horizon expert research work |

Difficulty is empirical, not assumed. Candidate tasks should be calibrated with repeated frontier-model rollouts and filtered using success rate, trajectory quality, execution cost, and failure-mode diversity.

The milestone graph provides a second curriculum axis: begin with a declared predecessor checkpoint, expand the required suffix of the workflow, and eventually evaluate the whole chain from the original initial state. These variants need separate difficulty measurements and remain in the same dataset split. More milestones or less assistance does not guarantee a particular pass rate.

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
10. **Realism:** the transformed task remains representative of expert work.

These gates are closed progressively using the [stage-owned evidence](#admission-policy-and-evidence-by-stage). Stage 11's `DifficultyReport` must reference current decisions and execution evidence; stage 12 packages only the accepted task revision. Missing mandatory evidence remains `needs_validation`, not a pass.

## Leakage and contamination controls

Public repositories create shortcut and benchmark-contamination risks. Evaluation tasks may require:

- network-disabled sandboxes;
- frozen and transformed repository snapshots;
- removal of answer-producing scripts and generated artifacts;
- held-out projects, commits, instances, or private extensions;
- similarity and provenance checks;
- train/evaluation separation at the project-family level;
- private task transformations and hidden tests.

Public-project tasks may still be useful for training, prototyping, and verifier development. High-stakes evaluation should rely on stronger held-out and privacy controls.

## Failure modes

The factory must explicitly handle:

### Reproducibility failure

Missing data, unreported seeds, dependency rot, hardware assumptions, and incomplete instructions are common. Failed reference reproduction triggers rejection or a separate repair process—not automatic task publication.

### Solution leakage

A repository may already contain the complete solution or a one-command reproduction path. The factory must transform the environment and verify that the intended work cannot be bypassed.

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
reproduce / repair / complete / port / extend
        ↓
feasibility + objective + gap + runtime verifier
```

Candidate task families include solver integration, formulation recovery, preprocessing and presolve, algorithm-component implementation, experiment reproduction, version migration, scaling analysis, and performance-regression diagnosis.

The same factory can later expand to ML systems, scientific computing, control, communications, EDA, computational biology, geospatial analysis, and other fields with executable expert workflows.

## Relationship to synthetic task generation

ALE-factory can combine two complementary data sources:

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
- generate one bounded task family per project;
- build deterministic numerical verifiers;
- validate sandbox isolation and leakage controls.

### Phase 2 — Semi-automated factory

- extract experimental targets from papers and repositories;
- mine workflow graphs from reference traces;
- propose task boundaries and transformations;
- automate sandbox packaging;
- run model-based difficulty calibration;
- store rejection reasons and generation lineage.

### Phase 3 — Multi-domain scaling

- add domain-specific transformation libraries and verifiers;
- support professional licensed software where deployment permits;
- create held-out project and mutation pools;
- benchmark scaling behavior across model sizes and agent harnesses;
- produce training mixtures and contamination-resistant evaluation sets.

## Current status

This repository is at the design and early implementation stage. The current branch implements a Codex CLI runner, GitHub metadata/commit/snapshot interfaces, some typed repo discovery models and configuration loading, and an initial schema export for DiscoverySpec. The twelve production stages and most agents remain scaffolds, and repo discovery is not yet connected end to end; Claude Code, direct MCP adapters, and stage-grouped artifact-schema exports remain to be implemented. Interfaces and schemas will evolve as real seed projects are reproduced and converted into validated task families. The ALE exporter is only a scaffold; compatibility requires the actual downstream delivery specification.
