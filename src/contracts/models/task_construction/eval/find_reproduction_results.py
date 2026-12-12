"""Draft input and output contract (0.1) for the Stage 6 find reproduction results agent.

Locate existing result files in a read-only view of the Stage 5 workspace
selected by the caller and return a small path index for the rubrics agent to
read as needed. The public task_prompt defines the task scope. The stage handles
mounts, read-only permissions, stable reference state, saving the result JSON,
and path translation; the path field itself provides no mount or access control.

This contract only declares fields, types, and basic constraints. It does not
read files, copy materials, run experiments, re-evaluate Stage 5, or add file
existence, path mapping, or other semantic validation. Finding a path does
not mean its result has been scientifically validated; preserve specific gaps
when results cannot be found or distinguished.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr
from .task_prompt import EvalTaskPrompt


class ReproductionResultsWorkspace(ContractModel):
    """Stage-provided entry point to a selected Stage 5 repo workspace; multiple repos are allowed."""

    repo_id: NonEmptyStr
    path: NonEmptyStr = Field(
        description=(
            "Absolute path to the repo root actually readable in the finder sandbox, mounted read-only. "
            "The stage selects the corresponding Stage 5 state; the agent does not select another workflow or latest attempt."
        ),
    )


class FindReproductionResultsInput(ContractModel):
    """Caller-fixed scientific scope and read-only directories; excludes Stage 8 results."""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr
    task_prompt: EvalTaskPrompt = Field(
        description="Inline public task and completion criteria used to determine which experiment results to find; no separate task file mount is required.",
    )
    workspace_roots: list[ReproductionResultsWorkspace] = Field(
        default_factory=list,
        description="Repo directories actually supplied in the selected Stage 5 state; search only within these readable scopes.",
    )


class ReproductionResultFile(ContractModel):
    """A file actually found and its scientific use, without inlining large numerical content."""

    repo_id: NonEmptyStr = Field(description="The repo in the input workspace_roots that owns the file.")
    path: NonEmptyStr = Field(
        description=(
            "Readable absolute path of this existing file in the finder sandbox, inside the corresponding repo root. "
            "Not merely a directory, guessed path, generation command, or host path outside the sandbox."
        ),
    )
    pointer: str = Field(
        default="",
        description="A JSON field, table row or column, report section, or curve location within the file; empty means the entire file.",
    )
    role: Literal["final_result", "intermediate_result", "experiment_protocol", "uncertainty_evidence"]
    scope: NonEmptyStr = Field(
        description="The public task's scientific objective and actual coverage, such as Table 5, a solver/precision level, or a performance curve.",
    )
    description: NonEmptyStr = Field(description="What the file actually contains and what the rubrics agent should read from it.")
    selection_basis: NonEmptyStr = Field(
        description=(
            "The basis for selecting the file after actually reading it, such as report references, table headers, or corresponding run records; "
            "distinguish final results from old runs or example data. This is not a new proof of numerical correctness or a scientific acceptance conclusion."
        ),
    )


class ReproductionResultsIssue(ContractModel):
    """Missing results, unreadable files, or ambiguous candidates for a scientific objective."""

    scope: NonEmptyStr
    description: NonEmptyStr = Field(description="What specifically cannot be found or determined; do not present guessed paths as found.")
    needed_information: NonEmptyStr = Field(description="Required files, read-only entry points for existing results, or a choice the caller must clarify.")


class FindReproductionResultsResult(ContractModel):
    """Private file index returned by the finder; the stage saves it before passing it to the rubrics agent."""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr
    result_files: list[ReproductionResultFile] = Field(
        default_factory=list,
        description="List final results first, followed by intermediate results, protocols, and uncertainty evidence actually needed; do not return a full directory inventory.",
    )
    issues: list[ReproductionResultsIssue] = Field(
        default_factory=list, description="Preserve partial gaps while returning found files; an empty result_files does not imply the result passed or does not exist.",
    )


__all__ = [
    "ReproductionResultsWorkspace", "FindReproductionResultsInput",
    "ReproductionResultFile", "ReproductionResultsIssue", "FindReproductionResultsResult",
]
