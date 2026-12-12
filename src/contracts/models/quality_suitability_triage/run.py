"""Export quality_suitability_triage schemas and parse/validate contract JSON.

Location: src/contracts/models/quality_suitability_triage/run.py.

Run from the project root:
    python -m src.contracts.models.quality_suitability_triage.run
    python -m src.contracts.models.quality_suitability_triage.run export --output-dir schemas
    python -m src.contracts.models.quality_suitability_triage.run validate triage_report PATH

With no subcommand, export the stage's five schemas. Validation uses Pydantic
model fields, types, defaults, and basic constraints and returns the model; it
does not prove semantic correctness of ID references, material coverage,
evidence, license bindings, or admission decisions. Validation and the stage
handle those checks, while the evaluator aggregates admission.

This module directly references stage models. Importing it writes no files,
calls no agents, and accesses no network. Once the summary contract is
implemented, a separate entry may be added to CONTRACT_MODELS.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .ALE_suitability import SuitabilityAnalysis
from .report import TriageReport
from .research_quality import QualityAnalysis
from .triage import TriageInput, TriagePolicy


# Register only top-level contracts requiring independent exchange, storage, or validation.
# TriageScope, PaperQualityAnalysis, SequenceDecision, and policy/check submodels
# enter schema $defs through their top-level models; do not export duplicate files.
# Names are used both as validate model arguments and schema filenames.
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "triage_policy": TriagePolicy,
    "triage_input": TriageInput,
    "quality_analysis": QualityAnalysis,
    "suitability_analysis": SuitabilityAnalysis,
    "triage_report": TriageReport,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """Export this stage's five JSON Schemas and return their absolute paths.

    output_dir is the schema root shared by all stages; this stage writes its
    quality_suitability_triage/ subdirectory. The default is schemas/ under the
    project root, independent of cwd. Explicit relative paths resolve against
    the caller's working directory.

    Registered files are regenerated from current models; other files are not
    deleted. Schemas supplied to agents should use the corresponding analysis
    model; triage_report describes the final stage/evaluator-assembled artifact.
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    # Generate schemas for all models before writing any.
    documents = {
        name: json.dumps(
            model.model_json_schema(mode="validation"),
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
        for name, model in CONTRACT_MODELS.items()
    }

    stage_dir = schema_root / "quality_suitability_triage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    exported_paths: list[Path] = []
    for name, document in documents.items():
        output_path = stage_dir / f"{name}.schema.json"
        output_path.write_text(document, encoding="utf-8")
        exported_paths.append(output_path)
    return exported_paths


def validate_json(
    model_name: str,
    data: str | bytes | bytearray,
) -> BaseModel:
    """Validate model structure by registered name and return the Pydantic model.

    Unknown names raise ValueError; JSON or fields inconsistent with the model
    raise ValidationError. Preserve existing defaults, type conversion, and
    constraints without adding business-semantic validation. Input must be JSON
    text or bytes; the config loader reads policy YAML and separates runtime.
    """
    try:
        model = CONTRACT_MODELS[model_name]
    except KeyError:
        available = ", ".join(CONTRACT_MODELS)
        raise ValueError(
            f"Unknown contract: {model_name!r}. Available: {available}"
        ) from None
    return model.model_validate_json(data)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")

    export_parser = commands.add_parser(
        "export",
        help="Export this stage's JSON Schemas (default command).",
    )
    export_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Schema root directory; defaults to project schemas/.",
    )

    validate_parser = commands.add_parser(
        "validate",
        help="Validate contract JSON structure; no business semantic checks.",
    )
    validate_parser.add_argument(
        "model",
        choices=sorted(CONTRACT_MODELS),
        help="Contract model to use.",
    )
    validate_parser.add_argument("path", type=Path, help="Path to the JSON file.")

    args = parser.parse_args(argv)
    try:
        if args.command in (None, "export"):
            for output_path in export_schemas(getattr(args, "output_dir", None)):
                print(f"Exported: {output_path}")
        elif args.command == "validate":
            path = args.path.expanduser()
            result = validate_json(args.model, path.read_bytes())
            print(f"Structure valid: {type(result).__name__} ({path})")
    except (OSError, ValidationError) as exc:
        parser.exit(1, f"{exc}\n")


__all__ = ["CONTRACT_MODELS", "export_schemas", "validate_json", "main"]


if __name__ == "__main__":
    main()
