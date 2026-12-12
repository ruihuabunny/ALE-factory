"""Deterministic validation of triage policy, scope, and input bindings.

Reuse common.py in this directory; parameters must first pass their respective
Pydantic structural validation. License input matches multi-paper LicenseInfo 0.2,
not the old single-paper 0.1 interface.

Responsibilities: check cross-field CheckRule constraints, set deduplication, and
TriageInput source/version/workflow/material identity bindings against the loaded
manifest / LicenseGateDecision. This module does not inspect TriageReport, invoke
analysis validators, or make admission decisions.

The caller must first:
- Read raw files from triage_input references, verify manifest_sha256 and
  license_decision_sha256, and parse both models from those same bytes.
- Confirm the source snapshot exists and matches the pinned commit; when moving a
  snapshot, save the local access path separately instead of resolving or rewriting
  source snapshot_ref here.
- Use the existing license gate decision and directly admit allow/review equally.
  Preserve original material coverage, use, and obligation records; do not reject an
  admitted workflow again due to pending license checks.
- Resolve and fix policy.budget_profile_ref. Failure is a preparation error, not a
  deferrable unknown resource requirement; a nonempty reference is not a loaded budget.

This function compares binding declarations in models; it does not reserialize models
and hash them as original files, or reinterpret license terms, uses, or obligations.
Successful return cannot prove these preparation conditions. The stage independently
loads manifest and license_decision; they cannot be inferred from agent/report content.
After preparation, retain independent expected_input for analysis/report validation.

CheckRule.required=False does not waive rule-configuration consistency; the evaluator
handles policy admission, valid fail/unknown/N/A, minimum counts, and insufficient
coverage. License gate reject does not meet the precondition for entering this stage.
Functions do not mutate parameters or perform I/O; failures raise TriageSemanticError.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel

from ...models.quality_suitability_triage.common import CheckRule
from .common import TriageSemanticError, check_unique, index_unique

if TYPE_CHECKING:
    from ...models.license_gate.common import LicenseGateDecision
    from ...models.quality_suitability_triage.triage import (
        TriageInput,
        TriagePolicy,
        TriageScope,
    )
    from ...models.repo_discovery.repo_discovery_analysis import RepoManifest


def _collect_rule_issues(
    value: BaseModel, path: str, issues: list[str],
) -> None:
    """Traverse actual CheckRules without a manually maintained rule list or executing policy paths."""
    if isinstance(value, CheckRule):
        if value.on_unknown == "defer":
            if value.defer_to is None:
                issues.append(f"{path}.defer_to: required when on_unknown='defer'")
        elif value.defer_to is not None:
            issues.append(f"{path}.defer_to: must be None when on_unknown is not 'defer'")
        return

    for field in type(value).model_fields:
        child = getattr(value, field)
        child_path = f"{path}.{field}"
        if isinstance(child, BaseModel):
            _collect_rule_issues(child, child_path, issues)
        elif isinstance(child, (list, tuple)):
            for i, item in enumerate(child):
                if isinstance(item, BaseModel):
                    _collect_rule_issues(item, f"{child_path}[{i}]", issues)


def _collect_policy_issues(policy: TriagePolicy, issues: list[str]) -> None:
    _collect_rule_issues(policy, "policy", issues)
    quality = policy.quality
    suitability = policy.suitability
    for values, path in (
        (
            quality.source_reliability.allowed_implementation_origins,
            "quality.source_reliability.allowed_implementation_origins",
        ),
        (
            quality.paper_code_alignment.required_aspects.experiment,
            "quality.paper_code_alignment.required_aspects.experiment",
        ),
        (
            quality.paper_code_alignment.required_aspects.evaluation,
            "quality.paper_code_alignment.required_aspects.evaluation",
        ),
        (
            suitability.task_construction.variants.allowed_axes,
            "suitability.task_construction.variants.allowed_axes",
        ),
        (
            suitability.task_verification.milestones.allowed_grading_modes,
            "suitability.task_verification.milestones.allowed_grading_modes",
        ),
    ):
        check_unique(values, f"policy.{path}", issues)
    # Do not force changes to CheckRule.required based on execution_constraints.
    # Do not loosen allow_not_applicable merely because a grading mode may encounter N/A.
    # Minimum counts, enums, and nonempty lists are checked by basic model constraints.


def _collect_scope_issues(
    scope: TriageScope, manifest: RepoManifest, issues: list[str],
) -> None:
    selected_papers = check_unique(scope.paper_ids, "scope.paper_ids", issues)
    selected_datasets = check_unique(scope.dataset_ids, "scope.dataset_ids", issues)
    papers = index_unique(
        manifest.analysis.paper_hints, lambda item: item.paper_id,
        "manifest.analysis.paper_hints", issues,
    )
    datasets = index_unique(
        manifest.analysis.dataset_hints, lambda item: item.dataset_id,
        "manifest.analysis.dataset_hints", issues,
    )
    workflows = index_unique(
        manifest.analysis.candidate_workflows,
        lambda item: item.workflow_info.workflow_id,
        "manifest.analysis.candidate_workflows", issues,
    )
    for field, selected, available in (
        ("paper_ids", selected_papers, papers),
        ("dataset_ids", selected_datasets, datasets),
    ):
        missing = sorted(selected - set(available))
        if missing:
            issues.append(f"scope.{field}: IDs absent from manifest {missing!r}")

    workflow = workflows.get(scope.workflow_id)
    if workflow is None:
        issues.append("scope.workflow_id: absent from manifest")
        return

    # paper_refs and dataset_refs have separate namespaces; strings need not be globally unique.
    for field, refs_field, selected, available in (
        ("paper_ids", "paper_refs", selected_papers, papers),
        ("dataset_ids", "dataset_refs", selected_datasets, datasets),
    ):
        path = f"manifest.workflow[{scope.workflow_id!r}].{refs_field}"
        linked = check_unique(getattr(workflow.workflow_info, refs_field), path, issues)
        unknown = sorted(linked - set(available))
        if unknown:
            issues.append(f"{path}: references absent from manifest {unknown!r}")
        unlinked = sorted(selected - linked)
        if unlinked:
            issues.append(f"scope.{field}: not linked to selected workflow {unlinked!r}")
    # scope may narrow to an explicit workflow sub-scope; selected need not equal linked.
    # dataset_ids=[] means the current selection is empty, not that the workflow has no data dependencies.


def _collect_license_binding_issues(
    triage_input: TriageInput,
    manifest: RepoManifest,
    license_decision: LicenseGateDecision,
    issues: list[str],
) -> None:
    decision = license_decision
    info = decision.license_info
    if decision.decision == "reject":
        issues.append("license_decision.decision: reject cannot enter triage")
    # The license gate owns evidence coverage. An admitted review may have no
    # evaluated material scopes yet; identity bindings are checked below.
    check_unique(decision.evaluated_scope, "license_decision.evaluated_scope", issues)

    if info.schema_version != "0.2":
        issues.append(
            "license_decision.license_info.schema_version: requires the multi-paper 0.2 contract"
        )
        return

    path = "license_decision.license_info"
    for field in ("manifest_ref", "manifest_sha256", "commit_sha"):
        if getattr(info, field) != getattr(triage_input, field):
            issues.append(f"{path}.{field}: differs from triage_input.{field}")
    if info.repo_identity.model_dump(mode="json") != manifest.repo_identity.model_dump(mode="json"):
        issues.append(f"{path}.repo_identity: differs from manifest.repo_identity")
    # allow/review both pass admission. Keep coverage_status and pending_checks
    # in the input, but do not turn them into a second license gate here.

    licensed_workflows = check_unique(info.workflow_ids, f"{path}.workflow_ids", issues)
    if triage_input.scope.workflow_id not in licensed_workflows:
        issues.append("scope.workflow_id: not included in the license decision's workflow_ids")

    # A license decision may cover multiple workflows; this selection need only be included, not equal the set.
    for records, id_field, identity_field, hints, selected, group in (
        (
            info.papers, "paper_id", "paper_identity", manifest.analysis.paper_hints,
            triage_input.scope.paper_ids, "papers",
        ),
        (
            info.datasets, "dataset_id", "dataset_identity", manifest.analysis.dataset_hints,
            triage_input.scope.dataset_ids, "datasets",
        ),
    ):
        licensed = index_unique(
            records, lambda item: getattr(item, id_field), f"{path}.{group}", issues,
        )
        # Duplicate manifest IDs are reported by scope validation; the index retains the first record.
        canonical = {}
        for hint in hints:
            canonical.setdefault(getattr(hint, id_field), hint)
        for selected_id in sorted(set(selected)):
            record = licensed.get(selected_id)
            if record is None:
                # Missing license evidence is retained upstream, not a new
                # admission failure. Any present identity must still match.
                continue
            reference = canonical.get(selected_id)
            if reference is None:
                continue  # Scope validation already reported that this ID is absent from the manifest.
            if getattr(record, identity_field).model_dump(mode="json") != (
                getattr(reference, identity_field).model_dump(mode="json")
            ):
                issues.append(
                    f"{path}.{group}[{selected_id!r}].{identity_field}: "
                    "differs from the fixed manifest identity"
                )
    # Do not parse natural-language applicable_scope; upstream specialized checks still verify uses and obligations.


def validate_triage_policy_semantics(policy: TriagePolicy) -> None:
    """Call after configuration loading and structural validation; check rule relationships and policy set duplicates."""
    issues: list[str] = []
    _collect_policy_issues(policy, issues)
    if issues:
        raise TriageSemanticError(issues)


def validate_triage_scope_semantics(
    scope: TriageScope, *, manifest: RepoManifest,
) -> None:
    """When selecting a scope, separately check IDs and workflow associations; this does not imply license or input preparation is complete."""
    issues: list[str] = []
    _collect_scope_issues(scope, manifest, issues)
    if issues:
        raise TriageSemanticError(issues)


def validate_triage_input_semantics(
    triage_input: TriageInput,
    *,
    manifest: RepoManifest,
    license_decision: LicenseGateDecision,
) -> None:
    """Check assembled input, including policy, scope, and upstream bindings; return None on success.

    manifest / license_decision must come from raw files whose hashes were verified by
    the stage. See module documentation for complete preparation conditions. This function
    accepts no boolean 'verified' bypass and does not treat input ref/hash strings as proof
    of file existence or correct contents. It does not swallow structural parsing errors
    or wrap invalid inputs as ordinary review/reject.
    """
    issues: list[str] = []
    _collect_policy_issues(triage_input.policy, issues)
    _collect_scope_issues(triage_input.scope, manifest, issues)
    for field, expected in (
        ("source_id", manifest.repo_identity.source_id),
        ("commit_sha", manifest.commit_sha),
        ("snapshot_ref", manifest.snapshot_ref),
    ):
        if getattr(triage_input, field) != expected:
            issues.append(f"triage_input.{field}: differs from manifest")
    _collect_license_binding_issues(triage_input, manifest, license_decision, issues)
    if issues:
        raise TriageSemanticError(issues)


__all__ = [
    "validate_triage_policy_semantics",
    "validate_triage_scope_semantics",
    "validate_triage_input_semantics",
]
