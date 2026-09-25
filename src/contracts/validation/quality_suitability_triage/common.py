"""Shared deterministic checks for quality_suitability_triage validation.

仅校验已通过 Pydantic 解析的对象；不应用准入 policy，不修改输入，不执行 I/O。
证据 ID 的命名空间由调用方决定：一次 collect_check_and_evidence_issues 调用
对应一份 analysis，不能将不同论文 agent 的局部 evidence_id 混为全局 ID。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable, Iterable
from typing import TypeVar

from pydantic import BaseModel

from ...models.quality_suitability_triage.common import CheckResult, EvidenceRef


T = TypeVar("T")
K = TypeVar("K", bound=Hashable)


class TriageSemanticError(ValueError):
    """汇总当前能够检查的问题；issues 中保留字段路径。"""

    def __init__(self, issues: list[str]) -> None:
        self.issues = list(issues)
        super().__init__("\n".join(self.issues))


def check_unique(values: Iterable[K], path: str, issues: list[str]) -> set[K]:
    """检查一个明确命名空间中的重复值。"""
    counts = Counter(values)
    repeated = sorted((key for key, count in counts.items() if count > 1), key=repr)
    if repeated:
        issues.append(f"{path}: duplicate values {repeated!r}")
    return set(counts)


def index_unique(
    records: Iterable[T],
    key: Callable[[T], str],
    path: str,
    issues: list[str],
) -> dict[str, T]:
    """建立 ID 索引；遇到重复保留第一项，以便继续收集其他错误。"""
    indexed: dict[str, T] = {}
    for i, record in enumerate(records):
        record_id = key(record)
        if record_id in indexed:
            issues.append(f"{path}[{i}]: duplicate ID {record_id!r}")
        else:
            indexed[record_id] = record
    return indexed


def collect_check_and_evidence_issues(
    root: BaseModel,
    issues: list[str],
    *,
    path: str = "analysis",
) -> None:
    """遍历本份分析的检查结果及所有嵌套证据，收集确定性自洽性问题。

    pass/fail 要有证据；unknown 要有待查事项。pass/fail 可以保留范围外的
    后续 pending_checks，不能仅凭列表非空就改判 unknown。
    not_applicable 的理由由模型要求；是否允许 N/A 由 evaluator 按 CheckRule
    判断。即使 required=False，证据、引用及状态的一致性仍必须成立。

    同一证据列表内 ID 不重复；不同位置可以复用完全一致的证据记录。
    不验证证据位置实际存在、原文内容或论证是否成立。
    """
    evidence_by_id: dict[str, tuple[dict, str]] = {}

    def walk(value: object, location: str) -> None:
        if isinstance(value, CheckResult):
            if value.status in ("pass", "fail") and not value.evidence:
                issues.append(f"{location}.evidence: required for status={value.status!r}")
            if value.status == "unknown" and not value.pending_checks:
                issues.append(f"{location}.pending_checks: required for status='unknown'")

        if isinstance(value, EvidenceRef):
            payload = value.model_dump(mode="json")
            previous = evidence_by_id.get(value.evidence_id)
            if previous is None:
                evidence_by_id[value.evidence_id] = (payload, location)
            elif payload != previous[0]:
                issues.append(
                    f"{location}: evidence_id={value.evidence_id!r} conflicts with "
                    f"{previous[1]}"
                )

        if isinstance(value, BaseModel):
            for field in type(value).model_fields:
                walk(getattr(value, field), f"{location}.{field}")
        elif isinstance(value, (list, tuple)):
            evidence = [item for item in value if isinstance(item, EvidenceRef)]
            if evidence:
                check_unique((item.evidence_id for item in evidence), location, issues)
            for i, item in enumerate(value):
                walk(item, f"{location}[{i}]")
        elif isinstance(value, dict):
            for key, item in value.items():
                walk(item, f"{location}[{key!r}]")

    walk(root, path)


__all__ = [
    "TriageSemanticError",
    "check_unique",
    "index_unique",
    "collect_check_and_evidence_issues",
]