# ALE-factory

English | [简体中文](README.zh-CN.md)

[arXiv:2612.31191](https://arxiv.org/abs/2612.31191) · [![ArXivSignals](https://arxivsignals.io/badge/2612.31191.svg)](https://arxivsignals.io/papers/2612.31191) · [PDF](https://arxiv.org/pdf/2612.31191) · [BibTeX](#citation)

**Branch and language note.** The `main-en` branch is the English translation of [`main`](https://github.com/ruihuabunny/ALE-factory/tree/main), covering documentation, agent prompts, and contract descriptions. The experiments reported in the Paper2ALE paper used Chinese-language prompts from the frozen experimental version. The English translation is provided for readability and reuse; its performance equivalence to the original Chinese prompts has not been separately evaluated.

**ALE-factory is the software behind Paper2ALE. It builds Agents’ Last Exam (ALE)-style tasks from research workflows.**

Download the **22 Paper2ALE Harbor tasks** in [English](https://github.com/ruihuabunny/ALE-factory/releases/tag/v1.0.0-en) or [Chinese](https://github.com/ruihuabunny/ALE-factory/releases/tag/v1.0.0-cn-main). Select the `.tar.zst` assets and `SHA256SUMS.txt` on the release page. Each archive contains private grading materials and reference results. Give the candidate only the public workspace.

ALE-factory discovers research repositories, checks source eligibility, plans and executes scientific reproduction, then constructs public tasks with private reference evidence and fixed evaluation rubrics. Tasks are exported to Harbor for candidate execution and independent agent-judge evaluation.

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

Snapshots and execution workspaces normally live in a sibling `../ALE-factory-workspaces/` directory. Existing experiment configurations can reference server-specific paths and prior artifacts; adapt those bindings before reuse. Cloning this repository alone does not supply private images, licenses, data, or generated references.

## Main experiments

Each paper has seven stage YAML files under `configs/<paper>/`, an integration preset at `_presets/first_five_stages.yaml`, and a `run_<paper>.sh` launcher. Shared policies, budgets, and launcher code live in `configs/_shared/`.

```bash
# Offline configuration preflight: no model or network calls.
bash configs/osqp/run_osqp.sh --check-only

# New run: discovery through task construction and Harbor export.
bash configs/osqp/run_osqp.sh
```

The launcher starts fresh at Stage 1 and binds downstream inputs to artifacts from that invocation. Stage 6 `inputs` and Stage 7 `manifests` in the paper's source YAML may be empty: the launcher supplies them. The run directory retains the effective `task_construction.yaml` and `harbor_export.yaml`.

Stage and workflow statuses, missing inputs, and artifact locations are printed during execution. Usable artifacts from incomplete or blocked upstream runs can still be passed downstream; their status remains recorded. A `constructed` task means the task and rubrics were assembled; successful export means packaging completed. Scientific adequacy and candidate performance require evaluation.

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
| C | Multi-stage synthesis with at most one routing round and one planning worker call in Stage 4, then at most one reproduction worker attempt and separate finalisation in Stage 5 |
| D | Full factory pipeline with routed planning, reproduction, and repair |

**Before running on a new host**, follow the [target guide](configs/ablation/osqp-basic-qp/README.md) to locate the paper and snapshots in `target.yaml`, check the presets in `ab.env`, and update the absolute paths in `C-generated/first_five_stages.yaml`. The committed C configurations point to the original server. Preserve the input revisions and run each check before launching its arm.

```bash
T=configs/ablation/osqp-basic-qp
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B

bash "$T/C-generated/run_c.sh" --check-only
bash "$T/C-generated/run_c.sh" --no-reuse
bash "$T/C-generated/c_task_construction.sh" --check-only
bash "$T/C-generated/c_task_construction.sh"
```

A/B use independent input IDs and workspaces. B runs K calls sequentially; the experimenter selects and records the result according to `B_SELECTION_RULE` in `ab.env`. Each constructed A/B run prints its Harbor export config; export the selected run separately.

C's downstream launcher defaults to the most recently updated C check, binds its recorded Stage 4/5 artifacts, constructs the task, and exports it. Use `--check-dir check-…` for an explicit selection. A matching constructed task is reused when retrying export.

For a new target, copy `configs/ablation/template/` to a fresh directory and fill in `target.yaml`, `ab.env`, `c.yaml` and `c_task_construction.yaml`. Follow the [target guide](configs/ablation/osqp-basic-qp/README.md) to generate and verify the C configuration.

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
| `../ALE-factory-workspaces/` | Snapshots, reproduction workspaces, taskspaces, and exports |

Run the offline regression suite with:

```bash
.venv/bin/python -m pytest tests
```

Contracts live in `src/contracts/models/`. The global schema CLI currently registers discovery; other implemented stages expose exporters in their own `run.py` modules. Notes such as [Stage 6 planning](docs/stage6_task_construction_plan.md) and [verifier training research](docs/verifier_cold_start_and_iterative_rl_plan.md) include proposed work; use the executable entry points above for current operation.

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
