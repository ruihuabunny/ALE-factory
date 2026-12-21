# Stage 6 serial construction

`run_eval_task_construction` now calls the three agents strictly in order:

1. `write_eval_task_prompt` returns the public task draft.
2. Stage saves the response and renders the public task, then calls `find_reproduction_results` against the selected Stage 5 repo roots.
3. Stage saves the finder response, builds the private reference-file index, then calls `write_judge_rubrics` with that index.
4. The shared runner collects the rubrics response back to the host; stage writes the private taskspace artifacts and final manifest.

The stage imports the existing agent adapters. All three use the existing `src/runtime/codex_runner.py` host-result collection path; no second runner is introduced.

## Run

```bash
python -m src.stages.task_construction.batch --config configs/osqp/task_construction.yaml
```

The existing YAML input layout remains. `timeout_s` limits the prompt call; finder and rubrics inherit it unless `finder_timeout_s` or `rubrics_timeout_s` is supplied. These are per-call limits, not the candidate budget or a cumulative stage budget. All calls use the configured model/reasoning settings and run control.

Optional `finder_prompt_path`, `finder_schema_path`, `rubrics_prompt_path`, and `rubrics_schema_path` override the corresponding assets. Their relative host paths are resolved in `src/config/task_construction.py`, using the same project-root convention as existing options. Input schemas are not used as agent output schemas.

## Sandbox and paths

With `sandbox_template`, the stage opens one sandbox session for the full serial chain. Its primary workspace is task-owned agent scratch/IO. Material mounts are read-only: `candidate/`, `verifier/`, and each explicitly selected Stage 5 source repo. Duplicate or explicitly covered nested source roots do not create overlapping mounts.

A borrowed `execution` must already grant these material roots read-only; the stage does not expand that session's mounts. Callers still select a stable Stage 5 state and protect it against concurrent changes. Local execution without a session keeps the adapters' existing read-only Codex mode.

Finder sees Stage 5 source paths. Stage relocates its returned locations to the corresponding reference copies already collected in taskspaces. The durable index uses host paths; a per-invocation index under `verifier/contexts/` uses paths visible to the rubrics sandbox. `SandboxSession.host_path` reverses known guest paths through the existing grant, including WSL mappings. No arbitrary guest/host prefix guessing is used.

Rubrics source references inside known mounts are normalized back to host paths for durable storage. Raw agent returns remain unchanged in the invocation records. File content is not inferred from a path: a locator is still only a locator. Paths that cannot be relocated become local finder issues; no numerical revalidation or new scientific semantic validator is added.

## Taskspace outputs

Paths below are relative to `<taskspaces_root>/<workflow_id>/<task_id>/`.

| Path | Content |
| --- | --- |
| `candidate/TASK.md` | Public task and execution/submission instructions |
| `candidate/task_prompt.json` | Public task contract only |
| `verifier/find_reproduction_results.json` | Full finder result with durable reference-file locations and issues |
| `verifier/judge_rubrics.json` | Full `JudgeRubricsConstructionResult`, including `.rubrics` and issues |
| `verifier/contexts/<invocation>/find_reproduction_results.json` | Rubrics-readable index with current guest paths |
| `verifier/contexts/<invocation>/public_task.json` | Public scientific task, supporting specifications and caller constraints |
| `records/construction/<invocation>/` | Inputs, raw agent returns, canonical private results and run record |
| `construction_manifest.json` | Current invocation status and artifact paths |

Runtime logs are separate from taskspaces, with `calls/task_prompt/`, `calls/finder/`, and `calls/rubrics/` directories. Finder/reference/rubrics data do not enter candidate resources.

## Drafts and failures

- A null task prompt keeps the task draft and skips finder/rubrics.
- Finder partial results or issues are saved and passed to rubrics; no new semantic gate blocks this handoff.
- A null rubrics spec keeps the task draft while retaining the public task and private evidence.
- Agent/runtime failure stops the chain, saves available earlier outputs, and re-raises the original failure. Batch processing records that task and continues according to its existing failure/cancellation rules.
- Before a new invocation, stage removes the two latest private result aliases. Prior invocation records remain available, so a failure cannot silently reuse an old rubric as the new result.

`constructed` means Stage 6 assembled the public task and a non-null rubrics spec. Stage 6 does not publish the task remotely or certify its scientific adequacy. After [Stage 7 export](stage7_harbor_export.md), experts conduct the Stage 8 **task package audit** before candidate rollout. After the rollout and automated grading, the **verifier/grading audit** checks the verdicts and scores of selected trials against the submitted evidence.

## Offline checks

```bash
python -m unittest discover -s tests -p 'test_task_construction*.py' -v
```

Tests cover the strict call order, host collection and taskspaces writes, private/public separation, path conversion, read-only grants, individual budgets, batch/CLI entry, drafts and retained failures. The shared runner's local and sandbox branches are exercised with a fake CLI and simulated sandbox transport. No paid model call or live Docker VM is used by these tests.
