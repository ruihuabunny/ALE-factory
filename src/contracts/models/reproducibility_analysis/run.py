"""Export reproducibility_analysis schemas and parse/validate contract JSON.


Run from the project root:
    python -m src.contracts.models.reproducibility_analysis.run
    python -m src.contracts.models.reproducibility_analysis.run export --output-dir schemas
    python -m src.contracts.models.reproducibility_analysis.run validate reproducibility_analysis PATH

Without a subcommand, export this stage's seven schemas by default. Validation uses Pydantic model fields,
types, defaults, and basic constraints and returns the model; it does not establish that ID references, dependency graphs,
plan changes, issue coverage, or acceptance bases are semantically correct. Those checks are handled by validation and
stage; evaluator handles subsequent admission aggregation.

This module directly imports existing models; importing does not write files, call agents, or access the network.
It does not resolve upstream report references, execute milestones, or determine repair/reproduction success.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .input import ReproducibilityInput
from .plan import ReproductionPlan
from .report import ReproducibilityAnalysis, ReproducibilityReport
from .context import TriageContext
from .planning_result import SequencePlanningResult, MilestonePlanningResult
from .router import ReproductionRoutingDecision
from .revision_context import PlanningRevisionContext


# Register only top-level contracts requiring separate exchange, persistence, or validation.
# reproduction_plan lets downstream independently save and read the final complete plan.
# Submodels such as MilestonePlan, MilestoneSequence, and PlanChange enter their top-level
# schema's $defs; do not also export separate files.
# Names serve both as validate model arguments and schema filenames.
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "reproducibility_input": ReproducibilityInput,
    "reproducibility_analysis": ReproducibilityAnalysis,
    "reproducibility_report": ReproducibilityReport,
    "reproduction_plan": ReproductionPlan,
    "triage_context": TriageContext,
    "sequence_planning_result": SequencePlanningResult,
    "milestone_planning_result": MilestonePlanningResult,
    "reproduction_routing_decision": ReproductionRoutingDecision,
    "planning_revision_context": PlanningRevisionContext
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """Export this stage's seven JSON Schemas and return their absolute paths.

    output_dir is the schema root shared by all stages; this stage writes its
    reproducibility_analysis/ subdirectory. By default it uses schemas/ under the project root,
    regardless of current working directory. Explicit relative paths resolve against the caller's working directory.

    Regenerate registered files from current models without deleting other files in the directory.
    The agent output schema uses reproducibility_analysis and includes a complete plan
    and required plan_changes; reproducibility_report describes the stage-assembled report.
    reproduction_plan describes the plan only and does not replace the agent's complete analysis output.
    triage_context describes a separate collection-aggregated input view, not agent output.
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    # Generate all model schemas before writing any files.
    documents = {
        name: json.dumps(
            model.model_json_schema(mode="validation"),
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
        for name, model in CONTRACT_MODELS.items()
    }

    stage_dir = schema_root / "reproducibility_analysis"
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
    """Validate model structure by registered name and return the corresponding Pydantic model.

    Unknown model names raise ValueError; invalid JSON or fields raise ValidationError.
    Preserve model defaults, type conversion, and constraint behavior without additional business-semantic validation.
    Input must be JSON text or bytes; loading upstream reports, budget files, and snapshots remains
    the caller's responsibility. This function does not fabricate plan_changes or treat structural validity as executability.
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
