"""LicenseInfo 的确定性语义校验（contract 0.2）。


入口参数都应已经通过 Pydantic 结构校验。expected_input 是 connector 在调用
agent 前生成并保留的独立副本；调用方负责验证原始 manifest 和计算其字节哈希。
本模块只接收 LicenseInfo，不读取 RepoManifest，不执行文件或网络操作。

只锁定来源、目标和身份；许可评估、checked_scope、coverage_status 和 pending_checks
允许随检查进展变化。ID 集合比较不依赖列表顺序。新增材料或修改来源身份，需要先由
上游更新 manifest / connector 输入，不能直接改变固定评估目标。

检查范围：输入绑定、ID/引用一致性、权限状态约束、证据及义务记录的一致性。
scope_id 和 assessment_id 在一个 LicenseInfo 中各自唯一。证据允许跨列表复用；
同一个 obligation_id 允许在同一 scope 的多个权限中复用，但内容必须一致。

边界：不解析 SPDX 表达式的语法/授权分支，不验证证据原文，不证明材料覆盖完整，
不执行 policy 或生成准入决定。SPDX 语法与 selected_expression 的授权路径关系
必须由专门的表达式校验补齐，不能把本函数成功当作该项已通过。
complete 可与 unknown 共存；空评估和 incomplete 也可以是内部一致的状态。
成功返回 None 只表示上述已实现的约束通过，不表示 allow。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from src.contracts.validation.repo_discovery import repo_identity_issues
from src.contracts.models.license_gate.common import (
    EvidenceRef,
    LicenseAssessment,
    LicenseInfo,
)


__all__ = ["LicenseGateSemanticError", "validate_license_info_semantics"]


class LicenseGateSemanticError(ValueError):
    """一次汇总所有可检查的语义问题；issues 保留各字段路径。"""

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("\n".join(self.issues))


def _check_unique(
    values: Iterable[str], path: str, issues: list[str]
) -> set[str]:
    """检查同一列表内的重复值，并返回可用于后续集合比较的 ID。"""
    counts = Counter(values)
    duplicates = sorted(value for value, count in counts.items() if count > 1)
    if duplicates:
        issues.append(f"{path}: duplicate IDs {duplicates}")
    return set(counts)


def _check_same_ids(
    actual: set[str], expected: set[str], path: str, issues: list[str]
) -> None:
    """必须与可信输入的目标集合相同；列表顺序可以变化。"""
    missing = sorted(expected - actual)
    unexpected = sorted(actual - expected)
    if missing:
        issues.append(f"{path}: missing expected IDs {missing}")
    if unexpected:
        issues.append(f"{path}: unexpected IDs {unexpected}")


def _check_input_binding(
    info: LicenseInfo, expected_input: LicenseInfo, issues: list[str]
) -> None:
    """只比较输入侧固定字段，不比较初始的空评估和待查状态。"""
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

    # 论文与数据集采用同一套 ID -> 身份检查。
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

        # 已记录重复 ID 错误；索引保留第一次出现的记录，继续检查其他问题。
        expected_by_id = {}
        for item in expected_items:
            expected_by_id.setdefault(getattr(item, id_field), item)

        for index, item in enumerate(actual_items):
            item_id = getattr(item, id_field)
            reference = expected_by_id.get(item_id)
            if reference is None:
                # 未知 ID 已在集合比较中报告，避免在此触发 KeyError。
                continue
            actual_identity = getattr(item, identity_field).model_dump(mode="json")
            expected_identity = getattr(reference, identity_field).model_dump(mode="json")
            if actual_identity != expected_identity:
                issues.append(
                    f"{group}[{index}].{identity_field}: differs from "
                    f"expected_input for {id_field}={item_id!r}"
                )


def _collect_assessments(info: LicenseInfo) -> list[tuple[str, LicenseAssessment]]:
    """将 repo / paper / dataset 评估汇总，保留准确的错误定位路径。"""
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
    """检查每条许可评估以及跨评估复用的证据/义务记录。"""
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

        # 当前只检查表达式字段的依赖和必要证据；不做字符串包含式的 SPDX 判断。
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

                # 动作/证据列表的顺序没有业务含义，比较前规范化顺序。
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
    """检查许可信息的输入绑定和已实现的硬语义约束。

    info：agent 返回并通过 Pydantic 结构校验的对象。
    expected_input：connector 输出的独立、未被 agent 修改的输入快照。

    不修改任何参数。所有可继续检查的问题收集到 issues，最后统一抛出
    LicenseGateSemanticError。无问题返回 None；不代表准入通过。
    """
    issues = repo_identity_issues(info.repo_identity)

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