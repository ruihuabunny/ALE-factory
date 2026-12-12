# License gate batch processing for multiple manifests

Added `src/stages/license_gate/batch.py`. This script reuses the previously delivered single-stage entry point, paths, runtime, and JSON writing functions. Existing single-item agent, evaluator, connector, and contract interfaces remain in use.

## Distinguish three scopes

| Scope | Current handling |
| --- | --- |
| Multiple papers and datasets referenced by selected workflows in one manifest | Connector collects and deduplicates them for one analysis |
| A group of workflows in one manifest | Existing `run_license_gate()` accepts `workflow_ids` and produces one decision for the group |
| Multiple manifests produced by repo discovery | New batch layer calls the single stage for each manifest and retains each result |

`required_uses` defines rules by material type and applies to corresponding materials in each task; it does not limit material counts. Repository names, paper IDs, and dataset IDs need not be individually listed in policy YAML; their identities come from the manifest.

## Integration file

Place `batch.py` at `src/stages/license_gate/batch.py`.

Current repo discovery `discover()` returns `list[RepoManifest]`, writes each successful result to a file, and records `candidates[].manifest_ref` in that run's `run.json`. Batch processing reads fixed manifest files from this index and uses the connector's hash of original bytes.

The batch reads only candidates with `status: completed` in the specified discovery run; it does not scan historical runs. Here completed means artifact generation succeeded. If the project requires passing repo assessment first, the caller must filter tasks and workflows.

## Run from the command line

Run from the project root in the project Python environment, substituting the actual discovery run path:

```bash
python -m src.stages.license_gate.batch \
  --config configs/_shared/license_gate.yaml \
  --discovery-run /path/to/discovery-run/run.json
```

`--output-root`, `--timeout-s`, `--model`, and `--reasoning-effort` are also accepted. As in the single-stage entry point, priority is CLI > YAML > defaults. `timeout_s` is per task.

By default one job is created per manifest, selecting all its candidate workflows. The batch executes sequentially, calling the existing agent and evaluator for each job. Failure, review, or rejection of one job does not stop the rest.

## Select workflows for each job in Python

```python
from src.stages.license_gate.batch import LicenseGateJob, run_license_gate_batch

jobs = [
    LicenseGateJob(
        manifest_path="/path/to/repo_a/repo_manifest.json",
        workflow_ids=("workflow_a1", "workflow_a2"),
    ),
    LicenseGateJob(
        manifest_path="/path/to/repo_b/repo_manifest.json",
        workflow_ids=("workflow_b1",),
    ),
]

report = run_license_gate_batch("configs/_shared/license_gate.yaml", jobs)
```

`workflow_ids=None` selects all candidate workflows in that manifest; an explicit empty list/tuple is an error, not all workflows. Each ID must come from its corresponding manifest; do not pass one global set of workflow IDs to all repositories.

To filter workflows individually, create multiple jobs for the same manifest, each with one workflow ID. When multiple workflows share one default job, the result is their joint admission decision; one blocker may prevent the entire group from passing. Batch does not automatically split or retain only a passing subset.

## Output and downstream stages

Each batch creates an independent `license-gate-batch-*` directory containing:

- `config.yaml`: shared batch configuration snapshot.
- `batch.json`: job scopes, statuses, decisions, errors, and result paths.
- Job directories such as `job-0001/`: single-stage run files; successful jobs also save fixed entry point `decision.json`, failures save `error.json`.

Batch statistics separately record `allow`, `review`, `reject`, and `failed`. A failed job has null decision, preventing runtime errors from being mistaken for license rejection. Only runtime failure makes batch status partial/failed; review/reject are successfully completed assessments.

Downstream stages should select `report["items"]` with `status == "completed"` and `decision in {"allow", "review"}`, using their `decision_ref`, `manifest_ref`, and `workflow_ids`. Both license decisions are admitted equally; original review and pending checks remain. A batch has no single admission decision covering every repository. An empty batch explicitly records `total: 0` and has no items to advance.

CLI exit codes: 1 if any job failed to run; otherwise 3 if any reject; 0 for allow/review. Original decisions and counts remain; exit codes do not replace reading individual records.

Actual verification still uses the single-stage `verification_provider`; the new batch does not complete unimplemented fact checking. Without verification, the original evaluator still produces review/reject.

## Offline checks

Place new tests at `tests/test_license_gate_batch.py` and retain the earlier `tests/test_license_gate_integration.py`, which supplies synthetic test inputs.

```bash
python -m unittest discover -s tests -p test_license_gate_batch.py -v
```

Seven offline integration tests passed, covering independent workflow scopes for different manifests, continuing after failure or rejection, isolation of bad inputs, shared configuration snapshots, CLI index integration, and output-directory constraints. The tests mock the agent, do not call Codex, and do not interpret real licenses.
