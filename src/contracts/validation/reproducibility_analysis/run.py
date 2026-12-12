"""Validation boundary used by the reproducibility-analysis stage.

Accept only contract models and Python call data; do not import stage, agents, or runner,
read/write files, schedule calls, or change candidate directories or drafts. The stage orchestrates based on validation results.

This module is the stage validation integration entry point: reuse planning/router call checks,
perform output structure/binding checks, assemble and dispatch local/global semantics rules, then check
ValidationOutcome. Shared types live in types.py and are re-exported here for existing callers.
The default factory connects actual semantic rules; StageValidators injection remains for testing or replacement.
semantics.py does not handle factories, call binding, or stage/runtime orchestration.

This is the Python validation entry point, separate from models/reproducibility_analysis/run.py
for schema export; it adds no JSON contract or command-line behavior.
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
    """Default zero-argument factory; stage/batch/config obtain actual semantic validators here."""
    return StageValidators(
        local=semantics.validate_local_result_semantics,
        analysis=semantics.validate_analysis_semantics,
    )


def _validate_output_binding(
    result: LocalResult | ReproducibilityAnalysis, context: ValidationContext,
) -> tuple[ValidationIssue, ...]:
    """Check output identity against the frozen call; semantic rules cannot replace or bypass this boundary."""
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
    """Check actual call materials before scheduling and return a JSON output validator bound to the request.

    The stage selects content according to the accepted route; this checks selected content, request, authorization, and
    finalizer parameters. The caller cannot validate one selection and then invoke another.
    The returned closure freezes identity fields for actual agents and offline replacement adapters.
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
    """Pure check: do not modify feedback, retire results, or update run state."""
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
    """Perform output structure/binding checks, semantic validation, and return-value checks.

    The scope uses feedback and candidate directories frozen at call time. Adapters receive independent copies and cannot
    expand authorization by changing context or modify the original candidate subsequently accepted by the stage.
    validate_worker_call still checks content/route authorization before scheduling; this entry point checks the returned object.
    Invalid structure raises model validation errors; failed binding/semantics return rejection; programming errors propagate unchanged.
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
    """Judge the validated current state; the stage decides when to stop and how to account."""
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