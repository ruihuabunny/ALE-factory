# ALE synthesis ablations

Run from the repository root with the project Python environment active. Use one directory per target. To inspect an existing target, set `T` to its directory.

```bash
T=configs/ablation/osqp-basic-qp
```

For a new target, use the following commands instead. Choose an unused directory name and complete the files before running any checks.

```bash
T=configs/ablation/my-target
test ! -e "$T" && cp -a configs/ablation/template "$T"
```

| File | What to check |
|---|---|
| `target.yaml` | Paper, source snapshot and pinned SHA, data, experiment scope and tools shared by A and B. |
| `ab.env` | A/B synthesis presets, model, permissions, time limits, K, selection rule and `HARBOR_CONFIG` for export. |
| `c.yaml` | Base configuration selected by `d_first_five_config`, D budget records, C time limits and target scope. |
| `c_task_construction.yaml` | Stage 6 settings for C. The downstream launcher binds the report, sequences, snapshots, reproduced repositories and environment records from a saved run. |

**On a new host**, point the inputs in `target.yaml` to local copies of the same revisions and check the preset and executable paths in `ab.env`. The committed `C-generated/first_five_stages.yaml` uses absolute paths from the original server. Set the Stage 1, 4 and 5 `config` entries to this target’s `C-generated/repo_discovery.yaml`, `C-generated/reproducibility_analysis.yaml` and `C-generated/baseline_reproduction.yaml` respectively. Paths may be relative to the repository root. Preserve historical provenance records.

## A and B synthesis

`run_ab.sh` reads `BASELINE_CONFIG` from `ab.env`. For OSQP Table 5, arm A uses `A_BASELINE_CONFIG`. The table lists synthesis sandbox limits from `runtime.sandbox` in the committed presets under `configs/ablation/presets/`. Harbor candidate evaluation has separate settings.

| Target | Arm | Synthesis preset | CPUs | RAM |
|---|---|---|---:|---:|
| OSQP Basic QP | A, B | `osqp-basic-qp/ab_synthesis.yaml` | 24 | 32 GiB |
| OSQP Table 5 | A | `osqp-table-5/a_synthesis.yaml` | 24 | 32 GiB |
| OSQP Table 5 | B | `osqp-table-5/baseline_reproduction.yaml` | 2 | 4 GiB |
| Clarabel, WPF | A, B | `{clarabel,wpf}/baseline_reproduction.yaml` | 24 | 16 GiB |
| IPP, QOCO | A, B | `{ipp,qoco}/baseline_reproduction.yaml` | 24 | 32 GiB |
| Compressed sensing, fast path planning | A, B | `{compressed-sensing,fast-path-planning}/baseline_reproduction.yaml` | 24 | 32 GiB |
| Rimless wheel, state polynomial | A, B | `{rimless-wheel,state-polynomial}/baseline_reproduction.yaml` | 24 | 32 GiB |

Braces list alternative directories. Choose the one for your target. Run `check` to validate inputs, presets, budgets and output paths before starting A or B. The source can be a Stage 1 `snapshot.json` or a Git checkout at the pinned commit.

```bash
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B
```

A runs once. B runs `B_K` independent calls sequentially, each with its own input ID, sandbox and workspace. A failed call leaves the remaining calls eligible to run. Budget for `B_K × B_TIMEOUT_S` plus selection and orchestration overhead. Before candidate evaluation, apply `B_SELECTION_RULE` and record the costs, selection rationale and chosen input ID.

Inspect `runs/ablation/<target_id>/<input_id>/run.json`. For a `constructed` result, replace `PATH` in `.venv-harbor/bin/python -m src.stages.harbor_export.batch --config PATH` with its `harbor_config` path. Export the selected A and B results separately.

## Arm C call limits and budgets

The 24 supplied targets use the limits below. The [launcher](../run_c.py) combines prompt templates for the current process and instructs each router which action to request. The YAML settings cap the number of calls. A stage may stop early if prerequisites are missing.

- **Stage 4** sets `max_rounds: 1`, `max_calls: 2` and `max_attempts: 1`. When planning is possible, the router is instructed to select `finalize` immediately. One worker receives both the sequence planning and finalisation prompts and returns the complete plan. No second planning or repair round is available.
- **Stage 5** sets `attempt_limit: 1`. When work is authorised, the router is instructed to select `reproduce_sequence`. The worker receives the reproduction and finalise prompts together, executes the sequence, checks results and records evidence in one attempt. A separate finaliser reports the actual end state. Inspection, build, routing and finalisation have separate call budgets.

`prepare_c.py` reads the base preset from `d_first_five_config`. Record effective D overrides in a preset copy or the allocation table. Stage 4 sums `d_s4_attempt_timeouts_s` for one dispatch. A value of `null` uses the base `max_attempts × timeout_s`. The router and worker both read the resulting per-call limit.

Stage 5 sums `d_s5_worker_attempt_timeouts_s`. For example, `[4800, 4800, 7200]` gives one attempt up to 16,800 seconds. Equal allocations can use `[{count: 3, timeout_s: 4800}]`. An explicit `c_s5_worker_timeout_s` overrides the sum for all four worker roles. Record the allocation or measured time basis in `c.yaml`.

Remaining wall time bounds every call. Stage 4 has `max_seconds − elapsed time` available. The Stage 5 worker has `total_timeout_s − finalise_reserve_s − elapsed time`. Check the outer limits, reserves and their basis in `c.yaml`.

## Preparing and running C

Run `python "$T/prepare_c.py" "$T"` only for a new target without `C-generated/`. The generator refuses to overwrite an existing directory. It inherits Stage 4 `max_rounds` and `max_calls` from the base preset, so verify the generated limits against the single-round settings above. For supplied targets, check local paths before running the preflight.

```bash
"$T/C-generated/run_c.sh" --check-only
"$T/C-generated/run_c.sh" --no-reuse
```

For independent discovery, check the paper, SHA, data version and sequence scope against A/B. Preserve all baseline bindings for multi-repository targets. By default, snapshots and workspaces go under `../ALE-factory-workspaces/` in `repo-discovery_ablation/<target>/C` and `workspaces_ablation/<target>/C` respectively. Logs go to `runs/ablation/<target>/C`.

Once the Stage 5 final record exists, check the handoff, construct the task and export it to Harbor.

```bash
"$T/C-generated/c_task_construction.sh" --check-only
"$T/C-generated/c_task_construction.sh"
```

The launcher selects the most recently updated run by default. Pass `--check-dir` with a `check-xxxx` name, full directory or `manual_check.json` path to select another. Stage 6 logs and configuration are under `C/task_construction/<check>/<configuration-id>/`. If export stops, rerun the same command to reuse a matching constructed task.
