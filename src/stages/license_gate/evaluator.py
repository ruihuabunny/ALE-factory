"""Pure Python admission rules. Target location:src/stages/license_gate/evaluator.py。

Do not call an LLM, read license files, or infer permissions or obligation triggers from natural language.
EvaluationChecks is a stage-internal verification record, not a new JSON contract or agent
output. Specialized checkers or evidence-backed human verification supply it; retain review/reject without verification.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Sequence

from ...contracts.models.license_gate.common import (
    EvidenceRef, LicenseAssessment, LicenseGateDecision, LicenseGatePolicy,
    LicenseInfo, ObligationHandling,
)
from ...contracts.validation.license_gate.license_gate import (
    validate_license_info_semantics,
)


def evaluation_digest(
    info: LicenseInfo,
    policy: LicenseGatePolicy,
    handling: Sequence[ObligationHandling] = (),
) -> str:
    """Bind verification records to this analysis, policy, and specific fulfillment records to prevent stale reuse."""
    payload = {
        "license_info": info.model_dump(mode="json"),
        "policy": policy.model_dump(mode="json"),
        "obligation_handling": [item.model_dump(mode="json") for item in handling],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvaluationChecks:
    """Caller verification records; include only actually completed checks with traceable evidence.

    coverage_evidence: checked material inventory, versions, scopes, and actual uses for selected workflows,
    including confirmation an empty inventory means no material is used. Do not copy the agent's complete claim alone.
    license_path_evidence: assessment_id -> verified expression, selected branch, and scope relationship.
    handling_evidence: obligation_id -> verified specific fulfillment measures/plans and
    deadlines for all relevant actions, not merely checked status strings. Enums imply no execute/modify/redistribute order.

    This class records checks but does not verify evidence texts; the analysis agent must not issue it.
    """

    input_digest: str
    coverage_evidence: tuple[EvidenceRef, ...] = ()
    license_path_evidence: dict[str, tuple[EvidenceRef, ...]] = field(default_factory=dict)
    handling_evidence: dict[str, tuple[EvidenceRef, ...]] = field(default_factory=dict)

    def to_dict(self) -> dict:
        def dump(records):
            return [item.model_dump(mode="json") for item in records]

        return {
            "input_digest": self.input_digest,
            "coverage_evidence": dump(self.coverage_evidence),
            "license_path_evidence": {
                key: dump(value) for key, value in self.license_path_evidence.items()
            },
            "handling_evidence": {
                key: dump(value) for key, value in self.handling_evidence.items()
            },
        }


def _materials(info: LicenseInfo):
    """Enumerate materials themselves, retaining those with no assessments."""
    yield "repo", info.repo_identity.source_id, info.repo_licenses
    for item in info.papers:
        yield "paper", item.paper_id, item.paper_licenses
    for item in info.datasets:
        yield "dataset", item.dataset_id, item.dataset_licenses


def evaluate_license_gate(
    info: LicenseInfo,
    policy: LicenseGatePolicy,
    *,
    expected_input: LicenseInfo,
    obligation_handling: Sequence[ObligationHandling] = (),
    checks: EvaluationChecks | None = None,
) -> LicenseGateDecision:
    """Check input, coverage, required permissions, and obligations and return a decision; conflicting input raises.

    checks=None runs normally and yields review/reject without assuming verification passed.
    This function does not modify inputs. The caller can reproduce a decision with the same checks.
    """
    # 1. Structural and existing semantic validation. Exceptions are input/analysis errors, not policy rejects.
    info = LicenseInfo.model_validate(info.model_dump(mode="json"))
    policy = LicenseGatePolicy.model_validate(policy.model_dump(mode="json"))
    expected_input = LicenseInfo.model_validate(expected_input.model_dump(mode="json"))
    handling = [ObligationHandling.model_validate(x.model_dump(mode="json"))
                for x in obligation_handling]
    validate_license_info_semantics(info, expected_input=expected_input)

    materials = list(_materials(info))
    assessments = [a for _, _, records in materials for a in records]
    assessment_ids = {a.assessment_id for a in assessments}
    obligation_ids = {o.obligation_id for a in assessments
                      for p in a.permissions for o in p.obligations}
    handling_by_id = {}
    for item in handling:
        if item.obligation_id in handling_by_id:
            raise ValueError(f"Duplicate obligation handling: {item.obligation_id}")
        if item.obligation_id not in obligation_ids:
            raise ValueError(f"Unknown obligation handling: {item.obligation_id}")
        handling_by_id[item.obligation_id] = item

    if checks is not None:
        if checks.input_digest != evaluation_digest(info, policy, handling):
            raise ValueError("EvaluationChecks belongs to different input/policy/handling")
        if set(checks.license_path_evidence) - assessment_ids:
            raise ValueError("EvaluationChecks contains unknown assessment IDs")
        if set(checks.handling_evidence) - set(handling_by_id):
            raise ValueError("EvaluationChecks contains unknown handling IDs")
        groups = [checks.coverage_evidence, *checks.license_path_evidence.values(),
                  *checks.handling_evidence.values()]
        for evidence_records in groups:
            for evidence in evidence_records:
                EvidenceRef.model_validate(evidence.model_dump(mode="json"))

    # 2. Collect all reasons to avoid returning early on review and missing a later reject.
    reasons: dict[str, list[str]] = {"reject": [], "review": []}
    pending: list[str] = []
    evaluated_scope: set[str] = set()

    def block(outcome: str, message: str, *, unresolved: bool = True) -> None:
        if message not in reasons[outcome]:
            reasons[outcome].append(message)
        if unresolved and message not in pending:
            pending.append(message)

    if info.coverage_status != "complete":
        block(policy.on_incomplete, "LicenseInfo reports incomplete material coverage")
    if checks is None or not checks.coverage_evidence:
        block(policy.on_incomplete, "Workflow material/version/use coverage not independently confirmed")
    for message in info.pending_checks:
        block(policy.on_unknown, f"Global pending check: {message}")

    required: dict[str, set[tuple[str, str]]] = {}
    for use in policy.required_uses:
        required.setdefault(use.material_type, set()).update(
            (use.scenario, action) for action in use.actions
        )

    # 3. Start with the trusted input's material inventory, not all() on existing permissions.
    actual = {(kind, key): records for kind, key, records in materials}
    for kind, key, _ in _materials(expected_input):
        pairs = required.get(kind, set())
        label = f"{kind}:{key}"
        if not pairs:
            block(policy.on_incomplete, f"{label}: policy has no required uses")
            continue
        records: list[LicenseAssessment] = actual[(kind, key)]
        if not records:
            block(policy.on_incomplete, f"{label}: missing license assessments")
            continue

        for assessment in records:
            scope_id = assessment.applicable_scope.scope_id
            evaluated_scope.add(scope_id)
            if scope_id not in info.checked_scope:
                block(policy.on_incomplete, f"{scope_id}: scope evidence check incomplete")
            if checks is None or not checks.license_path_evidence.get(assessment.assessment_id):
                block(policy.on_unknown, f"{scope_id}: license expression/path applicability not verified")

            permissions = {(p.scenario, p.action): p for p in assessment.permissions}
            for scenario, action in sorted(pairs):
                key_text = f"{scope_id}/{scenario}/{action}"
                permission = permissions.get((scenario, action))
                if permission is None:
                    block(policy.on_incomplete, f"{key_text}: missing required permission assessment")
                    continue
                if permission.status == "prohibited":
                    block("reject", f"{key_text}: prohibited: {permission.reason_summary}", unresolved=False)
                elif permission.status == "unknown":
                    detail = "; ".join(permission.pending_checks) or permission.reason_summary
                    block(policy.on_unknown, f"{key_text}: unknown: {detail}")
                elif permission.status == "allowed":
                    continue
                elif policy.on_conditional == "review":
                    block("review", f"{key_text}: policy requires review for conditional permission")
                else:
                    # allow_with_plan still checks each specific obligation, not only its type name.
                    for obligation in permission.obligations:
                        oid = obligation.obligation_id
                        prefix = f"{key_text}/{oid}"
                        if obligation.obligation_type == "other":
                            block("review", f"{prefix}: requires a specialized obligation rule")
                            continue
                        if obligation.obligation_type not in policy.accepted_obligations:
                            block("review", f"{prefix}: obligation type is not accepted by policy")
                            continue
                        record = handling_by_id.get(oid)
                        if record is None or record.status == "unresolved":
                            block("review", f"{prefix}: no resolved handling or concrete plan")
                            continue
                        if record.due_before not in obligation.trigger_actions:
                            block("review", f"{prefix}: handling deadline does not match a triggering action")
                        if record.status == "fulfilled" and not record.evidence:
                            block("review", f"{prefix}: fulfilled handling lacks evidence")
                        if checks is None or not checks.handling_evidence.get(oid):
                            block("review", f"{prefix}: concrete handling and all relevant deadlines not verified")

    # 4. Aggregate fully and save decision snapshots; do not rewrite conditional permissions as allowed.
    outcome = "reject" if reasons["reject"] else "review" if reasons["review"] else "allow"
    all_reasons = reasons["reject"] + reasons["review"]
    return LicenseGateDecision(
        schema_version=info.schema_version,
        decision=outcome,
        reason_summary="; ".join(all_reasons) or "Required permissions, coverage and applicable obligations satisfy policy.",
        policy=policy.model_copy(deep=True),
        license_info=info.model_copy(deep=True),
        evaluated_scope=sorted(evaluated_scope),
        obligation_handling=[item.model_copy(deep=True) for item in handling],
        pending_checks=pending,
    )


