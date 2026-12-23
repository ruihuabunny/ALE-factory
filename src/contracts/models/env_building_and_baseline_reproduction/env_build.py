"""Environment build reports passed directly to baseline reproduction.

One EnvBuildResult corresponds to one single-repo build call. After receiving it,
the stage hands it directly to router/worker without separate report_validation or
rechecking venvs, packages, environment identity, readiness coverage matrices, or
historical environment consistency. Declared IDs/file references need only exist
and be nonempty; do not compare SHA or copy metadata. Execution logs preserve
actual outcomes; accepting the report does not mean scientific acceptance.
Environment installations and excessively large generated data/results/cache may be
ignored; reproduction source, scripts, configurations, checkers, and tests must
never be written into ignored paths. Ignored content is not collected or validated.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import (
    CheckResult,
    ContractModel,
    EvidenceRef,
    NonEmptyStr,
)
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkflowRef, WorkspaceRef, WorkspaceStateRef, RepositoryStateRef
from .env_inspection import EnvInspectionScope, EnvRepositoryRef, SequenceRepositoryBinding


EnvBuildExecutionStatus = Literal["completed", "failed", "timed_out", "cancelled", "blocked"]
EnvReadinessStatus = Literal["ready", "not_ready", "unknown"]
EnvBuildCheckKind = Literal[
    "runtime", "dependency", "compilation", "data_access", "entrypoint",
    "smoke_test", "rebuild", "other",
]
EnvBuildChangeKind = Literal[
    "dependency_adjustment", "build_configuration", "compatibility_patch",
    "method_or_protocol_change", "other",
]


class EnvRuntimeEntrypoint(ContractModel):
    """A located runtime entry point, ensuring subsequent execution uses the actual built environment.

    argv_prefix is an actual argument array, e.g. ['/abs/workspace/repos/repo_a/.venv/bin/python']
    or ['conda', 'run', '--prefix', '/abs/env', 'python']. The caller appends the script
    and arguments without shell-expanding array elements again. BuiltEnvironment.manifest_ref
    records required environment configuration; do not assume a prior shell activation persists.
    """

    name: NonEmptyStr = Field(description="Entry point name unique within this environment, e.g. python, Rscript, julia, or solver.")
    argv_prefix: list[NonEmptyStr] = Field(
        min_length=1, description="Actual bound experiment-environment execution entry point and required prefix arguments; the default WSL/Linux venv uses <absolute_workspace_path>/<repo_path>/.venv/bin/python, independent of factory Python/pip or previous shell activation.",
    )
    working_directory: NonEmptyStr = Field(
        description="Checked default working directory for this entry point, relative to the shared workspace root; use the registered repo_path or a subdirectory such as repos/repo_a/examples. Record separately from that repo's .venv, do not resolve relative to the paper2ale-anon launch directory, and allow experiments to specify cwd separately.",
    )
    version: NonEmptyStr | None = Field(description="Actually queried version; null if not queried or unavailable.")
    evidence: list[EvidenceRef] = Field(description="Entry-point evidence obtained; do not require repeated environment checks just to add evidence.")


class BuiltEnvironment(ContractModel):
    """An environment actually observed in the final state; its existence alone does not imply ready.

    The manifest records actual platform, package/tool versions, provenance, startup
    configuration, collection scope, and gaps. Refer to the full dependency inventory
    by file rather than copying each package into the result. Multiple runtimes may
    form one experimental environment for this repo; other repos' environments are
    saved in their own EnvBuildResult and cannot be combined into a shared installation.

    Each Python repo's venv is workspace/<repo_path>/.venv, separate from the factory
    control environment. Repo-root .gitignore may exclude /.venv/; do not scan or
    validate installed contents. Save environment manifests, lockfiles, rebuild
    scripts, and handoff summaries in non-ignored paths.
    """

    environment_id: NonEmptyStr = Field(description="Identifier of an existing environment record; do not check consistency against copies in other reports.")
    workspace_id: NonEmptyStr = Field(description="Owning shared workflow workspace ID; multiple repo environments may share it.")
    repo_id: NonEmptyStr = Field(description="Registered repo_id uniquely owning the environment; workspace_id cannot distinguish repos.")
    environment_ref: NonEmptyStr = Field(description="Actual experimental environment location or runtime-resolvable reference; local relative paths resolve against workspace root. Python venv is <repo_path>/.venv, corresponding to <workspace_ref>/<repo_path>/.venv; do not resolve against repo root or factory cwd or reference the factory control environment.")
    managers: list[NonEmptyStr] = Field(
        description="Environment/package managers actually involved, e.g. venv, pip, conda, system.",
    )
    platform: NonEmptyStr = Field(description="Actually observed operating system, architecture, and relevant platform conditions.")
    runtimes: list[EnvRuntimeEntrypoint] = Field(description="Located runtime entry points; [] means none recorded yet, not proof of availability.")
    manifest_ref: DocumentRef = Field(description="Reference to an existing environment record whose target need only exist and be nonempty; do not reverify installed contents, scan packages, or compare SHA.")
    rebuild_recipe_ref: DocumentRef | None = Field(
        description="Actual build steps and required inputs, specifying target repo/cwd, independent environment creation location, and interpreter entry point; null if unsaved. Do not rely on factory environment or prior shell activation, or assume .venv can be moved across paths; the file's existence does not prove clean-state rebuild validation.",
    )


class EnvBuildCheck(ContractModel):
    """A check against a specific workspace state, reusing project CheckResult.

    Use result.status=unknown for checks not run or lacking evidence, explaining in
    reason/pending_checks. Conclusions apply only to the proposition actually checked.
    required_for_readiness records the check's purpose, not a fixed coverage matrix or
    output-acceptance gate.
    """

    check_id: NonEmptyStr = Field(description="Check ID unique within this result's checks.")
    kind: EnvBuildCheckKind = Field(description="Category of environment capability or behavior checked.")
    sequence_id: NonEmptyStr | None = Field(
        description="Target member of scope.sequence_ids; null denotes a common check for all sequences selected for this repo, not a check of other repos.",
    )
    requirement_ids: list[NonEmptyStr] = Field(
        description="Corresponding requirement_id values in the fixed inspection; may be [] for overall capability checks.",
    )
    required_for_readiness: bool = Field(description="Whether this check is required for its scope; retain the actual judgment without triggering fixed checklist coverage validation.")
    checked_state_ref: RepositoryStateRef | None = Field(
        description="Recorded checked-state reference with repo_id matching scope; null if not captured, preserving check facts and evidence without inventing a checkpoint.",
    )
    result: CheckResult = Field(description="Actual conclusion, scope, evidence, and pending checks; log evidence must locate this execution.")


class EnvReadinessAssessment(ContractModel):
    """Readiness assessment for a target scope in the current repo's delivered state.

    Judge from actual installation, build, and execution feedback; unknown if
    unconfirmed, not_ready if a required condition is known unmet. Missing captured
    output_state_ref does not negate existing build facts. Do not require a fixed
    check matrix or substitute structural validation for the agent's actual judgment.
    ready proves only environment capability for this scope in this repo, not other
    repos or the entire workflow; workflow aggregation requires actual records for
    all required repos.
    """

    sequence_id: NonEmptyStr | None = Field(
        description="Specific target sequence; only when scope.sequence_ids=[] use null for this repo's environment readiness at workflow scope, not as an overall judgment.",
    )
    status: EnvReadinessStatus = Field(description="ready, not_ready, or unknown for this explicit scope.")
    check_ids: list[NonEmptyStr] = Field(description="Recorded check_ids supporting the judgment, with common checks reusable; may be [] without separate check records, explaining actual build basis in reason/logs.")
    reason: NonEmptyStr = Field(description="Coverage, judgment basis, blockers, or unconfirmed conditions.")


class EnvBuildChange(ContractModel):
    """Recipe adjustments or source/configuration repairs actually made this invocation, not unexecuted recommendations.

    Routine installation and installed-package inventories are recorded in execution
    logs and the environment manifest, respectively; per-package change records are
    unnecessary. Method impact is a judgment requiring later verification, not proof
    of equivalence.
    """

    change_id: NonEmptyStr = Field(description="Change ID unique within this result's changes.")
    kind: EnvBuildChangeKind = Field(description="Category of actual modification.")
    description: NonEmptyStr = Field(description="What changed, why, and its applicable scope.")
    affected_paths: list[NonEmptyStr] = Field(
        description="Affected paths relative to the workspace root and within scope.repo_path; this record belongs only to scope.repo_id and single-repo builds must not modify other repos. External adjustments may use [] with explanation.",
    )
    patch_ref: DocumentRef | None = Field(
        description="Pinned diff/patch of actual modifications; null without a patch, but source/configuration changes must remain recoverable from state materials.",
    )
    method_impact: Literal["none_identified", "possible", "confirmed", "unknown"] = Field(
        description="Assessment of impact on method/experiment protocol; none_identified means no impact found, not proof of scientific equivalence.",
    )
    impact_reason: NonEmptyStr = Field(description="Basis for impact assessment and matters requiring baseline re-verification.")
    evidence: list[EvidenceRef] = Field(description="Evidence obtained for modifications; [] is allowed without separate records.")


class EnvBuildIssue(ContractModel):
    """Disposition of inspection leftovers or new issues, retaining unresolved states.

    inspection_issue_ids need only reference existing nonempty inspection issues;
    full coverage is not required. Untouched issues remain in inspection_ref and are
    not closed merely because this list is empty.
    """

    issue_id: NonEmptyStr = Field(description="Disposition record ID unique within this result's issues.")
    inspection_issue_ids: list[NonEmptyStr] = Field(description="Related original EnvInspectionIssue.issue_id values; [] for new issues in this invocation.")
    status: Literal["open", "resolved", "deferred"] = Field(description="Unresolved, closed with evidence, or deferred for later handling; deferred remains unresolved.")
    description: NonEmptyStr = Field(description="Issue details, actual affected scope, and blocking status.")
    check_ids: list[NonEmptyStr] = Field(description="Related check IDs in this result; [] if none can be linked, while retaining other evidence.")
    disposition: NonEmptyStr = Field(description="Actions taken and closure basis, or required follow-up actions and closure conditions.")
    next_stage: NonEmptyStr | None = Field(
        description="Next responsible stage for open/deferred; use existing records according to actual purpose; null if no follow-up.",
    )
    evidence: list[EvidenceRef] = Field(description="Existing disposition or diagnostic evidence; do not reject an environment report solely for lack of separate evidence.")


class EnvBuildResult(ContractModel):
    """Complete result of one build call; all lists and nullable fields are explicit.

    workspace=null is only for preparation failure before workspace creation/binding;
    retain an existing workspace even when the build fails. Keep missing input/output_state_ref
    null and record an issue; do not fabricate state or hashes. Saved failure states
    are valid handoff materials.

    scope retains inspection source identity; sequences may be partially reported and
    descriptions need not be verbatim. Build and validation happen in the workspace;
    do not use scope.snapshot_ref as a write target.
    """

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="ID of this fixed build input; the input explicitly records its relationship to inspection.input_id.")
    build_id: NonEmptyStr = Field(description="Build call ID assigned by stage/runtime; outer retries use new IDs.")
    inspection_ref: DocumentRef = Field(description="Reference to the inspection used; target need only exist and be nonempty, without field-by-field equality to copies elsewhere.")
    scope: EnvInspectionScope = Field(description="Retain the single-repo inspection source identity; inspection_scope may be rephrased, each sequence ID must be nonempty and reference a supplied sequence, and partial reporting or reordering is allowed.")
    workspace: WorkspaceRef | None = Field(description="Shared workflow workspace owning the current repo; scope.repo_id references a registered nonempty repo. Other repo builds may use the same workspace; null only if not yet bound.")
    input_state_ref: RepositoryStateRef | None = Field(description="Current repo entry in overall workspace state before this invocation's changes, not the creation-time parent_state_ref.")
    output_state_ref: RepositoryStateRef | None = Field(description="Current repo entry in overall workspace state at completion, including failed state; do not represent partial capture as complete workspace.")
    execution_status: EnvBuildExecutionStatus = Field(
        description="completed means normal completion; failed means execution error; timed_out/cancelled/blocked preserve actual termination cause separately from readiness.",
    )
    execution_log_ref: DocumentRef | None = Field(
        description="Pinned record or index with actual commands, cwd, exit codes, timing, and tool output; null with a gap explanation if unavailable.",
    )
    selected_recipe_ids: list[NonEmptyStr] = Field(
        description="inspection.setup_instructions.recipe_id values used; [] without an existing recipe, while still recording the actual build method.",
    )
    environment: BuiltEnvironment | None = Field(description="Current repo's independent environment in the shared workspace, located at <repo_path>/.venv. Null if no referable record exists; do not borrow another repo's environment/interpreter.")
    checks: list[EnvBuildCheck] = Field(description="Records of checks executed and explicitly not executed; retain failures and unknowns, not only passes.")
    readiness: list[EnvReadinessAssessment] = Field(description="Preserve existing build judgments; partial or empty is allowed. Coverage or status consistency is not a handoff gate.")
    changes: list[EnvBuildChange] = Field(description="Actual recipe adjustments and repairs; explicitly [] if none.")
    issues: list[EnvBuildIssue] = Field(description="Disposition of inspection issues and new issues this round, including evidenced resolved items and unfinished matters.")
    summary: NonEmptyStr = Field(description="Summarize execution results, scope, and limitations; does not replace readiness, checks, or issue records.")


class RepositoryBuildRecord(ContractModel):
    """A saved single-repo build result; aggregation selects the repo's currently delivered state."""

    build_ref: DocumentRef = Field(description="Pinned file and actual byte hash of the single-repo EnvBuildResult; the stage separately saves original retry records.")
    result: EnvBuildResult = Field(description="Complete original build document contents; preserve workspace, state, independent environment, checks, failures, and unknowns.")


class WorkflowEnvReadinessAssessment(ContractModel):
    """Summary of existing repo build judgments, not a downstream distribution gate.

    Do not downgrade for a missing overall checkpoint or reinstall/probe the
    environment. Declared sequence/repo/build references need only exist and be
    nonempty in supplied records.
    """

    sequence_id: NonEmptyStr | None = Field(description="Pinned selected sequence ID; null only when workflow sequence_ids=[].")
    status: EnvReadinessStatus = Field(description="Preserve existing environment judgments; not a report acceptance gate and does not require overall checkpoint or environment re-verification.")
    repository_build_ids: list[NonEmptyStr] = Field(description="Existing single-repo build_id references; need only exist within this WorkflowEnvBuildResult.builds.")
    missing_repositories: list[EnvRepositoryRef] = Field(description="Required repo versions whose build records are not yet obtained; do not substitute success of another repo.")
    reason: NonEmptyStr = Field(description="Existing judgments, specific issues, and follow-up run recommendations; no coverage matrix required.")


class WorkflowEnvBuildResult(ContractModel):
    """Workflow repo environment summary assembled by the stage, not a single-repo agent.

    Keep at most one current delivered result per fixed repo_id; historical retries
    remain in original build records. A repo may serve multiple sequences; different
    repos/versions have independent paths, Git state, and venvs within the same
    workflow workspace. This object does not create a shared environment or infer
    cross-repo in-process compatibility or scientific reproduction success.
    """

    schema_version: Literal["0.3"] = "0.3"
    input_id: NonEmptyStr = Field(description="Fixed workflow environment-build input ID; each single-repo call has independent input_id/build_id.")
    build_id: NonEmptyStr = Field(description="Stage-assigned workflow aggregation call ID; does not replace single-repo build_id.")
    inspection_ref: DocumentRef = Field(description="Original fixed WorkflowEnvInspectionResult document and actual byte hash.")
    workflow: WorkflowRef = Field(description="Retain the workflow inspection catalog's fixed definition and paper scope.")
    workspace: WorkspaceRef | None = Field(description="The single shared workflow workspace in this build; its repo catalog matches fixed repositories; null before creation.")
    input_state_ref: WorkspaceStateRef | None = Field(description="Overall workspace state before this workflow build starts.")
    output_state_ref: WorkspaceStateRef | None = Field(description="Overall workspace state at workflow build completion; retain null if unavailable and preserve existing nonempty records through each repo's build_ref and output_state_ref in builds without fabricating an overall checkpoint.")
    sequence_ids: list[NonEmptyStr] = Field(description="Complete selected sequence IDs inherited from the fixed workflow inspection catalog.")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="All required pinned repo versions; retain even when build results are missing.")
    sequence_repository_bindings: list[SequenceRepositoryBinding] = Field(min_length=1, description="Complete sequence-to-repo requirement bindings inherited from the workflow inspection catalog; do not remove dependencies to obtain ready.")
    builds: list[RepositoryBuildRecord] = Field(description="Actually obtained and selected per-repo delivered results; install repos separately and do not fabricate successful records for missing entries.")
    readiness: list[WorkflowEnvReadinessAssessment] = Field(description="Existing build judgments may be partial or empty; do not recheck any repo environment, and do not use as a distribution gate.")
    execution_status: EnvBuildExecutionStatus = Field(description="Actual termination status of workflow build/aggregation; completed does not imply all repos are ready.")
    execution_log_ref: DocumentRef | None = Field(description="Pinned log or index of workflow scheduling and repo calls; null if unavailable, while single-repo logs remain in their results.")
    summary: NonEmptyStr = Field(description="Per-repo environments, readiness scopes, failures/missing items, follow-up actions, and cross-repo handoff limitations.")


__all__ = [
    "EnvBuildExecutionStatus", "EnvReadinessStatus", "EnvBuildCheckKind",
    "EnvBuildChangeKind", "EnvRuntimeEntrypoint", "BuiltEnvironment",
    "EnvBuildCheck", "EnvReadinessAssessment", "EnvBuildChange",
    "EnvBuildIssue", "EnvBuildResult",
    "RepositoryBuildRecord", "WorkflowEnvReadinessAssessment", "WorkflowEnvBuildResult",
]


