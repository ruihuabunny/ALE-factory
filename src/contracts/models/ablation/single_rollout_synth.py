"""Contract for the single synthesis agent shared by A and B.

The stage renders five inputs into the main prompt, supplies input_id, and uses the
output model to generate the Codex JSON Schema and parse results. B calls share
scientific inputs but use independent clean workspaces. The host stage manages
directories, attempt numbers, cumulative budgets, best-of-K selection, and C's
first-round limit.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, GitCommitSha, NonEmptyStr
from ..task_construction.eval.judge_rubrics import JudgeRubricsSourceRef, JudgeRubricsSpec
from ..task_construction.eval.task_prompt import EvalPromptDocument, EvalTaskPrompt
from ..task_construction.harbor_env_requirement import HarborEnvRequirementResult


class SingleRolloutSourceRepository(ContractModel):
    """Pinned source code accessible to this synthesis."""

    repo_id: NonEmptyStr
    url: NonEmptyStr = Field(description="URL of the original source repository.")
    commit_sha: GitCommitSha = Field(description="Full Git commit SHA of the source snapshot.")
    snapshot_ref: JudgeRubricsSourceRef = Field(
        description="Source entry accessible in this sandbox, bound to the specified commit by the stage.",
    )


class SingleRolloutTargetExperiment(ContractModel):
    """Scientific target fixed before starting any condition."""

    target_id: NonEmptyStr = Field(description="Target experiment identifier shared by A–D.")
    objective: NonEmptyStr
    scope: NonEmptyStr = Field(
        description="Predefined experimental scope, such as paper tables or figures, selected instances, or configurations to cover.",
    )
    data_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list,
        description="Approved source data references. Pin the version and subset in ref or pointer where applicable.",
    )


class SingleRolloutExecutionContext(ContractModel):
    """Execution conditions available to this synthesis rollout."""

    environment: NonEmptyStr = Field(
        description="Initial sandbox environment, resources and permissions, including required network and solver access.",
    )
    allowed_tools: list[NonEmptyStr] = Field(description="Tools available to this rollout.")
    budget: NonEmptyStr = Field(
        description="Allocated budget for this continuous rollout, with explicit units and limits.",
    )


class SingleRolloutSynthInput(ContractModel):
    """Host-bound inputs corresponding to the five placeholders in single_rollout_task_compiler_prompt.md."""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="Host-assigned input identifier, returned unchanged by the agent.")
    paper: JudgeRubricsSourceRef = Field(description="Pinned paper version and readable reference.")
    repository_and_revision: list[SingleRolloutSourceRepository] = Field(
        min_length=1, description="The main repository comes first; include other pinned repositories needed for the target experiment.",
    )
    target_experiment: SingleRolloutTargetExperiment
    execution_context: SingleRolloutExecutionContext
    shared_construction_contract: NonEmptyStr = Field(
        description="Host-injected delivery conventions, Stage 6 scoring guide and SingleRolloutSynthResult JSON Schema (including EvalTaskPrompt and JudgeRubricsSpec definitions).",
    )


class SingleRolloutReferenceFile(ContractModel):
    """Verifier-private evidence selected from this reproduction."""

    path: NonEmptyStr = Field(
        description="An existing file, as a POSIX path relative to this rollout workspace root.",
    )
    kind: Literal[
        "final_result", "intermediate_result", "protocol", "uncertainty",
        "reproduction_script", "execution_log",
    ]
    description: NonEmptyStr = Field(description="The scientific finding, convention or execution fact supported by this file.")
    source_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list,
        description="Verifiable locations in the paper, pinned source or data. Use rubric pointers for locations within files.",
    )


class SingleRolloutSynthIssue(ContractModel):
    """Specific unresolved issue in this reproduction or delivery."""

    component: Literal["reproduction", "task_prompt", "candidate_environment", "references", "rubrics"]
    description: NonEmptyStr
    needed_information: NonEmptyStr = Field(description="Materials, run results or clarification needed to close this gap.")


class SingleRolloutSynthResult(ContractModel):
    """Synthesis agent delivery, verified and saved by the stage using the existing task package interface.

Stage 5 reference fields in rubrics refer to evidence produced by this rollout.
The stage resolves paths, verifies that files are in the workspace, checks scope and
scoring conditions, and binds verifier-private paths. Only task_prompt,
supporting_documents and the candidate environment enter the public package.
"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="Must match the input_id of this invocation.")
    status: Literal["completed", "partial", "failed"] = Field(
        description="Agent delivery status. Use completed when the specified scope is reproduced and all four deliverable types are complete.",
    )
    task_prompt: EvalTaskPrompt | None = Field(
        description="Public task as a Stage 6 EvalTaskPrompt, covering the fixed experimental scope and completion criteria. Use null if unavailable.",
    )
    supporting_documents: list[EvalPromptDocument] = Field(
        default_factory=list, description="Supplementary public specifications needed by the candidate.",
    )
    candidate_environment: HarborEnvRequirementResult | None = Field(
        description=(
            "Proposed initial Harbor candidate environment. copy_files references approved public initial inputs; "
            "environment files contain only configuration and dependencies needed to start the candidate task. Use null if unavailable."
        ),
    )
    private_reference_files: list[SingleRolloutReferenceFile] = Field(
        default_factory=list,
        description="Include only results, scientific conventions and execution evidence actually produced here and needed for evaluation.",
    )
    rubrics: JudgeRubricsSpec | None = Field(
        description=(
            "Private scoring as a Stage 6 JudgeRubricsSpec. For this reproduction evidence, ref uses a path from private_reference_files; "
            "pointer identifies a location within the file. Use null if unavailable."
        ),
    )
    issues: list[SingleRolloutSynthIssue] = Field(default_factory=list)


__all__ = [
    "SingleRolloutExecutionContext",
    "SingleRolloutReferenceFile",
    "SingleRolloutSourceRepository",
    "SingleRolloutSynthInput",
    "SingleRolloutSynthIssue",
    "SingleRolloutSynthResult",
    "SingleRolloutTargetExperiment",
]
