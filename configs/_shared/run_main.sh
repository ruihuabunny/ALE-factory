#!/usr/bin/env bash
set -euo pipefail

# Each paper links to this launcher from its own configuration directory.
paper_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
cd -- "$paper_dir/../.."
python_bin=${ALE_PYTHON:-.venv/bin/python}
if [[ -z ${ALE_PYTHON:-} && ! -x $python_bin ]]; then python_bin=python3; fi
exec "$python_bin" -m configs._shared.run_main "$paper_dir" "$@"
