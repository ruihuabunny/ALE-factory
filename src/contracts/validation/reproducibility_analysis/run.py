"""Validation boundary used by the reproducibility-analysis stage.

只接受 contracts 模型和 Python 调用数据；不导入 stage、agents、runner，
不读写文件、不安排调用、不修改候选目录或草稿。stage 根据校验结果编排。

本模块是 stage 的 validation 集成入口：复用 planning/router 的调用检查，
统一执行输出结构/绑定检查，装配并分发 semantics 的局部/全局规则，再核对
ValidationOutcome。共享类型位于 types.py，在这里重新导出供现有调用方使用。
默认工厂接入实际语义规则；StageValidators 注入保留用于测试或替换规则。
semantics.py 不负责工厂、调用绑定或 stage/runtime 编排。

这是 validation 的 Python 入口，与 models/reproducibility_analysis/run.py
的 schema 导出入口分开，不新增 JSON contract 或命令行行为。
"""
from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
import json
from pathlib import Path
from typing import Any, Literal, cast

from ...models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest, RoutingFeedback, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.planning_result import MilestonePlanningResult, SequencePlanningResult
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis, ReproducibilityReport
from ...models.reproducibility_analysis.input import ReproducibilityInput
from ...models.reproducibility_analysis.handoff import PendingPlanningResult
from .common import json_value, make_output_validator, validate_identifier
from .planning import prepare_local_call, validate_finalization, validate_materials, validate_planning_request
from . import semantics
from .types import ValidationContext, ValidationIssue, ValidationOutcome, StageValidators
from .router import validate_routing_decision, validate_routing_handoff, validate_routing_request
from .revision_context import validate_revision_context


def validate_stage_validators(validators: object) -> None:
    if not isinstance(validators, StageValidators) or not callable(validators.local) or not callable(validators.analysis):
        raise TypeError("Provide explicit local and global semantic validators.")


def build_stage_validators() -> StageValidators:
    """默认零参数工厂；stage/batch/config 均从本入口获取实际语义校验器。"""
    return StageValidators(
        local=semantics.validate_local_result_semantics,
        analysis=semantics.validate_analysis_semantics,
    )


def _validate_output_binding(
    result: LocalResult | ReproducibilityAnalysis, context: ValidationContext,
) -> tuple[ValidationIssue, ...]:
    """核对冻结调用的输出身份；语义规则不能代替或跳过这个边界。"""
    validate_materials(context.triage_context, context.materials)
    fixed = context.materials.reproducibility_input
    if context.triage_report.report_id != fixed.upstream_triage.report_id:
        raise ValueError("ValidationContext carries a different upstream report.")
    validate_identifier(context.plan_id, "plan_id")
    validate_identifier(context.id_namespace, "id_namespace")
    values: dict[str, Any] = {"input_id": fixed.input_id}
    global_call = isinstance(result, ReproducibilityAnalysis)
    if global_call:
        if context.worker_request is not None:
            raise ValueError("Global validation requires a finalizer context.")
        actual = {"input_id": result.input_id, "plan.plan_id": result.plan.plan_id}
        values["plan.plan_id"] = context.plan_id
    else:
        request = context.worker_request
        expected = MilestonePlanningRequest if isinstance(result, MilestonePlanningResult) else SequencePlanningRequest
        if not isinstance(request, expected):
            raise TypeError("Local result and its frozen request have different levels.")
        if request.id_namespace != context.id_namespace:
            raise ValueError("ValidationContext changed the assigned worker namespace.")
        mode, level = context.routing.decision.action.split("_", 1)
        validate_planning_request(request, cast(Literal["plan", "repair"], mode), context.triage_context, context.materials)
        values.update(request_id=request.request_id, mode=mode, base_plan_ref=context.materials.base_plan_ref)
        fields = ("sequence_id", "source_milestone_refs", "base_milestone_ids") if level == "milestone" else (
            "source_sequence_refs", "base_sequence_ids")
        values.update((name, getattr(request, name)) for name in fields)
        actual = {name: getattr(result, name) for name in values}
    return tuple(
        ValidationIssue(
            message=f"{name}: Output differs from its frozen worker request.",
            blocks_planning=False,
            details={"validator": "reproducibility-run-v1", "code": "output_binding",
                     "path": name, "scope": "analysis" if global_call else "local"},
        )
        for name, value in values.items()
        if actual[name] != (list(value) if isinstance(value, tuple) else value)
    )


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
                          ("materials", context.materials), ("routing", context.routing),
                          ("revision_context", context.revision_context)):
        if arguments.get(key) != expected:
            raise ValueError(f"Worker {key} differs from its validation context.")
    validate_revision_context(context)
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
        cast(Literal["milestone", "sequence"], level), cast(Literal["plan", "repair"], mode),
        context.triage_context, context.materials, request,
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
    validators: StageValidators | None = None,
) -> ValidationOutcome:
    """统一执行输出结构/绑定检查、语义校验和返回值检查。

    检查范围使用调用时冻结的反馈与候选目录。适配器收到独立副本，不能靠
    修改上下文来扩大授权，也不能修改 stage 随后接受的原始候选。
    validate_worker_call 仍负责调度前的正文/路由授权检查，本入口复核返回对象。
    结构无效抛出模型校验异常；绑定/语义不满足返回拒收结果；程序错误原样抛出。
    """
    if not isinstance(context, ValidationContext):
        raise TypeError("Provide a ValidationContext.")
    action = context.routing.decision.action
    if action not in {"finalize", "plan_milestone", "repair_milestone", "plan_sequence", "repair_sequence"}:
        raise ValueError("Output validation requires a planning or finalization action.")
    if validators is None:
        validators = build_stage_validators()
    validate_stage_validators(validators)
    global_call = action == "finalize"
    expected = (ReproducibilityAnalysis if global_call else
                MilestonePlanningResult if action.endswith("_milestone")
                else SequencePlanningResult)
    if not isinstance(result, expected):
        raise TypeError(f"Expected {expected.__name__} for the accepted routing action.")
    # Reparse even injected Python results: model_copy/model_construct can bypass
    # field constraints. Serialization also gives the rules an independent result.
    candidate = expected.model_validate_json(result.model_dump_json())
    snapshot = deepcopy(context)
    # Validate frozen revision inputs even when a custom semantic validator is used.
    validate_revision_context(snapshot)
    binding_issues = _validate_output_binding(candidate, snapshot)
    if binding_issues:
        outcome = ValidationOutcome(accepted=False, issues=binding_issues)
    else:
        outcome = (validators.analysis(cast(ReproducibilityAnalysis, candidate), snapshot) if global_call
                   else validators.local(cast(LocalResult, candidate), snapshot))
    validate_validation_outcome(outcome, global_call=global_call,
        feedback=context.routing.request.feedback, available_results=context.routing.request.available_results)
    return outcome


def validate_report(
    report: ReproducibilityReport, *, fixed_input: ReproducibilityInput,
    last_analysis: ReproducibilityAnalysis | None, planning_complete: bool,
    feedback: Sequence[RoutingFeedback], pending_results: Sequence[PendingPlanningResult],
) -> ReproducibilityReport:
    """Reparse/bind the stage envelope, then dispatch terminal handoff semantics."""
    parsed = ReproducibilityReport.model_validate(report.model_dump(mode="python"))
    if parsed.input != fixed_input or parsed.analysis != last_analysis:
        raise ValueError("Report changed the fixed input or last validated analysis.")
    if parsed.analysis is not None and parsed.analysis.input_id != fixed_input.input_id:
        raise ValueError("Report analysis belongs to another input.")
    semantics.validate_report_semantics(parsed, planning_complete=planning_complete,
        feedback=feedback, pending_results=pending_results)
    return parsed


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
    "build_stage_validators", "validate_stage_validators", "validate_worker_call", "validate_validation_outcome",
    "validate_run_output", "validate_report", "is_analysis_complete", "validate_materials",
    "validate_routing_request", "validate_routing_decision",
    "validate_revision_context",
]