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

## Proposed pipeline

```mermaid
flowchart TD
    A["Paper and repository discovery"] --> B["Raw research bundle"]
    B --> C["Reference reproduction"]
    C --> D{"Reference run passes?"}
    D -- No --> X["Reject or repair source"]
    D -- Yes --> E["Workflow mining"]
    E --> F["Task decomposition"]
    F --> G["Task transformation and mutation"]
    G --> H["Sandbox construction"]
    H --> I["Private truth and verifier"]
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
| 1. Repository discovery | Find candidate repositories and collect objective metadata | `RepoManifest` |
| 2. License gate | Decide whether code, data, models, and generated artifacts may be used and redistributed | `LicenseDecision` |
| 3. Paper linking | Resolve the official paper, version, venue, supplement, and implementation relationship | `PaperManifest` |
| 4. Quality and suitability triage | Score research quality separately from suitability for ALE task production | `SuitabilityReport` |
| 5. Reproducibility analysis | Identify concrete tables, figures, algorithms, metrics, and experiments worth reproducing | `ReproductionPlan` |
| 6. Environment building | Pin dependencies and make the source repository execute successfully | `EnvironmentManifest` |
| 7. Task mining | Convert reproducible targets into bounded tasks or a dependency-aware task graph | `TaskSpec[]` / `TaskGraph` |
| 8. Reference reproduction | Produce at least one trusted successful implementation and its outputs | `ReferenceResult` |
| 9. Verifier building | Check scientific outcomes without requiring the candidate patch to match the reference patch | `VerifierSpec` |
| 10. Candidate rollouts | Run the target agent repeatedly in the isolated task environment | `RolloutResult[]` |
| 11. Difficulty and quality filtering | Estimate empirical difficulty, diagnose failures, and accept, revise, or reject the task | `DifficultyReport` |
| 12. Packaging | Freeze the accepted public and private artifacts into a releaseable unit | `ALEInstance` |

```mermaid
flowchart TD
    A["Repository discovery"] --> B["License gate"]
    B --> C["Paper linking"]
    C --> D["Quality and suitability triage"]
    D --> E["Reproducibility analysis"]
    E --> F["Environment building"]
    F --> G["Task mining"]
    G --> H["Reference reproduction"]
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

Every stage consumes validated typed artifacts and emits a new artifact. Agents communicate through these contracts rather than through unstructured summaries:

```text
RepoManifest
    ↓
LicenseDecision
    ↓
PaperManifest
    ↓
SuitabilityReport
    ↓
ReproductionPlan
    ↓
EnvironmentManifest
    ↓
TaskSpec / TaskGraph
    ↓
ReferenceResult
    ↓
VerifierSpec
    ↓
RolloutResult[]
    ↓
DifficultyReport
    ↓
ALEInstance
```

A practical schema layout is:

```text
schemas/
├── repo_manifest.schema.json
├── license_decision.schema.json
├── paper_manifest.schema.json
├── suitability_report.schema.json
├── reproduction_plan.schema.json
├── environment_manifest.schema.json
├── task_spec.schema.json
├── verifier_spec.schema.json
├── reference_result.schema.json
├── rollout_result.schema.json
├── difficulty_report.schema.json
└── ale_instance.schema.json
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

The first milestone should use a curated development set of roughly 20–30 high-quality repository–paper pairs. The objective is to make every stage, contract, validator, failure path, and retry mechanism work end to end. Only after the factory is stable should discovery expand from tens of projects to hundreds or thousands. Collecting a very large raw repository pool before the downstream contracts are reliable creates inventory, not usable ALE data.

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

A source should satisfy most of the following conditions before entering the factory:

- [ ] The project contains a meaningful executable workflow.
- [ ] The expected outputs are explicit or recoverable.
- [ ] Important outcomes can be checked automatically.
- [ ] The environment can be reproduced or sandboxed.
- [ ] The task requires multiple dependent steps.
- [ ] Completion requires non-trivial domain or software knowledge.
- [ ] The workflow cannot be reduced to running one existing command.
- [ ] The required data and software can be used under their licenses.
- [ ] A trusted reference execution succeeds under a pinned environment.

A source that cannot pass reference reproduction must not enter the production task pool.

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

### 4. Reference reproduction

A trusted executor runs the original workflow before task transformation. It records:

- successful commands and intermediate states;
- output files and schemas;
- numerical metrics and tolerances;
- feasibility and constraint checks;
- runtime and resource usage;
- tables, figures, logs, and checkpoints;
- environment and dependency information.

The resulting artifacts become **private truth**. They remain inaccessible to the evaluated agent.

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

A bounded subgraph becomes a candidate task. Task boundaries should preserve a meaningful long-horizon workflow while keeping execution cost and verification manageable.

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

## Quality gates

A task enters the released pool only if it passes all applicable gates:

1. **Provenance:** the source, commit, assets, and licenses are recorded.
2. **Reference validity:** the trusted implementation runs successfully.
3. **Isolation:** private truth and hidden tests are inaccessible.
4. **Solvability:** all required information exists in the sandbox.
5. **Non-triviality:** the task cannot be completed by invoking an exposed answer script.
6. **Verification:** success and important failure modes are machine-checkable.
7. **Stability:** reruns are reliable under the pinned environment.
8. **Cost:** runtime and resource requirements fit the target evaluation setting.
9. **Difficulty:** repeated model rollouts place the task in the intended band.
10. **Realism:** the transformed task remains representative of expert work.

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

This repository is at the design stage. The architecture above defines the intended production system and the first optimization-focused MVP. Interfaces and schemas will evolve as real seed projects are reproduced and converted into validated task families.
