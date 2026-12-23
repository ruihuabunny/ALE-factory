#!/usr/bin/env bash
# Run from WSL with: bash run_candidate_rollout.sh
# Each invocation copies the original public candidate into a fresh rollout.
set -euo pipefail

project_root="${ALE_PROJECT_ROOT:-$HOME/projects/paper2ale-anon/paper2ale-anon}"
workspaces_root="$(dirname "$project_root")/paper2ale-anon-workspaces"
candidate_source="${TASK_CANDIDATE_DIR:-$workspaces_root/taskspaces/workflow-a/eval-task-001/candidate}"
template="${ROLLOUT_TEMPLATE:-docker.io/library/ale-codex-base:mosek-gurobi-wls-v1}"
model="${ROLLOUT_MODEL:-gpt-6.1-sol}"
effort="${ROLLOUT_EFFORT:-max}"
budget="${ROLLOUT_BUDGET:-5h}"

command -v sbx >/dev/null
if [[ ! -f "$candidate_source/TASK.md" ]]; then
    printf 'TASK.md not found: %s\n' "$candidate_source/TASK.md" >&2
    exit 2
fi

mkdir -p "$workspaces_root/rollouts"
rollout_dir="$(mktemp -d "$workspaces_root/rollouts/rollout-XXXXXXXX")"
rollout_dir="$(realpath "$rollout_dir")"
workspace="$rollout_dir/candidate"
sandbox_name="ale-$(basename "$rollout_dir")"
cp -a "$candidate_source" "$workspace"

printf 'Rollout directory: %s\n' "$rollout_dir"
printf 'Sandbox: %s\nModel: %s\nEffort: %s\nBudget: %s\n' "$sandbox_name" "$model" "$effort" "$budget"
printf 'Monitor from another terminal:\n  tail -f %q\n' "$rollout_dir/events.jsonl"
printf '%s\n' "sandbox=$sandbox_name" "template=$template" "model=$model" "effort=$effort" "budget=$budget" "candidate_source=$candidate_source" > "$rollout_dir/settings.txt"

sbx create \
    --name "$sandbox_name" \
    --template "$template" \
    --pull never \
    --skills off \
    --cpus 2 \
    --memory 4g \
    codex "$workspace"

cleanup() {
    sbx stop "$sandbox_name" || printf 'Could not confirm sandbox stop: %s\n' "$sandbox_name" >&2
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

prompt="Read TASK.md in the current directory and independently complete the reproduction task.
This is a non-interactive run. Your execution budget is $budget, including exploration, setup and experiments.
Continuously save actual results according to the reproduction/ instructions in TASK.md.
Before finishing, preserve existing work and honestly describe completed and unfinished objectives."

# Close stdin INSIDE the sandbox so Codex cannot wait forever for extra input.
set +e
sbx exec --workdir "$workspace" "$sandbox_name" \
    bash -c 'exec "$@" </dev/null' bash \
    timeout --signal=TERM --kill-after=30s "$budget" \
    codex exec \
        --cd "$workspace" \
        --sandbox workspace-write \
        --skip-git-repo-check \
        --json \
        --color never \
        --model "$model" \
        -c "model_reasoning_effort=\"$effort\"" \
        -c 'approval_policy="never"' \
        -c 'sandbox_workspace_write.network_access=true' \
        --output-last-message "$workspace/FINAL.md" \
        "$prompt" \
        > "$rollout_dir/events.jsonl" \
        2> "$rollout_dir/stderr.log"
rollout_exit=$?
set -e

printf '%s\n' "$rollout_exit" > "$rollout_dir/exit_code.txt"
printf '\nRollout finished. Exit code: %s\nFiles: %s\n' "$rollout_exit" "$rollout_dir"
if [[ "$rollout_exit" -eq 124 ]]; then
    printf 'The execution budget expired. Inspect the saved partial results.\n'
elif [[ "$rollout_exit" -ne 0 ]]; then
    printf 'Inspect stderr.log and events.jsonl for the execution error.\n'
fi
exit "$rollout_exit"
