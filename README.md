# paper2ale-anon

English | [简体中文](README.zh-CN.md)

The reported experiments used the Chinese prompts in this version. The English translation is provided for reference. Its performance has not been evaluated separately.

[Reproduction guide](#reproduction-guide) · [Offline checks](#offline-checks) · [Restore ablation inputs](#arms-a-and-b) · [Evaluate existing tasks](#harbor-evaluation)

**paper2ale-anon builds executable Agents’ Last Exam (ALE)-style tasks from research workflows.**

paper2ale-anon turns papers, research repositories, datasets, and scientific software environments into long-horizon, executable agent tasks. It discovers and screens research workflows, reproduces them in isolated workspaces, constructs public task instructions and private evaluation rubrics, and exports runnable Harbor tasks for candidate evaluation.

The unit of construction is a **complete research workflow**: its scientific objective, milestone dependency graph, existing experimental cases, and required deliverables. Tasks preserve the planning, implementation, debugging, experimentation, and integration that make expert work challenging.

[Quick start](#quick-start) · [Pipeline](#pipeline) · [Configuration](#configuration) · [Evaluation](#evaluation) · [Ablations](#ablation-experiments) · [Documentation](#documentation) · [Third-party notices](#third-party-notices)

## Pipeline

```mermaid
flowchart TD
    A["1. Repository and paper discovery"] --> B["2. License admission"]
    B --> C["3. Research quality and task suitability"]
    C --> D["4. Reproduction planning"]
    D --> E["5. Environment building and baseline reproduction"]
    E --> F["6. Task, private reference, rubrics, and environment recipe"]
    F --> G["7. Harbor export"]
    G --> P["8. Task package audit"]
    P --> H["Harbor candidate rollout"]
    H --> I["Independent verifier and scoring"]
    I --> V["Verifier/grading audit of selected trials"]
```

| Stage | Responsibility | Main artifacts |
|---|---|---|
| 1 · `repo_discovery` | Match repositories to papers, pin source revisions, and identify datasets and workflows | Source snapshots, repository manifests, discovery records |
| 2 · `license_gate` | Assess source and software licensing against admission policy | License evidence and admission decisions |
| 3 · `quality_suitability_triage` | Assess research quality, workflow suitability, and resource requirements | Quality, suitability, and triage reports |
| 4 · `reproducibility_analysis` | Plan workflow milestones, sequences, dependencies, and acceptance criteria | Reproduction plans and reports |
| 5 · `env_building_and_baseline_reproduction` | Inspect and build environments; reproduce, diagnose, repair, and finalize workflows | Reference workspaces, reproduction results, environment records, attempt history |
| 6 · `task_construction` | Write the public objective, locate private reference results, freeze rubrics, and collect the environment recipe | Taskspaces and `construction_manifest.json` |
| 7 · `harbor_export` | Package public inputs, candidate environments, private references, and verifier configuration | Harbor dataset, batch report, rollout job, and launcher |
| 8 · Task package audit | Before candidate rollout, check that the public requirements, experimental protocol, reference artifacts, and grading criteria agree. Verify that the task can run and that public files reveal no private answers. | Expert assessment of the task package |

The per-paper launcher runs Stages 1–7. In Stage 8, domain experts audit the exported task package. Once the package passes review, Harbor runs the candidate and a separate verifier grades the submission against the fixed rubric.

Stage orchestration, artifact checks, numerical comparisons, and score aggregation are handled in Python. Codex agents perform scientific analysis, planning, reproduction, task writing, and rubric-based judging. Pydantic models and semantic validators define the stage contracts.

## Quick start

Run commands from the repository root. The example below uses the supplied Clarabel configuration.

### 1. Prepare the runtime

- **Python 3.12** and `uv` for the two host environments.
- **Codex CLI**, authenticated on the host and in the execution environments that invoke it. Select models available to your account in the stage YAMLs.
- **Git** and GitHub credentials. Stage 5 fork operations use `GITHUB_TOKEN`, `GH_TOKEN`, or an authenticated `gh` CLI, in that order.
- **Docker and local `sbx`** for reproduction sandboxes; Docker for Harbor candidate and verifier containers. Set `runtime.sandbox.sbx_bin` to the installed executable.
- **Prepared base images and solver licenses** matching the selected configuration. The supplied configs reference the private image `docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1`; provision it or replace the configured images with suitable local images. The verifier image needs Codex, Python 3.11+, and venv/pip. Configure the scientific dependencies and licenses required by each workflow.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt

uv venv --python 3.12 .venv-harbor
uv pip install --python .venv-harbor/bin/python -r requirements-harbor.txt

source .venv/bin/activate
```

`requirements-dev.txt` includes the core dependency lock and test dependencies. The separate Harbor environment pins **Harbor 0.25.0**.

### 2. Review and check the paper configuration

Inspect `configs/clarabel/`, especially model names, budgets, source selection, sandbox settings, and output paths. Most workspace paths point to the sibling `../paper2ale-anon-workspaces/` directory.

```bash
./configs/clarabel/run_clarabel.sh --check-only
```

This checks configuration offline and prints the seven stage entries. Image availability, authentication, solver licensing, and scientific execution are verified during their respective runtime steps.

### 3. Construct and export tasks

```bash
./configs/clarabel/run_clarabel.sh
```

The launcher starts a fresh discovery run, processes the selected workflows, passes Stage 4/5 artifacts to Stage 6, and exports the resulting manifests through Stage 7. It prints stage and workflow statuses and the locations of reports, the Harbor dataset, and the generated rollout job.

The run directory saves the resolved `task_construction.yaml` and `harbor_export.yaml`. Workflows with available artifacts can continue downstream even when their upstream status is incomplete or blocked; missing required inputs are reported per workflow. Inspect the batch reports for the outcome of every item.

Launcher exit codes: `0` = export completed, `2` = required downstream artifacts missing, `1` = execution or export error, `130` = cancelled.

### 4. Run the exported evaluation

After the Stage 8 task package audit, set `BATCH` to the export directory printed by Stage 7:

```bash
BATCH='../paper2ale-anon-workspaces/harbor_exports/batch-REPLACE_ME'
.venv-harbor/bin/harbor run -c "$BATCH/rollout_job.yaml" --print-config
.venv-harbor/bin/harbor run -c "$BATCH/rollout_job.yaml" --dry-run
"$BATCH/run_rollout.sh"
```

The generated launcher first runs a model-free verifier sandbox probe, then starts Harbor. Stage 7 itself only exports files. Candidate authentication, verifier authentication, and solver licensing each need to be configured for the runtime that uses them. The optional `ALE_JUDGE_AUTH_B64` supplies verifier-only Codex authentication; see the [Harbor guide](docs/stage7_harbor_export.md) for setup, preflight diagnostics, AppArmor, and regrading.

## Configuration

Each paper has seven stage YAMLs and a launcher:

```text
configs/<paper>/
├── run_<paper>.sh
├── repo_discovery.yaml
├── license_gate.yaml
├── quality_suitability_triage.yaml
├── reproducibility_analysis.yaml
├── baseline_reproduction.yaml
├── task_construction.yaml
├── harbor_export.yaml
└── _presets/first_five_stages.yaml
```

`_presets/first_five_stages.yaml` binds the paper's stage files and orchestration settings. Shared admission policies, budgets, and export presets live in [`configs/_shared/`](configs/_shared/). Paper-specific `_presets/` directories provide additional budgets or experiment scopes where needed.

Supplied paper configurations include `clarabel`, `compressed_sensing`, `fast_path_planning`, `ipp`, `osqp`, `perspective_cuts`, `qoco`, `rimless_wheel`, `state_polynomials`, and `wpf`.

### Add a paper

```bash
paper=my_paper
cp -a configs/template "configs/$paper"
mv "configs/$paper/run_template.sh" "configs/$paper/run_$paper.sh"
sed -i "s|configs/template/|configs/$paper/|g" \
  "configs/$paper/_presets/first_five_stages.yaml"
```

Fill in the source repository, paper title, venue, and publication years in `repo_discovery.yaml`, then adjust the stage settings for the project. Configure models, resource limits, base images, network rules, licenses, and output locations before running:

```bash
"configs/$paper/run_$paper.sh" --check-only
"configs/$paper/run_$paper.sh"
```

For the paper launcher, `task_construction.yaml` may have `inputs: []` and `harbor_export.yaml` may have `manifests: []`: the launcher fills them from the current run. For direct stage invocation, provide explicit artifact bindings in those lists. Multi-repository workflows use `manual_check.source_repo_only: false` with complete `baseline_bindings`.

The launcher defaults to `.venv` for Stages 1–6 and `.venv-harbor` for export. Override the interpreters with `ALE_PYTHON` and `ALE_HARBOR_PYTHON`; the generated rollout script accepts `ALE_HARBOR_BIN`.

### Run stages separately

```bash
# Discovery through baseline reproduction
python scripts/manual_checks/manual_check_first_five_stages.py \
  --config configs/clarabel/_presets/first_five_stages.yaml

# Task construction with explicit inputs
python -m src.stages.task_construction.batch \
  --config configs/clarabel/task_construction.yaml

# Harbor export with explicit construction manifests
.venv-harbor/bin/python -m src.stages.harbor_export.batch \
  --config configs/clarabel/harbor_export.yaml
```

### Resume baseline reproduction

Use the saved check record to inspect and continue selected Stage 5 workflows:

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-REPLACE_ME/manual_check.json \
  --list-workflows

python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-REPLACE_ME/manual_check.json \
  --workflow-id YOUR_WORKFLOW_ID --check-only
```

Remove `--check-only` to execute the continuation. Repeat `--workflow-id` to select several workflows; add `--source-id` when IDs overlap across sources. Resume preserves the working repositories and attempt history, skips Stages 1–4 and environment preparation, and allocates additional attempts using the current baseline configuration. Continue from the newest saved run each time. See the [resume guide](docs/manual_check_resume.md) for required records and recovery boundaries.

## Evaluation

### Public workspace and private reference

The candidate starts from independent copies of the original discovery snapshots and public documents. The completed Stage 5 reproduction, reference results, and rubrics remain private. Each candidate repository uses `reproduction/` as its result entry point; source changes and outputs elsewhere remain inspectable.

Stage 6 runs the task-prompt → reproduction-result finder → rubric chain. Environment collection runs alongside it when inspection context is supplied. Its environment configuration is TOML text plus recipe files. Stage 7 packages the collected recipe into the candidate build context and places selected reference files in the verifier package.

A taskspace contains public `candidate/TASK.md`, private `verifier/find_reproduction_results.json` and `verifier/judge_rubrics.json`, environment files, construction records, and `construction_manifest.json`. Agent call logs live separately under the manifest's `run_dir` in `calls/<agent>/codex-…/`.

The exported task includes public instructions and an environment, plus `tests/test.sh` and `tests/private/` for verification. Full taskspaces and exported packages contain private evaluation material; supply only the public workspace to the candidate.

### Judging and scoring

Harbor transfers the candidate's final `/workspace/candidate` artifacts to a separate verifier. The judge evaluates them read-only against fixed rubrics and private reference evidence, returning criterion verdicts, observations, and evidence. Python validates coverage, recomputes numerical tolerance checks, and aggregates rubric weights and protocol penalties.

Trial verifier logs contain:

| File | Meaning |
|---|---|
| `sandbox_preflight.log` | Verifier sandbox read/write isolation check |
| `judge_result.json` | Criterion-level judgments and evidence |
| `score_breakdown.json` | Numerical checks and score contributions |
| `evaluation_status.json` | Evaluation validity and diagnostics |
| `reward.json` | Reward for a valid scored evaluation |

A candidate failure can yield a valid zero score. Evaluation errors or unassessable results retain diagnostics without a numerical reward. Batch export failures remain in `batch.json`; preserve the original batch inventory when reporting aggregate results.

The **verifier/grading audit** takes place after candidate rollout and automated grading. For each selected trial, reviewers compare the verdicts, cited evidence, and score calculation with the candidate submission and fixed rubric. They distinguish candidate failures from evaluation errors.

## Artifacts and repository layout

Default locations are configuration-dependent; use printed paths, manifests, and run records as the authoritative references.

| Path | Contents |
|---|---|
| `configs/` | Paper launchers, stage YAMLs, shared policies, and ablation settings |
| `src/agents/` | Agent adapters, prompts, and context assembly |
| `src/stages/` | Discovery, admission, triage, planning, reproduction, construction, export, and ablation implementations |
| `src/contracts/` | Pydantic models, semantic validation, and contract checks |
| `src/runtime/`, `src/sandbox/` | Codex invocation, logs, sandbox execution, and resource controls |
| `src/config/`, `src/integrations/`, `src/storage/` | Configuration, external resource access, and artifact bookkeeping |
| `schemas/` | Exported JSON Schemas |
| `scripts/manual_checks/`, `tests/` | Stage drivers, offline checks, and regression tests |
| `docs/` | Detailed construction, export, and resume documentation |
| `runs/integration/` | Main experiment records and resolved handoff configurations |
| `../paper2ale-anon-workspaces/repo-discovery/` | Source snapshots |
| `../paper2ale-anon-workspaces/workspaces/` | Baseline reproduction workspaces |
| `../paper2ale-anon-workspaces/taskspaces/` | Constructed public/private task material, grouped by run for the paper launcher |
| `../paper2ale-anon-workspaces/harbor_exports/` | Export batches, datasets, and rollout launchers |
| `jobs/` | Harbor trial records when using its default jobs directory |

Migrating an experiment requires its referenced workspaces, taskspaces, private files, and run history as well as the source checkout. Review stored host paths on the destination.

## Ablation experiments

[`configs/ablation/`](configs/ablation/) provides per-target configurations for comparison with the full pipeline:

| Arm | Construction method |
|---|---|
| A | One synthesis rollout from public research inputs |
| B | K independent synthesis rollouts with a declared best-of-K selection rule |
| C | Multi-stage synthesis. Stage 4 allows at most one routing round and one planning worker call. Stage 5 allows at most one reproduction worker attempt, with a separate finalisation step. |
| D | Full pipeline with iterative reproduction and repair |

The [reproduction guide](#reproduction-guide) uses OSQP Table 5 to show how to restore missing inputs, run the ablations and check the exports.

For a new target, copy the [template](configs/ablation/template/), fill in the configuration and run `python "$T/prepare_c.py" "$T"` once. Existing targets already include generated configurations.

## Reproduction guide

Use the **Chinese implementation** for comparisons with the paper. The English version is a translation for inspection. Run the commands below in Bash from the selected version's root, after [setting up Python 3.12](#1-prepare-the-runtime). Activate `.venv` for synthesis. Harbor uses `.venv-harbor`.

| Goal | Start here | What you need |
|---|---|---|
| Inspect the pipeline offline | [Configuration checks](#offline-checks) | Source and Python dependencies |
| Synthesize new tasks | [Full pipeline D](#full-pipeline-d) | Model access, source materials, a sandbox and solver dependencies |
| Compare synthesis methods | [A and B](#arms-a-and-b) or [C](#arm-c) | Matched inputs, revisions and resource profiles |
| Evaluate existing tasks | [Harbor evaluation](#harbor-evaluation) | A complete local export or separately supplied task packages |

### Offline checks

```bash
bash configs/clarabel/run_clarabel.sh --check-only
T=configs/ablation/osqp-table-5
bash "$T/C-generated/run_c.sh" --check-only
```

Expect seven configured stages for Clarabel and a message confirming that C loaded five stage configurations. These commands do not run models or verify the paper files, budget contents, images or licenses. The A/B input check below also tests whether local inputs exist.

### Full pipeline D

Use the [Clarabel configuration](configs/clarabel/) for a fresh end-to-end run. Check model availability, the local `sbx` executable, Docker images, solver licenses and authentication first. Live runs consume model and compute budgets.

```bash
bash configs/clarabel/run_clarabel.sh
```

Follow the printed run and export paths. Inspect the workflow statuses, resolved `task_construction.yaml` and `harbor_export.yaml`, and each item in `batch.json`. A successful export confirms packaging. During the [Stage 8 task package audit](docs/stage7_harbor_export.md), check scientific agreement and rubric coverage before running the candidate. For a target-specific comparison, use its matching preset and confirm the discovered commit, dataset and selected workflow before comparing results. For example, [OSQP Table 5](configs/osqp/_presets/table5/first_five_stages.yaml) has its own Stage 1–5 preset.

### Local paths and inputs

The archive omits historical `runs/` and `jobs/`, external workspaces, private images, credentials and the 22 prebuilt tasks. Keep outputs from the two language versions separate. They share a default sibling workspace when unpacked side by side.

| Setting | How to bind it on this machine |
|---|---|
| `runs/` and `jobs/` | New runs create output records. A reference to a previous `check-*` or trial requires the corresponding input artifact. Creating an empty directory will not supply it. |
| `../paper2ale-anon-workspaces/` | Default location for external snapshots, workspaces, taskspaces and exports. Check each YAML for overrides. |
| `ALE_ABLATION_B_ROOT` | Optional alternate root for B's workspaces, taskspaces and exports. B's run logs stay under `runs/ablation/`. |
| `ALE_HARBOR_BIN` | Optional Harbor executable override for the generated launcher. The default is `.venv-harbor/bin/harbor`. |

### Arms A and B

All 24 supplied [targets](configs/ablation/) refer to historical Stage 1 snapshots. Work on a local copy of the configuration. For [OSQP Table 5](configs/ablation/osqp-table-5/target.yaml), prepare the pinned source in a new directory with network access.

```bash
T=configs/ablation/osqp-table-5
SRC=../reproduction-inputs/osqp
git clone --no-checkout https://github.com/osqp/osqp.git "$SRC"
git -C "$SRC" checkout --detach 1572ae068e9ce9ca723cf8223548ade1ff7acc29
git -C "$SRC" rev-parse HEAD
```

1. Verify the printed SHA against `repository_and_revision[0].commit_sha` in `$T/target.yaml`. Set `repository_and_revision[0].snapshot_ref.ref` to the literal path `../reproduction-inputs/osqp`. A Stage 1 `snapshot.json` with the matching URL, commit and accessible archive also works.
2. Set `paper.ref` to a local copy of the specified 2020 journal article. Check `target_experiment.data_refs` against the pinned Maros–Mészáros dataset. If using local data, point each relevant `ref` to its file or directory. Preserve the 138 instances, solver settings, accuracy levels and timing protocol.
3. Check the presets, model, time limits and `B_SELECTION_RULE` in `$T/ab.env`. Run the first command below separately. Resolve missing inputs before launching either live arm.

```bash
bash "$T/run_ab.sh" "$T" check
```

```bash
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B
```

A makes one attempt. B runs three independent attempts. Before candidate evaluation, apply `B_SELECTION_RULE` from `ab.env` and save the scores, rationale and selected input ID. For each arm, use the export configuration printed by the chosen `constructed` run.

```bash
EXPORT_CONFIG=/path/to/selected/harbor_export.yaml
.venv-harbor/bin/python -m src.stages.harbor_export.batch --config "$EXPORT_CONFIG"
```

### Arm C

Use the supplied `C-generated/` files. The [Table 5 profile](configs/osqp/_presets/table5/budgets.yaml) is included. Point `runtime.collection.local_pdfs.paper_1` in the [Stage 3 preset](configs/ablation/presets/osqp-table-5/quality_suitability_triage.yaml) to the same PDF used for A/B.

**For the other 23 targets**, the configured `planning_budget.json` was part of a historical run. Follow `C-generated/first_five_stages.yaml` to locate the Stage 3 and 4 configurations. Bind `runtime.budget_profile` and `budget_path` to the matching budget file. Check its `profile_ref` against `budget_profile_ref` and compare its SHA-256 with `d_budget_source.s4_budget.sha256` in `c.yaml` where available. If the original profile is unavailable, document any reconstruction or substituted budget as a separate experimental condition. A generic default can change the comparison.

```bash
T=configs/ablation/osqp-table-5
bash "$T/C-generated/run_c.sh" --no-reuse
```

By default, the downstream launcher selects the most recently updated C run. Once Stage 5 produces its final record, set `CHECK` to the run you inspected and pass it with `--check-dir`. Verify the selected workflow and source revision before constructing and exporting the task.

```bash
CHECK=runs/ablation/osqp-table-5/C/check-REPLACE_ME
bash "$T/C-generated/c_task_construction.sh" --check-dir "$CHECK" --check-only
bash "$T/C-generated/c_task_construction.sh" --check-dir "$CHECK"
```

### Harbor evaluation

If you already have a complete export, skip synthesis and confirm that the exact revision you plan to evaluate passed the [Stage 8 task package audit](docs/stage7_harbor_export.md). For a local Stage 7 batch, use the generated `rollout_job.yaml` and `run_rollout.sh` described in [the evaluation instructions](#4-run-the-exported-evaluation). If you moved a batch, check the dataset, launcher and verifier paths first.

For a separately unpacked **single Table 5 task**, point `TASK` at the directory containing `task.toml`. Use the matching rollout preset. Configure candidate and verifier access separately as described in the [Harbor guide](docs/stage7_harbor_export.md). Keep private references outside the candidate workspace.

```bash
TASK=/path/to/unpacked/osqp-table-5
JOB=configs/ablation/osqp-table-5/harbor_rollout.yaml
.venv-harbor/bin/harbor run -c "$JOB" --path "$TASK" --dry-run
```

After reviewing the resolved configuration and checking the verifier environment, repeat without `--dry-run` for a live trial. Inspect `evaluation_status.json`, `judge_result.json` and `score_breakdown.json`. Record missing `reward.json` separately from a valid zero. For comparisons, retain the target inventory, model and harness versions, resource limits and all failed or incomplete trials.

## Development and checks

```bash
# Core offline tests and contract checks
.venv/bin/python -m pytest tests src/contracts/validation

# Harbor export and verifier tests, using the separate dependency environment
PYTHONPATH=tests .venv-harbor/bin/python -m unittest \
  test_harbor_export_batch test_harbor_verifier_runtime -q
```

Offline checks use fixtures and mocked services. Full scientific reproduction and live Harbor evaluation require the configured credentials, images, data, and licenses.

## Documentation

- [New-paper configuration template](configs/template/README.md)
- [Repository discovery](src/stages/repo_discovery/README.md)
- [Agent prompts and input boundaries](src/agents/prompts/README.md)
- [Stage 5 continuation](docs/manual_check_resume.md)
- [Stage 6 task construction design](docs/stage6_task_construction_plan.md)
- [Stage 6 agent handoffs](docs/stage6_serial_wiring.md)
- [Harbor export, verifier setup, and regrading](docs/stage7_harbor_export.md)
- [Ablation configuration and budgets](configs/ablation/clarabel-workflow-1/README.md)

## Third-party notices

The verifier policy retains its upstream [license](src/stages/harbor_export/verifier_policy/LICENSE) and [attribution notice](src/stages/harbor_export/verifier_policy/NOTICE).
