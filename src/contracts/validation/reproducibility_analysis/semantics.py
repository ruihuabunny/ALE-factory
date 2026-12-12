"""Deterministic semantic validation for reproducibility-analysis plans.

This module implements semantic rules for local candidates, final plans, and terminal reports.
The unified entry points are run.validate_run_output / run.validate_report: they handle structural reparsing, call/output binding,
default validator assembly, local/global dispatch, and return-value checks. This module does not provide the stage factory
or import back from run.py; shared Python types are defined in types.py.
When directly calling the rules below, callers must first complete structural and binding checks.

Pure functions: no file reads, model calls, experiments, or input mutation. accepted means structure
and authorization are consistent; complete means mechanically checkable planning obligations are satisfied, not that scientific claims, evidence,
repairs, or execution results are proven. Missing content remains an incomplete draft; contradictory/unauthorized structure is rejected.

Conservative boundaries:
* Selected local results may be rephrased, revised, and consolidated; handoff checks only nonempty references and
  supplied sources, not old/new generated content. candidate_dispositions may explicitly record
  replacement/withdrawal; new results are validated independently, and historical text and validation conclusions are not rewritten.
* Check source IDs, pointers, and nonempty content; issue/check descriptions may update with analysis. Do not judge scope, evidence
  authenticity, arbitrary formulas, CPU hardware descriptions, or overall scheduling for scientific correctness.
* Still-open execution issues may be handed off for later handling; check issue references exist and content is nonempty,
  without forcing the current candidate to add resolving milestones, closure criteria, or evidence lists.
  unknown does not mean fail; scheduling or handing off repair does not mean it is fixed.
* Do not sum alternative wall_time or cross-stage peaks. Compare only protocol-estimated limits for the same phase/resource;
  cross-protocol total resources need later confirmation. An upper bound exceeding the limit does not prove actual exceedance.
* semantic_key is a structural fingerprint ignoring object naming, display order, and explanatory wording, used only
  to detect no progress, not to authenticate evidence, accept candidates, or prove graph isomorphism.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass, field
from hashlib import sha256
import json
import math
import re
from typing import Any, cast

from pydantic import BaseModel

from ...models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest, RoutingFeedback, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.handoff import PendingPlanningResult
from ...models.reproducibility_analysis.plan import ReproductionPlan
from ...models.reproducibility_analysis.planning_result import (
    MilestonePlanningResult, SequencePlanningResult,
)
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis, ReproducibilityReport
from ...models.reproducibility_analysis.sequence import MilestoneSequence
from ..quality_suitability_triage.common import collect_check_and_evidence_issues
from .types import ValidationContext, ValidationIssue, ValidationOutcome
from .revision_context import validate_revision_context

_VERSION = "reproducibility-semantics-v1"
_CATALOGS = {
    "target": ("targets", "target_id"), "protocol": ("protocols", "protocol_id"),
    "artifact": ("artifacts", "artifact_id"), "oracle": ("oracles", "oracle_id"),
    "criterion": ("acceptance_criteria", "criterion_id"),
    "issue": ("issue_resolutions", "issue_id"),
    "sequence": ("sequences", "sequence_id"), "sequence_group": ("sequence_groups", "group_id"),
}
_UNITS = {"cpu_cores": "cores", "memory": "GiB", "disk": "GiB", "wall_time": "seconds"}
_REF_FIELDS = {
    "target_refs": "target", "affected_target_refs": "target",
    "protocol_refs": "protocol", "artifact_ref": "artifact", "artifact_refs": "artifact",
    "reference_artifact_ref": "artifact", "input_artifact_refs": "artifact",
    "initial_input_refs": "artifact", "final_output_refs": "artifact",
    "expected_output_refs": "artifact", "target_artifact_refs": "artifact",
    "oracle_refs": "oracle", "acceptance_criteria_refs": "criterion",
    "required_criteria_refs": "criterion", "precondition_refs": "criterion",
    "completion_criteria_refs": "criterion", "closure_criteria_refs": "criterion",
    "pending_issue_refs": "issue", "issue_refs": "issue", "related_issue_refs": "issue",
    "sequence_ids": "sequence", "sequence_id": "sequence",
}
Key = tuple[str, str, str | None]


def _data(value: Any) -> Any:
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else value


def _json(value: Any) -> str:
    return json.dumps(_data(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _pointer(document: Any, pointer: str) -> Any:
    """RFC 6901 lookup; no eval, URI decoding, negative indices or coercion."""
    if not isinstance(pointer, str) or not pointer.startswith("/") or re.search(r"~(?![01])", pointer):
        raise ValueError(f"Invalid report JSON Pointer: {pointer!r}")
    current = document
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", token):
                raise ValueError(f"Invalid array index in {pointer!r}")
            try:
                current = current[int(token)]
            except IndexError as exc:
                raise ValueError(f"Missing report object: {pointer!r}") from exc
        elif isinstance(current, dict) and token in current:
            current = current[token]
        else:
            raise ValueError(f"Missing report object: {pointer!r}")
    return current


def _object_key(ref: Any) -> Key:
    return ref.object_kind, ref.object_id, ref.sequence_id


def _source_key(ref: Any) -> tuple[str, str, str | None]:
    return ref.report_id, ref.sequence_id, getattr(ref, "milestone_id", None)


def _namespace(identifier: str, namespace: str) -> bool:
    tail = identifier[len(namespace):] if identifier.startswith(namespace) else ""
    return len(tail) > 1 and tail[0] in ":/_-."


def _audit_fields(value: Mapping[str, Any]) -> set[str]:
    return ({"evidence_id"} if {"evidence_id", "location", "basis"} <= set(value)
            else {"reason", "rationale", "summary", "schema_version"})


def _substance(value: Any) -> Any:
    """Discard audit wording/temporary evidence IDs, never instructions or quantities."""
    value = _data(value)
    if isinstance(value, dict):
        omitted = _audit_fields(value)
        return {k: _substance(v) for k, v in value.items() if k not in omitted}
    if isinstance(value, (tuple, list)):
        return [_substance(v) for v in value]
    return value


@dataclass
class _Audit:
    global_call: bool
    errors: list[ValidationIssue] = field(default_factory=list)
    gaps: list[ValidationIssue] = field(default_factory=list)
    superseded: dict[str, str] = field(default_factory=dict)
    resolved_feedback: dict[str, str] = field(default_factory=dict)

    def add(self, code: str, path: str, message: str, *, gap: bool = False) -> None:
        issue = ValidationIssue(
            message=f"{path}: {message}", blocks_planning=gap and self.global_call,
            details={"validator": _VERSION, "code": code, "path": path,
                     "scope": "analysis" if self.global_call else "local"},
        )
        target = self.gaps if gap else self.errors
        if issue not in target:
            target.append(issue)

    def unique(self, values: list[Any], path: str) -> None:
        if len({_json(v) for v in values}) != len(values):
            self.add("duplicate", path, "Duplicate values in one namespace/reference list.")


class _View:
    def __init__(self, plan: ReproductionPlan, audit: _Audit):
        self.plan = plan
        self.objects: dict[Key, Any] = {("plan", plan.plan_id, None): plan}
        self.paths: dict[Key, str] = {("plan", plan.plan_id, None): "plan"}
        for kind, (collection, attr) in _CATALOGS.items():
            for i, obj in enumerate(getattr(plan, collection)):
                self.put((kind, getattr(obj, attr), None), obj, f"plan.{collection}[{i}]", audit)
        for sequence in plan.sequences:
            for i, milestone in enumerate(sequence.milestones):
                self.put(("milestone", milestone.milestone_id, sequence.sequence_id), milestone,
                         f"{self.path('sequence', sequence.sequence_id)}.milestones[{i}]", audit)

    def put(self, key: Key, obj: Any, path: str, audit: _Audit) -> None:
        if key in self.objects:
            audit.add("duplicate_id", path, f"Duplicate object ID {key!r}.")
        else:
            self.objects[key], self.paths[key] = obj, path

    def get(self, kind: str, identity: str, parent: str | None = None) -> Any:
        return self.objects.get((kind, identity, parent))

    def path(self, kind: str, identity: str, parent: str | None = None) -> str:
        return self.paths.get((kind, identity, parent), f"{kind}:{identity}")

    def ref(self, ref: Any, path: str, audit: _Audit, *, returned: set[Key] | None = None) -> Any:
        key = _object_key(ref)
        if (ref.object_kind == "milestone") != (ref.sequence_id is not None):
            audit.add("parent_binding", path, "Only milestone refs require sequence_id.")
        obj = self.objects.get(key)
        if obj is None or (returned is not None and key not in returned):
            audit.add("dangling_ref", path, f"Reference {key!r} does not resolve in its permitted catalog.")
        return obj


def _fingerprint(view: _View, extra: Any = None) -> str:
    """Typed color refinement for deduplication; never an equivalence proof."""
    nodes = {key: obj for key, obj in view.objects.items() if key[0] != "plan"}
    own_ids = {attr for _, attr in _CATALOGS.values()} | {"milestone_id"}

    def normalize(value: Any, colors: Mapping[Key, str], parent: str | None = None, field: str = "") -> Any:
        value = _data(value)
        if isinstance(value, dict):
            if "report_id" in value:
                return _substance(value)  # upstream identities stay fixed
            if "object_kind" in value and "object_id" in value:
                key = (value["object_kind"], value["object_id"], value.get("sequence_id"))
                return {"reference": colors.get(key, list(key))}
            if set(value) == {"sequence_id", "milestone_id"}:
                key = ("milestone", value["milestone_id"], value["sequence_id"])
                return {"reference": colors.get(key, list(key))}
            # Filter each original node once, so evidence.summary is not later
            # mistaken for generic audit wording after evidence_id was removed.
            return {k: normalize(v, colors, parent, k) for k, v in value.items()
                    if k not in _audit_fields(value)}
        if isinstance(value, list):
            result = [normalize(v, colors, parent, field) for v in value]
            return result if field == "procedure" else sorted(result, key=_json)
        if isinstance(value, str):
            kind = _REF_FIELDS.get(field)
            if field in {"depends_on", "producer_milestone_id"}:
                return colors.get(("milestone", value, parent), value)
            if kind:
                return colors.get((kind, value, None), value)
        return value

    colors = {key: key[0] for key in nodes}
    for _ in range(len(nodes) + 1):
        updated = {}
        for key, obj in nodes.items():
            payload = _data(obj).copy()
            for attr in own_ids:
                payload.pop(attr, None)
            if key[0] == "sequence":
                payload["milestones"] = sorted(colors[("milestone", m.milestone_id, key[1])]
                                                 for m in obj.milestones)
            normalized = normalize(payload, colors, key[2])
            updated[key] = sha256(_json([key[0], normalized]).encode()).hexdigest()
        colors = updated
    root = {"objective": view.plan.objective,
            "completion_criteria_refs": normalize(view.plan.completion_criteria_refs, colors, field="completion_criteria_refs"),
            "objects": sorted((key[0], color) for key, color in colors.items()),
            "extra": normalize(extra, colors)}
    return sha256(_json([_VERSION, root]).encode()).hexdigest()


class _Checks:
    def __init__(self, context: ValidationContext, audit: _Audit, view: _View):
        self.context, self.audit, self.view = context, audit, view
        self.fixed = context.materials.reproducibility_input
        self.report = context.triage_report.model_dump(mode="json")
        self.sources = {s.sequence_id: s for s in context.triage_context.sequences}
        self.components = {(c.component.paper_id, c.component.component_kind, c.component.component_id): c
                           for c in context.triage_context.components}
        # Source checks identify supplied history; their metadata need not be copied verbatim.
        self.check_sources, _ = _disposition_sources(context)
        self.check_sources[self.fixed.upstream_triage.report_id] = self.report
        self.ancestors: dict[tuple[str, str], set[str]] = {}
        self.producers: dict[str, list[tuple[str, str]]] = {}
        for s in view.plan.sequences:
            for m in s.milestones:
                for artifact in m.expected_output_refs:
                    self.producers.setdefault(artifact, []).append((s.sequence_id, m.milestone_id))

    def refs(self, ids: list[str], kind: str, path: str) -> None:
        self.audit.unique(ids, path)
        for identity in ids:
            if self.view.get(kind, identity) is None:
                self.audit.add("dangling_ref", path, f"Unknown {kind} ID {identity!r}.")
            elif kind == "issue" and (not identity.strip() or not self.view.get(kind, identity).finding.strip()):
                self.audit.add("issue_content", path, "Issue reference must resolve to a nonempty finding.")
            elif kind == "issue" and path.endswith(".pending_issue_refs"):
                if self.view.get(kind, identity).disposition != "open":
                    self.audit.add("pending_issue_disposition", path, "A pending obligation cannot point to an already-closed/out-of-scope issue.")

    def lineage(self, ref: Any, path: str) -> None:
        source = self.sources.get(ref.sequence_id)
        if ref.report_id != self.fixed.upstream_triage.report_id or source is None:
            self.audit.add("source_binding", path, "Source must be in this input's selected report/sequence scope.")
        elif hasattr(ref, "milestone_id") and ref.milestone_id not in {m.milestone_id for m in source.milestones}:
            self.audit.add("source_binding", path, "Unknown source milestone in the selected sequence.")

    def pointer_ref(self, ref: Any, path: str) -> Any:
        # Plan-object lineage still uses the fixed triage report.
        sources = ({self.fixed.upstream_triage.report_id: self.report}
                   if hasattr(ref, "object_kind") else self.check_sources)
        if not ref.report_id.strip() or ref.report_id not in sources:
            self.audit.add("source_binding", path, "Source ID must be nonempty and exist in the supplied triage/attempt context.")
            return None
        try:
            result = _pointer(sources[ref.report_id], ref.result_pointer)
        except ValueError as exc:
            self.audit.add("source_pointer", path, str(exc))
            return None
        if hasattr(ref, "object_kind"):
            kind = ref.object_kind
            attr = "milestone_id" if kind == "milestone" else _CATALOGS.get(kind, (None, None))[1]
            if ref.object_id is not None and (not isinstance(result, dict) or attr is None or result.get(attr) != ref.object_id):
                self.audit.add("source_identity", path, "object_id must equal the source object's actual typed ID.")
            if ref.object_id is None and isinstance(result, dict) and attr in result:
                self.audit.add("source_identity", path, "A source object's existing typed ID must not be replaced with null.")
            if kind in {"sequence", "milestone"} and (not isinstance(result, dict) or attr not in result):
                self.audit.add("source_kind", path, f"Pointer does not identify a source {kind} object.")
        elif (result is None or result == {} or result == []
              or (isinstance(result, str) and not result.strip())):
            self.audit.add("source_content", path, "Source check must resolve to nonempty content.")
        return result

    def common(self, root: BaseModel) -> None:
        problems: list[str] = []
        collect_check_and_evidence_issues(root, problems, path="result")
        for problem in problems:
            self.audit.add("check_evidence", "result", problem)

        def walk(value: Any, path: str) -> None:
            if isinstance(value, BaseModel):
                data = value.model_dump(mode="json")
                if {"paper_id", "component_kind", "component_id", "step_id"} == set(data):
                    component = self.components.get((data["paper_id"], data["component_kind"], data["component_id"]))
                    if component is None or (data["step_id"] is not None and data["step_id"] not in {s.step_id for s in component.steps}):
                        self.audit.add("component_scope", path, "Component/step must resolve in the fixed context.")
                for field_name in type(value).model_fields:
                    walk(getattr(value, field_name), path + "." + field_name)
            elif isinstance(value, list):
                for i, item in enumerate(value):
                    walk(item, f"{path}[{i}]")
        walk(root, "result")

    def definitions(self) -> None:
        p, a, v = self.view.plan, self.audit, self.view
        for target in p.targets:
            path = v.path("target", target.target_id)
            self.refs(target.protocol_refs, "protocol", path + ".protocol_refs")
            self.refs(target.acceptance_criteria_refs, "criterion", path + ".acceptance_criteria_refs")
            if target.scope_change_reason is not None:
                a.add("scope_authorization", path, "A proposed scope change is not caller authorization.", gap=True)
        for artifact in p.artifacts:
            path = v.path("artifact", artifact.artifact_id)
            if artifact.origin == "provided" and artifact.source is None:
                a.add("missing_source", path, "Provided artifact has no source locator.", gap=True)
            if artifact.origin == "milestone_output" and artifact.source is not None:
                a.add("future_source", path, "Future output must not carry an already-existing ArtifactSource.")
            producers = self.producers.get(artifact.artifact_id, [])
            if artifact.origin == "provided" and producers:
                a.add("provided_producer", path, "A provided artifact cannot also be a milestone output.")
            if len(producers) > 1:
                a.add("multiple_producers", path, "A planned output must have one producer across all sequences.")
            if artifact.origin == "milestone_output" and not producers:
                a.add("missing_producer", path, "No milestone declares this future artifact as an output.", gap=True)
        for oracle in p.oracles:
            path = v.path("oracle", oracle.oracle_id)
            self.refs(oracle.artifact_refs, "artifact", path + ".artifact_refs")
            self.refs(oracle.pending_issue_refs, "issue", path + ".pending_issue_refs")
            planned = any(self.producers.get(ref) for ref in oracle.artifact_refs)
            if oracle.availability in {"unknown", "proposed"} and not oracle.pending_issue_refs and not planned:
                a.add("oracle_gap", path, "Unconfirmed/proposed oracle needs a tracked issue or a planned construction artifact.", gap=True)
        for criterion in p.acceptance_criteria:
            path = v.path("criterion", criterion.criterion_id)
            self.refs(criterion.target_artifact_refs, "artifact", path + ".target_artifact_refs")
            self.refs(criterion.oracle_refs, "oracle", path + ".oracle_refs")
            self.refs(criterion.pending_issue_refs, "issue", path + ".pending_issue_refs")
            if criterion.expected.reference_artifact_ref is not None:
                self.refs([criterion.expected.reference_artifact_ref], "artifact", path + ".expected.reference_artifact_ref")
            # Artifact ID overlap alone does not establish self-comparison or oracle dependence.
            rule = criterion.comparison
            if rule.lower_bound is not None and rule.upper_bound is not None and rule.lower_bound > rule.upper_bound:
                a.add("comparison_bounds", path, "Comparison lower_bound exceeds upper_bound.")
            if criterion.grading_mode == "hybrid" and not criterion.aggregation_rule:
                a.add("hybrid_aggregation", path, "Hybrid grading requires aggregation_rule.")
            if criterion.grading_mode is not None and criterion.grading_mode not in self.context.triage_context.planning_requirements.allowed_grading_modes:
                a.add("grading_mode", path, "Grading mode is outside the fixed planning requirements.")
            missing = criterion.expected.determination == "pending" or criterion.grading_mode is None
            missing |= rule.kind == "numeric" and rule.absolute_tolerance is None and rule.relative_tolerance is None
            missing |= rule.kind == "range" and rule.lower_bound is None and rule.upper_bound is None
            missing |= any(x is not None for x in (rule.absolute_tolerance, rule.relative_tolerance)) and rule.tolerance_basis is None
            if missing and not criterion.pending_issue_refs:
                a.add("criterion_specification", path, "Undetermined expectation/grading/threshold needs a pending issue.", gap=True)
            if not criterion.required_evidence:
                a.add("acceptance_evidence", path, "Specify evidence that future acceptance must retain.", gap=True)
        for protocol in p.protocols:
            path = v.path("protocol", protocol.protocol_id)
            self.refs(protocol.input_artifact_refs, "artifact", path + ".input_artifact_refs")
            self.refs(protocol.pending_issue_refs, "issue", path + ".pending_issue_refs")
            if not protocol.procedure and not protocol.pending_issue_refs:
                a.add("protocol_procedure", path, "An unspecified procedure needs a tracked planning issue.", gap=True)
            a.unique([parameter.name for parameter in protocol.parameters], path + ".parameters")
            for i, assumption in enumerate(protocol.assumptions):
                self.refs(assumption.pending_issue_refs, "issue", f"{path}.assumptions[{i}].pending_issue_refs")
            self.resources(protocol, path)
        self.refs(p.completion_criteria_refs, "criterion", "plan.completion_criteria_refs")

    def resources(self, protocol: Any, path: str) -> None:
        a, constraints = self.audit, self.fixed.execution_constraints
        limits = {}
        for record in self.context.materials.budget_profile.get("limits", []):
            if not isinstance(record, Mapping):
                raise ValueError("Prepared budget requires validated resource limit mappings.")
            record = cast(Mapping[str, Any], record)
            key = (record.get("phase"), record.get("resource"))
            maximum = record.get("maximum")
            if (key in limits or record.get("unit") != (_UNITS.get(key[1]) if key[1] is not None else None) or isinstance(maximum, bool)
                    or not isinstance(maximum, (int, float)) or not math.isfinite(maximum) or maximum < 0):
                raise ValueError("Prepared budget contains duplicate/invalid resource limits.")
            limits[key] = maximum
        if not limits:
            raise ValueError("A real resolved resource budget is required.")
        a.unique([(e.phase, e.resource) for e in protocol.resource_estimates], path + ".resource_estimates")
        for i, estimate in enumerate(protocol.resource_estimates):
            loc = f"{path}.resource_estimates[{i}]"
            if estimate.unit != _UNITS[estimate.resource]:
                a.add("resource_unit", loc, "Resource and unit do not match.")
            lo, hi = estimate.lower_bound, estimate.upper_bound
            if lo is not None and hi is not None and lo > hi:
                a.add("resource_bounds", loc, "Resource lower_bound exceeds upper_bound.")
            limit = limits.get((estimate.phase, estimate.resource))
            if limit is None:
                a.add("budget_missing", loc, "No limit exists for this resource/phase.", gap=True)
            elif lo is not None and lo > limit:
                a.add("resource_lower_exceeds", loc, "Resource lower bound exceeds budget; revise the protocol.", gap=True)
            elif (hi is None or hi > limit) and not protocol.pending_issue_refs:
                a.add("resource_uncertain", loc, "Budget feasibility is unconfirmed; track verification/mitigation.", gap=True)
        a.unique([r.requirement_id for r in protocol.execution_requirements], path + ".execution_requirements")
        for requirement in protocol.execution_requirements:
            if requirement.necessity == "optional":
                continue
            runtime = requirement.phase in {"experiment", "grading"}
            conflict = ((requirement.kind == "physical_process" and constraints.require_code_only)
                        or (runtime and requirement.kind == "credential" and not constraints.allow_login_at_runtime)
                        or (runtime and requirement.kind == "external_service" and not constraints.allow_live_service_at_runtime))
            if conflict:
                a.add("execution_constraint", path, f"Requirement {requirement.requirement_id!r} conflicts with a fixed constraint.", gap=True)
            elif requirement.necessity == "unknown" and not protocol.pending_issue_refs:
                a.add("requirement_unknown", path, "Unknown necessity needs a tracked issue.", gap=True)
        a.unique([m.material_id for m in protocol.material_requirements], path + ".material_requirements")
        for material in protocol.material_requirements:
            if material.dataset_id is not None and material.dataset_id not in self.fixed.scope.dataset_ids:
                a.add("dataset_scope", path, "Material dataset_id is outside the fixed input scope.")
            if material.availability != "available" and not protocol.pending_issue_refs:
                a.add("material_gap", path, "Unavailable/unknown materials need a tracked issue.", gap=True)

    def criterion_artifacts(self, identity: str) -> set[str]:
        criterion = self.view.get("criterion", identity)
        if criterion is None:
            return set()
        needed = set(criterion.target_artifact_refs)
        if criterion.expected.reference_artifact_ref:
            needed.add(criterion.expected.reference_artifact_ref)
        for ref in criterion.oracle_refs:
            oracle = self.view.get("oracle", ref)
            if oracle is not None:
                needed.update(oracle.artifact_refs)
        return needed

    def sequences(self, *, deferred_objects: Set[Key] = frozenset(), returned: set[Key] | None = None) -> None:
        a, v = self.audit, self.view
        for sequence in v.plan.sequences:
            sid, path = sequence.sequence_id, v.path("sequence", sequence.sequence_id)
            self.refs(sequence.target_refs, "target", path + ".target_refs")
            self.refs(sequence.protocol_refs, "protocol", path + ".protocol_refs")
            self.refs(sequence.initial_input_refs, "artifact", path + ".initial_input_refs")
            self.refs(sequence.final_output_refs, "artifact", path + ".final_output_refs")
            self.refs(sequence.completion_criteria_refs, "criterion", path + ".completion_criteria_refs")
            a.unique(sequence.source_sequence_refs, path + ".source_sequence_refs")
            for ref in sequence.source_sequence_refs:
                self.lineage(ref, path)
            for ref in sequence.initial_input_refs:
                artifact = v.get("artifact", ref)
                if artifact is not None and artifact.origin != "provided":
                    a.add("initial_input_origin", path, "Initial inputs must be provided, not another sequence's output.")
            milestones = {m.milestone_id: m for m in sequence.milestones}
            dependencies = {m.milestone_id: set(m.depends_on) for m in sequence.milestones}
            for mid in milestones:
                seen, todo = set(), list(dependencies[mid])
                while todo:
                    node = todo.pop()
                    if node in seen:
                        continue
                    seen.add(node)
                    todo.extend(dependencies.get(node, ()))
                self.ancestors[sid, mid] = seen
                if mid in seen:
                    a.add("dependency_cycle", path, "Milestone dependency graph contains a cycle.")
            external = set(sequence.initial_input_refs)
            outputs = {r for m in sequence.milestones for r in m.expected_output_refs}
            for artifact in sequence.final_output_refs:
                if artifact not in outputs | external:
                    a.add("final_output_binding", path, "Final output is not produced/provided in this sequence.")
            for identity in sequence.completion_criteria_refs:
                if not self.criterion_artifacts(identity) <= outputs | external:
                    a.add("sequence_acceptance_dependency", path, "Acceptance requires artifacts outside this sequence.")
            for milestone in sequence.milestones:
                mid, loc = milestone.milestone_id, v.path("milestone", milestone.milestone_id, sid)
                deferred = (("milestone", mid, sid) in deferred_objects and returned is not None
                            and ("milestone", mid, sid) not in returned)
                a.unique(milestone.depends_on, loc + ".depends_on")
                for dep in milestone.depends_on:
                    if dep not in milestones:
                        a.add("dependency_reference", loc, f"Missing same-sequence dependency {dep!r}.", gap=deferred)
                for name, kind in (("target_refs", "target"), ("protocol_refs", "protocol"),
                                   ("expected_output_refs", "artifact"), ("precondition_refs", "criterion"),
                                   ("acceptance_criteria_refs", "criterion")):
                    self.refs(getattr(milestone, name), kind, loc + "." + name)
                a.unique(milestone.source_milestone_refs, loc + ".source_milestone_refs")
                for ref in milestone.source_milestone_refs:
                    self.lineage(ref, loc)
                    if sequence.source_sequence_refs and (ref.report_id, ref.sequence_id) not in {
                        (r.report_id, r.sequence_id) for r in sequence.source_sequence_refs}:
                        a.add("lineage_parent", loc, "Milestone lineage lies outside parent sequence lineage.")
                available_before = external | {r for parent in self.ancestors[sid, mid]
                                               for r in (milestones[parent].expected_output_refs if parent in milestones else [])}
                a.unique([item.artifact_ref for item in milestone.inputs], loc + ".inputs")
                for item in milestone.inputs:
                    self.refs([item.artifact_ref], "artifact", loc + ".inputs")
                    self.refs(item.required_criteria_refs, "criterion", loc + ".inputs.required_criteria_refs")
                    producer = item.producer_milestone_id
                    if producer is None:
                        if item.artifact_ref not in external:
                            a.add("external_input", loc, "External input is absent from sequence.initial_input_refs.", gap=deferred)
                    elif (producer not in milestones or item.artifact_ref not in milestones[producer].expected_output_refs
                          or producer not in self.ancestors[sid, mid] or producer == mid):
                        a.add("producer_binding", loc, "Input must name its true, already-dependent same-sequence producer.", gap=deferred)
                before = [*milestone.precondition_refs, *(r for item in milestone.inputs for r in item.required_criteria_refs)]
                for identity in before:
                    if not self.criterion_artifacts(identity) <= available_before:
                        a.add("precondition_timing", loc, "Precondition needs an unavailable future artifact.", gap=deferred)
                available_after = available_before | set(milestone.expected_output_refs)
                for identity in milestone.acceptance_criteria_refs:
                    if not self.criterion_artifacts(identity) <= available_after:
                        a.add("acceptance_timing", loc, "Acceptance needs a later or foreign artifact.", gap=deferred)
                for identity in milestone.protocol_refs:
                    protocol = v.get("protocol", identity)
                    if protocol is not None and not set(protocol.input_artifact_refs) <= available_before:
                        a.add("protocol_input_timing", loc, "Protocol inputs are unavailable when the step starts.", gap=deferred)
                if milestone.kind == "repair":
                    if set(milestone.expected_output_refs) & {x.artifact_ref for x in milestone.inputs}:
                        a.add("repair_artifact_identity", loc, "Repair needs different IDs for before/after states.")
                    if not milestone.inputs or not milestone.expected_output_refs or not milestone.editable_targets:
                        a.add("repair_specification", loc, "Repair needs inputs, new outputs and editable scope.", gap=True)
                    later = any(m.kind == "verify" and mid in self.ancestors[sid, m.milestone_id]
                                and m.acceptance_criteria_refs for m in sequence.milestones)
                    if not milestone.acceptance_criteria_refs and not later:
                        a.add("repair_verification", loc, "Repair needs acceptance or a dependent verification step.", gap=True)

    def issues(self) -> None:
        a, v = self.audit, self.view
        for issue in v.plan.issue_resolutions:
            path = v.path("issue", issue.issue_id)
            if not issue.issue_id.strip() or not issue.finding.strip():
                a.add("issue_content", path, "Issue ID and finding must be nonempty.")
            self.refs(issue.affected_target_refs, "target", path + ".affected_target_refs")
            self.refs(issue.closure_criteria_refs, "criterion", path + ".closure_criteria_refs")
            a.unique(issue.source_checks, path + ".source_checks")
            for ref in issue.source_checks:
                self.pointer_ref(ref, path + ".source_checks")
            for label in ("resolving_milestone_refs", "blocked_milestone_refs"):
                a.unique(getattr(issue, label), path + "." + label)
                for ref in getattr(issue, label):
                    if v.get("milestone", ref.milestone_id, ref.sequence_id) is None:
                        a.add("issue_milestone", path, f"Unknown milestone in {label}.")
            resolving = {(r.sequence_id, r.milestone_id) for r in issue.resolving_milestone_refs}
            blocked = {(r.sequence_id, r.milestone_id) for r in issue.blocked_milestone_refs}
            if resolving & blocked:
                a.add("self_blocking_repair", path, "An issue cannot block its own resolution milestone.")
            for sid, mid in blocked:
                same = {m for s, m in resolving if s == sid}
                if same and not same <= self.ancestors.get((sid, mid), set()):
                    a.add("issue_dependency", path, "Blocked step must depend on its resolution steps.")
                if resolving and not same:
                    a.add("cross_sequence_issue_dependency", path, "Issue creates a cross-sequence execution dependency.")
            if issue.disposition == "out_of_scope":
                if issue.action != "out_of_scope" or resolving or blocked:
                    a.add("out_of_scope_issue", path, "Out-of-scope issues cannot carry in-plan repair/blocking steps.")
                if not issue.evidence:
                    a.add("out_of_scope_basis", path, "Out-of-scope disposition requires evidence.", gap=True)
            elif issue.action == "out_of_scope":
                a.add("issue_disposition", path, "action=out_of_scope requires disposition=out_of_scope.")
            elif issue.disposition == "resolved_by_analysis":
                check = issue.analysis_check
                if (issue.action == "repair" or resolving or blocked or check is None or check.status != "pass"
                        or not check.evidence or check.pending_checks):
                    a.add("premature_resolution", path, "Static resolution needs a completed supported check and no future repair/blocking steps.")
                dynamic = ("resource_feasibility", "grading_repeatability", "hard_verifier_feasibility",
                           "runtime_accessibility", "hidden_test_feasibility")
                if any(ref.check_path and any(part in ref.check_path for part in dynamic) for ref in issue.source_checks):
                    a.add("execution_resolution", path, "Execution/measurement obligations must remain open.")
            # An open issue records work still to be done, including a repair
            # deferred after analysis. Its supplied references are checked above;
            # do not require a resolving milestone (or a particular milestone
            # kind), closure criteria, or an evidence checklist to retain it.
            # Missing execution detail does not itself make this analysis invalid.

    def changes(self, changes: list[Any], *, returned: set[Key] | None = None) -> None:
        a, v = self.audit, self.view
        a.unique([getattr(x, "change_id", getattr(x, "proposal_id", "")) for x in changes], "changes")
        seen_before, seen_after = set(), set()
        for i, change in enumerate(changes):
            path = f"changes[{i}]"
            self.refs(change.issue_refs, "issue", path + ".issue_refs")
            a.unique(change.before_refs, path + ".before_refs")
            a.unique(change.after_refs, path + ".after_refs")
            n, m, op = len(change.before_refs), len(change.after_refs), change.operation
            valid = {"add": n == 0 and m >= 1, "remove": n >= 1 and m == 0,
                     "revise": n == m == 1, "relink": n == m == 1,
                     "split": n == 1 and m >= 2, "merge": n >= 2 and m == 1}[op]
            if not valid:
                a.add("change_cardinality", path, "Operation has invalid before/after cardinality.")
            kinds = {ref.object_kind for ref in [*change.before_refs, *change.after_refs]}
            if op not in {"add", "remove"} and len(kinds) != 1:
                a.add("change_kind", path, "revise/relink/split/merge must preserve object kind.")
            if op in {"split", "merge"} and not kinds <= {"sequence", "milestone"}:
                a.add("change_kind", path, "Only sequences/milestones may be split or merged.")
            for ref in change.before_refs:
                self.pointer_ref(ref, path + ".before_refs")
                key = (ref.report_id, ref.result_pointer)
                if key in seen_before:
                    a.add("net_change_conflict", path, "An upstream object appears in multiple net transformations.")
                seen_before.add(key)
            for ref in change.after_refs:
                v.ref(ref, path + ".after_refs", a, returned=returned)
                key = _object_key(ref)
                if key in seen_after:
                    a.add("net_change_conflict", path, "A final object appears in multiple net transformations.")
                seen_after.add(key)
            if op in {"revise", "relink", "split", "merge"} and kinds <= {"sequence", "milestone"}:
                required_lineage = set()
                for ref in change.before_refs:
                    source = self.pointer_ref(ref, path)
                    if isinstance(source, dict):
                        if ref.object_kind == "sequence":
                            required_lineage.add((ref.report_id, source.get("sequence_id"), None))
                        else:
                            # Use selected context ownership, never guess a parent from an ID.
                            for sequence in self.context.triage_context.sequences:
                                for milestone in sequence.milestones:
                                    if milestone.source.result_pointer == ref.result_pointer:
                                        required_lineage.add((ref.report_id, sequence.sequence_id, milestone.milestone_id))
                actual_lineage = set()
                for ref in change.after_refs:
                    obj = v.objects.get(_object_key(ref))
                    if obj is not None:
                        name = "source_sequence_refs" if ref.object_kind == "sequence" else "source_milestone_refs"
                        actual_lineage.update(_source_key(x) for x in getattr(obj, name))
                if not required_lineage <= actual_lineage:
                    a.add("change_lineage", path, "After objects must retain the before objects' actual source lineage.")
            if op == "remove" and not change.evidence:
                a.add("removal_basis", path, "Removing an upstream obligation needs supporting evidence.", gap=True)

    def complete_plan(self, changes: list[Any]) -> None:
        """Full-plan coverage; do not apply these obligations to a local fragment."""
        p, a, v, context = self.view.plan, self.audit, self.view, self.context.triage_context
        for name in ("targets", "protocols", "sequences", "sequence_groups", "completion_criteria_refs"):
            if not getattr(p, name):
                a.add("plan_incomplete", "plan." + name, "No complete planning definition is available.", gap=True)
        owners = Counter(sid for group in p.sequence_groups for sid in group.sequence_ids)
        group_targets: set[str] = set()
        guaranteed = {x.artifact_id for x in p.artifacts if x.origin == "provided"}
        for group in p.sequence_groups:
            path = v.path("sequence_group", group.group_id)
            self.refs(group.target_refs, "target", path + ".target_refs")
            self.refs(group.sequence_ids, "sequence", path + ".sequence_ids")
            members = [v.get("sequence", sid) for sid in group.sequence_ids]
            members = [s for s in members if s is not None]
            coverage = [set(s.target_refs) for s in members]
            targets = set(group.target_refs)
            group_targets.update(targets)
            if not targets:
                a.add("group_targets", path, "A sequence group needs explicit common targets.", gap=True)
            if group.completion_mode == "any":
                if any(not targets <= covered for covered in coverage):
                    a.add("any_target_coverage", path, "Every alternative must cover all of the group's common targets.")
            elif not targets <= set().union(*coverage):
                a.add("all_target_coverage", path, "The all-group's sequences do not collectively cover its targets.")
            if group.completion_mode == "all" or len(members) == 1:
                guaranteed.update(r for s in members for m in s.milestones for r in m.expected_output_refs)
        for sequence in p.sequences:
            path = v.path("sequence", sequence.sequence_id)
            if owners[sequence.sequence_id] > 1:
                a.add("group_membership", path, "Each sequence belongs to exactly one group.")
            elif owners[sequence.sequence_id] == 0:
                a.add("group_membership_missing", path, "Sequence has no group.", gap=True)
            if (len(sequence.milestones) < context.planning_requirements.min_milestones or
                    not sequence.target_refs or not sequence.final_output_refs or not sequence.completion_criteria_refs):
                a.add("sequence_incomplete", path, "Need the required milestone count, targets, final outputs and end-to-end acceptance.", gap=True)
            covered = {t for m in sequence.milestones for t in m.target_refs}
            if not set(sequence.target_refs) <= covered:
                a.add("milestone_target_coverage", path, "Sequence target has no milestone that advances it.", gap=True)
            protocols = set(sequence.protocol_refs)
            protocols.update(r for m in sequence.milestones for r in m.protocol_refs)
            protocols.update(r for tid in sequence.target_refs if (target := v.get("target", tid)) is not None
                             for r in target.protocol_refs)
            if not protocols:
                a.add("protocol_coverage", path, "This sequence has no applicable protocol binding.", gap=True)
            for milestone in sequence.milestones:
                loc = v.path("milestone", milestone.milestone_id, sequence.sequence_id)
                if not milestone.expected_output_refs:
                    a.add("milestone_outputs", loc, "A complete milestone needs an explicit expected output.", gap=True)
                if not milestone.acceptance_criteria_refs and milestone.kind != "repair":
                    a.add("milestone_acceptance", loc, "A complete milestone needs acceptance criteria.", gap=True)
        for target in p.targets:
            path = v.path("target", target.target_id)
            if target.target_id not in group_targets or not target.acceptance_criteria_refs:
                a.add("target_coverage", path, "Target needs required-group coverage and common acceptance.", gap=True)
            for ref in target.acceptance_criteria_refs:
                if not self.criterion_artifacts(ref) <= guaranteed:
                    a.add("alternative_forced", path, "Target acceptance would force an optional alternative's exclusive output.")
        for ref in p.completion_criteria_refs:
            if not self.criterion_artifacts(ref) <= guaranteed:
                a.add("alternative_forced", "plan.completion_criteria_refs", "Plan acceptance requires an output absent from some valid all/any selections.")

        # Preserve upstream lineage unless a milestone has an explicit removal.
        # changes() validates its source binding and evidence; scientific component
        # coverage below still applies when task-construction work is removed.
        source_sequences = {_source_key(r) for s in p.sequences for r in s.source_sequence_refs}
        source_milestones = {_source_key(r) for s in p.sequences for m in s.milestones for r in m.source_milestone_refs}
        removed = {r.result_pointer for c in changes if c.operation == "remove" for r in c.before_refs}
        removed_milestones = {r.result_pointer for c in changes if c.operation == "remove"
                              for r in c.before_refs if r.object_kind == "milestone"}
        for source in context.sequences:
            key = (self.fixed.upstream_triage.report_id, source.sequence_id, None)
            if key not in source_sequences:
                a.add("source_sequence_coverage", source.source.result_pointer,
                      "Selected upstream sequence is not represented; a removal proposal still needs scope review." if source.source.result_pointer in removed
                      else "Selected upstream sequence disappeared from lineage.", gap=True)
            for milestone in source.milestones:
                key = (self.fixed.upstream_triage.report_id, source.sequence_id, milestone.milestone_id)
                if key not in source_milestones and milestone.source.result_pointer not in removed_milestones:
                    a.add("source_milestone_coverage", milestone.source.result_pointer,
                          "Selected upstream milestone is not represented; retain its lineage or record an evidence-backed removal.", gap=True)
        # Compare component identities, never require copying a whole paper's prose.
        required = {(r.paper_id, r.component_kind, r.component_id) for s in context.sequences
                    for r in [*s.component_refs, *(r for m in s.milestones for r in m.component_refs)]}
        if not context.sequences:
            required = set(self.components)
        represented = {(r.paper_id, r.component_kind, r.component_id) for target in p.targets for r in target.component_refs}
        represented.update((r.paper_id, r.component_kind, r.component_id)
                           for s in p.sequences for m in s.milestones for r in m.component_refs)
        if required - represented:
            a.add("component_coverage", "plan.targets", f"Unrepresented fixed-scope components: {sorted(required - represented)!r}.", gap=True)

        # Each supplied source is checked above; updates need not reproduce the
        # original triage pointer checklist one-for-one.
        for issue in p.issue_resolutions:
            if not issue.source_checks and not issue.evidence:
                a.add("issue_basis", v.path("issue", issue.issue_id), "New issues need their own evidence.", gap=True)
        # Variant construction and candidate grading/protection belong to later
        # task design, not baseline reproduction completeness. Do not invent an
        # issue or handoff requirement for a catalog this plan does not contain.


def _objects_from_result(result: LocalResult) -> dict[Key, Any]:
    objects: dict[Key, Any] = {}
    for kind, (collection, attr) in _CATALOGS.items():
        if hasattr(result.definitions, collection):
            objects.update(((kind, getattr(obj, attr), None), obj) for obj in getattr(result.definitions, collection))
    if isinstance(result, MilestonePlanningResult):
        objects.update((("milestone", m.milestone_id, result.sequence_id), m) for m in result.milestones)
    else:
        for sequence in result.sequences:
            objects["sequence", sequence.sequence_id, None] = sequence
            objects.update((("milestone", m.milestone_id, sequence.sequence_id), m) for m in sequence.milestones)
    return objects


def _selected(context: ValidationContext) -> list[LocalResult]:
    available = {r.request_id: r for r in context.routing.request.available_results}
    # A malformed caller context is a programming error, not a candidate defect.
    return [available[key] for key in context.routing.decision.selected_result_request_ids]


def _same(left: Any, right: Any) -> bool:
    def normalize(value: Any, field_name: str = "") -> Any:
        if isinstance(value, dict):
            return {k: normalize(v, k) for k, v in value.items()}
        if isinstance(value, list):
            converted = [normalize(v, field_name) for v in value]
            return converted if field_name == "procedure" else sorted(converted, key=_json)
        return value
    return normalize(_substance(left)) == normalize(_substance(right))


def _local_view(result: LocalResult, context: ValidationContext, audit: _Audit) -> tuple[_View, set[Key]]:
    base = context.materials.base_plan or ReproductionPlan(plan_id=context.plan_id, objective="Local candidate fragment")
    original = _View(base, audit)
    selected = {key: obj for r in _selected(context) for key, obj in _objects_from_result(r).items()}
    inherited = validate_revision_context(context)
    writable = {_object_key(ref) for ref in cast(MilestonePlanningRequest | SequencePlanningRequest, context.worker_request).writable_objects}
    updates: dict[str, Any] = {}
    for kind, (collection, attr) in _CATALOGS.items():
        if not hasattr(result.definitions, collection):
            continue
        new = getattr(result.definitions, collection)
        audit.unique([getattr(obj, attr) for obj in new], "definitions." + collection)
        merged = {getattr(obj, attr): obj for obj in getattr(base, collection)}
        for obj in new:
            identity, key = getattr(obj, attr), (kind, getattr(obj, attr), None)
            previous = original.objects.get(key)
            if previous is not None and not _same(obj, previous) and key not in writable:
                audit.add("write_authorization", "definitions." + collection, f"Shared object {identity!r} is read-only.")
            if previous is None and key not in selected and key not in inherited and not _namespace(identity, context.id_namespace):
                audit.add("new_id_namespace", "definitions." + collection, f"New ID {identity!r} is outside id_namespace.")
            merged[identity] = obj
        updates[collection] = list(merged.values())
    sequences = {s.sequence_id: s for s in base.sequences}
    returned = _objects_from_result(result)
    if isinstance(result, MilestonePlanningResult):
        assigned, retired = set(result.base_milestone_ids), set(result.retired_base_milestone_ids)
        audit.unique(result.retired_base_milestone_ids, "retired_base_milestone_ids")
        audit.unique([m.milestone_id for m in result.milestones], "milestones")
        ids = {m.milestone_id for m in result.milestones}
        if not retired <= assigned:
            audit.add("retirement", "milestones", "Cannot retire unassigned base milestones.")
        old = sequences.get(result.sequence_id)
        if old is None:
            # The parent is only a local reference environment, not a claimed output.
            external = {x.artifact_ref for m in result.milestones for x in m.inputs if x.producer_milestone_id is None}
            old = MilestoneSequence(sequence_id=result.sequence_id, objective="Local parent",
                                    rationale="Uncommitted reference environment", initial_input_refs=sorted(external))
        # Omitted base steps remain unchanged; only explicit returns/retirements replace them.
        retained = [m for m in old.milestones if m.milestone_id not in ids | retired]
        inherited_sources = {_source_key(r) for m in old.milestones if m.milestone_id in assigned for r in m.source_milestone_refs}
        allowed_sources = {_source_key(r) for r in result.source_milestone_refs} | inherited_sources
        for m in result.milestones:
            key = ("milestone", m.milestone_id, result.sequence_id)
            if original.objects.get(key) is not None and m.milestone_id not in assigned:
                audit.add("write_authorization", "milestones", "Returned an unassigned base milestone.")
            if m.milestone_id not in assigned and key not in selected and key not in inherited and not _namespace(m.milestone_id, context.id_namespace):
                audit.add("new_id_namespace", "milestones", "New milestone ID is outside id_namespace.")
            if not {_source_key(r) for r in m.source_milestone_refs} <= allowed_sources:
                audit.add("local_source_scope", "milestones", "Milestone lineage exceeds this local request's scope.")
        sequences[result.sequence_id] = old.model_copy(update={"milestones": [*retained, *result.milestones]})
    else:
        assigned, retired = set(result.base_sequence_ids), set(result.retired_base_sequence_ids)
        audit.unique(result.retired_base_sequence_ids, "retired_base_sequence_ids")
        audit.unique([s.sequence_id for s in result.sequences], "sequences")
        ids = {s.sequence_id for s in result.sequences}
        if not retired <= assigned:
            audit.add("retirement", "sequences", "Cannot retire unassigned base sequences.")
        if retired & ids:
            audit.add("retirement", "sequences", "Returned sequences cannot also be retired.")
        inherited_sources = {_source_key(r) for s in base.sequences if s.sequence_id in assigned for r in s.source_sequence_refs}
        allowed_sources = {_source_key(r) for r in result.source_sequence_refs} | inherited_sources
        for sid in retired:
            sequences.pop(sid, None)
        for sequence in result.sequences:
            sid = sequence.sequence_id
            if sid in sequences and sid not in assigned:
                audit.add("write_authorization", "sequences", "Returned an unassigned base sequence.")
            key = ("sequence", sid, None)
            if sid not in assigned and key not in selected and key not in inherited and sid not in context.routing.request.sequence_bindings and not _namespace(sid, context.id_namespace):
                audit.add("new_id_namespace", "sequences", "New sequence ID is outside id_namespace.")
            if not {_source_key(r) for r in sequence.source_sequence_refs} <= allowed_sources:
                audit.add("local_source_scope", "sequences", "Sequence lineage exceeds the local source scope.")
            audit.unique([m.milestone_id for m in sequence.milestones], "sequences.milestones")
            for m in sequence.milestones:
                key = ("milestone", m.milestone_id, sid)
                if not {(r.report_id, r.sequence_id, None) for r in m.source_milestone_refs} <= allowed_sources:
                    audit.add("local_source_scope", "sequences.milestones", "Milestone lineage exceeds the sequence request's source scope.")
                if key not in original.objects and key not in selected and key not in inherited and not _namespace(m.milestone_id, context.id_namespace):
                    audit.add("new_id_namespace", "sequences.milestones", "New milestone ID is outside id_namespace.")
            sequences[sid] = sequence
    updates["sequences"] = list(sequences.values())
    return _View(base.model_copy(update=updates), audit), set(returned)


def _followup_disposition(followup: Any, view: _View, *, sources: Mapping[str, Any]) -> bool:
    """Check nonempty issue references, never generated wording or disposition labels."""
    data = _data(followup)
    if not isinstance(data, Mapping):
        return False
    refs = data.get("related_issue_refs")
    action = data.get("required_action")
    if not isinstance(refs, list) or not isinstance(action, str) or not action.strip():
        return False
    issues = {i.issue_id for i in view.plan.issue_resolutions
              if i.issue_id.strip() and i.finding.strip()}
    for source in sources.values():
        definitions = source.get("plan", source.get("definitions", {}))
        for issue in definitions.get("issue_resolutions", []):
            if (isinstance(issue, Mapping) and isinstance(issue.get("issue_id"), str)
                    and isinstance(issue.get("finding"), str) and issue["finding"].strip()):
                issues.add(issue["issue_id"])
    return all(isinstance(ref, str) and bool(ref.strip()) and ref in issues for ref in refs)


def _disposition_sources(
    context: ValidationContext,
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """Index supplied attempt bodies by ID, including rejected historical versions."""
    candidates = {r.request_id: _data(r) for r in context.routing.request.available_results}
    revision = context.revision_context
    if revision is not None:
        for record in [*revision.history, revision.latest]:
            old = (revision.latest_result if record.worker_request_id == revision.latest.worker_request_id
                   else revision.history_results.get(record.worker_request_id))
            if old is not None:
                candidates[record.worker_request_id] = _data(old)
            elif record.result_ref.ref in context.revision_documents:
                # The revision validator already bound these bytes to this attempt.
                candidates[record.worker_request_id] = json.loads(context.revision_documents[record.result_ref.ref])
    stale_feedback: dict[str, list[str]] = {}
    for feedback in context.routing.request.feedback:
        raw = feedback.details.get("result")
        if feedback.source != "stale_result" or not isinstance(raw, Mapping):
            continue
        identity = raw.get("request_id")
        if (not isinstance(identity, str) or not identity.strip()
                or raw.get("input_id") != context.triage_context.input_id
                or feedback.details.get("request_id", identity) != identity):
            raise ValueError("Stale candidate feedback has an invalid input/request reference.")
        candidates.setdefault(identity, dict(raw))
        if not feedback.resolved:
            stale_feedback.setdefault(identity, []).append(feedback.feedback_id)
    return candidates, stale_feedback


def _integration(result: Any, context: ValidationContext, view: _View, audit: _Audit) -> None:
    """Validate references in the new result without requiring historical content preservation."""
    candidates, stale_feedback = _disposition_sources(context)
    available = {r.request_id for r in context.routing.request.available_results}
    returned = (set(view.objects) if isinstance(result, ReproducibilityAnalysis)
                else set(_objects_from_result(result)))
    for index, followup in enumerate(getattr(result, "followups", ())):
        path = f"followups[{index}].related_issue_refs"
        audit.unique(followup.related_issue_refs, path)
        if not _followup_disposition(followup, view, sources=candidates):
            audit.add("followup_reference", path,
                      "Issue references must be nonempty and exist in supplied attempts or current definitions.")
    dispositions = result.candidate_dispositions
    audit.unique([d.request_id for d in dispositions], "candidate_dispositions.request_id")
    for index, disposition in enumerate(dispositions):
        path = f"candidate_dispositions[{index}]"
        identity = disposition.request_id
        if not identity.strip() or not candidates.get(identity):
            audit.add("candidate_disposition_source", path,
                      "request_id must be nonempty and identify a supplied historical attempt.")
            continue
        audit.unique([_object_key(ref) for ref in disposition.replacement_refs], path + ".replacement_refs")
        for ref in disposition.replacement_refs:
            view.ref(ref, path + ".replacement_refs", audit, returned=returned)
        if disposition.action == "revise" and not disposition.replacement_refs:
            audit.add("candidate_replacement", path, "A revised candidate requires returned replacement references.")
        elif disposition.action == "discard" and disposition.replacement_refs:
            audit.add("candidate_replacement", path, "discard requires empty replacement_refs; use revise for replacements.")
        reason = f"{disposition.action}: {disposition.reason}"
        for feedback_id in stale_feedback.get(identity, ()):
            audit.resolved_feedback[feedback_id] = reason
        # Historical references do not make rejected/retired attempts available again.
        if identity in available:
            audit.superseded[identity] = reason


def _local_change_scope(result: LocalResult, context: ValidationContext, audit: _Audit) -> None:
    """before_refs cannot smuggle an unassigned upstream object into a local edit."""
    source_sequences, source_milestones = set(), set()
    if isinstance(result, MilestonePlanningResult):
        source_milestones.update(_source_key(r) for r in cast(MilestonePlanningRequest, context.worker_request).source_milestone_refs)
        if context.materials.base_plan is not None:
            for sequence in context.materials.base_plan.sequences:
                if sequence.sequence_id == result.sequence_id:
                    source_milestones.update(_source_key(r) for m in sequence.milestones
                                             if m.milestone_id in cast(MilestonePlanningRequest, context.worker_request).base_milestone_ids
                                             for r in m.source_milestone_refs)
    else:
        source_sequences.update(_source_key(r) for r in cast(SequencePlanningRequest, context.worker_request).source_sequence_refs)
        if context.materials.base_plan is not None:
            source_sequences.update(_source_key(r) for s in context.materials.base_plan.sequences
                                    if s.sequence_id in cast(SequencePlanningRequest, context.worker_request).base_sequence_ids for r in s.source_sequence_refs)
    roots, component_keys = set(), set()
    report_id = context.triage_report.report_id
    for sequence in context.triage_context.sequences:
        all_steps = (report_id, sequence.sequence_id, None) in source_sequences
        if all_steps:
            roots.add(sequence.source.result_pointer)
            if sequence.verification_source is not None:
                roots.add(sequence.verification_source.result_pointer)
            component_keys.update((r.paper_id, r.component_kind, r.component_id) for r in sequence.component_refs)
        for milestone in sequence.milestones:
            if all_steps or (report_id, sequence.sequence_id, milestone.milestone_id) in source_milestones:
                roots.add(milestone.source.result_pointer)
                if milestone.verification is not None:
                    roots.add(milestone.verification.source.result_pointer)
                component_keys.update((r.paper_id, r.component_kind, r.component_id) for r in milestone.component_refs)
    for component in context.triage_context.components:
        ref = component.component
        if (ref.paper_id, ref.component_kind, ref.component_id) in component_keys:
            roots.add(component.source.result_pointer)
    for i, change in enumerate(result.change_proposals):
        for ref in change.before_refs:
            allowed = any(ref.result_pointer == root or ref.result_pointer.startswith(root + "/") for root in roots)
            if ref.object_kind in {"plan", "sequence_group"} or not allowed:
                audit.add("local_change_scope", f"change_proposals[{i}]", "before_refs exceeds the local source selection.")


def _finish(result: Any, context: ValidationContext, view: _View, audit: _Audit) -> ValidationOutcome:
    if audit.errors:
        # A rejected candidate never becomes current state; its gaps must not be
        # installed as permanent blockers that a later valid candidate cannot clear.
        issues = tuple(ValidationIssue(message=i.message, blocks_planning=False, details=i.details)
                       for i in [*audit.errors, *audit.gaps])
        return ValidationOutcome(accepted=False, issues=issues)
    resolved = dict(audit.resolved_feedback)
    current = {(i.details["code"], i.details["path"]) for i in audit.gaps}
    referenced = set(context.routing.decision.selected_result_request_ids)
    referenced.update(d.request_id for d in result.candidate_dispositions)
    definitions = result.plan if isinstance(result, ReproducibilityAnalysis) else result.definitions
    referenced.update(ref.report_id for issue in definitions.issue_resolutions for ref in issue.source_checks)
    selected_feedback = set(context.routing.decision.feedback_ids)
    for feedback in context.routing.request.feedback:
        if feedback.resolved or feedback.feedback_id in resolved:
            continue
        details = feedback.details
        if (audit.global_call and feedback.source == "validation" and details.get("validator") == _VERSION
                and details.get("scope") == "analysis"
                and (details.get("code"), details.get("path")) not in current):
            resolved[feedback.feedback_id] = "This module rechecked the full current plan; the prior diagnostic no longer applies."
        elif (feedback.source in {"followup", "stale_result"}
              and (feedback.feedback_id in selected_feedback
                   or (isinstance(details.get("request_id"), str) and details["request_id"] in referenced))):
            # The current output handles the referenced attempt/feedback. Do not
            # compare its prose or require copying the old followup into it.
            resolved[feedback.feedback_id] = "Referenced historical feedback was handed off to the validated current result."
    blockers = any(f.blocks_planning and not f.resolved and f.feedback_id not in resolved
                   for f in context.routing.request.feedback)
    extra = None if isinstance(result, ReproducibilityAnalysis) else {
        "source_scope": [_data(r) for r in getattr(result, "source_milestone_refs", getattr(result, "source_sequence_refs", []))],
        "followups": [_data(f) for f in result.followups],
    }
    return ValidationOutcome(
        accepted=True, semantic_key=_fingerprint(view, extra),
        complete=audit.global_call and not audit.gaps and not blockers and result.coverage.status == "pass",
        issues=tuple(audit.gaps), resolved_feedback=resolved,
        superseded_results=dict(audit.superseded),
    )


def validate_local_result_semantics(result: LocalResult, context: ValidationContext) -> ValidationOutcome:
    """Validate one local candidate against its fixed request, draft and authority."""
    if not isinstance(result, (MilestonePlanningResult, SequencePlanningResult)):
        raise TypeError("Expected MilestonePlanningResult or SequencePlanningResult.")
    if not isinstance(context, ValidationContext):
        raise TypeError("Expected ValidationContext.")
    audit = _Audit(global_call=False)
    view, returned = _local_view(result, context, audit)
    checks = _Checks(context, audit, view)
    checks.common(result)
    deferred: set[Key] = set()
    for i, followup in enumerate(result.followups):
        path = f"followups[{i}]"
        if isinstance(result, SequencePlanningResult) and followup.target_scope != "workflow":
            audit.add("followup_scope", path, "Sequence results may only hand off to workflow scope.")
        for ref in followup.affected_object_refs:
            view.ref(ref, path + ".affected_object_refs", audit)
            if followup.blocks_integration:
                deferred.add(_object_key(ref))
        for ref in followup.source_object_refs:
            checks.pointer_ref(ref, path + ".source_object_refs")
    checks.definitions()
    checks.sequences(deferred_objects=deferred, returned=returned)
    checks.issues()
    checks.changes(result.change_proposals, returned=returned)
    _local_change_scope(result, context, audit)
    _integration(result, context, view, audit)
    return _finish(result, context, view, audit)


def validate_analysis_semantics(result: ReproducibilityAnalysis, context: ValidationContext) -> ValidationOutcome:
    """Validate a complete draft's references, execution graph and planning coverage."""
    if not isinstance(result, ReproducibilityAnalysis) or not isinstance(context, ValidationContext):
        raise TypeError("Expected ReproducibilityAnalysis and ValidationContext.")
    audit = _Audit(global_call=True)
    view = _View(result.plan, audit)
    known: set[Key] = set()
    if context.materials.base_plan is not None:
        known.update(_View(context.materials.base_plan, audit).objects)
    for candidate in _selected(context):
        known.update(_objects_from_result(candidate))
    known.update(validate_revision_context(context))
    for key in view.objects:
        kind, identity, _ = key
        if kind == "plan" or key in known:
            continue
        if kind == "sequence" and identity in context.routing.request.sequence_bindings:
            continue
        if not _namespace(identity, context.id_namespace):
            audit.add("new_id_namespace", view.paths[key], f"New {kind} ID is outside the finalizer namespace.")
    checks = _Checks(context, audit, view)
    checks.common(result)
    checks.definitions()
    checks.sequences()
    checks.issues()
    checks.changes(result.plan_changes)
    checks.complete_plan(result.plan_changes)
    _integration(result, context, view, audit)
    selected = set(context.routing.decision.selected_result_request_ids) | set(audit.superseded)
    if any(r.request_id not in selected for r in context.routing.request.available_results):
        audit.add("unselected_candidates", "available_results", "Finalizing would leave eligible candidates unabsorbed.", gap=True)
    return _finish(result, context, view, audit)


def validate_report_semantics(
    report: ReproducibilityReport, *, planning_complete: bool,
    feedback: Sequence[RoutingFeedback], pending_results: Sequence[PendingPlanningResult],
) -> None:
    """Check terminal state and exhaustive handoff; never certify candidate execution."""
    if planning_complete and (
        report.analysis is None or report.analysis.coverage.status != "pass" or pending_results
        or any(item.blocks_planning and not item.resolved for item in feedback)
    ):
        raise ValueError("Planning completion requires a current passing analysis and no pending planning blockers.")
    if report.status == "completed":
        if not planning_complete or report.analysis is None or report.analysis.coverage.status != "pass":
            raise ValueError("completed requires a globally complete current analysis.")
        if report.stop_reason != "completed" or report.pending_result_refs:
            raise ValueError("completed cannot retain unintegrated candidates or another stop reason.")
        if any(item.blocks_execution for item in report.deferred_items):
            raise ValueError("completed cannot retain a blocking planning handoff.")
    elif report.stop_reason == "completed":
        raise ValueError("Only completed may use stop_reason=completed.")
    if (report.status in {"failed", "cancelled"}) != (report.error is not None):
        raise ValueError("Only failed/cancelled reports must carry an error.")

    def unique(values, label):
        if len(values) != len(set(values)):
            raise ValueError(f"Duplicate {label} in report handoff.")

    unique([item.request_id for item in report.pending_result_refs], "candidate request_id")
    unique([item.item_id for item in report.deferred_items], "deferred item_id")
    unique([(item.source_kind, item.source_id) for item in report.deferred_items], "deferred source")
    unique(report.open_issue_refs, "open issue_id")
    if report.pending_result_refs != list(pending_results):
        raise ValueError("Report must preserve every pending candidate's state and original version.")
    expected_issues = ([] if report.analysis is None else
        [item.issue_id for item in report.analysis.plan.issue_resolutions if item.disposition == "open"])
    if report.open_issue_refs != expected_issues:
        raise ValueError("Report must reference every open plan issue without closing or duplicating it.")

    # Each expected source is accounted for exactly once. References bind actual
    # frozen snapshots; the stage writes them, this module performs no file IO.
    expected = {}
    # A runtime stop alone does not create unfinished planning work.
    if report.status != "completed" and not planning_complete:
        expected["planning", report.input.input_id] = (report.context_ref, "", True)
    for index, item in enumerate(feedback):
        if not item.resolved:
            expected["feedback", item.feedback_id] = (report.feedback_ref, f"/{index}", item.blocks_planning)
    for item in pending_results:
        expected["candidate", item.request_id] = (item.result_ref, "", True)
    actual = {(item.source_kind, item.source_id): item for item in report.deferred_items}
    if actual.keys() != expected.keys():
        raise ValueError("Report handoff must cover exactly the unfinished planning, feedback and candidates.")
    for key, (ref, pointer, blocks) in expected.items():
        item = actual[key]
        if (item.source_ref, item.source_pointer, item.blocks_execution) != (ref, pointer, blocks):
            raise ValueError("Deferred source/version or blocking scope differs from the retained state.")
        if item.owner_stage != "reproducibility_analysis":
            raise ValueError("Unfinished planning must retain its planning owner; execution issues belong in the plan.")


__all__ = ["validate_local_result_semantics", "validate_analysis_semantics", "validate_report_semantics"]