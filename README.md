# paper2ale-anon

English | [简体中文](README.zh-CN.md)

This English translation is provided for reference. The reported experiments used the original Chinese prompts. Performance equivalence of the translation has not been evaluated separately.

[Reproduction guide](#reproduction-guide) · [Offline checks](#offline-checks) · [Restore ablation inputs](#arms-a-and-b) · [Evaluate existing tasks](#harbor-evaluation)

**paper2ale-anon builds executable Agents’ Last Exam (ALE)-style tasks from research workflows.**

paper2ale-anon discovers research repositories, checks source eligibility, plans and executes scientific reproduction, then constructs public tasks with private reference evidence and fixed evaluation rubrics. Tasks are exported to Harbor for candidate execution and independent agent-judge evaluation.

The task unit is a complete scientific workflow and its milestone dependency graph. Existing datasets, benchmark instances, configurations, and tests provide evaluation coverage. Long-horizon difficulty comes from dependent decisions across implementation, debugging, integration, and experimentation.

## Pipeline

| Stage | Responsibility | Implementation |
|---|---|---|
| 1. Repository discovery | Find repositories and papers, pin source revisions, collect snapshots, and identify workflows | [repo_discovery](src/stages/repo_discovery/) |
| 2. License gate | Assess source and dependency terms under the configured admission policy | [license_gate](src/stages/license_gate/) |
| 3. Quality and suitability triage | Evaluate research quality and suitability for executable agent tasks | [quality_suitability_triage](src/stages/quality_suitability_triage/) |
| 4. Reproducibility analysis | Define scientific scope, milestone DAGs, inputs, acceptance criteria, and experiment constraints | [reproducibility_analysis](src/stages/reproducibility_analysis/) |
| 5. Environment and baseline reproduction | Prepare per-workflow environments; route reproduction and repair attempts; retain evidence and final assessments | [env_building_and_baseline_reproduction](src/stages/env_building_and_baseline_reproduction/) |
| 6. Task construction | Write the public task, locate reference results, freeze judge rubrics, and collect the environment recipe | [task_construction](src/stages/task_construction/) |
| 7. Harbor export | Package candidate workspaces, environment recipes, private references, and verifier entry points | [harbor_export](src/stages/harbor_export/) |
| 8. Task package audit | Before candidate rollout, check that the public requirements, experimental protocol, reference artifacts, and grading criteria agree. Verify that the task can run and that public files reveal no private answers. | Independent domain experts |

The per-paper launcher runs Stages 1–7. In Stage 8, domain experts audit the exported task package. Once the package passes review, Harbor runs the candidate and a separate verifier grades the submission against the fixed rubric.

```mermaid
flowchart TD
    A["1. Repository discovery"] --> B["2. License gate"]
    B --> C["3. Quality and suitability triage"]
    C --> D["4. Reproducibility analysis"]
    D --> E["5. Environment and baseline reproduction"]
    E --> F["6. Task construction"]
    F --> G["7. Harbor export"]
    G --> P["8. Task package audit"]
    P --> H["Harbor candidate rollout"]
    H --> I["Independent verifier and score"]
    I --> V["Verifier/grading audit of selected trials"]
    A -. "Original source snapshot" .-> F
    E -. "Private reference evidence" .-> I
```

The runnable orchestration is in the per-paper launchers and stage batch modules. `src/cli.py` and `src/pipeline/` retain planning scaffolds. SFT/RL construction entry points are placeholders; the implemented construction path is `task_construction/eval/`.

## Setup

Run commands from the repository root. Use Python 3.12 for the host tools and a separate environment for the pinned Harbor exporter:

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
python3.12 -m venv .venv-harbor
.venv-harbor/bin/python -m pip install -r requirements-harbor.txt
source .venv/bin/activate
```

`requirements-dev.txt` includes the project dependencies in `requirement.lock` and pytest. `requirements-harbor.txt` pins Harbor 0.25.0.

For live runs, prepare:

- Codex CLI and model authentication wherever agents execute, including the synthesis sandbox and independent verifier.
- Docker and the local Docker Sandboxes `sbx` executable. Check `runtime.sandbox.sbx_bin`, image names, resource limits, and network policy in the selected baseline YAML.
- The configured sandbox and verifier base images. Existing presets reference the private local image `docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1`; provide it or replace it with a compatible image. The verifier base needs Codex CLI and Python 3.11+ with venv/pip.
- GitHub credentials for Stage 5 fork/clone: `GITHUB_TOKEN`, then `GH_TOKEN`, then an authenticated `gh` CLI.
- Solver licenses and data access required by the workflow. Candidate authentication, judge authentication, and solver licensing are configured separately.

Snapshots and execution workspaces normally live in a sibling `../paper2ale-anon-workspaces/` directory. Check local paths and restore any required artifacts from earlier runs before reusing a configuration. Cloning this repository alone does not supply private images, licenses, data, or generated references.

## Main experiments

Each paper has seven stage YAML files under `configs/<paper>/`, an integration preset at `_presets/first_five_stages.yaml`, and a `run_<paper>.sh` launcher. Shared policies, budgets, and launcher code live in `configs/_shared/`.

```bash
# Offline configuration preflight: no model or network calls.
bash configs/osqp/run_osqp.sh --check-only

# New run: discovery through task construction and Harbor export.
bash configs/osqp/run_osqp.sh
```

The launcher starts fresh at Stage 1 and binds downstream inputs to artifacts from that invocation. Stage 6 `inputs` and Stage 7 `manifests` in the paper's source YAML may be empty: the launcher supplies them. The run directory retains the effective `task_construction.yaml` and `harbor_export.yaml`.

Stage and workflow statuses, missing inputs, and artifact locations are printed during execution. Usable artifacts from incomplete or blocked upstream runs can still be passed downstream; their status remains recorded. A `constructed` task means the task and rubrics were assembled. Successful export means packaging completed. Experts review scientific adequacy in Stage 8. Candidate performance is measured after the package passes review.

The main launcher exits with `0` for completed export, `2` for missing required downstream artifacts, `1` for execution/export failure, and `130` for cancellation. It defaults to `.venv/bin/python` and `.venv-harbor/bin/python`; override these with `ALE_PYTHON` and `ALE_HARBOR_PYTHON`.

Configured papers include `clarabel`, `compressed_sensing`, `fast_path_planning`, `ipp`, `osqp`, `perspective_cuts`, `qoco`, `rimless_wheel`, `state_polynomials`, and `wpf`. OSQP also has Basic QP and Table 5 presets. See [the paper template](configs/template/README.md) to add a source.

For Stage 1–5 selection, reuse, or continuation, use the integration driver:

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --config configs/osqp/_presets/first_five_stages.yaml --check-only

# Replace the example path with an existing run summary.
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-OLD/manual_check.json --list-workflows
```

Continuation preserves the existing workspace and attempt history while allocating additional budget. See [continuation behavior](docs/manual_check_resume.md) before selecting a previous run.

## Task construction and export

For standalone Stage 6, bind `task_construction.yaml` to the selected Stage 4 report and sequence IDs, original source snapshots, and Stage 5 reference repositories. Include the final baseline result and environment inspection/build records where available. Then bind Stage 7 to the resulting construction manifests:

```bash
python -m src.stages.task_construction.batch \
  --config configs/osqp/task_construction.yaml

.venv-harbor/bin/python -m src.stages.harbor_export.batch \
  --config configs/osqp/harbor_export.yaml
```

Stage 6 runs **task prompt → reproduction-result finder → rubrics** in order. When environment inspection is supplied, environment collection runs alongside that chain. It returns recipe files and an `environment_config` TOML string; collecting a recipe does not build an image or validate a solver license.

The candidate starts from independent copies of the original discovery snapshots. Stage 5 reproduction changes, results, and reference evidence remain private. Each candidate repository has a `reproduction/` result entry point; the judge can also inspect relevant source and outputs elsewhere in the final workspace. The current path uses existing workflow cases; numerical variants, deliberate fault injection, and a mandatory hidden-test split are outside this path.

```text
<taskspaces_root>/<workflow_id>/<task_id>/
├── candidate/                       # Public start, TASK.md, repositories and documents
├── verifier/
│   ├── reference/                   # Private reference copies
│   ├── find_reproduction_results.json
│   └── judge_rubrics.json
├── environment/                     # Collected environment recipe
├── task.toml
├── records/construction/            # Invocation inputs, responses and records
└── construction_manifest.json
```

The main launcher adds a run-specific directory below the taskspaces root. Runtime agent logs are stored separately under the manifest's `run_dir`, with calls for `task_prompt`, `finder`, `rubrics`, and, when enabled, `environment`.

Stage 7 creates an export batch with `batch.json` and `tasks/`. When at least one task exports, it also writes `rollout_job.yaml` and `run_rollout.sh`. Export records failures per task and continues with other tasks; retain the batch report when reporting coverage. Export itself makes no model calls or Docker builds.

See [Stage 6 wiring and artifacts](docs/stage6_serial_wiring.md) and [Harbor export, reference attachments, and verifier setup](docs/stage7_harbor_export.md).

## Candidate evaluation

After the Stage 8 task package audit, use the job path printed by Stage 7:

```bash
JOB='/replace/with/export-batch/rollout_job.yaml'
.venv-harbor/bin/harbor run -c "$JOB" --print-config
.venv-harbor/bin/harbor run -c "$JOB" --dry-run

# Verifier sandbox preflight followed by the Harbor job.
bash "$(dirname "$JOB")/run_rollout.sh"
```

The generated launcher checks the verifier's read-only sandbox on the current Docker daemon before starting trials. It uses no model and does not check solver licenses. Each verifier saves its internal check in `sandbox_preflight.log`. Set `ALE_HARBOR_BIN` to choose another Harbor executable.

The optional `ALE_JUDGE_AUTH_B64` carries an authorized Codex `auth.json` into the verifier only. Keep credentials out of committed YAML and logs. AppArmor configuration, updating existing exports, and regrading are documented in [the export guide](docs/stage7_harbor_export.md).

To evaluate other candidate models on the same exported tasks, use [model_client.py](src/integrations/model_client.py):

```bash
.venv-harbor/bin/python -m src.integrations.model_client "$JOB" \
  --agent terminus-2 \
  --model "openai/$CANDIDATE_MODEL" \
    base_url="$CANDIDATE_API_BASE" api_key_env=CANDIDATE_API_KEY \
    api_format=openai_chat_completions \
  --dry-run
```

Set the model, endpoint, and credential environment variables first; remove `--dry-run` to execute. Repeat `--model` to compare candidates. All models in a job use the selected agent: `terminus-2` (default), `pi`, or `codex`. Each task retains its packaged judge. Codex requires a Responses-compatible endpoint; optional dependency requirements for Responses calls are noted in the module.

| Verifier output | Meaning |
|---|---|
| `judge_result.json` | Per-criterion verdicts, metric observations, protocol observations, and evidence |
| `score_breakdown.json` | Recomputed numerical comparisons, protocol penalties, group scores, and total |
| `evaluation_status.json` | `scored`, `unassessable`, or evaluation `error` |
| `reward.json` | Numerical reward, written only for a valid overall score |

Python checks criterion and observation coverage, recomputes tolerance comparisons, and aggregates the frozen weights and group allocations. Scientific verdicts follow the rubric's evaluation instructions. Protocol penalties apply as `1 − 0.20 × protocol_penalty_share` to the affected criterion contribution. A candidate can validly score zero; evaluation faults and unassessable evidence produce diagnostics without a numerical reward.

The **verifier/grading audit** takes place after candidate rollout and automated grading. For each selected trial, reviewers compare the verdicts, cited evidence, and score calculation with the candidate submission and fixed rubric. They distinguish candidate failures from evaluation errors.

The root [run_candidate_rollout.sh](run_candidate_rollout.sh) is an earlier direct-sbx smoke helper. Formal evaluation uses the exported Harbor job and independent verifier.

## Synthesis ablations

`configs/ablation/<target>/` keeps the public target, resource/time budgets, and launchers for comparisons with the full factory pipeline (D).

| Arm | Construction procedure |
|---|---|
| A | One synthesis rollout produces a task, reference evidence, rubrics, and environment recipe |
| B | K independent synthesis rollouts; select one using the recorded rule before downstream candidate evaluation |
| C | Multi-stage synthesis. Stage 4 allows at most one routing round and one planning worker call. Stage 5 allows at most one reproduction worker attempt, with a separate finalisation step. |
| D | Full factory pipeline with routed planning, reproduction, and repair |

The [reproduction guide](#reproduction-guide) uses OSQP Table 5 to show how to restore missing inputs, run the ablations and check the exports.

For a new target, copy the [template](configs/ablation/template/), fill in the configuration and run `python "$T/prepare_c.py" "$T"` once. Existing targets already include generated configurations.

## Reproduction guide

Use the **Chinese implementation** for comparisons with the paper. The English version is a translation for inspection. Run the commands below in Bash from the selected version's root, after [setting up Python 3.12](#setup). Activate `.venv` for synthesis. Harbor uses `.venv-harbor`.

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

If you already have a complete export, skip synthesis and confirm that the exact revision you plan to evaluate passed the [Stage 8 task package audit](docs/stage7_harbor_export.md). For a local Stage 7 batch, use the generated `rollout_job.yaml` and `run_rollout.sh` described in [the evaluation instructions](#candidate-evaluation). If you moved a batch, check the dataset, launcher and verifier paths first.

For a separately unpacked **single Table 5 task**, point `TASK` at the directory containing `task.toml`. Use the matching rollout preset. Configure candidate and verifier access separately as described in the [Harbor guide](docs/stage7_harbor_export.md). Keep private references outside the candidate workspace.

```bash
TASK=/path/to/unpacked/osqp-table-5
JOB=configs/ablation/osqp-table-5/harbor_rollout.yaml
.venv-harbor/bin/harbor run -c "$JOB" --path "$TASK" --dry-run
```

After reviewing the resolved configuration and checking the verifier environment, repeat without `--dry-run` for a live trial. Inspect `evaluation_status.json`, `judge_result.json` and `score_breakdown.json`. Record missing `reward.json` separately from a valid zero. For comparisons, retain the target inventory, model and harness versions, resource limits and all failed or incomplete trials.

## Repository layout and development

| Path | Contents |
|---|---|
| `configs/` | Per-paper settings, shared policies/budgets, main launchers, and ablations |
| `src/agents/` | Agent adapters and prompts |
| `src/contracts/`, `schemas/` | Pydantic contracts, semantic validation, and JSON Schemas |
| `src/stages/` | Stage orchestration and artifact handoffs |
| `src/runtime/`, `src/sandbox/` | Codex execution, logs, resource grants, and sandbox lifecycle |
| `src/integrations/` | GitHub, papers, taskspaces, and candidate model connections |
| `scripts/manual_checks/` | Integration, preflight, selection, and continuation tools |
| `tests/` | Offline contract, stage, isolation, retention, and export regression tests |
| `docs/` | Stage guides and research/design notes |
| `runs/`, `jobs/` | Local execution records and Harbor jobs; ignored by Git |
| `../paper2ale-anon-workspaces/` | Snapshots, reproduction workspaces, taskspaces, and exports |

Run the offline regression suite with:

```bash
.venv/bin/python -m pytest tests
```

Contracts live in `src/contracts/models/`. The global schema CLI currently registers discovery; other implemented stages expose exporters in their own `run.py` modules. Notes such as [Stage 6 planning](docs/stage6_task_construction_plan.md) and [verifier training research](docs/verifier_cold_start_and_iterative_rl_plan.md) include proposed work; use the executable entry points above for current operation.

## Third-party notices

The verifier policy retains its upstream [license](src/stages/harbor_export/verifier_policy/LICENSE) and [attribution notice](src/stages/harbor_export/verifier_policy/NOTICE).
