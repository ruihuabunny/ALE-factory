"""Export repo discovery schemas and validate search/analysis JSON structure.

Run from the project root with ``python -m src.contracts.models.repo_discovery.run``.
No arguments exports the registered schemas. Validation checks model fields,
types, defaults, and constraints using Pydantic; it does not perform the business
semantic checks reserved for src/contracts/validation/ and the calling stage.
Importing this module does not write files or start agents or network requests.
"""

import argparse
from pathlib import Path

from pydantic import ValidationError

from ..schema_export import export_schemas
from .repo_discovery_analysis import RepoDiscoveryAnalysis
from .repo_discovery_search import RepoDiscoverySearchResult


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
        "export", help="Export the registered JSON Schemas (default)."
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
