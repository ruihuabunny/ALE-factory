"""Per-repo execution facts inside one shared workflow workspace.

Repo rows resolve nonempty repo_id references against the registered catalog;
copied source/path metadata is not an exact-equality binding. The stage-owned
catalog supplies actual execution paths. States select an entry in a
whole-workspace manifest; they never allocate separate workspace identities.
The enclosing attempt/result/resume owns the common WorkspaceRef and whole state.
An unavailable repo stays in the fixed catalog with null observations and gaps.
"""
from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import RepositoryStateRef
from .env_build import BuiltEnvironment
from .env_inspection import EnvRepositoryRef


# A direct saved-document reference is sufficient. Retain BuiltEnvironment for
# existing histories; only its manifest_ref is evidence here, not live authority.
RepositoryEnvironment = DocumentRef | BuiltEnvironment
_ENVIRONMENT_HISTORY = (
    "Historical environment source; reference a saved document directly via DocumentRef or use the BuiltEnvironment manifest_ref. "
    "References need only exist and be nonempty; they need not equal the current checkpoint, resume, or env build manifest, "
    "and do not establish current environment paths, ownership, or executability. The first attempt may use null; the first direct document reference only permits "
    "env_build/env_inspection results (single repo or workflow), which need only exist and be nonempty; do not reference upstream context or initial workspace state. "
    "Subsequently reported repos must provide a nonempty historical reference and may reference earlier attempt records."
)


class RepositoryExecutionState(ContractModel):
    """One repo's before/after observations, selected from whole workspace states.

    Each selector refers to an existing nonempty saved state for this repo in
    the bound workspace. It may retain an earlier checkpoint independently of
    the enclosing input/output checkpoint. A new whole-workspace observation
    does not require a new repo selector or different Git contents.
    """

    repository: EnvRepositoryRef = Field(description="Reference a registered repo: repo_id must exist and be nonempty; do not compare copied source, path, paper_ids, or other metadata verbatim. Actual execution paths and access are determined by the stage's registered directory.")
    input_state_ref: RepositoryStateRef | None = Field(description="Repo input state reference; the target record must exist and be nonempty. An existing earlier checkpoint may be chosen independently of root input_state_ref and the repo's resume.state_ref. Multiple preparation sources are recorded in the corresponding resume.source_state_refs.")
    output_state_ref: RepositoryStateRef | None = Field(description="Repo output state reference; the target record must exist and be nonempty. An existing checkpoint may be retained and need not match root output_state_ref.")
    environment: RepositoryEnvironment | None = Field(description=_ENVIRONMENT_HISTORY)
    capture_gaps: list[NonEmptyStr] = Field(description="Actual gaps where this repo was not prepared or its state/environment was not obtained; do not borrow another repo's success.")


class RepositoryResumeState(ContractModel):
    """One repo in the shared workspace handed to the next worker."""

    repository: EnvRepositoryRef = Field(description="Reference a registered repo: repo_id must exist and be nonempty; copied metadata is not an overall equality condition and does not change actual stage-registered execution paths.")
    state_ref: RepositoryStateRef | None = Field(description="State reference for this repo; the target record must exist and be nonempty. An existing checkpoint may be retained and need not match enclosing resume.state_ref; use null and retain pending work when unavailable.")
    environment: RepositoryEnvironment | None = Field(description=_ENVIRONMENT_HISTORY)
    source_state_refs: list[RepositoryStateRef] = Field(description="One or more prior checkpoints actually used to prepare this repo; each reference must exist and be nonempty and may come from a registered derived source. The list does not imply merging completed; actual operations are recorded in the preparation log.")
    preparation_log_ref: DocumentRef | None
    pending_checks: list[NonEmptyStr]


__all__ = ["RepositoryEnvironment", "RepositoryExecutionState", "RepositoryResumeState"]
