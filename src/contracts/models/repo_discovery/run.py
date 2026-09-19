"""Export repo discovery schemas and validate search/analysis JSON structure.

Run from the project root with ``python -m src.contracts.models.repo_discovery.run``.
This package owns its model registry and export implementation; it does not depend
on the all-stage CLI. No arguments exports only this stage's schemas. Validation
checks model fields, types, defaults, and constraints using Pydantic; it does not
perform the business semantic checks reserved for validation and the calling stage.
Importing this module does not write files or start agents or network requests.
"""

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .common import DiscoverySpec
from .repo_discovery_analysis import RepoAssessment, RepoDiscoveryAnalysis, RepoManifest
from .repo_discovery_search import RepoDiscoverySearchResult


# Paths are relative to the schema root. This registry belongs only to discovery.
SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "repo_discovery/discovery_spec.schema.json": DiscoverySpec,
    "repo_discovery/repo_discovery_search.schema.json": RepoDiscoverySearchResult,
    "repo_discovery/repo_discovery_analysis.schema.json": RepoDiscoveryAnalysis,
    "repo_discovery/repo_manifest.schema.json": RepoManifest,
    "repo_discovery/repo_assessment.schema.json": RepoAssessment,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """Export this stage's five schemas and return their absolute file paths.

    output_dir is the schema root; files are written to its repo_discovery/
    subdirectory. The default is the project's schemas/ directory, independent
    of the working directory. When using this package outside the project,
    supply an explicit output_dir. Existing files are regenerated from models.
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    exported_paths: list[Path] = []
    for relative_path, model in SCHEMA_MODELS.items():
        schema = model.model_json_schema(mode="validation")
        output_path = schema_root / relative_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(schema, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        exported_paths.append(output_path)
    return exported_paths


def validate_search_json(data: str | bytes | bytearray) -> RepoDiscoverySearchResult:
    """Validate search JSON structure, without checking cross-object semantics."""
    return RepoDiscoverySearchResult.model_validate_json(data)


def validate_analysis_json(data: str | bytes | bytearray) -> RepoDiscoveryAnalysis:
    """Validate analysis JSON structure, without checking cross-object semantics."""
    return RepoDiscoveryAnalysis.model_validate_json(data)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    export_parser = commands.add_parser(
        "export", help="Export this stage's registered JSON Schemas (default)."
    )
    export_parser.add_argument(
        "--output-dir", type=Path,
        help="Schema root directory; defaults to project schemas/.",
    )
    for command in ("validate-search", "validate-analysis"):
        validation_parser = commands.add_parser(
            command, help="Validate JSON structure only; no business semantic checks."
        )
        validation_parser.add_argument(
            "path", type=Path, help="Path to the JSON output to validate."
        )
    args = parser.parse_args(argv)

    try:
        if args.command in (None, "export"):
            for output_path in export_schemas(getattr(args, "output_dir", None)):
                print(f"Exported: {output_path}")
        else:
            data = args.path.read_bytes()
            if args.command == "validate-search":
                result = validate_search_json(data)
            else:
                result = validate_analysis_json(data)
            print(f"Structure valid: {type(result).__name__} ({args.path})")
    except (OSError, ValidationError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
