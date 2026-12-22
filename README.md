# ALE-factory

English | [简体中文](README.zh-CN.md)

[arXiv:2612.31191](https://arxiv.org/abs/2612.31191) · [![ArXivSignals](https://arxivsignals.io/badge/2612.31191.svg)](https://arxivsignals.io/papers/2612.31191) · [PDF](https://arxiv.org/pdf/2612.31191) · [BibTeX](#citation)

**ALE-factory is the software behind Paper2ALE. It builds Agents’ Last Exam (ALE)-style tasks from research workflows.**

Download the **22 Paper2ALE Harbor tasks** in [English](https://github.com/ruihuabunny/ALE-factory/releases/tag/v1.0.0-en) or [Chinese](https://github.com/ruihuabunny/ALE-factory/releases/tag/v1.0.0-cn-main). Select the `.tar.zst` assets and `SHA256SUMS.txt` on the release page. Each archive contains private grading materials and reference results. Give the candidate only the public workspace.

The paper used Chinese prompts from the frozen experimental version. [`main-en`](https://github.com/ruihuabunny/ALE-factory/tree/main-en) provides an English translation. We have not separately evaluated the performance of the translated prompts.

ALE-factory turns papers, research repositories, datasets, and scientific software environments into long-horizon, executable agent tasks. It discovers and screens research workflows, reproduces them in isolated workspaces, constructs public task instructions and private evaluation rubrics, and exports runnable Harbor tasks for candidate evaluation.

The unit of construction is a **complete research workflow**: its scientific objective, milestone dependency graph, existing experimental cases, and required deliverables. Tasks preserve the planning, implementation, debugging, experimentation, and integration that make expert work challenging.

[Quick start](#quick-start) · [Pipeline](#pipeline) · [Configuration](#configuration) · [Evaluation](#evaluation) · [Ablations](#ablation-experiments) · [Documentation](#documentation) · [License](#license)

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

Inspect `configs/clarabel/`, especially model names, budgets, source selection, sandbox settings, and output paths. Most workspace paths point to the sibling `../ALE-factory-workspaces/` directory.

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
BATCH='../ALE-factory-workspaces/harbor_exports/batch-REPLACE_ME'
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
| `../ALE-factory-workspaces/repo-discovery/` | Source snapshots |
| `../ALE-factory-workspaces/workspaces/` | Baseline reproduction workspaces |
| `../ALE-factory-workspaces/taskspaces/` | Constructed public/private task material, grouped by run for the paper launcher |
| `../ALE-factory-workspaces/harbor_exports/` | Export batches, datasets, and rollout launchers |
| `jobs/` | Harbor trial records when using its default jobs directory |

Migrating an experiment requires its referenced workspaces, taskspaces, private files, and run history as well as the source checkout. Review stored host paths on the destination.

## Ablation experiments

[`configs/ablation/`](configs/ablation/) provides per-target configurations for comparison with the full pipeline:

| Arm | Construction method |
|---|---|
| A | One synthesis rollout from public research inputs |
| B | K independent synthesis rollouts with a declared best-of-K selection rule |
| C | Multi-stage synthesis with at most one routing round and one planning worker call in Stage 4, then at most one reproduction worker attempt and separate finalisation in Stage 5 |
| D | Full pipeline with iterative reproduction and repair |

**Before running on a new host**, follow the [target guide](configs/ablation/clarabel-workflow-1/README.md) to locate the paper and snapshots in `target.yaml`, check the presets in `ab.env`, and update the absolute paths in `C-generated/first_five_stages.yaml`. The committed C configurations point to the original server. Preserve the input revisions and run each check before launching its arm.

```bash
T=configs/ablation/clarabel-workflow-1
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B

"$T/C-generated/run_c.sh" --check-only
"$T/C-generated/run_c.sh" --no-reuse
"$T/C-generated/c_task_construction.sh" --check-only
"$T/C-generated/c_task_construction.sh"
```

A/B `check` validates local inputs, budgets and output paths. For B, select one of the K runs using `B_SELECTION_RULE` and record its input ID before evaluation. The C downstream launcher uses the most recently updated run by default. Pass `--check-dir` to select a specific run.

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

## Citation

If you use ALE-factory or the Paper2ALE tasks in your research, please cite the following paper.

```bibtex
@misc{luo2026paper2ale,
  title         = {{Paper2ALE: Synthesizing Verifiable Long-Horizon Agents' Last Exam-Style Tasks from Research Papers}},
  author        = {Ruihua Luo and Yuan Guo and Jiaxuan Li and Yilong Chen and Jiani Wu and Jie Xu},
  year          = {2026},
  eprint        = {2612.31191},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  doi           = {10.48550/arXiv.2612.31191},
  url           = {https://arxiv.org/abs/2612.31191}
}
```

## License

The [Paper2ALE Research Use License v0.4](LICENSE) covers original project materials across all branches, including anonymized review branches. The [main branch license](https://github.com/ruihuabunny/ALE-factory/blob/main/LICENSE) defines the scope and exclusions. See [NOTICE](NOTICE) for attribution. Commercial use and industry-sponsored or commissioned work require separate prior written permission. Third-party materials and separately licensed task packages remain subject to their own terms.
