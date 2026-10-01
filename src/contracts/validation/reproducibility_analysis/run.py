"""Validation boundary used by the reproducibility-analysis stage.

只接受 contracts 模型和 Python 调用数据；不导入 stage、agents、runner，
不读写文件、不安排调用、不修改候选目录或草稿。stage 根据校验结果编排。

本模块集中定义校验上下文/结果、worker 调用与输出绑定校验、语义校验
适配器调用及其返回值检查。已有 planning/router 校验复用原实现。
DAG、目标/问题覆盖等完整语义校验仍通过 StageValidators 注入；这里没有
默认放行实现，也不将 schema 校验或 coverage=pass 当作语义校验通过。

这是 validation 的 Python 入口，与 models/reproducibility_analysis/run.py
的 schema 导出入口分开，不新增 JSON contract 或命令行行为。
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
from typing import Any

from ...models.quality_suitability_triage.report import TriageReport
from ...models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest, ReproducibilityMaterials, RoutingFeedback,
    RoutingHandoff, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.context import TriageContext
from ...models.reproducibility_analysis.planning_result import MilestonePlanningResult, SequencePlanningResult
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis
from .common import json_value, make_output_validator, validate_identifier
from .planning import prepare_local_call, validate_finalization, validate_materials
from .router import validate_routing_decision, validate_routing_handoff, validate_routing_request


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


def validate_stage_validators(validators: StageValidators) -> None:
    if not isinstance(validators, StageValidators) or not callable(validators.local) or not callable(validators.analysis):
        raise TypeError("Provide explicit local and global semantic validators.")


def validate_worker_call(
    context: ValidationContext, arguments: Mapping[str, Any],
) -> Callable[[str], LocalResult | ReproducibilityAnalysis]:
    """在调度前检查实际调用材料，返回绑定本次请求的 JSON 输出校验器。

    stage 负责按已接受的路由选择正文；此处复核选出的正文、请求、授权和
    finalizer 参数。调用方不能只校验一个选择、随后调用另一个选择。
    返回的闭包冻结身份字段，适用于实际 agent 和离线替代适配器。
    """
    if not isinstance(context, ValidationContext) or not isinstance(arguments, Mapping):
        raise TypeError("Provide ValidationContext and worker argument mapping.")
    for key, expected in (("triage_context", context.triage_context),
                          ("materials", context.materials), ("routing", context.routing)):
        if arguments.get(key) != expected:
            raise ValueError(f"Worker {key} differs from its validation context.")
    action = context.routing.decision.action
    if action == "finalize":
        if context.worker_request is not None:
            raise ValueError("Finalization must not carry a local worker request.")
        for key in ("plan_id", "id_namespace"):
            if arguments.get(key) != getattr(context, key):
                raise ValueError(f"Finalizer {key} differs from its validation context.")
        instructions = arguments.get("integration_instructions", ())
        sequences, milestones = validate_finalization(
            context.triage_context, context.materials, context.plan_id, context.id_namespace,
            instructions, arguments.get("sequence_results", ()), arguments.get("milestone_results", ()))
        validate_routing_handoff(context.routing, action=action, context=context.triage_context,
            materials=context.materials, local_results=(*sequences, *milestones),
            integration_instructions=instructions)
        return make_output_validator(ReproducibilityAnalysis,
            {"input_id": context.triage_context.input_id}, plan_id=context.plan_id)
    if action not in ("plan_milestone", "repair_milestone", "plan_sequence", "repair_sequence"):
        raise ValueError("A worker call requires a planning or finalization action.")
    request = context.worker_request
    if request is None or arguments.get("request") != request:
        raise ValueError("Worker request differs from its validation context.")
    if request.id_namespace != context.id_namespace:
        raise ValueError("Worker namespace differs from its validation context.")
    mode, level = action.split("_", 1)
    payload, _, results = prepare_local_call(
        level, mode, context.triage_context, context.materials, request,
        arguments.get("sequence"), arguments.get("current_milestone"),
        arguments.get("milestone_results", ()))
    validate_routing_handoff(context.routing, action=action, context=context.triage_context,
        materials=context.materials, worker_request=request, local_results=results)
    if level == "milestone":
        model = MilestonePlanningResult
        keys = ("sequence_id", "source_milestone_refs", "base_milestone_ids")
    else:
        model = SequencePlanningResult
        keys = ("source_sequence_refs", "base_sequence_ids")
    expected = {key: payload[key] for key in ("input_id", "request_id", "mode", "base_plan_ref", *keys)}
    return make_output_validator(model, expected)


def _json_path(value: Any) -> str:
    # Preserve the stage's previous path serialization without reading any files.
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"Validation data is not JSON compatible: {type(value).__name__}.")


def validate_validation_outcome(
    outcome: ValidationOutcome, *, global_call: bool,
    feedback: Sequence[RoutingFeedback], available_results: Sequence[LocalResult],
) -> None:
    """纯检查：不修改反馈、退休结果或更新运行状态。"""
    if not isinstance(outcome, ValidationOutcome):
        raise TypeError("Semantic validator must return ValidationOutcome, never None.")
    if not isinstance(outcome.accepted, bool) or not isinstance(outcome.complete, bool):
        raise TypeError("Validator acceptance/completion must be booleans.")
    if outcome.complete and (not global_call or not outcome.accepted):
        raise ValueError("Only an accepted global analysis may be complete.")
    if outcome.accepted:
        validate_identifier(outcome.semantic_key, "validated semantic_key")
    elif not outcome.issues:
        raise ValueError("A rejected candidate requires actionable validation issues.")
    if not outcome.accepted and (outcome.resolved_feedback or outcome.superseded_results):
        raise ValueError("Rejected candidates cannot resolve feedback or supersede results.")
    known_feedback = {item.feedback_id for item in feedback}
    known_results = {item.request_id for item in available_results}
    for key, reason in outcome.resolved_feedback.items():
        if key not in known_feedback:
            raise ValueError("Validator resolved an unknown feedback ID.")
        validate_identifier(reason, "feedback resolution reason")
    for key, reason in outcome.superseded_results.items():
        if key not in known_results:
            raise ValueError("Validator superseded an ineligible result.")
        validate_identifier(reason, "result supersession reason")
    for issue in outcome.issues:
        if not isinstance(issue, ValidationIssue) or not isinstance(issue.blocks_planning, bool):
            raise TypeError("Validator issues must be ValidationIssue objects.")
        validate_identifier(issue.message, "validation issue")
    json.dumps(json_value(outcome), allow_nan=False, default=_json_path)


def validate_run_output(
    result: LocalResult | ReproducibilityAnalysis,
    context: ValidationContext,
    validators: StageValidators,
) -> ValidationOutcome:
    """调用对应语义校验器，并验证返回值；result 须先通过绑定/schema 检查。

    检查范围使用调用时冻结的反馈与候选目录。适配器收到独立副本，不能靠
    修改上下文来扩大授权，也不能修改 stage 随后接受的原始候选。
    语义不满足时返回 accepted=False 和 issues；适配器程序错误原样抛出。
    """
    validate_stage_validators(validators)
    global_call = context.routing.decision.action == "finalize"
    expected = (ReproducibilityAnalysis if global_call else
                MilestonePlanningResult if context.routing.decision.action.endswith("_milestone")
                else SequencePlanningResult)
    if not isinstance(result, expected):
        raise TypeError(f"Expected {expected.__name__} for the accepted routing action.")
    validator = validators.analysis if global_call else validators.local
    outcome = validator(deepcopy(result), deepcopy(context))
    validate_validation_outcome(outcome, global_call=global_call,
        feedback=context.routing.request.feedback, available_results=context.routing.request.available_results)
    return outcome


def is_analysis_complete(
    analysis: ReproducibilityAnalysis | None, *, globally_complete: bool,
    available_results: Sequence[LocalResult], feedback: Sequence[RoutingFeedback],
) -> bool:
    """判断已校验的当前状态；何时停止和如何记账由 stage 决定。"""
    return (analysis is not None and globally_complete and not available_results
            and analysis.coverage.status == "pass"
            and not any(item.blocks_planning and not item.resolved for item in feedback))


__all__ = [
    "ValidationIssue", "ValidationOutcome", "ValidationContext", "StageValidators",
    "validate_stage_validators", "validate_worker_call", "validate_validation_outcome",
    "validate_run_output", "is_analysis_complete", "validate_materials",
    "validate_routing_request", "validate_routing_decision",
]

