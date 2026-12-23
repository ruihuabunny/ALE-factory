# Stage 7 batch export of Harbor tasks

Run from the paper2ale-anon repository root. Stage 6 fixes the task and rubrics. Stage 7 exports a local dataset from host taskspaces. Experts review each exported package before Harbor runs the candidate. The first version supports Linux, single-step, Dockerfile tasks.

## Initial export

Use the branch and local files with generated Stage 6 taskspaces. An example configuration is in `configs/_shared/harbor_export.yaml`. By default the exporter scans `../paper2ale-anon-workspaces/taskspaces/*/*/construction_manifest.json`. To test only OSQP first, replace `taskspaces_root` with:

```yaml
manifests:
  - ../paper2ale-anon-workspaces/taskspaces/workflow-osqp-table5/eval-task-001/construction_manifest.json
```

Prepare the independent verifier's `verifier_base_image`. The example uses the local private template name; it must be available to the Docker daemon running Harbor and contain `codex` runnable from PATH, Python 3.11+, and venv/pip. tests/Dockerfile uses this image as FROM and installs the repository-pinned Pydantic version at build time. The source environment and verifier use separate Dockerfiles. First inspect the local image:

```bash
docker image inspect docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1 --format '{{.Id}}'
uv run --no-project --with 'harbor==0.25.0' --with PyYAML python -m src.stages.harbor_export.batch --config configs/_shared/harbor_export.yaml
```

Alternatively run the same module directly in a Python environment containing Harbor 0.25.0 and PyYAML. Export does not build Docker images, initialize solver licenses, or call a model.

The CLI prints this run's `Dataset:` and `Batch report:`. Each run creates a new batch directory. Each task is assembled in a staging directory and loaded by Harbor's Task class before being moved into `tasks/<workflow-id>--<task-id>/`. Failed tasks are recorded in `batch.json` while other tasks continue. A nonzero process exit code means at least one task failed. With partial success, `tasks/` contains only exported tasks; use the original batch manifest as the denominator for the complete benchmark.

## Stage 8 · Task package audit before candidate rollout

Domain experts review the exported package before the candidate runs. The export status in `batch.json` and the sandbox preflight cover technical checks only.

1. Compare the inputs, constraints, and deliverables in `instruction.md` with the source protocol. Check that the candidate workspace supplies the required public materials without revealing private answers.
2. Trace reference values in `tests/private/` to the corresponding Stage 5 execution records and independently recompute key quantities.
3. Check the criteria, tolerances, and weights in `tests/private/judge_rubrics.json` against the public requirements. If the package changes, review the affected materials again and evaluate the approved revision.

## Verifier runtime and batch preflight

Stage 7 generates Docker Compose configuration and a seccomp file for each task's `tests/`. Rules come from the bubblewrap configuration in a fixed OpenClaw version, extended from Moby's default policy; provenance and license are in `src/stages/harbor_export/verifier_policy/`. Rules apply to the whole verifier container, which enables no-new-privileges and explicitly drops the SYS_ADMIN capability. Codex inside runs in read-only mode. Compose uses Harbor's `${CONTEXT_DIR}` to locate this task's seccomp file.

Each export batch also generates `run_rollout.sh`. Use it for actual runs: first it checks the shared verifier base image's sandbox once on the current Docker daemon. The check uses temporary rubric and candidate files and calls local `codex sandbox`; Harbor starts only after read access and write denial are verified. The check requires no model and does not initialize solver licenses. If it fails, inspect its error output; candidate experiments in the batch have not yet started.

```bash
../paper2ale-anon-workspaces/harbor_exports/batch-xxxx/run_rollout.sh
```

By default the script uses `.venv-harbor/bin/harbor` in the repository root; specify another executable with `ALE_HARBOR_BIN`. Before the actual verifier starts the judge, it performs the same read/write check on the current rubric and candidate; diagnostics are saved in the trial's `verifier/sandbox_preflight.log`.

The same policy can be applied in bulk to already exported tasks. The directory argument below can refer to a single task, a `tasks/` dataset, or an export root containing multiple `batch-*/tasks/`. If `--image` is also specified, the host environment is checked before changes are written.

```bash
python3 -m src.stages.harbor_export.verifier_runtime \
  --image docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1 \
  --update-exports ../paper2ale-anon-workspaces/harbor_exports
```

The updater only installs shared policy files; newly exported tasks include the internal check before judge execution. The updater may be run repeatedly and reports results individually. A task with a custom verifier Compose file reports a conflict requiring its configuration to be merged. For jobs with saved artifacts, after updating use `harbor jobs regrade <original job directory> -p <corresponding tasks directory> -n 1` to create a regrading job.

If the Docker daemon has AppArmor enabled and audit logs show the default policy blocks bubblewrap, install a dedicated AppArmor profile on the host where that daemon runs. `verifier_policy/apparmor.profile` provides a template; replace the placeholder with the selected profile name during installation. Then set `verifier_apparmor_profile` in YAML and supply the same `--apparmor-profile` when manually running the check or updater. The Docker Desktop daemon may use a different kernel or policy namespace from the WSL distribution; use the profile actually loaded by the daemon. The current machine's preflight verifies whether the policy works.

## Handoff to Harbor in WSL

The example sets Codex rollout to `max` and judge to `high`; these can be adjusted independently. If at least one task exports successfully, the CLI prints `Rollout job:`, pointing to the batch's `rollout_job.yaml`. Harbor reads candidate effort from `agents[0].kwargs.reasoning_effort`; each task's verifier reads judge effort from its own `tests/private/judge_config.json`. The old YAML's `reasoning_effort` controls only the judge; when rollout effort is unset, Harbor/Codex defaults apply. Already exported tasks must be re-exported to adopt a new judge effort. If changing only rollout effort, the same dataset can be reused.

Replace JOB below with the path printed for this batch. First inspect the effective configuration with `--print-config`, then dry-run. Use existing candidate authentication and license settings as usual.

```bash
JOB='/replace/with/printed/batch-xxxx/rollout_job.yaml'
.venv-harbor/bin/harbor run -c "$JOB" --print-config
.venv-harbor/bin/harbor run -c "$JOB" --dry-run
```

Codex in the separate verifier also needs authentication. The default configuration references the optional host variable `ALE_JUDGE_AUTH_B64` only during verification; if working verifier authentication already exists, this variable may be removed. When using an authorized Codex login file, set it in WSL with:

```bash
export ALE_JUDGE_AUTH_B64="$(base64 -w0 < "$HOME/.codex/auth.json")"
```

This login file is temporarily decoded only inside the verifier for the judge CLI and deleted on exit. Base64 is not encryption; run records and complete task packages should be handled as private materials. This variable does not configure candidate login or provide Gurobi WLS / MOSEK licenses. Once the package passes review and the candidate runtime is ready, remove `--dry-run` to start the actual candidate rollout. For the first run, retaining `-n 1` is recommended.

## Artifacts and scoring

- `instruction.md` and container `/workspace/candidate/TASK.md` use the Stage 6 task. Candidate repos and public documents retain their relative layout. Harbor sends the final candidate directory to the same absolute path in the verifier. Source and results outside reproduction/ can be inspected. Git metadata, .venv, and Python caches are excluded.
- `environment/` uses only environment recipe files listed in the Stage 6 manifest and adds a public workspace layer. The exported TOML uses this Dockerfile to build the final image, removing `environment.docker_image` that would bypass COPY. If depending on a prebuilt image, have the Stage 6 Dockerfile use it as FROM. Preserve Stage 6 candidate resource and network configuration.
- `tests/private/` collects the finder index and selected Stage 5 files explicitly referenced by the rubric, rewriting package references and retaining in-file pointers. Packaging does not search other attempts. If a referenced report depends on an attachment not listed by the finder, set `reference_extras: {"workflow-osqp-table5--eval-task-001": ["repos/source/reproduction/attachment-path"]}` in the YAML; the path is relative to that task's `verifier/reference/`. Required files that cannot be resolved are listed in the batch report.
- `tests/test.sh` is the Harbor verifier entry point. The judge inspects read-only and outputs item verdicts, observations, and evidence. The verifier checks coverage of criteria/metrics/protocol conditions, recomputes numerical comparisons using fixed tolerances, and generates the total score using the rubric's within-group weights and group budgets. Logical combinations among metrics follow the judge's base verdict according to evaluation_instructions.
- Each item's `protocol_penalty_share` is the portion of its base contribution to multiply by 0.80. For example, if half is affected, the factor is 0.90. Different criteria are penalized independently; within one criterion, use fixed instance shares. Qualitative impact and weight rationale remain in `impact`. If older rubrics explicitly require deduplication across items, harmonize that rule before evaluation.
- Results are in the trial's verifier logs: `judge_result.json`, `score_breakdown.json`, and `evaluation_status.json`. Only a valid overall score produces `reward.json`. Candidate failure can legitimately receive 0; unassessable cases or evaluation-side faults retain diagnostics without a numerical reward.

## Verifier/grading audit after candidate rollout and automated grading

For each selected trial, reviewers first inspect `evaluation_status.json` to distinguish candidate failure from insufficient evidence or an evaluation error. When `judge_result.json` is available, they check its verdicts and evidence against the final candidate workspace and the fixed rubric to identify false accepts and false rejects. If `score_breakdown.json` exists, they recompute tolerance checks, protocol penalties, and the weighted total, then compare the total with `reward.json` when a valid reward was issued.
