#!/usr/bin/env bash
# Each target links to this launcher from its C-generated directory.
set -euo pipefail

entry_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${entry_dir##*/} != C-generated ]]; then
    echo '请运行 configs/ablation/<target>/C-generated/c_task_construction.sh' >&2
    exit 2
fi
project=$(cd -- "$entry_dir/../../../.." && pwd -P)
source "$entry_dir/../ab.env"
python_bin="$project/.venv/bin/python"
if [[ ! -x $python_bin ]]; then python_bin=python3; fi
export PYTHONPATH="$project${PYTHONPATH:+:$PYTHONPATH}"
exec "$python_bin" -m configs.ablation.c_task_construction "$entry_dir" "$HARBOR_CONFIG" "$@"
