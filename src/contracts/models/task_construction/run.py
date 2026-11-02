"""Export task-construction JSON Schemas.

Run from the project root:
    python -m src.contracts.models.task_construction.run
    python -m src.contracts.models.task_construction.run export --output-dir schemas

Task-prompt, finder, rubrics, judge and environment-collection contracts are registered here.
Nested models are included in $defs. Importing this module does not write files.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel

from .eval.agent_judge import JudgeEvaluationResult
from .eval.task_prompt import EvalTaskPromptResult
from .eval.find_reproduction_results import FindReproductionResultsInput, FindReproductionResultsResult
from .eval.judge_rubrics import JudgeRubricsConstructionInput, JudgeRubricsConstructionResult
from .reproducibility_report_context import ReproducibilityReportContext
from .env_inspection_context import EnvInspectionContext
from .harbor_env_requirement import HarborEnvRequirementResult


_SCHEMA_SUBDIRECTORY = "task_construction"

CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "env_inspection_context": EnvInspectionContext,
    "harbor_env_requirement_result": HarborEnvRequirementResult,
    "reproducibility_report_context": ReproducibilityReportContext,
    "eval_task_prompt_result": EvalTaskPromptResult,
    "find_reproduction_results_input": FindReproductionResultsInput,
    "find_reproduction_results_result": FindReproductionResultsResult,
    "judge_rubrics_construction_input": JudgeRubricsConstructionInput,
    "judge_rubrics_construction_result": JudgeRubricsConstructionResult,
    "judge_evaluation_result": JudgeEvaluationResult,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """Export registered schemas beneath the supplied schema root.

    The default root is the project's schemas/ directory, independent of cwd.
    An explicit root is resolved relative to the caller's cwd. Existing
    registered schemas are overwritten; unrelated files are preserved.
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


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    export_parser = commands.add_parser(
        "export", help="Export all registered JSON Schemas (default command).",
    )
    export_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Schema root directory; defaults to the project schemas/ directory.",
    )
    args = parser.parse_args(argv)
    try:
        for output_path in export_schemas(getattr(args, "output_dir", None)):
            print(f"Exported: {output_path}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


__all__ = ["CONTRACT_MODELS", "export_schemas", "main"]


if __name__ == "__main__":
    main()
