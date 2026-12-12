# ALE synthesis ablation configuration

For the ALE-factory `ablation` branch (`bb95026`). Run from the repository root on the server, using a Python environment with the project dependencies installed. Keep a completed configuration for each target.

```bash
T=configs/ablation/osqp-basic-qp
cp -r configs/ablation/templates "$T"
```

| File | Contents to fill in on the server |
|---|---|
| `target.yaml` | Public paper, original repository and pinned SHA, target experiment scope, data, available environment and tools. Shared by A/B. |
| `ab.env` | Baseline and Harbor presets for the same target, model, permissions, A/B time limits, B's K and selection rule. |
| `c.yaml` | S1–S5 configuration entry used by D, D's attempt time allocations and outer time budget. |
| `c_task_construction.yaml` | Stage 6 settings for this target. The downstream entry point fills in the report, sequence, snapshot, reproduction directory and environment records from the selected C run. |

## A: single rollout and B: independent rollout best-of-K

Set `BASELINE_CONFIG` to the target's effective `baseline_reproduction.yaml`. The stage reads the image, CPU, memory and network rules from its `runtime.sandbox`. The time limit for one synthesis comes from the command line. A/B use the same target, with independent input IDs, sandboxes and working directories for each call. Check that model, search and network settings in `ab.env` match the experiment's agreement.

| Target | Baseline preset in the repository | CPU / RAM |
|---|---|---|
| OSQP Basic QP | `configs/osqp/_presets/basic_qp/baseline_reproduction.yaml` | 24 / 16 GiB |
| OSQP Table 5 | `configs/osqp/_presets/table5/baseline_reproduction.yaml` | 24 / 8 GiB |
| WPF | `configs/wpf/baseline_reproduction.yaml` | 24 / 16 GiB |
| Clarabel, IPP, QOCO | `configs/{clarabel,ipp,qoco}/baseline_reproduction.yaml`, select the corresponding directory | 24 / 32 GiB |

```bash
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B
```

`check` renders the prompt and checks local material paths, presets and budgets. Source may point to the Stage 1 `snapshot.json` or a Git checkout at a fixed commit. The actual stage binds the source and creates a sandbox. B makes K sequential calls; a failed call does not prevent subsequent independent calls. The script checks the declared budget allocation: B's total is K × the per-call limit plus reserves for selection and orchestration. The experimenter selects according to the preregistered rule and records actual costs and the single selected input ID.

After each call inspect `runs/ablation/<target_id>/<input_id>/run.json`. When its status is `constructed`, `harbor_config` identifies that run's export configuration. Export the selected A and B results separately with `python -m src.stages.harbor_export.batch --config <that-run-harbor_export.yaml>`.

## C: budget and independent execution for a multi-stage single rollout

The generator copies stage settings from D's configuration for the target on the server. If D has command-line overrides, enter their effective values in a copy of the source preset or C's allocation table. The copied S1 snapshots go to `repo-discovery_ablation/<target>/C`, the S5 working directory to `workspaces_ablation/<target>/C`, and run logs to `runs/ablation/<target>/C`.

| Stage | C configuration | D allocation combined |
|---|---|---|
| S4 reproduction planning | `runtime.max_attempts: 1`, `runtime.timeout_s: sum` | Attempts allowed per worker dispatch. If D's attempts have equal allocations, calculate directly from D's `max_attempts × timeout_s`. |
| S5 baseline | `runtime.attempt_limit: 1`, all four `runtime.workers.*.timeout_s` set to the same sum | Allocations for all D baseline worker attempts for the same target. The four worker types share the attempt total; C's router selects one. |
| Other S5 calls | Retain D's inspection, build, router and finalise settings | These have separate call budgets and do not count against worker attempts. |

For example, if D's three S5 worker attempts receive 4800, 4800 and 7200 seconds, set `d_s5_worker_attempt_timeouts_s: [4800, 4800, 7200]` in `c.yaml`. The generated C has one 16800-second worker attempt. For equal allocations, use `[{count: 3, timeout_s: 4800}]`. By default D's allocations are summed. If the target sets `c_s5_worker_timeout_s`, all four worker types use that value. For targets based on actual consumption, record each `elapsed_s` in `c.yaml`; for manual configurations, record the budget calculation.

S4's native YAML has only one `runtime.timeout_s`, which router and other calls also read after consolidation. `max_attempts` controls retries within a dispatch; the router can still initiate subsequent planning or repair rounds. S5's `attempt_limit` constrains the total worker calls for the entire workflow.

Both stages truncate individual calls to the remaining wall-clock time. S4's available time is `max_seconds − elapsed time`; S5 workers have `total_timeout_s − finalise_reserve_s − elapsed time`. The generator checks configured seconds and reserves and reports a lower bound when the window is too small. The outer cap defaults to D's and can be overridden in `c.yaml`. If adjusted, record D's original value as well; after startup, the remaining time at that point still applies.

For a new target, first generate the entry point with `python "$T/prepare_c.py" "$T"`. Targets with an existing `C-generated/` can run directly.

```bash
"$T/C-generated/run_c.sh" --check-only
"$T/C-generated/run_c.sh" --no-reuse
```

Before running, verify that D's entry points to this target. If C uses independent discovery, verify that its paper, SHA, data version and selected sequence agree with A/B. Multi-repository targets retain the target's complete baseline bindings. To change generated configuration before it has started, edit the YAML in `C-generated/` directly; save a new experiment version in a separate directory.

When a C run already exists, run the target's downstream entry point. The script takes the Stage 4 plan, Stage 5 final result, environment records and corresponding repository from the most recently updated run, and retains the target's build and Harbor settings.

```bash
"$T/C-generated/c_task_construction.sh" --check-only
"$T/C-generated/c_task_construction.sh"
```

Use `--check-dir check-xxxx` to select a run, or pass its full directory or `manual_check.json` path. If the run has not produced the Stage 5 final record, the script reports the missing item and exits. Stage 6 logs and configuration are saved under the task's `C/task_construction/<check>/<configuration-id>/`. After construction the task is exported and the terminal displays the Harbor dataset path. If export is interrupted, rerun the same command to reuse the constructed task.
