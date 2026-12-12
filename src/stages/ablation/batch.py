"""Launch one ablation synthesis attempt. Each B attempt uses its own input ID.
    python -m src.stages.ablation.batch \
  --config configs/ablation/synthesis.yaml \
  --baseline-config configs/osqp/_presets/basic_qp/baseline_reproduction.yaml \
  --arm A --input-id osqp-basic-A-001 \
  --model gpt-6.1-sol --reasoning-effort max \
  --timeout-s "${SYNTH_TIMEOUT_S:?Set the time budget in seconds for one synthesis run}" \
  --network-access
"""
import argparse
import json
from pathlib import Path

from ...config.config_loader import load_baseline_reproduction_config, read_config_mapping
from .single_rollout_synth import PROJECT, run_single_rollout_stage


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True, help="four-field target YAML")
    parser.add_argument("--baseline-config", type=Path, required=True,
                        help="paper/preset baseline_reproduction.yaml providing runtime.sandbox")
    parser.add_argument("--arm", choices=("A", "B"), required=True)
    parser.add_argument("--input-id", required=True)
    parser.add_argument("--timeout-s", type=float, required=True, help="single synthesis call budget")
    parser.add_argument("--model", required=True)
    parser.add_argument("--reasoning-effort", choices=("minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
                        required=True)
    parser.add_argument("--network-access", action=argparse.BooleanOptionalAction, required=True)
    parser.add_argument("--web-search", choices=("disabled", "cached", "live"), default="disabled")
    parser.add_argument("--harbor-config", type=Path, default=Path("configs/_shared/harbor_export.yaml"),
                        help="export settings; stage binds manifest and output_root to this attempt")
    args = parser.parse_args()
    sandbox = load_baseline_reproduction_config(args.baseline_config).sandbox
    if sandbox is None:
        parser.error("baseline config must supply runtime.sandbox")
    record = run_single_rollout_stage(
        read_config_mapping(PROJECT / args.config), arm=args.arm, input_id=args.input_id,
        sandbox=sandbox, model=args.model, reasoning_effort=args.reasoning_effort,
        timeout_s=args.timeout_s, network_access=args.network_access,
        web_search=args.web_search, harbor_config=args.harbor_config)
    state = json.loads(record.read_bytes())
    print(f"{state['status']}: {record}")
    if "harbor_config" in state:
        print(f"Harbor export config: {state['harbor_config']}")
    return int(state["status"] != "constructed")


if __name__ == "__main__":
    raise SystemExit(main())
