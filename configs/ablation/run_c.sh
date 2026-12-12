#!/usr/bin/env bash
# The per-target C-generated/run_c.sh links select their own config and workflow.
set -euo pipefail

entry_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${entry_dir##*/} != C-generated ]]; then
    echo '请运行 configs/ablation/<target>/C-generated/run_c.sh' >&2
    exit 2
fi
cd -- "$entry_dir/../../../.."
python_bin=.venv/bin/python
if [[ ! -x $python_bin ]]; then python_bin=python3; fi
exec "$python_bin" -m configs.ablation.run_c "$entry_dir" "$@"
