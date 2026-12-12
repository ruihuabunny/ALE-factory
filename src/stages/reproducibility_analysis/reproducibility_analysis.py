"""Single-workflow orchestration for reproducibility analysis.

The business entry point consumes only collection's PreparedReproducibilityInput. Each router round selects
one action; the stage saves the frozen request, invokes the six existing agents, validates, and manages candidate lifetimes.
Local results do not directly patch the draft; only globally validated finalizer output becomes a new draft.
All triage decisions may enter planning; there is no new admission evaluator here.

Validation types, worker call/output binding, and semantic validation entry points are centralized in
contracts/validation/reproducibility_analysis/run.py; the stage only calls these interfaces.
Local/global semantic validators remain required dependencies with no default no-op implementation.

Runtime call counts, rounds, and elapsed time are managed separately from the experiment budget in
materials.budget_profile. A single workflow runs serially; workflows may share CodexRunControl.
This version saves audit and intermediate versions, does not support cross-process resume, and does not execute milestones.

Match the latest candidate by pinned input/plan/base/target/authorization and supply worker/finalizer with
its full text and original diagnostics; earlier compatible records support selective merging. Original document bytes go only to validation;
historical rejected results do not become available and later successful revisions do not rewrite their original validation outcomes.

agent_reasoning_effort is completed from role defaults for all six agents and each role may be overridden.
reasoning_effort is a global fallback only; a role inherits it only when its agent_reasoning_effort is
None (YAML null). model/web_search are still supplied uniformly by the stage.
Configuration loading, defaults, parameter validation, and path resolution are centralized in src/config/config_loader.py;
this entry point accepts a runtime_config mapping, and programmatic calls use the same runtime resolver.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from tempfile import mkdtemp, NamedTemporaryFile
from threading import Timer
from time import monotonic
from typing import Any
from uuid import uuid4

from src.config.config_loader import (
    REPRODUCIBILITY_RUNTIME_DEFAULTS as RUNTIME_DEFAULTS,
    resolve_reproducibility_runtime,
)
from src.contracts.models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest,
    ReproductionRoutingRequest, RoutingFeedback, RoutingHandoff, SequencePlanningRequest,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef, SourceSequenceRef
from src.contracts.models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, PlanningObjectKind, PlanningObjectRef, SequencePlanningResult,
)
from src.contracts.models.reproducibility_analysis.report import ReproducibilityAnalysis, ReproducibilityReport
from src.contracts.models.reproducibility_analysis.handoff import (
    DeferredWorkItem, PendingPlanningResult, StageError, StageStatus,
)
from src.contracts.models.reproducibility_analysis.router import RoutingAction
from src.contracts.models.reproducibility_analysis.revision_context import PlanningRevisionRecord
from src.contracts.validation.reproducibility_analysis import run as validation
from src.contracts.validation.reproducibility_analysis.common import json_value
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl, CodexRunError
from .collection import PreparedReproducibilityInput
from .revision_history import RevisionHistory, revision_scope

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ACTIONS: tuple[RoutingAction, ...] = (
    "plan_milestone", "repair_milestone", "plan_sequence", "repair_sequence", "finalize", "stop",
)
_SHARED: dict[str, tuple[PlanningObjectKind, str]] = {
    "targets": ("target", "target_id"), "protocols": ("protocol", "protocol_id"),
    "artifacts": ("artifact", "artifact_id"), "oracles": ("oracle", "oracle_id"),
    "acceptance_criteria": ("criterion", "criterion_id"),
}


@dataclass(frozen=True)
class ReproducibilityStageResult:
    """completed means planning complete only; stopped is not reject or execution failure."""
    status: StageStatus
    run_dir: Path
    stop_reason: str
    report: ReproducibilityReport
    calls: int
    rounds: int

    @property
    def report_path(self) -> Path:
        return self.run_dir / "reproducibility_report.json"


class _BudgetStop(Exception):
    pass


def _json(value: Any) -> Any:
    # json_value deliberately doesn't stringify arbitrary unsupported objects.
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(item) for item in value]
    converted = json_value(value)
    return _json(converted) if converted is not value else value


def _bytes(value: Any) -> bytes:
    return (json.dumps(_json(value), ensure_ascii=False, sort_keys=True,
                       indent=2, allow_nan=False) + "\n").encode("utf-8")


def _write_json(path: Path, value: Any) -> DocumentRef:
    raw = _bytes(value)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(raw)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())


def _runtime(config: Mapping[str, Any] | None) -> dict[str, Any]:
    """Compatibility wrapper; configuration policy belongs to config_loader."""
    return resolve_reproducibility_runtime(config, project_root=PROJECT_ROOT)


def _default_agents() -> dict[str, Callable[..., Any]]:
    from src.agents import reproducibility_analysis as agents
    return {
        "route": agents.route_reproduction_analysis,
        "plan_milestone": agents.plan_milestone_reproduction,
        "repair_milestone": agents.repair_milestone_reproduction,
        "plan_sequence": agents.plan_sequence_reproduction,
        "repair_sequence": agents.repair_sequence_reproduction,
        "finalize": agents.finalize_reproduction_plan,
    }


class _Run:
    """State for one workflow; candidates and feedback are not shared across workflows."""
    def __init__(self, prepared, settings, validators, agents, control, run_dir):
        self.prepared, self.settings, self.validators = prepared, settings, validators
        self.agents, self.control, self.run_dir = agents, control, run_dir
        self.materials = prepared.materials
        self.context = prepared.triage_context
        self.calls = self.rounds = self.no_progress = 0
        self.started = monotonic()
        self.deadline = self.started + settings["max_seconds"]
        self.plan_id = "plan-" + uuid4().hex
        self.available: dict[str, LocalResult] = {}
        self.keys: dict[str, str] = {}
        self.catalog: dict[str, dict[str, Any]] = {}
        self.feedback: dict[str, RoutingFeedback] = {}
        self.history: list[dict[str, Any]] = []
        self.revisions = RevisionHistory()
        self.seen_progress: set[str] = set()
        self.task_counts: dict[str, int] = {}
        self.analysis: ReproducibilityAnalysis | None = None
        self.analysis_complete = False
        self.base_key: str | None = None
        self.bindings: dict[str, tuple[SourceSequenceRef, ...]] = {
            f"{self.plan_id}:source:{i}": (SourceSequenceRef(
                report_id=self.context.upstream_triage.report_id, sequence_id=sequence.sequence_id),)
            for i, sequence in enumerate(self.context.sequences, start=1)
        }
        self.bindings[f"{self.plan_id}:new"] = ()
        self.reserved_bindings = set(self.bindings)
        self.record = {
            "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
            "input_id": self.context.input_id, "plan_id": self.plan_id,
            "run_dir": str(run_dir), "runtime": settings,
        }
        for i, gap in enumerate(self.context.preparation_gaps):
            self.add_feedback("preparation", gap.description, True,
                              {"pointer": f"/preparation_gaps/{i}", "gap": _json(gap),
                               "required_action": (
                                   "Assess the source gap's effect on the fixed scope. Use available evidence "
                                   "for bounded planning and retain unresolved obligations in the plan. "
                                   "This feedback blocks declaring planning complete, not every planning call. "
                                   "If required information cannot be obtained by an allowed planning call, "
                                   "identify the missing material or external action before stopping."
                               )})

    def add_feedback(self, source, message, blocks, details):
        key = f"feedback-{len(self.feedback) + 1:04d}"
        self.feedback[key] = RoutingFeedback(feedback_id=key, source=source,
            message=message, blocks_planning=blocks, details=deepcopy(details))

    def save(self, **changes):
        self.record.update(changes, calls=self.calls, rounds=self.rounds,
            consecutive_no_progress=self.no_progress, elapsed_seconds=monotonic() - self.started)
        _write_json(self.run_dir / "run.json", self.record)
        _write_json(self.run_dir / "feedback.json", list(self.feedback.values()))
        _write_json(self.run_dir / "result_catalog.json", self.catalog)
        _write_json(self.run_dir / "history.json", self.history)
        _write_json(self.run_dir / "revision_history.json", list(self.revisions.records.values()))

    def time_check(self):
        # Deadline cancellation is local; cancelling this workflow cannot cancel siblings.
        if monotonic() >= self.deadline:
            raise _BudgetStop("Stage wall-time limit reached.")
        self.control.raise_if_cancelled()

    def invoke(self, action, kwargs, call_dir, *, attempts=1):
        """Worker retries keep one logical request; every dispatch consumes one call.

        Router retries use a new round/request because budget/history has changed.
        Timeout covers queueing through the workflow deadline timer as well.
        """
        reasoning_effort = self.settings["agent_reasoning_effort"][action]
        if reasoning_effort is None:
            reasoning_effort = self.settings["reasoning_effort"]
        last = None
        for attempt in range(1, attempts + 1):
            self.time_check()
            if self.calls >= self.settings["max_calls"]:
                raise _BudgetStop("Agent-call limit reached.")
            self.calls += 1
            self.save(phase=action)
            attempt_dir = call_dir / f"attempt-{attempt:02d}"
            timeout = min(self.settings["timeout_s"], self.deadline - monotonic())
            if timeout <= 0:
                raise _BudgetStop("Stage wall-time limit reached.")
            try:
                # A runner/adapter cannot mutate the state later used for validation.
                result = self.agents[action](**deepcopy(kwargs), workspace=self.settings["workspace"],
                    run_dir=attempt_dir, timeout_s=timeout,
                    model=self.settings["model"], reasoning_effort=reasoning_effort,
                    web_search=self.settings["web_search"], run_control=self.control)
                self.time_check()
                return result
            except CodexRunError as exc:
                self.time_check()
                _write_json(call_dir / f"attempt-{attempt:02d}.error.json",
                            {"type": type(exc).__name__, "kind": exc.kind, "message": str(exc)})
                if exc.kind == "io_error":
                    raise
                last = exc
        assert last is not None
        raise last

    def routing_request(self):
        writable = () if self.materials.base_plan is None else tuple(
            PlanningObjectRef(object_kind=kind, object_id=getattr(obj, attr))
            for collection, (kind, attr) in _SHARED.items()
            for obj in getattr(self.materials.base_plan, collection)
        )
        request = ReproductionRoutingRequest(
            request_id=f"{self.plan_id}:router:{self.rounds:04d}", allowed_actions=ACTIONS,
            remaining_calls=max(0, self.settings["max_calls"] - self.calls - 1),
            # max_rounds counts routing/dispatch cycles; this round's worker is still allowed.
            remaining_rounds=max(0, self.settings["max_rounds"] - self.rounds + 1),
            remaining_seconds=max(0, self.deadline - monotonic()),
            sequence_bindings=deepcopy(self.bindings), writable_objects=writable,
            available_results=tuple(deepcopy(list(self.available.values()))),
            feedback=tuple(deepcopy(list(self.feedback.values()))),
            history=deepcopy(self.revisions.router_history(self.history, self.materials.base_plan_ref)),
            no_progress_limit_reached=self.no_progress >= self.settings["max_no_progress"],
            validated_analysis=deepcopy(self.analysis) if self.analysis_complete else None,
        )
        validation.validate_routing_request(request, self.context, self.materials)
        return request

    def task_key(self, decision, revision_key=None):
        # Exclude fresh IDs, prose/instructions, feedback numbering and file hashes.
        # Same target can receive a bounded number of retries, not infinite rewordings.
        choice = {name: getattr(decision, name) for name in (
            "action", "sequence_id", "source_milestone_refs", "base_milestone_ids",
            "source_sequence_refs", "base_sequence_ids", "writable_objects")}
        choice.update(base_semantics=self.base_key,
            result_semantics=sorted(self.keys[key] for key in decision.selected_result_request_ids),
            available_semantics=sorted(self.keys[key] for key in self.available),
            revision_input=revision_key)
        return sha256(_bytes(choice)).hexdigest()

    def worker_call(self, decision, routing, worker_id, namespace):
        common = {"triage_context": self.context, "materials": self.materials, "routing": routing}
        selected = [self.available[key] for key in decision.selected_result_request_ids]
        request = None
        kwargs: dict[str, Any]
        if decision.action == "finalize":
            sequences = tuple(item for item in selected if isinstance(item, SequencePlanningResult))
            milestones = tuple(item for item in selected if isinstance(item, MilestonePlanningResult))
            kwargs = dict(common, sequence_results=sequences, milestone_results=milestones,
                plan_id=self.plan_id, id_namespace=namespace, integration_instructions=tuple(decision.instructions))
        else:
            _, level = decision.action.split("_", 1)
            req: dict[str, Any] = dict(request_id=worker_id, id_namespace=namespace,
                writable_objects=tuple(decision.writable_objects), instructions=tuple(decision.instructions))
            sources = {item.sequence_id: item for item in self.context.sequences}
            bases = {item.sequence_id: item for item in self.materials.base_plan.sequences} if self.materials.base_plan else {}
            if level == "milestone":
                request = MilestonePlanningRequest(**req, sequence_id=decision.sequence_id,
                    source_milestone_refs=tuple(decision.source_milestone_refs), base_milestone_ids=tuple(decision.base_milestone_ids))
                if request.base_milestone_ids or request.sequence_id in bases:
                    sequence = bases[request.sequence_id]
                    milestones = [m for m in sequence.milestones if m.milestone_id in request.base_milestone_ids]
                elif request.source_milestone_refs:
                    sequence = sources[request.source_milestone_refs[0].sequence_id]
                    ids = {ref.milestone_id for ref in request.source_milestone_refs}
                    milestones = [m for m in sequence.milestones if m.milestone_id in ids]
                else:
                    sequence, milestones = None, []
                kwargs = dict(common, prompt_path=None, schema_path=None, sequence=sequence,
                              current_milestone=milestones, request=request)
            else:
                request = SequencePlanningRequest(**req, source_sequence_refs=tuple(decision.source_sequence_refs),
                                                  base_sequence_ids=tuple(decision.base_sequence_ids))
                sequence = [sources[ref.sequence_id] for ref in request.source_sequence_refs]
                sequence += [bases[key] for key in request.base_sequence_ids]
                kwargs = dict(common, prompt_path=None, schema_path=None, sequence=sequence,
                              milestone_results=tuple(selected), request=request)
        return kwargs, request

    def retire(self, key, status, reason):
        self.catalog[key].update(status=status, reason=reason)
        self.available.pop(key)

    def accept(self, result, outcome, routing, worker_id, call_dir):
        decision = routing.decision
        for issue in outcome.issues:
            self.add_feedback("validation", issue.message, issue.blocks_planning,
                              {**issue.details, "worker_request_id": worker_id})
        if not outcome.accepted:
            return False
        progress_key = f"{type(result).__name__}:{outcome.semantic_key}"
        resolved = False
        for key, reason in outcome.resolved_feedback.items():
            item = self.feedback[key]
            resolved |= not item.resolved
            self.feedback[key] = replace(item, resolved=True,
                details={**item.details, "resolution": reason, "resolved_by": worker_id})
            if item.source == "stale_result":
                old_id = item.details.get("request_id")
                entry = self.catalog.get(old_id) if isinstance(old_id, str) else None
                if entry is not None and entry["status"] == "stale":
                    revised = any(d.request_id == old_id for d in result.candidate_dispositions)
                    entry.update(status="superseded" if revised else "absorbed",
                                 reason=reason, resolved_by=worker_id)
        progressed = progress_key not in self.seen_progress or resolved
        self.seen_progress.add(progress_key)
        if not isinstance(result, ReproducibilityAnalysis) and not progressed:
            self.catalog[result.request_id].update(status="duplicate")
            return False
        for key, reason in outcome.superseded_results.items():
            self.retire(key, "superseded", reason)
            self.catalog[key]["resolved_by"] = worker_id
        for key in decision.selected_result_request_ids:
            if key in self.available:
                self.retire(key, "absorbed", f"Validated integration by {worker_id}.")
                self.catalog[key]["resolved_by"] = worker_id
        if isinstance(result, ReproducibilityAnalysis):
            self.catalog[worker_id].update(status="draft")
            # Unselected old-base results cannot be relabelled with the new hash.
            for key in list(self.available):
                item = self.available[key]
                self.retire(key, "stale", f"Base advanced at {worker_id}; replan or justify retirement.")
                self.add_feedback("stale_result", "An unabsorbed result belongs to the previous draft.", True,
                    {"request_id": key, "result": _json(item), "required_action": "Replan or explicitly justify retirement."})
            draft_ref = _write_json(call_dir / "reproduction_plan.json", result.plan)
            self.materials = replace(self.materials, base_plan=result.plan.model_copy(deep=True), base_plan_ref=draft_ref)
            self.analysis = result.model_copy(deep=True)
            self.analysis_complete = outcome.complete
            self.base_key = outcome.semantic_key
            for sequence in result.plan.sequences:
                self.bindings[sequence.sequence_id] = tuple(deepcopy(sequence.source_sequence_refs))
            # Remove retired current-parent aliases, retaining only stage reservations/current sequences.
            current = {item.sequence_id for item in result.plan.sequences}
            self.bindings = {key: refs for key, refs in self.bindings.items() if key in self.reserved_bindings | current}
            validation.validate_materials(self.context, self.materials)
            _write_json(self.run_dir / "draft.json", {"base_plan_ref": draft_ref, "analysis_path": str(call_dir / "output.json")})
        else:
            self.available[result.request_id] = result.model_copy(deep=True)
            # A new candidate changes the current material set. The old plan's
            # validation cannot certify completion before another global merge.
            self.analysis_complete = False
            self.keys[result.request_id] = outcome.semantic_key
            self.catalog[result.request_id].update(status="available", semantic_key=outcome.semantic_key)
            for i, followup in enumerate(result.followups):
                self.add_feedback("followup", followup.required_action, followup.blocks_integration,
                    {"request_id": result.request_id, "pointer": f"/followups/{i}", "followup": _json(followup)})
        return progressed

    def completed(self):
        return validation.is_analysis_complete(self.analysis, globally_complete=self.analysis_complete,
            available_results=tuple(self.available.values()), feedback=tuple(self.feedback.values()))

    def finish(self, status: StageStatus, reason: str, *, error: StageError | None = None):
        """Always export a terminal handoff from retained state; never invoke an agent."""
        context_ref = _write_json(self.run_dir / "triage_context.json", self.context)
        materials_ref = _write_json(self.run_dir / "terminal_materials.json", self.materials)
        feedback = list(self.feedback.values())
        feedback_ref = _write_json(self.run_dir / "feedback.json", feedback)
        unresolved_stale = {item.details.get("request_id") for item in feedback
                            if item.source == "stale_result" and not item.resolved}
        pending = [PendingPlanningResult(
            request_id=key, result_type=item["result_type"], result_ref=item["result_ref"],
            base_plan_ref=item["base_plan_ref"], status=item["status"],
        ) for key, item in self.catalog.items()
            if item["status"] == "available" or (item["status"] == "stale" and key in unresolved_stale)]
        planning_complete = self.completed()
        deferred = []

        def defer(kind, identity, ref, pointer, why, action, closure, blocks):
            deferred.append(DeferredWorkItem(
                item_id=f"deferred-{len(deferred) + 1:04d}", source_kind=kind,
                source_id=identity, source_ref=ref, source_pointer=pointer,
                owner_stage="reproducibility_analysis", reason=why,
                required_action=action, closure_condition=closure, blocks_execution=blocks,
            ))

        if status != "completed" and not planning_complete:
            gaps = []
            if self.analysis is None:
                gaps.append("No globally validated analysis has been retained.")
            else:
                coverage = self.analysis.coverage
                if coverage.status != "pass":
                    gaps.append(f"Planning coverage is {coverage.status}: {coverage.reason}")
                gaps.extend(coverage.pending_checks)
                if not self.analysis_complete:
                    gaps.append("The current analysis has not passed global planning completion checks.")
            gaps.extend(f"{item.feedback_id}: {item.message}" for item in feedback
                        if item.blocks_planning and not item.resolved)
            gaps.extend(f"Candidate {item.request_id} remains {item.status}." for item in pending)
            defer("planning", self.context.input_id, context_ref, "",
                f"Stage ended with {reason}; retained planning gaps: " + " ".join(dict.fromkeys(gaps)),
                "Resolve the listed planning gaps and validate the current plan for the fixed scope. "
                "Keep already-planned future measurements, repairs and verification as open execution "
                "issues with their own owners, prerequisites and closure evidence.",
                "Obtain a globally complete current plan with all planning blockers and candidates "
                "disposed of; future execution results are not required to certify planning coverage.", True)
        for index, item in enumerate(feedback):
            if not item.resolved:
                action = item.details.get("required_action") or item.message
                defer("feedback", item.feedback_id, feedback_ref, f"/{index}", item.message,
                    action, "Record an evidenced disposition of this exact feedback; revalidate affected planning.",
                    item.blocks_planning)
        for item in pending:
            defer("candidate", item.request_id, item.result_ref, "",
                f"Locally validated {item.result_type} candidate remains {item.status}.",
                "Integrate and globally validate this candidate, or record a justified retirement; "
                "replan against the current base if stale.",
                "Candidate is absorbed into a validated current plan or explicitly retired with evidence.", True)
        report = ReproducibilityReport(
            report_id="reproducibility-" + uuid4().hex, created_at=datetime.now(timezone.utc),
            input=self.prepared.reproducibility_input.model_copy(deep=True), status=status, stop_reason=reason,
            analysis=None if self.analysis is None else self.analysis.model_copy(deep=True),
            context_ref=context_ref, materials_ref=materials_ref, feedback_ref=feedback_ref,
            pending_result_refs=pending, deferred_items=deferred,
            open_issue_refs=[] if self.analysis is None else [item.issue_id
                for item in self.analysis.plan.issue_resolutions if item.disposition == "open"], error=error,
        )
        report = validation.validate_report(report, fixed_input=self.prepared.reproducibility_input,
            last_analysis=self.analysis, planning_complete=planning_complete, feedback=feedback, pending_results=pending)
        _write_json(self.run_dir / "reproducibility_report.json", report)
        self.save(status=status, phase="done" if error is None else "failed", stop_reason=reason,
            report_path=str(self.run_dir / "reproducibility_report.json"),
            error=None if error is None else error.model_dump(mode="json"),
            finished_at=datetime.now(timezone.utc).isoformat())
        return ReproducibilityStageResult(status, self.run_dir, reason, report, self.calls, self.rounds)

    def loop(self):
        while True:
            self.time_check()
            if self.completed():
                return "completed"
            if self.calls >= self.settings["max_calls"] or self.rounds >= self.settings["max_rounds"]:
                return "budget_exhausted"
            if self.no_progress >= self.settings["max_no_progress"]:
                return "no_progress"
            self.rounds += 1
            request = self.routing_request()
            round_dir = self.run_dir / "rounds" / f"{self.rounds:04d}"
            _write_json(round_dir / "routing_input.json", {
                "request": request, "materials": self.materials, "context": self.context})
            try:
                decision = self.invoke("route", {"triage_context": self.context,
                    "materials": self.materials, "request": request}, round_dir / "router")
            except CodexRunError as exc:
                if exc.kind == "io_error":
                    raise
                self.add_feedback("router_runtime", str(exc), False, {"kind": exc.kind})
                self.no_progress += 1
                self.history.append({"round": self.rounds, "action": "route", "status": "failed"})
                self.save()
                continue
            _write_json(round_dir / "routing_decision.json", decision)
            try:
                validation.validate_routing_decision(decision, request=request, context=self.context, materials=self.materials)
            except ValueError as exc:
                self.add_feedback("router_validation", str(exc), False, {"request_id": request.request_id})
                self.no_progress += 1
                self.history.append({"round": self.rounds, "action": "route", "status": "invalid"})
                self.save()
                continue
            if decision.action == "stop":
                self.history.append({"round": self.rounds, "action": "stop", "reason": decision.stop_reason})
                return decision.stop_reason
            self.time_check()
            worker_id = f"{self.plan_id}:worker:{self.rounds:04d}"
            namespace = f"{worker_id}:new"
            routing = RoutingHandoff(decision=deepcopy(decision), request=deepcopy(request))
            kwargs, worker_request = self.worker_call(decision, routing, worker_id, namespace)
            scope = revision_scope(self.context.input_id, self.plan_id, self.materials.base_plan_ref, decision)
            revision, documents, revision_key = self.revisions.prepare(scope)
            if revision is not None:
                kwargs["revision_context"] = revision
            validation_context = validation.ValidationContext(
                triage_report=self.prepared.triage.triage_report, triage_context=self.context,
                materials=self.materials, routing=routing, worker_request=worker_request,
                plan_id=self.plan_id, id_namespace=namespace, worker_request_id=worker_id,
                revision_context=revision, revision_documents=documents)
            check = validation.validate_worker_call(validation_context, kwargs)
            key = self.task_key(decision, revision_key)
            self.task_counts[key] = self.task_counts.get(key, 0) + 1
            if self.task_counts[key] > self.settings["max_repeated_task"]:
                self.add_feedback("deduplication", "Repeated task has no new validated material or revision input.", False,
                                  {"action": decision.action, "task_key": key})
                self.no_progress += 1
                self.history.append({"round": self.rounds, "action": decision.action, "status": "duplicate_task"})
                self.save()
                continue
            call_dir = round_dir / "worker"
            request_ref = _write_json(call_dir / "request.json", {
                "worker_request_id": worker_id, "id_namespace": namespace, "arguments": kwargs})
            try:
                result = self.invoke(decision.action, kwargs, call_dir, attempts=self.settings["max_attempts"])
            except CodexRunError as exc:
                if exc.kind == "io_error":
                    raise
                self.add_feedback("worker_runtime", str(exc), False, {"worker_request_id": worker_id, "kind": exc.kind})
                self.no_progress += 1
                self.history.append({"round": self.rounds, "action": decision.action, "status": "failed"})
                self.save()
                continue
            result_ref = _write_json(call_dir / "output.json", result)
            try:
                # Defence in depth: mock/custom adapters receive the same binding checks.
                result = check(_bytes(result).decode("utf-8"))
            except ValueError as exc:
                self.add_feedback("output_binding", str(exc), False, {"worker_request_id": worker_id})
                self.no_progress += 1
                self.history.append({"round": self.rounds, "action": decision.action, "status": "invalid_binding"})
                self.save()
                continue
            outcome = validation.validate_run_output(result, validation_context, self.validators)
            self.time_check()
            validation_ref = _write_json(call_dir / "validation.json", outcome)
            record = PlanningRevisionRecord(
                worker_request_id=worker_id, scope=scope, id_namespace=namespace,
                request_ref=request_ref, result_ref=result_ref, validation_ref=validation_ref,
                validation_status="accepted" if outcome.accepted else "rejected",
                validation_issues=_json(outcome.issues), summary=result.summary,
                revision_of_request_id=None if revision is None else revision.latest.worker_request_id,
            )
            self.revisions.add(record)
            _write_json(call_dir / "revision_record.json", record)
            self.catalog[worker_id] = {
                "status": record.validation_status, "path": result_ref.ref, "result_ref": result_ref,
                "result_type": scope.result_type, "base_plan_ref": scope.base_plan_ref,
                "validation_ref": validation_ref, "validation_status": record.validation_status,
                "revision_of_request_id": record.revision_of_request_id,
            }
            progressed = self.accept(result, outcome, routing, worker_id, call_dir)
            self.no_progress = 0 if progressed else self.no_progress + 1
            self.history.append({"round": self.rounds, "action": decision.action,
                "worker_request_id": worker_id, "status": "accepted" if outcome.accepted else "rejected",
                "made_progress": progressed, "semantic_key": outcome.semantic_key,
                "revision_of_request_id": record.revision_of_request_id,
                "revision_input_key": revision_key,
                "feedback_ids": [key for key, item in self.feedback.items()
                                 if item.details.get("worker_request_id") == worker_id]})
            self.save()


def run_reproducibility_analysis(
    prepared: PreparedReproducibilityInput,
    *,
    validators: validation.StageValidators,
    runtime_config: Mapping[str, Any] | None = None,
    run_control: CodexRunControl | None = None,
    agents: Mapping[str, Callable[..., Any]] | None = None,
) -> ReproducibilityStageResult:
    """Run one workflow's planning loop without reading discovery/license or repeating collection.

    validators must provide real local/global semantic validation. agents default to the six existing adapters;
    injection supports offline testing/backend replacement and cannot omit binding or semantic validation.
    runtime_config accepts only RUNTIME_DEFAULTS keys; relative paths use the development repository root.
    All calls (including router, failures, and worker retries) count toward max_calls; each router
    request counts one max_rounds. max_seconds includes queueing, retries, validation, and persistence.
    External cancellation and configuration/IO/validator programming errors are recorded then raised; normal stops such as exhausted budget return
    stopped. Started runs save reports; without global analysis use analysis=null, with local
    candidates/feedback retained as pending, not a fabricated complete plan. Exceptions attempt to save a report before propagating unchanged,
    with saved results in the exception's reproducibility_stage_result attribute for the batch index.
    Input preparation failure, unwritable disk, or forced termination cannot guarantee a report; its existence does not mean planning is complete.
    """
    if not isinstance(prepared, PreparedReproducibilityInput):
        raise TypeError("prepared must come from collect_reproducibility_input().")
    validation.validate_stage_validators(validators)
    prepared = deepcopy(prepared)
    validation.validate_materials(prepared.triage_context, prepared.materials)
    if prepared.materials.base_plan is not None:
        raise ValueError("This entry starts from collection; cross-run draft resume is not implemented.")
    settings = _runtime(runtime_config)
    source = Path(prepared.materials.source_dir).resolve(strict=True)
    if not source.is_dir():
        raise NotADirectoryError(source)
    output = settings["output_root"]
    if output.is_relative_to(source):
        raise ValueError("output_root must be outside the source snapshot.")
    if settings["workspace"].is_relative_to(source):
        raise ValueError("runtime workspace must be separate from the source snapshot.")
    backend = dict(_default_agents() if agents is None else agents)
    expected = {"route", *ACTIONS} - {"stop"}
    if set(backend) != expected or any(not callable(fn) for fn in backend.values()):
        raise TypeError("agents must provide exactly the six callable adapters.")
    control = (run_control or CodexRunControl(settings["max_codex_processes"])).child()
    control.raise_if_cancelled()
    output.mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="reproducibility-", dir=output)).resolve()
    run = _Run(prepared, settings, validators, backend, control, run_dir)
    timer = Timer(settings["max_seconds"], control.cancel)
    timer.daemon = True
    timer.start()
    try:
        run.save(phase="preparation")
        _write_json(run_dir / "reproducibility_input.json", prepared.reproducibility_input)
        _write_json(run_dir / "triage_context.json", prepared.triage_context)
        _write_json(run_dir / "materials.json", prepared.materials)
        _write_json(run_dir / "upstream_triage.json", prepared.triage.triage_report)
        try:
            reason = run.loop()
        except _BudgetStop:
            reason = "budget_exhausted"
        except CodexRunCancelled:
            if monotonic() < run.deadline:
                raise
            reason = "budget_exhausted"
        status = "completed" if reason == "completed" and run.completed() else "stopped"
        return run.finish(status, reason)
    except BaseException as exc:
        control.cancel()
        try:
            cancelled = isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit))
            setattr(exc, "reproducibility_stage_result", run.finish(
                "cancelled" if cancelled else "failed", "cancelled" if cancelled else "runtime_error",
                error=StageError(type=type(exc).__name__, message=str(exc))))
        except Exception as log_error:
            exc.add_note(f"Could not save stage failure: {log_error}")
        exc.add_note(f"Reproducibility run artifacts: {run_dir}")
        raise
    finally:
        timer.cancel()


__all__ = ["ReproducibilityStageResult", "run_reproducibility_analysis"]
