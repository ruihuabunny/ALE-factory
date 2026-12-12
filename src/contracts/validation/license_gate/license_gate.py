"""Deterministic semantic validation of LicenseInfo (contract 0.2).


All inputs should already have passed Pydantic structural validation. expected_input is the
independent copy created by the connector before the agent call; the caller validates the original manifest and hashes its bytes.
This module receives only LicenseInfo; it does not read RepoManifest or perform file or network operations.

Only source, target, and identity are fixed; license assessments, checked_scope, coverage_status, and pending_checks
may change as inspection progresses. ID set comparisons ignore list order. Adding materials or changing source identity requires
upstream manifest/connector input updates; fixed assessment targets cannot be changed directly.

Checks include input binding, ID/reference consistency, permission status constraints, and evidence/obligation record consistency.
scope_id and assessment_id are each unique within a LicenseInfo. Evidence may be reused across lists;
the same obligation_id may be reused across permissions in the same scope if its contents match.

Boundaries: do not parse SPDX syntax/license branches, verify source evidence, prove complete material coverage,
or execute policy or generate admission decisions. SPDX syntax and the selected_expression license route
require dedicated expression validation; success here does not mean that check passed.
complete can coexist with unknown; empty assessments and incomplete can also be internally consistent.
Successfully returning None means only that the implemented constraints above passed, not allow.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from src.contracts.models.license_gate.common import (
    EvidenceRef,
    LicenseAssessment,
    LicenseInfo,
)


__all__ = ["LicenseGateSemanticError", "validate_license_info_semantics"]


class LicenseGateSemanticError(ValueError):
    """Collect all checkable semantic issues at once; issues retain each field path."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("\n".join(self.issues))


def _check_unique(
    values: Iterable[str], path: str, issues: list[str]
) -> set[str]:
    """Check duplicates in one list and return IDs for subsequent set comparison."""
    counts = Counter(values)
    duplicates = sorted(value for value, count in counts.items() if count > 1)
    if duplicates:
        issues.append(f"{path}: duplicate IDs {duplicates}")
    return set(counts)


def _check_same_ids(
    actual: set[str], expected: set[str], path: str, issues: list[str]
) -> None:
    """Must match the trusted input target set; list order may differ."""
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing:
        issues.append(f"{path}: missing expected IDs {missing}")
    if unexpected:
        issues.append(f"{path}: unexpected IDs {unexpected}")


def _check_input_binding(
    info: LicenseInfo, expected_input: LicenseInfo, issues: list[str]
) -> None:
    """Compare fixed input fields only, not initial empty assessments or pending states."""
    for field in (
        "schema_version", "manifest_ref", "manifest_sha256", "commit_sha"
    ):
        if getattr(info, field) != getattr(expected_input, field):
            issues.append(f"{field}: differs from expected_input")

    if info.repo_identity.model_dump(mode="json") != (
        expected_input.repo_identity.model_dump(mode="json")
    ):
        issues.append("repo_identity: differs from expected_input")

    expected_workflows = _check_unique(
        expected_input.workflow_ids, "expected_input.workflow_ids", issues
    )
    actual_workflows = _check_unique(info.workflow_ids, "workflow_ids", issues)
    _check_same_ids(actual_workflows, expected_workflows, "workflow_ids", issues)

    # Papers and datasets share the same ID -> identity checks.
    for group, id_field, identity_field in (
        ("papers", "paper_id", "paper_identity"),
        ("datasets", "dataset_id", "dataset_identity"),
    ):
        actual_items = getattr(info, group)
        expected_items = getattr(expected_input, group)
        actual_ids = _check_unique(
            (getattr(item, id_field) for item in actual_items), group, issues
        )
        expected_ids = _check_unique(
            (getattr(item, id_field) for item in expected_items),
            f"expected_input.{group}", issues,
        )
        _check_same_ids(actual_ids, expected_ids, group, issues)

        # Duplicate ID errors are recorded; retain the first record in the index and continue other checks.
        expected_by_id = {}
        for item in expected_items:
            expected_by_id.setdefault(getattr(item, id_field), item)

        for index, item in enumerate(actual_items):
            item_id = getattr(item, id_field)
            reference = expected_by_id.get(item_id)
            if reference is None:
                # Unknown IDs are reported by set comparison; avoid a KeyError here.
                continue
            actual_identity = getattr(item, identity_field).model_dump(mode="json")
            expected_identity = getattr(reference, identity_field).model_dump(mode="json")
            if actual_identity != expected_identity:
                issues.append(
                    f"{group}[{index}].{identity_field}: differs from "
                    f"expected_input for {id_field}={item_id!r}"
                )


def _collect_assessments(info: LicenseInfo) -> list[tuple[str, LicenseAssessment]]:
    """Collect repo / paper / dataset assessments while retaining precise error paths."""
    entries = [
        (f"repo_licenses[{i}]", assessment)
        for i, assessment in enumerate(info.repo_licenses)
    ]
    for p, paper in enumerate(info.papers):
        entries.extend(
            (f"papers[{p}].paper_licenses[{i}]", assessment)
            for i, assessment in enumerate(paper.paper_licenses)
        )
    for d, dataset in enumerate(info.datasets):
        entries.extend(
            (f"datasets[{d}].dataset_licenses[{i}]", assessment)
            for i, assessment in enumerate(dataset.dataset_licenses)
        )
    return entries


def _check_assessments(
    entries: list[tuple[str, LicenseAssessment]], issues: list[str]
) -> None:
    """Check each license assessment and evidence/obligation records reused across assessments."""
    evidence_by_id: dict[str, tuple[dict, str]] = {}
    obligations_by_id: dict[str, tuple[str, dict, str]] = {}

    def check_evidence(records: list[EvidenceRef], path: str) -> None:
        _check_unique((item.evidence_id for item in records), path, issues)
        for index, item in enumerate(records):
            location = f"{path}[{index}]"
            payload = item.model_dump(mode="json")
            previous = evidence_by_id.get(item.evidence_id)
            if previous is None:
                evidence_by_id[item.evidence_id] = (payload, location)
            elif payload != previous[0]:
                issues.append(
                    f"{location}: evidence_id={item.evidence_id!r} conflicts "
                    f"with {previous[1]}"
                )

    for path, assessment in entries:
        scope = assessment.applicable_scope
        check_evidence(assessment.license_evidence, f"{path}.license_evidence")
        check_evidence(
            scope.applicable_evidence,
            f"{path}.applicable_scope.applicable_evidence",
        )

        if assessment.selected_expression is not None and (
            assessment.license_expression is None
        ):
            issues.append(
                f"{path}.selected_expression: requires license_expression"
            )

        # Currently check only expression field dependencies and required evidence; do not judge SPDX by substring matching.
        if any(
            p.status in ("allowed", "conditional") for p in assessment.permissions
        ):
            if assessment.selected_expression is None:
                issues.append(
                    f"{path}.selected_expression: required for positive permissions"
                )
            if not assessment.license_evidence:
                issues.append(
                    f"{path}.license_evidence: required for positive permissions"
                )
            if not scope.applicable_evidence:
                issues.append(
                    f"{path}.applicable_scope.applicable_evidence: "
                    "required for positive permissions"
                )

        counts = Counter((p.scenario, p.action) for p in assessment.permissions)
        repeated = sorted(key for key, count in counts.items() if count > 1)
        if repeated:
            issues.append(f"{path}.permissions: duplicate scenario/action pairs {repeated}")

        for index, permission in enumerate(assessment.permissions):
            permission_path = f"{path}.permissions[{index}]"
            check_evidence(permission.evidence, f"{permission_path}.evidence")

            if permission.status != "unknown":
                if not permission.evidence:
                    issues.append(
                        f"{permission_path}.evidence: required for a resolved permission"
                    )
                if permission.pending_checks:
                    issues.append(
                        f"{permission_path}.pending_checks: unresolved permission "
                        "checks require status='unknown'"
                    )
            if permission.status == "allowed" and permission.obligations:
                issues.append(
                    f"{permission_path}: obligations require status='conditional'"
                )
            if permission.status == "conditional" and not permission.obligations:
                issues.append(
                    f"{permission_path}.obligations: required when status='conditional'"
                )

            _check_unique(
                (item.obligation_id for item in permission.obligations),
                f"{permission_path}.obligations", issues,
            )
            for o, obligation in enumerate(permission.obligations):
                obligation_path = f"{permission_path}.obligations[{o}]"
                _check_unique(
                    obligation.trigger_actions,
                    f"{obligation_path}.trigger_actions", issues,
                )
                if permission.action not in obligation.trigger_actions:
                    issues.append(
                        f"{obligation_path}.trigger_actions: must include "
                        f"the assessed action {permission.action!r}"
                    )
                check_evidence(obligation.evidence, f"{obligation_path}.evidence")

                # Action/evidence list order has no business meaning; normalize before comparison.
                payload = obligation.model_dump(mode="json")
                payload["trigger_actions"] = sorted(payload["trigger_actions"])
                payload["evidence"] = sorted(
                    payload["evidence"], key=lambda item: item["evidence_id"]
                )
                previous = obligations_by_id.get(obligation.obligation_id)
                if previous is None:
                    obligations_by_id[obligation.obligation_id] = (
                        scope.scope_id, payload, obligation_path
                    )
                elif previous[0] != scope.scope_id or previous[1] != payload:
                    issues.append(
                        f"{obligation_path}: obligation_id={obligation.obligation_id!r} "
                        f"has a different scope or definition from {previous[2]}"
                    )


def validate_license_info_semantics(
    info: LicenseInfo,
    *,
    expected_input: LicenseInfo,
) -> None:
    """Check license information input bindings and implemented hard semantic constraints.

    info: agent-returned object that passed Pydantic structural validation.
    expected_input: independent input snapshot from connector, unmodified by the agent.

    Do not modify parameters. Collect all checkable problems in issues and finally raise
    LicenseGateSemanticError. Return None if none; this does not imply admission.
    """
    issues: list[str] = []

    _check_input_binding(info, expected_input, issues)
    entries = _collect_assessments(info)

    _check_unique(
        (assessment.assessment_id for _, assessment in entries),
        "assessment_id", issues,
    )
    scope_ids = _check_unique(
        (assessment.applicable_scope.scope_id for _, assessment in entries),
        "scope_id", issues,
    )
    checked_ids = _check_unique(info.checked_scope, "checked_scope", issues)
    unknown_scope_ids = sorted(checked_ids - scope_ids)
    if unknown_scope_ids:
        issues.append(f"checked_scope: unknown scope IDs {unknown_scope_ids}")

    _check_assessments(entries, issues)

    if issues:
        raise LicenseGateSemanticError(issues)