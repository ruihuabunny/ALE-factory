"""Top-level triage policy, selected scope, and stage-assembled input.

TriagePolicy combines quality rules, suitability rules, and execution
requirements as the YAML configuration model. The stage assembles
TriageScope / TriageInput from upstream materials, not directly from policy
YAML. The loader should remove runtime before validating remaining policy fields.

Import TriagePolicy, TriageScope, and TriageInput from this module; import
quality-specific rules and QUALITY_CHECK_PATHS from quality_policy.py. Shared
types used in research_quality.py remain in common.py.

Import SuitabilityPolicy and ExecutionConstraints from suitability_policy.py.
Cross-object and cross-artifact checks are handled by
src/contracts/validation/quality_suitability_triage/ and the caller according
to their roles; model structural validation does not read referenced files or
filter execution entry points.
"""

from __future__ import annotations

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    BlockingAction,
    ContractModel,
    GitCommitSha,
    NonEmptyStr,
    Sha256,
)
from .quality_policy import QualityPolicy

from .suitability_policy import ExecutionConstraints, SuitabilityPolicy


class TriagePolicy(ContractModel):
    """User-configured admission rules, not concrete candidates or their check results.

    The evaluator applies CheckRule to checks in the fixed scope, handles count
    and coverage requirements, and generates reports and sequence decisions.
    allow/review/reject retain their meanings; downstream analysis routing follows
    the receiving stage's entry conventions without rewriting original checks.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    policy_id: NonEmptyStr
    policy_version: NonEmptyStr = Field(description="Rule content version, distinct from schema_version.")
    quality: QualityPolicy = Field(default_factory=QualityPolicy)
    suitability: SuitabilityPolicy = Field(default_factory=SuitabilityPolicy)
    execution_constraints: ExecutionConstraints = Field(
        default_factory=ExecutionConstraints
    )
    budget_profile_ref: NonEmptyStr = Field(
        description=(
            "A resolvable fixed-version budget reference for the stage to load; do not treat missing configuration as unlimited."
            " A resolution failure must block preparation; record unknown if resource needs are unclear."
            " This file does not preset runtime, memory, or disk thresholds."
        ),
    )
    on_incomplete: BlockingAction = "review"


class TriageScope(ContractModel):
    """Caller-selected scope of one workflow; IDs retain those from the fixed manifest.

    paper_ids is the set of papers to check in this invocation; do not silently
    select the first. QualityAnalysis is a single-paper model, and
    TriageReport.quality_analyses binds each paper_id to its analysis via
    PaperQualityAnalysis. Relevant analyses jointly cover this scope; missing
    paper analyses follow policy coverage rules. dataset_ids=[] only means the
    input currently lists no datasets and does not prove there are no unidentified
    data dependencies; dataset_coverage and semantic validation handle that.
    """

    scope_id: NonEmptyStr
    workflow_id: NonEmptyStr
    paper_ids: list[NonEmptyStr] = Field(min_length=1)
    dataset_ids: list[NonEmptyStr]
    description: NonEmptyStr = Field(
        description="Boundary of the selected method, workflow portion, or candidate objective; does not replace structured IDs.",
    )


class TriageInput(ContractModel):
    """Stage-assembled input for one workflow, not generated directly from policy YAML.

    The stage resolves references and supplies actual materials in scope to agents.
    It must verify:
    - manifest/license decision file hashes, source_id, commit, and snapshot agree;
    - scope workflow/paper/dataset IDs resolve and their relationships are correct;
    - license admission directly admits LicenseGateDecision allow/review equally
      and skips reject;
    - actual license coverage of materials, uses, and obligations and unresolved
      matters are retained; review does not imply all permissions are granted.
      This input's license reference points to the full original decision, not
      just decision;
    - added, replaced, or expanded material scopes and uses undergo applicable
      renewed license checks;
    - the policy budget reference resolves; a reference string alone does not
      prove a budget is configured.
    License review and associated pending records no longer block later analysis,
    building, or reproduction. Source bindings and other stages' admission rules
    are checked independently. License facts remain unchanged by admission.
    Model format validation alone cannot establish these cross-artifact conditions.
    """

    schema_version: SCHEMA_VERSION = "0.1"
    manifest_ref: NonEmptyStr
    manifest_sha256: Sha256
    license_decision_ref: NonEmptyStr
    license_decision_sha256: Sha256
    source_id: NonEmptyStr
    commit_sha: GitCommitSha
    snapshot_ref: NonEmptyStr
    scope: TriageScope
    policy: TriagePolicy