# Manual check: continuing a previous attempt

Based on `baseline-reproduction-new @ ea644a7bfd01ffa28c903902b0ccec55bc55dd53`.

## Usage

First list the existing Stage 5 workflows:

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-OLD/manual_check.json \
  --list-workflows
```

Continue selected workflows:

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-OLD/manual_check.json \
  --workflow-id YOUR_WORKFLOW_ID
```

Repeat `--workflow-id` to select multiple workflows; add `--source-id` when different source repositories have identically named workflows. Without a filter, all workflows in the old batch are resumed. If a workflow has no resumable record, the command reports it before execution; exclude it with a workflow filter.

Alternatively, specify a single Stage 5 run directory or its `run.json`:

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-run runs/integration/check-OLD/baseline/workflows/WORKFLOW_DIR/run
```

Add `--check-only` to validate inputs without calling a model or the network or creating an output directory. `--resume-check`, `--resume-run`, `--rerun-check`, and `--first-three-check` are mutually exclusive. Continuation ignores reuse in the overall configuration.

## Behavior

- The original workspace, each repo's `.venv`, and experiment artifacts are reused. The current Git file state is recorded and existing environments are probed before continuation. Local fixes made after stopping are retained; files are not reset.
- Stages 1–4, fork/clone, and environment inspection/build scheduling are skipped. History is restored and execution enters the router directly. No GitHub token is needed.
- Execution continues from `attempt N+1`. Original candidate text, diagnostics, artifacts, Git requests/receipts, pending items, and historical references remain readable. Old requests are not automatically replayed.
- New logs go to a new check/run directory. Old registry, attempt files, and final results are retained. The old run gains a `continuation_target.json` pointing to its successor, preventing the same history tail from being reused for the same mutable workspace.
- A finalised run can be continued. Its historical judgment is retained, but a historical scientific acceptance pass does not automatically count as a pass for the new run.
- The current baseline YAML allocates additional budget: `attempt_limit` is the maximum number of additional attempts in this run. Wall-clock time, tokens, router calls, and consecutive stagnation counts restart. The original scientific objectives, acceptance criteria, and fixed inputs still come from the old run.
- For a subsequent continuation, use the newly generated `manual_check.json` or run path; numbering continues to increase.
- Multiple workflows retain the existing batch concurrency limit and workspace locks; each workflow executes serially.

## Continuation boundaries

Continuation occurs between finished attempts; it does not resume a running Codex session. Keep the old `run.json`, registry, preparation/materials, referenced original records, and execution workspace. Do not delete the old run chain.

Attempts with a recorded start but no end, and runs without confirmed sandbox cleanup, report the specific gaps. Pending attempts are not skipped, results are not fabricated, and uncertain Git operations are not replayed. Use `--rerun-check` for runs without a fixed Stage 5 environment handoff.

The environment and files retained in the repo are reused; system-level temporary installations in the old sandbox VM are not guaranteed to persist. Actual model or experiment runs may still encounter dependency or scientific computing problems, which the worker can address under its original authorization.

## Validation

New tests cover finalised and old-format runs, repeated continuation, preservation of real Git/files/venvs, numbering and additional budgets, archived Git documents, retention without replay of old Git requests, pending dispatch, sandbox cleanup gaps, batch execution without GitHub/Paper clients, workflow selection, and read-only preflight.

```bash
PYTHONPATH=tests python -m unittest \
  test_baseline_continuation test_manual_check_resume \
  test_manual_check_workflow_selection test_baseline_reproduction_stage -q
```

The 54 relevant offline tests and the manual check with `--check-only` passed. No real Codex call or Docker Sandbox scientific experiment was run.

Two existing tests failed in additional checks and were independently reproduced on the unmodified ea644a7 source:

- `test_baseline_registry.RegistryTests.test_foreign_record_and_incomplete_repo_catalog_rejected`: the old test still expects an incomplete repo catalog to be rejected, while the current validator allows it.
- `test_stage5_sandbox_wiring.WiringTests.test_config_resolves_sandbox_without_credentials_or_host_side_effects`: the old test expects the template `ale-codex-base:v1`, while the current YAML specifies `ale-codex-base:mosek-v1`.

Production code was not changed for these existing assertions.
