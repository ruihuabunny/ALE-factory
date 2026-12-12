"""Draft output contract (0.2) for the Eval task-prompt writing agent using an agent judge.

task_prompt and supporting_documents are public task content; source_mappings
and issues are private to construction. The stage injects workspace entry
points, resource mounts, and runtime budgets before rendering TASK.md. The full
agent result must not be exposed directly to the candidate.

The caller prepares inputs from selected Stage 4 sequences, necessary scientific
definitions, and effective Stage 5 specifications. The public text abstracts
scientific objectives, milestones, completion criteria, and necessary
dependencies for the complete reproduction task; reference commands, repair
locations, private intermediate answers, and repo role guides are excluded.
Candidates may plan, explore, debug, rerun, and recover within the budget.

The agent judge gathers evidence against public completion criteria. The
candidate should retain implementations, results, or explanations actually
required by those criteria; no universal script entry point, function signature,
filename, directory layout, or output format is imposed for automatic scoring.
When the task itself requires an interface or format, specify it in the
corresponding completion criterion. Public dependencies express scientific
prerequisites; they do not require reproducing reference implementation steps
or a linear execution order.

This module only declares fields, types, and basic constraints. It does not
read materials, generate judge rubrics or scores, or generate workspaces,
hidden tests, or RL rewards. It adds no reference uniqueness, historical
content equality, hash comparison, coverage, or other semantic validation.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr


class EvalPromptSourceRef(ContractModel):
    """Private source location; the caller binds versions and resolves references."""

    ref: NonEmptyStr = Field(
        description="Material reference or document location in the actual input; the agent need not recompute hashes.",
    )
    pointer: str = Field(
        default="",
        description="Location in the source document, such as a JSON Pointer, section, or page number; an empty string means the whole material.",
    )


class EvalTaskMilestone(ContractModel):
    """A public reproduction objective; the candidate may choose its own implementation route."""

    milestone_id: NonEmptyStr = Field(
        description="Public objective identifier within this task; it may be renamed, with its relationship to the upstream objective retained in private source_mappings.",
    )
    objective: NonEmptyStr = Field(
        description="Scientific work to complete or result to achieve. Abstract the objective from the upstream plan without copying reference commands, temporary fixes, code locations, or tool-operation checklists.",
    )
    completion_criteria: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "Public, observable completion conditions, including the necessary experiment scope, scientific acceptance criteria, and implementations, "
            "results, or explanations to retain. Tailor them to the task so an agent judge can read artifacts, inspect code, or use tools to gather evidence; "
            "do not substitute candidate self-reports for evidence or impose script names, paths, JSON formats, or function signatures solely for uniform scoring. "
            "Specify input/output conventions, numerical tolerances, methods, or file formats that the task itself requires. "
            "State applicability conditions for conditional requirements; an empty list is only a draft."
        ),
    )
    depends_on: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "Public milestone_id values of necessary prerequisite objectives within this task; cross-sequence references are allowed. "
            "Retain only genuine scientific or artifact dependencies; list position does not imply execution order, and independent objectives must not be serialized. "
            "Empty if no prerequisites are needed."
        ),
    )


class EvalTaskMilestoneSequence(ContractModel):
    """Public scientific objectives for a selected upstream sequence, retaining necessary dependency branches."""

    sequence_id: NonEmptyStr = Field(
        description="Public sequence identifier within this task; it need not match the upstream sequence ID.",
    )
    objective: NonEmptyStr = Field(
        description="Reproduction scope and final scientific objective of this sequence, excluding private reference answers and the complete execution plan.",
    )
    milestones: list[EvalTaskMilestone] = Field(
        default_factory=list,
        description=(
            "Public reproduction objectives required to complete this sequence. Upstream milestones may be merged or split, "
            "while retaining necessary scientific work and dependencies; reference operations such as installation or temporary repairs do not automatically become required steps. "
            "Do not require copying each step of the reference process or split a single complete workflow into independent small tasks. "
            "An empty list is only a draft."
        ),
    )


class EvalTaskPrompt(ContractModel):
    """Public task text for the stage to render."""

    title: NonEmptyStr = Field(description="A brief, specific reproduction task name.")
    objective: NonEmptyStr = Field(
        description="Describe the scientific subject, overall scope of the selected workflow, and final reproduction objective.",
    )
    milestone_sequences: list[EvalTaskMilestoneSequence] = Field(
        default_factory=list,
        description=(
            "Reproduction sequences and public objectives required for this task; a complete task may contain multiple related sequences. "
            "Define scope by the scientific endpoint and necessary dependencies; the candidate plans its own execution route. "
            "An empty list is only a draft and does not indicate the task is complete."
        ),
    )
    execution_constraints: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "Restrictions on methods, tools, modifiable scope, and similar matters declared by fixed inputs or required by the task itself; "
            "empty if there are no additional constraints. Budgets, network, and mounts follow the stage configuration; "
            "do not invent restrictions or prohibit normal exploration, debugging, rerunning, and recovery."
        ),
    )


class EvalPromptDocument(ContractModel):
    """Supplementary public scientific specification as needed."""

    path: NonEmptyStr = Field(
        description="New file path relative to the public document root specified by the stage; it must not overwrite source repo files.",
    )
    description: NonEmptyStr = Field(description="Purpose of the newly added specification document.")
    content: NonEmptyStr = Field(
        description=(
            "Complete public text supplementing only scientific definitions, "
            "experimental conditions, or actual format requirements needed by the task but missing from candidate materials. "
            "Reference existing content instead of creating extra protocol documents for a uniform submission template. "
            "Do not generate repo guides, solution tutorials, reference repairs, private reference results, or internal judge scoring rules."
        ),
    )


class EvalPromptSourceMapping(ContractModel):
    """Private mapping from public content to its construction basis; sources may be merged or split."""

    output_pointer: NonEmptyStr = Field(
        description="JSON Pointer relative to this result's root locating a public field or document; for traceability, not necessarily one-to-one with upstream objects.",
    )
    source_refs: list[EvalPromptSourceRef] = Field(
        default_factory=list,
        description="Upstream sequences, milestones, scientific specifications, effective Stage 5 revisions, or other materials actually used; multiple relevant historical records may be retained.",
    )
    note: str = Field(
        default="",
        description="Explanation of objective abstraction, dependency preservation, merging, or splitting as needed; not included in TASK.md.",
    )


class EvalPromptIssue(ContractModel):
    """A specific construction gap or conflict, not a public task requirement or automatic rejection."""

    description: NonEmptyStr
    affected_output_pointers: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Affected output locations; may be empty if the corresponding content has not yet been formed.",
    )
    source_refs: list[EvalPromptSourceRef] = Field(default_factory=list)
    needed_information: NonEmptyStr = Field(
        description="Specific information needed to fill the gap or scientific conditions requiring clarification; do not expand blocking scope merely because secondary metadata is unavailable.",
    )


class EvalTaskPromptResult(ContractModel):
    """Output of one Eval task-prompt agent invocation, not a stage publication or evaluation result."""

    schema_version: Literal["0.2"] = "0.2"
    input_id: NonEmptyStr = Field(
        description="Corresponds to the actual fixed input; task_id, workflow_id, time, and publication information are managed by the stage.",
    )
    task_prompt: EvalTaskPrompt | None = Field(
        description="Renderable public task draft; null with specific issues if task text cannot be formed. A non-null value does not prove solvability or judge acceptance.",
    )
    supporting_documents: list[EvalPromptDocument] = Field(
        default_factory=list,
        description="Public scientific specification files added as needed; a separate specification document is not required for every task.",
    )
    source_mappings: list[EvalPromptSourceMapping] = Field(
        default_factory=list,
        description="Private construction basis; exhaustive per-milestone mappings or verbatim equality of historical objects are not required.",
    )
    issues: list[EvalPromptIssue] = Field(
        default_factory=list,
        description="Specific gaps or conflicts; do not invent nonexistent scientific requirements, numerical tolerances, or reference results to complete the draft.",
    )


__all__ = [
    "EvalPromptSourceRef",
    "EvalTaskMilestone",
    "EvalTaskMilestoneSequence",
    "EvalTaskPrompt",
    "EvalPromptDocument",
    "EvalPromptSourceMapping",
    "EvalPromptIssue",
    "EvalTaskPromptResult",
]
