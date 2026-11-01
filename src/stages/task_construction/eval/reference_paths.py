"""Relocate private result references between supplied Stage 5 and task roots.

These are path transformations, not scientific validation or file discovery.
Raw agent returns are saved separately by the owning stage.
"""

from pathlib import Path
from typing import TYPE_CHECKING

from ....contracts.models.task_construction.eval.find_reproduction_results import (
    FindReproductionResultsResult, ReproductionResultsIssue,
)
from ....contracts.models.task_construction.eval.judge_rubrics import JudgeRubricsConstructionResult

if TYPE_CHECKING:
    from ....sandbox.runner import SandboxSession


def collect_result_locations(
    result: FindReproductionResultsResult,
    repositories: list[dict],
    session: "SandboxSession | None",
) -> FindReproductionResultsResult:
    """Use the stage's collected reference copies as durable host locations."""
    roots = {item["repo_id"]: item for item in repositories}
    files, issues = [], list(result.issues)
    for item in result.result_files:
        try:
            repository = roots[item.repo_id]
            source = Path(repository["reference_source_path"])
            path = session.host_path(item.path) if session is not None else Path(item.path)
            relative = path.relative_to(source)
            if ".." in relative.parts:
                raise ValueError("Result path contains '..'.")
            destination = Path(repository["reference_path"]) / relative
            files.append(item.model_copy(update={"path": str(destination)}))
        except (KeyError, ValueError) as exc:
            issues.append(ReproductionResultsIssue(
                scope=item.scope,
                description=f"Cannot relocate finder path {item.path}: {exc}",
                needed_information="Return a file path inside the supplied Stage 5 repo root.",
            ))
    return result.model_copy(update={"result_files": files, "issues": issues})


def guest_result_locations(
    result: FindReproductionResultsResult, session: "SandboxSession | None",
) -> FindReproductionResultsResult:
    if session is None:
        return result
    return result.model_copy(update={"result_files": [
        item.model_copy(update={"path": session.guest_path(item.path)})
        for item in result.result_files
    ]})


def host_rubrics_references(
    result: JudgeRubricsConstructionResult, session: "SandboxSession | None",
) -> JudgeRubricsConstructionResult:
    """Normalize known guest source refs; leave symbolic IDs/URLs untouched."""
    if session is None:
        return result

    def convert(value):
        if isinstance(value, list):
            return [convert(item) for item in value]
        if not isinstance(value, dict):
            return value
        converted = {key: convert(item) for key, item in value.items()}
        reference = converted.get("ref")
        if isinstance(reference, str) and reference.startswith("/"):
            try:
                converted["ref"] = str(session.host_path(reference))
            except ValueError:
                pass
        return converted

    return JudgeRubricsConstructionResult.model_validate(convert(result.model_dump(mode="json")))
