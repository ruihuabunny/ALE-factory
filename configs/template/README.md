# Main experiment template

There is one entry point per paper. For example, run `./configs/clarabel/run_clarabel.sh` from the project root to execute from repo discovery through Harbor export. Add `--check-only` to check the configuration offline.

## Adding a paper

```bash
paper=my_paper
cp -a configs/template "configs/$paper"
mv "configs/$paper/run_template.sh" "configs/$paper/run_$paper.sh"
sed -i "s|configs/template/|configs/$paper/|g" "configs/$paper/_presets/first_five_stages.yaml"
```

Fill in the seed repository, paper title, journal or conference, and publication year in the new directory's `repo_discovery.yaml`. Each of the seven stage YAML files can be edited independently. Stages 3 and 4 in the template share `configs/_shared/budgets.yaml`. For multiple repository bindings, set `source_repo_only: false` and `baseline_bindings` in the integration configuration's `manual_check`.

```bash
"configs/$paper/run_$paper.sh" --check-only
"configs/$paper/run_$paper.sh"
```

## Results

The entry point starts a new run at Stage 1 using the paper's `_presets/first_five_stages.yaml`, processing all workflows discovered by the configuration. A full-paper OSQP run uses the general budget from that paper's overall configuration.

The `inputs` in `task_construction.yaml` and `manifests` in `harbor_export.yaml` may be empty lists. Stage 6 uses all sequences selected in this run, their source snapshots, and Stage 5 reference workspaces. Reproduction results and environment inspection and build records are passed with the task when available. Stage 7 receives the manifests returned by Stage 6, including drafts, and Harbor records each export result.

The terminal prints the `status` of each stage, each workflow's status, and artifact locations. Results such as `incomplete` and `blocked` are passed on when usable artifacts exist. If a workflow lacks required downstream inputs, the terminal lists them and other workflows continue. `task_construction.yaml` and `harbor_export.yaml` in the run directory record the actual handoff paths. Stage 6 retains the original workflow ID; duplicate names from different sources in the same run are distinguished by task ID.

Exit code `0` means export completed, `2` means required downstream artifacts are missing, `1` means execution or export failed, and `130` means cancellation. Stages 1–6 use the project's `.venv` by default; Harbor uses `.venv-harbor`. Set `ALE_PYTHON` and `ALE_HARBOR_PYTHON` respectively to select interpreters.
