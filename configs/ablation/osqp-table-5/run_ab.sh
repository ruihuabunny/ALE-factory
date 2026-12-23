#!/usr/bin/env bash
# Run from the paper2ale-anon root. The first argument is the filled target directory.
set -euo pipefail
dir=$(realpath "${1:?Missing target configuration directory}")
mode=${2:?Choose check, A or B}
case "$mode" in check|A|B) ;; *) exit 2 ;; esac
source "$dir/ab.env"
baseline_configs=("$BASELINE_CONFIG")
if [[ $mode == A ]]; then
    baseline_configs=("$A_BASELINE_CONFIG")
elif [[ $mode == check ]]; then
    baseline_configs+=("$A_BASELINE_CONFIG")
fi
yaml="$dir/target.yaml"
target=$(python - "$yaml" "$HARBOR_CONFIG" "${baseline_configs[@]}" <<'PY'
import re
import sys
from pathlib import Path
from src.config.config_loader import load_baseline_reproduction_config, read_config_mapping
from src.agents.render_ablation_prompt import render_synthesis_prompt

cfg = read_config_mapping(sys.argv[1])
if "FILL_" in str(cfg):
    raise SystemExit("Replace FILL_* fields in target.yaml")
target = cfg["target_experiment"]["target_id"]
if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", target) or ".." in target:
    raise SystemExit("target_id must be a valid path identifier")
render_synthesis_prompt(cfg, input_id=f"{target}-check")
for preset in sys.argv[3:]:
    if load_baseline_reproduction_config(preset).sandbox is None:
        raise SystemExit(f"{preset} is missing runtime.sandbox")
read_config_mapping(sys.argv[2])
refs = [cfg["paper"], *cfg["target_experiment"].get("data_refs", [])]
paths = [r["ref"] for r in refs if not r["ref"].startswith(("https://", "http://"))]
paths += [repo["snapshot_ref"]["ref"] for repo in cfg["repository_and_revision"]]
for path in paths:
    if not Path(path).expanduser().exists():
        raise SystemExit(f"Public input does not exist: {path}")
print(target)
PY
)
number() {
    [[ ${!1} =~ ^(0|[1-9][0-9]*)$ ]] || { echo "Set an integer in ab.env for $1" >&2; exit 2; }
}
number TOTAL_BUDGET_S
if [[ $mode != B ]]; then
    number A_TIMEOUT_S
    number A_OVERHEAD_S
    (( A_TIMEOUT_S > 0 && A_TIMEOUT_S + A_OVERHEAD_S <= TOTAL_BUDGET_S )) || { echo 'A exceeds the total budget or has a zero per-call timeout' >&2; exit 2; }
fi
if [[ $mode != A ]]; then
    number B_K
    number B_TIMEOUT_S
    number B_SELECTION_AND_OVERHEAD_S
    [[ -n $B_SELECTION_RULE ]] || { echo 'Set B_SELECTION_RULE' >&2; exit 2; }
    (( B_K > 0 && B_TIMEOUT_S > 0 && B_K * B_TIMEOUT_S + B_SELECTION_AND_OVERHEAD_S <= TOTAL_BUDGET_S )) || { echo 'Check B K, per-call timeout, selection/orchestration reserve and total budget' >&2; exit 2; }
fi
if [[ $mode == check ]]; then
    python - "$target" "$B_K" <<'PY_PATHS'
import sys
from src.stages.ablation.single_rollout_synth import ablation_paths

target = sys.argv[1]
ablation_paths(target, f"{target}-A-001")
for k in range(1, int(sys.argv[2]) + 1):
    ablation_paths(target, f"{target}-B-{k:03d}")
PY_PATHS
    echo "$target: prompt, inputs, budget, A/B mounts and output paths passed preflight"
    exit
fi

run_one() {
    python -m src.stages.ablation.batch --config "$yaml" --baseline-config "${baseline_configs[0]}" \
        --harbor-config "$HARBOR_CONFIG" --arm "$mode" --input-id "$1" --timeout-s "$2" \
        --model "$MODEL" --reasoning-effort "$REASONING_EFFORT" "$NETWORK_FLAG" --web-search "$WEB_SEARCH"
}
if [[ $mode == A ]]; then
    run_one "$target-A-001" "$A_TIMEOUT_S"
else
    status=0
    for ((k=1; k<=B_K; k++)); do
        printf -v id '%s-B-%03d' "$target" "$k"
        if [[ -e "runs/ablation/$target/$id" ]]; then
            echo "$id already has a record; check the original run.json" >&2
            status=1
            continue
        fi
        run_one "$id" "$B_TIMEOUT_S" || status=1
    done
    exit "$status"
fi
