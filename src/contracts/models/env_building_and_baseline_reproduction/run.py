"""Export env-building/baseline-reproduction schemas and validate contract JSON.

Run from the repository root:
    python -m src.contracts.models.env_building_and_baseline_reproduction.run
    python -m src.contracts.models.env_building_and_baseline_reproduction.run export --output-dir schemas
    python -m src.contracts.models.env_building_and_baseline_reproduction.run validate baseline_reproduction_result PATH

Without a subcommand, export every registered JSON Schema. --output-dir specifies
the schema root shared by all stages; this module creates this stage's subdirectory.

Register top-level models currently defined and exchanged independently, and
workflow, workspace, and repo state references needed for registry/state exchange.
Submodels such as artifacts, checks, and budgets enter $defs with their parents.
Explicitly add later-stage input/per-round request contracts after finalization;
do not silently skip missing models by ignoring ImportError.

validate_json uses only Pydantic fields, types, defaults, and basic constraints
and returns a model object; it does not check cross-object IDs, state/material
continuity, budget ledgers, or actual acceptance evidence. The stage entry point
under src/contracts/validation handles semantic validation.

Importing this module does not write files, run stages, or call agents. Attempt
and final result are registered separately: intermediate agents use the attempt
schema, while the final-result schema is for stage summary artifacts; do not
return the final result to the internal repair loop.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ..workspace import WorkflowRef, WorkspaceRef, RepositoryStateRef
from .baseline_reproduction import BaselineReproductionResult
from .env_build import EnvBuildResult, WorkflowEnvBuildResult
from .env_inspection import EnvInspectionResult, WorkflowEnvInspectionResult
from .git_capture import GitCaptureRequest, GitCaptureResult
from .git_operations import GitOperationRequestDocument, GitOperationResult
from .reproduction_attempt import BaselineReproductionAttemptResult
from .reproduction_context import ReproductionContext
from .reproduction_history_context import BaselineReproductionHistoryContext
from .router import BaselineReproductionRoutingDecision
from .workspace_manifest import DirectoryManifest, WorkspaceStateManifest


_SCHEMA_SUBDIRECTORY = "env_building_and_baseline_reproduction"

# Registered names serve both as validate model arguments and exported filenames.
# Register new top-level contracts here explicitly; do not duplicate model field definitions.
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "workflow_ref": WorkflowRef,
    "workspace_ref": WorkspaceRef,
    "repository_state_ref": RepositoryStateRef,
    "env_inspection_result": EnvInspectionResult,
    "env_build_result": EnvBuildResult,
    "workflow_env_inspection_result": WorkflowEnvInspectionResult,
    "workflow_env_build_result": WorkflowEnvBuildResult,
    "reproduction_context": ReproductionContext,
    "baseline_reproduction_attempt_result": BaselineReproductionAttemptResult,
    "baseline_reproduction_history_context": BaselineReproductionHistoryContext,
    "baseline_reproduction_result": BaselineReproductionResult,
    "baseline_reproduction_routing_decision": BaselineReproductionRoutingDecision,
    "directory_manifest": DirectoryManifest,
    "workspace_state_manifest": WorkspaceStateManifest,
    "git_operation_request": GitOperationRequestDocument,
    "git_operation_result": GitOperationResult,
    "git_capture_request": GitCaptureRequest,
    "git_capture_result": GitCaptureResult,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """Export all registered models and return absolute schema paths in registration order.

    The default root is the project's schemas/, located from this module's deployment
    path independently of cwd. Explicit output_dir is resolved relative to the
    caller's cwd and expands ~; this stage always writes the
    env_building_and_baseline_reproduction/ subdirectory under that root.

    Generate all schemas before writing any files so a generation error does not
    partially update models. Registered files are regenerated; other files in the
    directory are not deleted.
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    documents = {
        name: json.dumps(
            model.model_json_schema(mode="validation"),
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
        for name, model in CONTRACT_MODELS.items()
    }

    stage_dir = schema_root / _SCHEMA_SUBDIRECTORY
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
    """Parse and validate JSON for a registered contract, preserving the model's own coercion rules.

    An unknown model name raises ValueError; invalid JSON/structure raises
    ValidationError. Structural validation does not imply the environment is ready,
    budget permits continuation, or baseline reproduction passed.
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
        help="Export all registered JSON Schemas (default command).",
    )
    export_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Schema root directory; defaults to the project schemas/ directory.",
    )

    validate_parser = commands.add_parser(
        "validate",
        help="Validate contract JSON structure; no business semantic checks.",
    )
    validate_parser.add_argument(
        "model",
        choices=sorted(CONTRACT_MODELS),
        help="Registered contract model to use.",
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
    except (OSError, ValidationError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


__all__ = ["CONTRACT_MODELS", "export_schemas", "validate_json", "main"]


if __name__ == "__main__":
    main()

