"""Static environment inspection contracts for environment building and baseline reproduction.

EnvInspectionResult is the inspect_environment agent's static inspection result.
It records environment declarations, setup instructions, and information gaps in
pinned source snapshots; it does not imply dependencies were resolved, environments
installed, commands run, or the baseline reproduced. Pydantic schema descriptions
may be provided to the agent; this file does not read repos, execute scripts, or
create IDs.

Common sources include requirements/constraints, pyproject, setup, lockfiles,
Conda environments, Dockerfiles, build scripts, CI, and installation documents.
Filenames are leads; ecosystems remain open and research repos are not restricted to
Python. Full dependency files remain in the snapshot and are referenced by sources;
there is no need to expand entire lockfiles.

Inspection is per repo: one EnvInspectionResult inspects one pinned repo version.
A workflow may depend on multiple repos inspected by separate agent calls; do not
combine requirements, recipes, or source IDs across repos into one installation.
The stage aggregates pinned per-repo results into WorkflowEnvInspectionResult and
retains every repo needed by each sequence. Cross-repo version differences are not
automatic conflicts; separately explain actual compatibility requirements when they
must be imported into the same Python process.

Semantic conventions (checked by separate validation later, not model validators):
- Retain caller input_id and repo identity; inspection_scope need not match verbatim;
  sequence ID references must exist and be nonempty.
- IDs are unique within each catalog; source/requirement references must resolve.
- Paths are relative to the pinned snapshot; evidence must support relevant claims,
  conditions, and attribution.
- Preserve declarations, constraints, and inferences separately; a constraint alone
  does not require installation.
- Record alternative setup recipes separately; do not merge all manifests, extras,
  or version requirements by default.
- Retain missing materials, unread scopes, dynamic configuration, and unknown
  applicability conditions in issues.
- complete means only that the agreed static scope was inspected; questions may
  still need build-stage confirmation. partial/blocked must identify unfinished scope
  and follow-up; empty lists do not establish no dependencies.

This draft reuses quality_suitability_triage.common base types and EvidenceRef;
input context, actual build results, and stage report are defined separately.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..workspace import WorkflowRef, WorkspaceRepositoryRef

from ..quality_suitability_triage.common import (
    ContractModel,
    EvidenceRef,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef


EnvInspectionStatus = Literal["complete", "partial", "blocked"]
EnvSourceKind = Literal[
    "manifest", "lockfile", "constraints", "environment_file",
    "container_file", "build_script", "ci_config", "documentation",
    "source_code", "other",
]
EnvRequirementKind = Literal[
    "runtime", "package", "system_package", "build_tool", "platform",
    "hardware", "environment_variable", "external_service", "other",
]
EnvRequirementRole = Literal["requirement", "constraint"]
EnvRequirementBasis = Literal["declared", "inferred"]
EnvIssueKind = Literal[
    "missing_declaration", "conflicting_declarations", "unresolved_reference",
    "dynamic_configuration", "unreadable_source", "incomplete_inspection",
    "ambiguous_applicability", "other",
]


class EnvRepositoryRef(WorkspaceRepositoryRef):
    """Repo binding frozen within a workflow, reusing shared source/path/multi-paper mappings.

    Inspection still targets the read-only repo snapshot; repo_path is only its
    planned location within the same workflow workspace and does not prove clone
    or environment build success.
    """


class EnvInspectionScope(EnvRepositoryRef):
    """Workflow/sequence scope served by one single-repo inspection.

    sequence_ids belong to the final ReproductionPlan of this frozen binding, not
    triage candidate IDs. List only selected sequences served by this repo; this
    does not mean other workflow repos were inspected. [] denotes only this repo's
    declared workflow scope.
    """

    workflow: WorkflowRef = Field(description="Owning fixed workflow and complete paper scope; checked jointly with the current repo's paper_ids and parent catalog.")
    sequence_ids: list[NonEmptyStr] = Field(
        description="Final plan sequence IDs served by this repo; do not merge other repo inspection scopes. [] does not automatically mean all workflow environments are covered.",
    )
    inspection_scope: NonEmptyStr = Field(
        description="Inspection scope, such as experiment entry points, subdirectories, and related build uses; may be rephrased to reflect observations without verbatim equality checks.",
    )


class EnvSource(ContractModel):
    """Located environment files, including files that exist but cannot be read fully.

    Usually register a path once; EvidenceRef.location identifies positions within
    files. Referenced missing files belong in issues, not fabricated read EnvSources.
    """

    env_source_id: NonEmptyStr = Field(description="File identifier unique within this result's sources.")
    path: NonEmptyStr = Field(description="Relative file path within the pinned snapshot.")
    kind: EnvSourceKind = Field(description="The file's main role, not determined solely by extension.")
    ecosystem: NonEmptyStr | None = Field(
        description="Associated tool or ecosystem, e.g. pip, conda, Julia, or CMake; null if mixed or unknown.",
    )
    read_status: Literal["read", "partially_read", "unreadable"] = Field(
        description="Actual read status; read does not mean declarations are correct or installable.",
    )
    inspected_scope: NonEmptyStr = Field(
        description="File scope, sections, or fields actually read; explain limitations if incomplete.",
    )
    referenced_paths: list[NonEmptyStr] = Field(
        description=(
            "Associated local dependency/constraint/configuration paths in the file, relative to snapshot root when resolvable; "
            "record an issue when missing or unlocatable. External dependency addresses remain in original declarations."
        ),
    )


class EnvRequirement(ContractModel):
    """One evidence-backed environment requirement or constraint, not an installed-software inventory.

    specification preserves the declaration's own syntax, such as version ranges,
    extras, markers, VCS revisions, or local paths, without forcing a uniform
    name/version model. Do not enumerate all transitive dependencies; lockfile
    excerpts must not be represented as direct dependencies.
    """

    requirement_id: NonEmptyStr = Field(description="Identifier unique within this result's requirements.")
    kind: EnvRequirementKind = Field(description="Requirement category such as runtime, package, or platform.")
    role: EnvRequirementRole = Field(
        description="requirement denotes a requirement; constraint only limits selected dependencies and does not itself require installation.",
    )
    ecosystem: NonEmptyStr | None = Field(
        description="Tool or ecosystem interpreting this declaration; null if unknown or inapplicable.",
    )
    specification: NonEmptyStr = Field(
        description=(
            "For declared retain the original declaration or excerpt; for inferred explicitly state the inferred requirement. "
            "Retain versions, conditions, paths, and source addresses; do not replace version ranges with guessed exact versions."
        ),
    )
    basis: EnvRequirementBasis = Field(
        description="declared means explicitly stated by a source; inferred means inferred from materials and requires a rationale.",
    )
    applicability: NonEmptyStr = Field(
        description=(
            "Applicable build/run/test use, setup recipe, dependency group, platform, or optional condition; "
            "if attribution is unknown, say so and record an issue; do not select all extras by default."
        ),
    )
    source_ids: list[NonEmptyStr] = Field(
        min_length=1, description="Corresponding env_source_id values in sources.",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="Evidence locatable in referenced files; inferred entries must explain reasoning and limitations.",
    )


class EnvSetupInstruction(ContractModel):
    """Installation or initialization instructions already in the repo, not a plan generated here.

    Use the same recipe_id for one installation recipe and different IDs for
    alternatives; do not concatenate steps across alternatives. Extract only
    existing instructions; the build stage plans new repair commands.
    """

    instruction_id: NonEmptyStr = Field(description="Identifier unique within this result's setup_instructions.")
    recipe_id: NonEmptyStr = Field(
        description="Installation recipe grouping key within this result, such as readme-pip or readme-conda; does not indicate selection.",
    )
    description: NonEmptyStr = Field(description="Installation, compilation, or initialization operation required by the original instruction.")
    command: NonEmptyStr | None = Field(
        description="Command text present in the source; null if no specific command is provided, without inventing one.",
    )
    working_directory: NonEmptyStr | None = Field(
        description="Working directory determinable from the source, relative to snapshot; '.' for root, null if unknown.",
    )
    order: int | None = Field(
        ge=1, description="Source-determinable step order within a recipe, starting at 1; null if undetermined.",
    )
    applicability: NonEmptyStr = Field(description="Environments, components, and prerequisites to which this recipe/step applies.")
    source_ids: list[NonEmptyStr] = Field(
        min_length=1, description="env_source_id values supplying this instruction.",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1, description="Original material locations supporting the operation, command, and order.",
    )


class EnvInspectionIssue(ContractModel):
    """Unresolved static-inspection issues, not a substitute for the full upstream issue/handoff.

    Version declarations conflict only if their scopes overlap and they are actually
    incompatible; multiple recipes are not themselves conflicts. Missing files or
    read failures do not prove the environment cannot be built.
    """

    issue_id: NonEmptyStr = Field(description="Identifier unique within this result's issues.")
    kind: EnvIssueKind = Field(description="Category of information gap, conflict, or inspection limitation.")
    description: NonEmptyStr = Field(description="What specifically is missing, which declarations conflict, or what remains undetermined.")
    impact: NonEmptyStr = Field(description="Which scope and subsequent judgments are affected; do not independently decide stage admission.")
    source_ids: list[NonEmptyStr] = Field(
        description="Existing env_source_id values involved; may be [] for missing files and similar cases.",
    )
    requirement_ids: list[NonEmptyStr] = Field(
        description="Existing requirement_id values involved; may be [] when no requirement entry was formed.",
    )
    required_follow_up: NonEmptyStr = Field(
        description="What must next be read, clarified, or executed during build to confirm this issue.",
    )
    evidence: list[EvidenceRef] = Field(
        description="Existing material evidence; may be [] for missing items, but description must state actual search scope or read failure.",
    )


class EnvInspectionResult(ContractModel):
    """Static environment inspection result for one repo version under fixed inputs.

    Provide all lists explicitly. [] means no entries were recorded this round, not
    that the repo has no dependencies, setup steps, or issues. summary explains
    findings and limitations without replacing structured fields. Even complete
    inspection still requires actual dependency resolution, build, and validation;
    it cannot establish readiness of other repos or the entire workflow.
    """

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(
        description="Retain the caller's fixed input ID binding upstream report/plan version and execution constraints; do not regenerate it.",
    )
    scope: EnvInspectionScope = Field(description="Retain this single-repo invocation's source version and workflow/sequence scope.")
    inspection_status: EnvInspectionStatus = Field(
        description="complete means agreed static scope completed; partial means partially completed; blocked means no substantive inspection possible.",
    )
    sources: list[EnvSource] = Field(description="Environment files located and their actual read scopes.")
    requirements: list[EnvRequirement] = Field(description="Requirements and constraints for this repo only; exclude other repos' installation requirements and do not treat as resolved installation results.")
    setup_instructions: list[EnvSetupInstruction] = Field(description="Current repo's original instructions grouped by setup recipe; recipe_id/source_ids resolve only within this result.")
    issues: list[EnvInspectionIssue] = Field(description="Unresolved gaps, conflicts, and inspection limitations; explicitly [] if no known issues.")
    summary: NonEmptyStr = Field(description="Summarize inspection findings and uncovered scope without claiming environment build or reproduction success.")


class SequenceRepositoryBinding(ContractModel):
    """All repo environments required by one caller-frozen target scope.

    The agent must not reduce dependencies to obtain ready. A repo may serve multiple
    sequences; retain the same repo_id and complete catalog entry across bindings so
    the stage can reuse its independent environment. When no specific workflow
    sequence is selected, only one binding with sequence_id=null is allowed.
    """

    sequence_id: NonEmptyStr | None = Field(description="Selected sequence ID in the final plan; null only when workflow sequence_ids=[].")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="All required repo catalog entries for this scope; repo_id values are unique and field-by-field match the complete catalog, without deletion for missing inspection/build.")


class RepositoryInspectionRecord(ContractModel):
    """A saved single-repo inspection result and original document reference, aggregated by the stage."""

    inspection_ref: DocumentRef = Field(description="Pinned file and actual byte hash of this single-repo EnvInspectionResult.")
    result: EnvInspectionResult = Field(description="Complete structured contents of the referenced document; do not retain only successful results or rearrange local IDs.")


class WorkflowEnvInspectionResult(ContractModel):
    """Workflow repo environment catalog, aggregated by the stage rather than output by a single-repo agent.

    repositories and sequence_repository_bindings come from fixed inputs; inspections
    retains only single-repo results actually obtained, while omissions remain in the
    fixed catalog. Targets with the same source_id but different commit/snapshot get
    separate repo_ids and directories. Each repo's local source, requirement, recipe,
    and issue IDs resolve only in its own result. complete requires all fixed-catalog
    repos inspected complete; otherwise retain partial/blocked and gaps accurately,
    without forcibly merging independent environments merely because no conflict exists.
    """

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="ID of the fixed workflow environment input; each single-repo invocation uses its own input_id.")
    workflow: WorkflowRef = Field(description="Fixed workflow definition and full paper scope; this report covers explicitly selected sequences/repos.")
    sequence_ids: list[NonEmptyStr] = Field(description="Complete final-plan sequence IDs selected for this workflow; [] denotes workflow scope.")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="Fixed identity, source, path, and paper mapping for all required repos in the workflow workspace; retain entries even when failed or missing.")
    sequence_repository_bindings: list[SequenceRepositoryBinding] = Field(min_length=1, description="Complete repo environment requirements for each selected target scope, covering exactly sequence_ids or the sole null scope.")
    inspections: list[RepositoryInspectionRecord] = Field(description="Actually available pinned per-repo inspection records; at most one per repo_id, with complete source/path/paper binding matching the catalog and no historical retries.")
    inspection_status: EnvInspectionStatus = Field(description="complete only if all required repos are complete; partial if some usable scope remains incomplete; blocked if no substantive inspections were obtained.")
    summary: NonEmptyStr = Field(description="Explain per-repo coverage, sources and reasons for missing records, and follow-up needed for cross-repo coordination.")


__all__ = [
    "EnvInspectionStatus", "EnvSourceKind", "EnvRequirementKind",
    "EnvRequirementRole", "EnvRequirementBasis", "EnvIssueKind",
    "EnvRepositoryRef", "EnvInspectionScope", "EnvSource", "EnvRequirement",
    "EnvSetupInstruction", "EnvInspectionIssue", "EnvInspectionResult",
    "SequenceRepositoryBinding", "RepositoryInspectionRecord", "WorkflowEnvInspectionResult",
]
