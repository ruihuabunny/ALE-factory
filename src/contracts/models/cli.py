"""Export JSON Schemas for the stages registered in STAGE_EXPORTERS.

Run ``python -m src.contracts.models.cli`` from the project root, optionally with
``--output-dir PATH``. Each stage owns its model registry and export logic; this
module selects a shared schema root and delegates to the registered exporters.
The current registry contains repo_discovery only; other implemented stage
exporters are available through their own run.py modules.
Importing this module does not export files or execute agents or stages.
"""

import argparse
from collections.abc import Callable
from pathlib import Path

from .repo_discovery.run import export_schemas as export_repo_discovery_schemas


# Register each stage here once it supplies an exporter with this interface.
# Placeholder stages are intentionally absent until their models are implemented.
STAGE_EXPORTERS: dict[str, Callable[[str | Path | None], list[Path]]] = {
    "repo_discovery": export_repo_discovery_schemas,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """Export all registered stages under one root, returning absolute paths.

    Each stage writes its own subdirectory. The default schema root is the
    project's schemas/ directory and does not depend on the working directory.
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[3] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    exported_paths: list[Path] = []
    for export_stage in STAGE_EXPORTERS.values():
        exported_paths.extend(export_stage(schema_root))
    return exported_paths


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir", type=Path,
        help="Schema root directory; defaults to project schemas/.",
    )
    args = parser.parse_args(argv)

    try:
        for output_path in export_schemas(args.output_dir):
            print(f"Exported: {output_path}")
    except OSError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
