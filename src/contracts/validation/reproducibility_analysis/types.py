"""Shared Python validation types; no dispatch, rules, stage or runtime imports.

run.py re-exports these types as the stage-facing API. Keeping them here lets
run.py import semantics.py without a reverse import or a circular dependency.
These dataclasses are not agent output contracts and do not export JSON schemas.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ...models.quality_suitability_triage.report import TriageReport
from ...models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest, ReproducibilityMaterials,
    RoutingHandoff, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.context import TriageContext
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis


@dataclass(frozen=True, kw_only=True)
class ValidationIssue:
    message: str
    blocks_planning: bool = True
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class ValidationOutcome:
    """由可信的语义校验适配器返回，不能由 agent 直接生成。

    accepted：候选满足相应语义约束，可进入结果目录/成为草稿；允许保留缺口。
    semantic_key：已验证内容的稳定语义标识，忽略 request/hash/新 ID 命名及
    reason/summary 措辞，保留目标、依赖、验收、证据和问题处置等实质变化。
    complete：仅全局校验可设置；须核对完整 scope、上游问题和所有规划反馈。
    它与 agent 的 coverage=pass、无未解决 blocker 共同决定 stage 完成。

    局部校验还必须检查 namespace、授权、退休对象、引用、变更提案，以及
    所选结果已被吸收或明确交接；全局校验负责 DAG/生产者、预算、all/any、
    目标/验收/问题覆盖、净变更和共享定义归并。返回 None 不表示校验通过。
    resolved_feedback / superseded_results 的值必须是有依据的处置说明。
    规划本身不能把未来执行问题标为已修复。
    """
    accepted: bool
    semantic_key: str | None = None
    complete: bool = False
    issues: tuple[ValidationIssue, ...] = ()
    resolved_feedback: Mapping[str, str] = field(default_factory=dict)
    superseded_results: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class ValidationContext:
    """只含 contracts 数据与冻结调用；不依赖 stage 的 prepared 容器。"""
    triage_report: TriageReport
    triage_context: TriageContext
    materials: ReproducibilityMaterials
    routing: RoutingHandoff
    worker_request: MilestonePlanningRequest | SequencePlanningRequest | None
    plan_id: str
    id_namespace: str


@dataclass(frozen=True, kw_only=True)
class StageValidators:
    local: Callable[[LocalResult, ValidationContext], ValidationOutcome]
    analysis: Callable[[ReproducibilityAnalysis, ValidationContext], ValidationOutcome]


__all__ = ["ValidationIssue", "ValidationOutcome", "ValidationContext", "StageValidators"]