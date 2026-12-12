"""Build a source-preserving TriageContext from one fixed triage report.

Called by collection, this module performs deterministic projection, cataloging, and ID linking only; it does not call agents,
read/write files, apply admission rules, or modify the upstream report or inputs.

Version one retains all papers, components, execution materials, and checks within fixed scope; only explicitly selected
candidate plan bodies are included. Unselected candidates' fail/unknown/pending and original decision/deferral records remain;
their concerns are marked out_of_scope, or undetermined with a gap when attribution is unreliable.
This is conservative structural pruning; arbitrary reports are not guaranteed to fit a fixed token count.

Source pointers always retain original full-report indices. CheckResult bodies appear only in checks;
EvidenceRef is deduplicated only by complete content, retaining every occurrence location in the original report.
Do not fabricate missing verification or rewrite preparation gaps as upstream fail/unknown.

connect_triage verifies file bytes and SHA-256. Here, check the pinned identity between PreparedTriageInput and
ReproducibilityInput. Full plan semantic validation, budget and licensing material parsing,
whether gaps block calls, and plan/repair routing remain collection/validation/stage responsibilities.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
import json
import re
from typing import Any, Iterator, Literal, TypeVar

from pydantic import BaseModel

from src.contracts.models.quality_suitability_triage.common import CheckResult, EvidenceRef
from src.contracts.models.quality_suitability_triage.quality_policy import QUALITY_CHECK_PATHS
from src.contracts.models.quality_suitability_triage.suitability_policy import SUITABILITY_CHECK_PATHS
from src.contracts.models.reproducibility_analysis import context as ctx
from src.contracts.models.reproducibility_analysis.common import ComponentRef, SourceMilestoneRef
from src.contracts.models.reproducibility_analysis.input import ReproducibilityInput
from .connect_triage import PreparedTriageInput


_CONSTRUCTION = "/suitability_analysis/task_construction/sequential_milestone_candidates"
_VERIFICATION = "/suitability_analysis/task_verification"
_POLICY = "/triage_input/policy/suitability"
_EXECUTION_CATEGORIES = {"execution", "materials", "resources", "license"}
_Model = TypeVar("_Model", bound=BaseModel)
_ComponentKey = tuple[str, Literal["experiment", "evaluation"], str, str | None]


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _pointer(parent: str, key: str | int) -> str:
    return parent + "/" + str(key).replace("~", "~0").replace("/", "~1")


def _walk(value: Any, pointer: str = "") -> Iterator[tuple[str, Any]]:
    yield pointer, value
    if isinstance(value, BaseModel):
        for name in type(value).model_fields:
            yield from _walk(getattr(value, name), _pointer(pointer, name))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _walk(item, _pointer(pointer, index))


def _source(pointer: str) -> ctx.ReportRecordRef:
    return ctx.ReportRecordRef(result_pointer=pointer)


def _component_key(value: dict[str, Any]) -> _ComponentKey:
    return value["paper_id"], value["component_kind"], value["component_id"], value.get("step_id")


def _component(key: _ComponentKey) -> ComponentRef:
    return ComponentRef(paper_id=key[0], component_kind=key[1], component_id=key[2], step_id=key[3])


def _category(path: str | None) -> ctx.ConcernCategory:
    """Classify only by declared rule paths; do not infer root causes from reason text."""
    path = path or ""
    if path == "on_incomplete" or path.endswith(("coverage", "scope_alignment")) or ".min_" in path:
        return "coverage"
    if path.startswith("quality.source_reliability."):
        return "source_traceability"
    if path.startswith("suitability.execution.resource_"):
        return "resources"
    if path.startswith("suitability.execution."):
        return "execution"
    if path.startswith("suitability.materials."):
        return "materials"
    if "variant" in path:
        return "variants"
    if path.endswith("answer_isolation_feasibility"):
        return "answer_isolation"
    if path.startswith("suitability.task_verification."):
        return "verification"
    if "specification" in path or path.startswith("suitability.task_construction."):
        return "specification"
    if path.startswith(("quality.experiments.", "quality.evaluations.", "quality.paper_code_alignment.",
                        "quality.experiment_evaluation_alignments")):
        return "method_alignment"
    return "other"


@dataclass(frozen=True)
class _Address:
    owner: str
    paper_id: str | None = None
    sequence_id: str | None = None
    milestone_ids: tuple[str, ...] = ()
    components: tuple[_ComponentKey, ...] = ()
    object_ids: tuple[str, ...] = ()


class _Builder:
    def __init__(self, prepared: PreparedTriageInput, stage_input: ReproducibilityInput):
        self.prepared = prepared
        self.input = stage_input
        self.report = prepared.triage_report
        self.raw = self.report.model_dump(mode="json")
        self.nodes = dict(_walk(self.report))
        self.selected = set(stage_input.selected_source_sequence_ids)
        self.papers_in_scope = set(stage_input.scope.paper_ids)
        self.gaps: list[ctx.PreparationGap] = []
        self._gap_keys: set[str] = set()
        self._identifiers: dict[tuple[str, str], str] = {}
        self._id_counts: dict[str, int] = defaultdict(int)
        self.evidence: dict[str, ctx.EvidenceContext] = {}
        self.evidence_sources: dict[str, list[str]] = defaultdict(list)
        self.checks: dict[str, ctx.CheckContext] = {}
        self.check_paths: dict[str, str | None] = {}
        self.addresses: dict[str, _Address] = {}
        self.keep_checks: set[str] = set()
        self.component_paths: dict[tuple[str, str, str], str] = {}
        self.sequence_paths = self.index(_CONSTRUCTION, "sequence_id")
        self.known_sequences = set(self.sequence_paths)
        self._reject_duplicate_identities()
        unknown = self.selected - self.known_sequences
        if unknown:
            raise ValueError(f"Selected sequence IDs do not exist in the fixed report: {sorted(unknown)!r}")
        for p, value in self.nodes.items():
            if isinstance(value, EvidenceRef):
                evidence = value.model_dump(mode="json")
                self.evidence_sources[_canonical(evidence)].append(p)
                self.identifier("evidence", evidence)
            elif isinstance(value, CheckResult):
                self.identifier("check", p)
                self.check_paths[p] = self.rule_path(p)
                self.addresses[p] = self.address(p)
                if self.applicability(self.addresses[p])[0] == "in_scope" or self.is_problem(value):
                    self.keep_checks.add(p)

    def at(self, pointer: str) -> Any:
        value: Any = self.raw
        for part in pointer.split("/")[1:]:
            part = part.replace("~1", "/").replace("~0", "~")
            value = value[int(part)] if isinstance(value, list) else value[part]
        return value

    def identifier(self, prefix: str, value: Any) -> str:
        """Catalog keys have meaning only within the pinned context; cross-report references require upstream_triage.

        check/evidence are pre-numbered when traversing the complete original report, so changing candidate selection does not
        renumber the same original check/evidence. record/concern are numbered in deterministic construction order.
        Use complete canonical contents as internal keys without truncated-hash collisions or rewriting upstream evidence_id.
        """
        identity = prefix, _canonical(value)
        if identity not in self._identifiers:
            self._id_counts[prefix] += 1
            self._identifiers[identity] = f"{prefix}_{self._id_counts[prefix]:04d}"
        return self._identifiers[identity]

    def index(self, pointer: str, field: str) -> dict[str, list[str]]:
        result: dict[str, list[str]] = defaultdict(list)
        for i, item in enumerate(self.at(pointer)):
            result[item[field]].append(_pointer(pointer, i))
        return dict(result)

    def gap(self, kind: Literal["missing_verification", "unmatched_verification", "ambiguous_join",
                               "missing_component", "unresolved_reference", "other"],
            pointers: list[str], description: str) -> None:
        gap = ctx.PreparationGap(kind=kind, source_refs=[_source(p) for p in dict.fromkeys(pointers)],
                                 description=description)
        key = gap.model_dump_json()
        if key not in self._gap_keys:
            self._gap_keys.add(key)
            self.gaps.append(gap)

    def _reject_duplicate_identities(self) -> None:
        """Raise a preparation error if the input object cannot be uniquely identified; do not silently choose the first."""
        for key, pointers in self.sequence_paths.items():
            if len(pointers) != 1:
                raise ValueError(f"Ambiguous source sequence_id {key!r}: {pointers!r}")
        paper_ids: set[str] = set()
        for i, binding in enumerate(self.raw["quality_analyses"]):
            paper_id = binding["paper_id"]
            if paper_id in paper_ids:
                raise ValueError(f"Duplicate paper_id in quality analyses: {paper_id!r}")
            paper_ids.add(paper_id)
            component_fields: tuple[tuple[Literal["experiment", "evaluation"], str], ...] = (
                ("experiment", "experiments"), ("evaluation", "evaluations"))
            for kind, field in component_fields:
                for j, item in enumerate(binding["analysis"][field]):
                    key = paper_id, kind, item[kind + "_id"]
                    if key in self.component_paths:
                        raise ValueError(f"Duplicate component identity: {key!r}")
                    self.component_paths[key] = f"/quality_analyses/{i}/analysis/{field}/{j}"

    @staticmethod
    def is_problem(check: CheckResult) -> bool:
        return check.status in {"fail", "unknown"} or bool(check.pending_checks)

    def rule_path(self, pointer: str) -> str | None:
        if pointer.startswith("/quality_analyses/"):
            suffix = pointer.split("/analysis/", 1)[1]
            mapping, prefix = QUALITY_CHECK_PATHS, "quality."
        elif pointer.startswith("/suitability_analysis/"):
            suffix = pointer.removeprefix("/suitability_analysis/")
            mapping, prefix = SUITABILITY_CHECK_PATHS, "suitability."
        else:
            return None
        path = re.sub(r"/\d+(?=/|$)", "[*]", suffix).replace("/", ".")
        matches = [prefix + rule for rule, result in mapping.items() if result == path]
        return matches[0] if len(matches) == 1 else None

    def address(self, pointer: str) -> _Address:
        """Locate object identity using structural fields, consistent with upstream evaluator object_ids conventions."""
        parts = pointer.split("/")[1:]
        parent = pointer.rsplit("/", 1)[0]
        if parts[0] == "quality_analyses":
            binding = self.raw["quality_analyses"][int(parts[1])]
            paper_id = binding["paper_id"]
            branch = parts[3:]
            if branch[0] in {"experiments", "evaluations"}:
                kind = "experiment" if branch[0] == "experiments" else "evaluation"
                p = "/" + "/".join(parts[:5])
                item = self.at(p)
                step = self.at("/" + "/".join(parts[:7])) if len(branch) > 3 else None
                step_id = step[kind + "_step_id"] if step is not None else None
                key = (paper_id, kind, item[kind + "_id"], step_id)
                return _Address(parent, paper_id, components=(key,), object_ids=(step_id or key[2],))
            if branch[:2] == ["paper_code_alignment", "checks"]:
                item = self.at(parent)
                key = (paper_id, item["component_kind"], item["component_id"], item["step_id"])
                ids = (key[2],) if key[3] is None else (key[2], key[3])
                return _Address(parent, paper_id, components=(key,), object_ids=ids)
            if branch[0] == "experiment_evaluation_alignments":
                item = self.at(parent)
                keys: tuple[_ComponentKey, ...] = ((paper_id, "experiment", item["experiment_id"], None),
                        (paper_id, "evaluation", item["evaluation_id"], None))
                return _Address(parent, paper_id, components=keys,
                                object_ids=(item["experiment_id"], item["evaluation_id"]))
            if "datasets" in branch:
                item = self.at(parent)
                ids = (item["dataset_id"],) if item["dataset_id"] is not None else ()
                return _Address(parent, paper_id, object_ids=ids)
            return _Address(parent, paper_id, object_ids=(paper_id,))
        for prefix in (_CONSTRUCTION, _VERIFICATION):
            if pointer.startswith(prefix + "/"):
                tail = pointer[len(prefix) + 1:].split("/")
                seq = self.at(prefix + "/" + tail[0])
                sid = seq["sequence_id"]
                components = tuple(_component_key(c) for c in seq.get("component_refs", []))
                mids: tuple[str, ...] = ()
                ids = (sid,)
                if len(tail) >= 3 and tail[1] in {"milestones", "variant_probes"}:
                    item = self.at(prefix + "/" + "/".join(tail[:3]))
                    if tail[1] == "milestones":
                        mids = (item["milestone_id"],)
                        ids = mids
                        components = tuple(_component_key(c) for c in item.get("component_refs", []))
                    else:
                        mids = tuple(item["milestone_ids"])
                        ids = (item["variant_id"],)
                return _Address(parent, sequence_id=sid, milestone_ids=mids, components=components, object_ids=ids)
        return _Address(parent, object_ids=(self.input.scope.scope_id,))

    def applicability(self, address: _Address) -> tuple[Literal["in_scope", "out_of_scope", "undetermined"], str]:
        if address.sequence_id is not None:
            if address.sequence_id not in self.known_sequences:
                return "undetermined", "The source sequence ID has no construction candidate."
            if address.sequence_id not in self.selected:
                return "out_of_scope", "Unselected candidate; record remains unresolved."
            return "in_scope", "Explicitly selected source sequence."
        if address.paper_id is not None and address.paper_id not in self.papers_in_scope:
            return "out_of_scope", "The source paper ID is outside the fixed input scope."
        return "in_scope", "Paper or shared workflow record in the fixed scope."

    def evidence_refs(self, pointer: str) -> list[str]:
        result = []
        for value in self.at(pointer):
            content = _canonical(value)
            key = self.identifier("evidence", value)
            if key not in self.evidence:
                sources = self.evidence_sources.get(content)
                if not sources:
                    raise ValueError(f"Evidence has no source in the fixed report: {pointer}")
                self.evidence[key] = ctx.EvidenceContext(
                    context_evidence_id=key, evidence=value, source_refs=[_source(p) for p in sources])
            result.append(key)
        return result

    def make(self, model: type[_Model], pointer: str, **extra: Any) -> _Model:
        raw = self.at(pointer)
        data = {name: raw[name] for name in model.model_fields if name in raw}
        if "source" in model.model_fields:
            data["source"] = _source(pointer)
        if "evidence_refs" in model.model_fields:
            data["evidence_refs"] = self.evidence_refs(pointer + "/evidence")
        data.update(extra)
        return model.model_validate(data)

    def direct_checks(self, pointer: str) -> list[str]:
        return [self.identifier("check", p) for p in self.checks if p.rsplit("/", 1)[0] == pointer]

    def build_checks(self) -> None:
        for p, path in self.check_paths.items():
            if p in self.keep_checks:
                self.checks[p] = self.make(ctx.CheckContext, p, check_id=self.identifier("check", p), check_path=path)
                if path is None:
                    self.gap("unresolved_reference", [p], "No unique declared policy path maps to this CheckResult.")

    def records(self) -> tuple[list[ctx.DecisionRecordContext], list[ctx.DeferredRecordContext]]:
        decisions: list[ctx.DecisionRecordContext] = []
        deferred: list[ctx.DeferredRecordContext] = []
        self.record_addresses: dict[str, tuple[_Address, str, bool]] = {}
        items: list[tuple[str, str | None, bool]] = [
            (f"/decision_reasons/{i}", None, False) for i in range(len(self.raw["decision_reasons"]))]
        for i, decision in enumerate(self.raw["sequence_decisions"]):
            items.extend((f"/sequence_decisions/{i}/decision_reasons/{j}", decision["sequence_id"], False)
                         for j in range(len(decision["decision_reasons"])))
        items.extend((f"/deferred_checks/{i}", None, True) for i in range(len(self.raw["deferred_checks"])))
        for p, sequence_id, is_deferred in items:
            record = self.at(p)
            path = record["check_path" if is_deferred else "policy_path"]
            matches = [cp for cp, rule in self.check_paths.items()
                       if rule == path and self.addresses[cp].paper_id == record["paper_id"]
                       and self.addresses[cp].object_ids == tuple(record["object_ids"])
                       and (sequence_id is None or self.addresses[cp].sequence_id == sequence_id)
                       and (not is_deferred or self.at(cp)["status"] == "unknown")]
            uncertain = False
            shared_address: _Address | None = None
            if is_deferred and record["scope_id"] != self.input.scope.scope_id:
                matches = []
                uncertain = True
                self.gap("unresolved_reference", [p], "Deferred record scope_id differs from the fixed input scope.")
            if len(matches) > 1:
                # DecisionReason identifies a rule/object, not one assertion.
                # Several paper-code checks can legitimately share that address.
                # Preserve the whole bounded group; do not choose a cause by
                # status or free-form reason text. Different component kinds,
                # steps or sequence namespaces must still remain ambiguous.
                addresses = {replace(self.addresses[cp], owner="") for cp in matches}
                if not is_deferred and len(addresses) == 1:
                    shared_address = replace(next(iter(addresses)), owner=p)
                else:
                    self.gap("ambiguous_join", [p, *matches], "Record matches multiple checks; no unique link is asserted.")
                    matches = []
                    uncertain = True
            elif not matches and is_deferred:
                self.gap("unresolved_reference", [p], "No unique original check matches this record's rule and object identity.")
                uncertain = True
            self.keep_checks.update(matches)
            refs = [self.identifier("check", cp) for cp in matches]
            key = self.identifier("deferred" if is_deferred else "decision", p)
            address = shared_address or (self.addresses[matches[0]] if matches else _Address(
                p.rsplit("/", 1)[0], record["paper_id"], sequence_id, object_ids=tuple(record["object_ids"])))
            self.record_addresses[key] = address, path, uncertain
            if is_deferred:
                deferred.append(ctx.DeferredRecordContext(record_id=key, source=_source(p),
                                                          deferred=record, check_refs=refs))
            else:
                decisions.append(ctx.DecisionRecordContext(record_id=key, source=_source(p),
                                                          sequence_id=sequence_id, reason=record, check_refs=refs))
        return decisions, deferred

    def papers_and_components(self) -> tuple[list[ctx.PaperContext], list[ctx.ComponentContext]]:
        papers: list[ctx.PaperContext] = []
        components: list[ctx.ComponentContext] = []
        found: set[str] = set()
        for i, binding in enumerate(self.raw["quality_analyses"]):
            pid = binding["paper_id"]
            if pid not in self.papers_in_scope:
                continue
            found.add(pid)
            p = f"/quality_analyses/{i}"
            a = p + "/analysis"
            reliability = a + "/source_reliability"
            trace = reliability + "/source_traceability"
            datasets = [self.make(ctx.DatasetContext, f"{trace}/datasets/{j}",
                                  check_refs=self.direct_checks(f"{trace}/datasets/{j}"))
                        for j in range(len(self.at(trace + "/datasets")))]
            papers.append(ctx.PaperContext(
                source=_source(p), paper_id=pid, paper=self.at(trace + "/paper"),
                assessment_scope=self.at(a + "/assessment_scope"),
                implementation_origin=self.at(reliability + "/implementation_origin"), datasets=datasets,
                check_refs=self.direct_checks(reliability) + self.direct_checks(trace)
                           + self.direct_checks(a + "/paper_code_alignment") + self.direct_checks(a)))
            component_fields: tuple[tuple[Literal["experiment", "evaluation"], str], ...] = (
                ("experiment", "experiments"), ("evaluation", "evaluations"))
            for kind, field in component_fields:
                for j in range(len(self.at(a + "/" + field))):
                    components.append(self.component_context(pid, kind, f"{a}/{field}/{j}", a))
        for pid in self.input.scope.paper_ids:
            if pid not in found:
                self.gap("missing_component", ["/quality_analyses", "/triage_input/scope/paper_ids"],
                         f"No quality analysis is available for selected paper_id={pid!r}.")
        return papers, components

    def component_context(self, pid: str, kind: Literal["experiment", "evaluation"], p: str, analysis: str) -> ctx.ComponentContext:
        item = self.at(p)
        cid = item[kind + "_id"]
        experiment_refs = [_component((pid, "experiment", eid, None))
                           for eid in item.get("experiment_ids", [])]
        for ref in experiment_refs:
            if (pid, "experiment", ref.component_id) not in self.component_paths:
                self.gap("missing_component", [p], f"Unresolved evaluation experiment_id={ref.component_id!r}.")
        steps = []
        for i, step in enumerate(item[kind + "_method"]):
            sp = f"{p}/{kind}_method/{i}"
            linked = []
            for step_id in step.get("experiment_step_ids", []):
                matches: list[_ComponentKey] = []
                for eid in item.get("experiment_ids", []):
                    ep = self.component_paths.get((pid, "experiment", eid))
                    if ep is not None:
                        matches.extend((pid, "experiment", eid, step_id)
                                       for es in self.at(ep + "/experiment_method") if es["experiment_step_id"] == step_id)
                if len(matches) == 1:
                    linked.append(_component(matches[0]))
                else:
                    self.gap("ambiguous_join" if matches else "unresolved_reference", [sp],
                             f"Evaluation experiment_step_id={step_id!r} has {len(matches)} matches in its declared experiments.")
            steps.append(self.make(
                ctx.ComponentStepContext, sp, step_id=step[kind + "_step_id"], experiment_step_refs=linked,
                inputs=step[kind + "_inputs"], state_action_pairs=step[kind + "_state_action_pairs"],
                assumptions=step[kind + "_assumptions"], check_refs=self.direct_checks(sp)))
        alignments = []
        for i, check in enumerate(self.at(analysis + "/paper_code_alignment/checks")):
            if (check["component_kind"], check["component_id"]) != (kind, cid):
                continue
            ap = f"{analysis}/paper_code_alignment/checks/{i}"
            alignments.append(self.make(
                ctx.PaperCodeContext, ap, paper_evidence_refs=self.evidence_refs(ap + "/paper_evidence"),
                code_evidence_refs=self.evidence_refs(ap + "/code_evidence"),
                check_ref=self.identifier("check", ap + "/assessment")))
        inconsistencies = []
        for i, inconsistency in enumerate(item["inconsistent_" + kind + "_steps"]):
            ip = f"{p}/inconsistent_{kind}_steps/{i}"
            inconsistencies.append(self.make(
                ctx.InconsistencyContext, ip, check_name=inconsistency.get("check_name"),
                left=self.make(ctx.StatementContext, ip + "/left"),
                right=self.make(ctx.StatementContext, ip + "/right")))
        checks = self.direct_checks(p)
        for i, alignment in enumerate(self.at(analysis + "/experiment_evaluation_alignments")):
            if alignment[kind + "_id"] == cid:
                checks.extend(self.direct_checks(f"{analysis}/experiment_evaluation_alignments/{i}"))
        return self.make(ctx.ComponentContext, p, component=_component((pid, kind, cid, None)),
                         experiment_refs=experiment_refs, steps=steps, paper_code_alignment=alignments,
                         inconsistencies=inconsistencies, check_refs=checks, concern_refs=[])

    def one_join(self, pointers: list[str], parent: str, missing_kind: Literal["missing_verification", "other"], label: str) -> str | None:
        if len(pointers) == 1:
            return pointers[0]
        self.gap("ambiguous_join" if pointers else missing_kind, pointers or [parent],
                 f"Expected one {label}; found {len(pointers)}. No substitute is constructed.")
        return None

    def sequences(self) -> list[ctx.SequenceContext]:
        result = []
        verifications = self.index(_VERIFICATION, "sequence_id")
        decisions = self.index("/sequence_decisions", "sequence_id")
        for sid, pointers in verifications.items():
            if sid not in self.known_sequences:
                self.gap("unmatched_verification", pointers, f"Verification sequence_id={sid!r} has no construction candidate.")
        for sid, pointers in decisions.items():
            if sid not in self.known_sequences:
                self.gap("unresolved_reference", pointers, f"Decision sequence_id={sid!r} has no construction candidate.")
        for sid, pointers in self.sequence_paths.items():
            if sid not in self.selected:
                continue
            p = pointers[0]
            raw = self.at(p)
            vp = self.one_join(verifications.get(sid, []), p, "missing_verification", f"verification for {sid!r}")
            dp = self.one_join(decisions.get(sid, []), p, "other", f"sequence decision for {sid!r}")
            milestone_paths = self.index(p + "/milestones", "milestone_id")
            for mid, mps in milestone_paths.items():
                if len(mps) != 1:
                    raise ValueError(f"Ambiguous milestone_id={mid!r} within sequence_id={sid!r}.")
            vm = self.index(vp + "/milestones", "milestone_id") if vp else {}
            for mid, mps in vm.items():
                if mid not in milestone_paths:
                    self.gap("unmatched_verification", mps, f"Verification milestone_id={mid!r} is absent from sequence_id={sid!r}.")
            milestones = []
            for mid, mps in milestone_paths.items():
                mp = mps[0]
                mvp = self.one_join(vm.get(mid, []), mp, "missing_verification", f"verification for {sid!r}/{mid!r}") if vp else None
                verification = None
                if mvp is not None:
                    verification = self.make(ctx.VerificationContext, mvp, check_refs=self.direct_checks(mvp),
                        oracle_candidates=[self.make(ctx.OracleContext, f"{mvp}/oracle_candidates/{i}")
                                           for i in range(len(self.at(mvp + "/oracle_candidates")))])
                milestones.append(self.make(
                    ctx.MilestoneContext, mp,
                    inputs=[self.make(ctx.MilestoneInputContext, f"{mp}/inputs/{i}") for i in range(len(self.at(mp + "/inputs")))],
                    expected_outputs=[self.make(ctx.TaskArtifactContext, f"{mp}/expected_outputs/{i}")
                                      for i in range(len(self.at(mp + "/expected_outputs")))],
                    verification=verification, check_refs=self.direct_checks(mp), concern_refs=[]))
            variants = [self.make(ctx.VariantContext, f"{p}/variant_probes/{i}",
                                 feasibility_check_ref=self.identifier("check", f"{p}/variant_probes/{i}/feasibility"))
                        for i in range(len(raw["variant_probes"]))]
            sequence = self.make(
                ctx.SequenceContext, p, milestones=milestones, variant_probes=variants,
                verification_source=_source(vp) if vp else None,
                protected_artifacts=self.at(vp + "/protected_artifacts") if vp else [],
                randomness_controls=self.at(vp + "/randomness_controls") if vp else [],
                decision_source=_source(dp) if dp else None,
                upstream_decision=self.at(dp + "/decision") if dp else None,
                check_refs=self.direct_checks(p) + (self.direct_checks(vp) if vp else []), concern_refs=[])
            self.sequence_references(sequence)
            result.append(sequence)
        return result

    def sequence_references(self, sequence: ctx.SequenceContext) -> None:
        """Check dependencies that must resolve after projection; validators still check full DAG/acceptance semantics."""
        milestones = {m.milestone_id: m for m in sequence.milestones}

        def artifact(mid: str, aid: str, p: str) -> None:
            m = milestones.get(mid)
            count = sum(o.artifact_id == aid for o in m.expected_outputs) if m else 0
            if count != 1:
                self.gap("ambiguous_join" if count > 1 else "unresolved_reference", [p],
                         f"Artifact reference {sequence.sequence_id!r}/{mid!r}/{aid!r} has {count} matches.")

        for m in sequence.milestones:
            p = m.source.result_pointer
            for mid in m.depends_on:
                if mid not in milestones:
                    self.gap("unresolved_reference", [p], f"Missing milestone dependency {sequence.sequence_id!r}/{mid!r}.")
            for item in m.inputs:
                if item.upstream_output is not None:
                    artifact(item.upstream_output.milestone_id, item.upstream_output.artifact_id, item.source.result_pointer)
            if m.verification is not None:
                for aid in m.verification.target_artifact_ids:
                    artifact(m.milestone_id, aid, m.verification.source.result_pointer)
        for output in sequence.final_outputs:
            artifact(output.milestone_id, output.artifact_id, sequence.source.result_pointer)
        for variant in sequence.variant_probes:
            for mid in variant.milestone_ids:
                if mid not in milestones:
                    self.gap("unresolved_reference", [variant.source.result_pointer], f"Variant references missing milestone {mid!r}.")

    def execution(self) -> ctx.ExecutionContext:
        p = "/suitability_analysis/execution"
        m = "/suitability_analysis/materials"
        return ctx.ExecutionContext(
            requirements=[self.make(ctx.ExecutionRequirementContext, f"{p}/requirements/{i}")
                          for i in range(len(self.at(p + "/requirements")))],
            materials=[self.make(ctx.MaterialRequirementContext, f"{m}/requirements/{i}")
                       for i in range(len(self.at(m + "/requirements")))],
            resource_estimates=[self.make(ctx.ResourceEstimateContext, f"{p}/resource_estimates/{i}")
                                for i in range(len(self.at(p + "/resource_estimates")))],
            check_refs=self.direct_checks(p) + self.direct_checks(m) + self.direct_checks("/suitability_analysis"),
            concern_refs=[])

    def requirements(self) -> ctx.PlanningRequirementsContext:
        policy = self.at(_POLICY)
        construction = policy["task_construction"]
        return ctx.PlanningRequirementsContext(
            source=_source(_POLICY), allowed_grading_modes=policy["task_verification"]["milestones"]["allowed_grading_modes"],
            min_milestones=construction["min_milestones"], allowed_variant_axes=construction["variants"]["allowed_axes"],
            variants_required=construction["variant_potential"]["required"],
            min_feasible_variants=construction["variants"]["min_feasible_variants"])

    def concerns(self, decisions: list[ctx.DecisionRecordContext],
                 deferred: list[ctx.DeferredRecordContext]) -> list[ctx.ConcernContext]:
        groups: dict[str, ctx.ConcernContext] = {}

        def add(address: _Address, path: str | None, field: str, record_id: str, uncertain: bool = False) -> None:
            applicability, reason = self.applicability(address)
            if uncertain:
                applicability, reason = "undetermined", "The original record could not be uniquely linked; no scope is inferred."
            category = _category(path)
            key = _canonical([address.owner, address.paper_id, address.sequence_id, address.milestone_ids,
                              address.components, address.object_ids, category, applicability])
            if key not in groups:
                groups[key] = ctx.ConcernContext(
                    concern_id=self.identifier("concern", key), category=category, title=f"{category} observations",
                    grouping_basis=f"owner={address.owner}; object_ids={list(address.object_ids)!r}; category={category}",
                    applicability=applicability, applicability_reason=reason,
                    component_refs=[_component(k) for k in dict.fromkeys(address.components)],
                    sequence_ids=[address.sequence_id] if address.sequence_id is not None else [],
                    milestone_refs=[SourceMilestoneRef(report_id=self.report.report_id, sequence_id=address.sequence_id,
                                                       milestone_id=mid) for mid in address.milestone_ids]
                                    if address.sequence_id is not None else [],
                    check_refs=[], decision_record_refs=[], deferred_record_refs=[])
            refs = getattr(groups[key], field)
            if record_id not in refs:
                refs.append(record_id)

        for p, check in self.checks.items():
            if self.is_problem(self.nodes[p]):
                add(self.addresses[p], check.check_path, "check_refs", check.check_id)
        for records, field in ((decisions, "decision_record_refs"), (deferred, "deferred_record_refs")):
            for record in records:
                address, path, uncertain = self.record_addresses[record.record_id]
                add(address, path, field, record.record_id, uncertain)
        return list(groups.values())

    def reference_gaps(self, papers: list[ctx.PaperContext], components: list[ctx.ComponentContext],
                       sequences: list[ctx.SequenceContext]) -> None:
        retained = [p.source.result_pointer for p in papers]
        retained += [s.source.result_pointer for s in sequences]
        retained += ["/suitability_analysis/execution", "/suitability_analysis/materials"]
        component_index = {_component_key(c.component.model_dump())[:3]: c for c in components}
        for p in self.checks:
            address = self.addresses[p]
            if self.applicability(address)[0] != "in_scope":
                continue
            for key in address.components:
                component = component_index.get(key[:3])
                if component is None:
                    self.gap("missing_component", [p], f"Check refers to an absent component: {key[:3]!r}.")
                elif key[3] is not None and sum(s.step_id == key[3] for s in component.steps) != 1:
                    self.gap("unresolved_reference", [p], f"Check refers to a missing or ambiguous component step: {key!r}.")
        for p, item in self.nodes.items():
            if not isinstance(item, ComponentRef) or not any(p.startswith(root + "/") for root in retained):
                continue
            key = (item.paper_id, item.component_kind, item.component_id)
            component = component_index.get(key)
            if component is None:
                self.gap("missing_component", [p], f"Referenced component is absent from the fixed scope: {key!r}.")
            elif item.step_id is not None:
                count = sum(s.step_id == item.step_id for s in component.steps)
                if count != 1:
                    self.gap("ambiguous_join" if count > 1 else "unresolved_reference", [p],
                             f"Referenced component step {key!r}/{item.step_id!r} has {count} matches.")
        for c in components:
            step_ids = {s.step_id for s in c.steps}
            for a in c.paper_code_alignment:
                if a.step_id is not None and a.step_id not in step_ids:
                    self.gap("unresolved_reference", [a.source.result_pointer], f"Alignment step_id={a.step_id!r} is absent from its component.")
            for record in c.inconsistencies:
                for side in (record.left, record.right):
                    if side.step_id not in step_ids:
                        self.gap("unresolved_reference", [side.source.result_pointer], f"Inconsistency step_id={side.step_id!r} is absent from its component.")

    @staticmethod
    def attach_concerns(components: list[ctx.ComponentContext], sequences: list[ctx.SequenceContext],
                        execution: ctx.ExecutionContext, concerns: list[ctx.ConcernContext]) -> None:
        def keys(refs: list[ComponentRef]) -> set[tuple[str, str, str]]:
            return {(r.paper_id, r.component_kind, r.component_id) for r in refs}

        for concern in concerns:
            if concern.applicability == "out_of_scope":
                continue
            ckeys = keys(concern.component_refs)
            for component in components:
                if ckeys & keys([component.component]):
                    component.concern_refs.append(concern.concern_id)
            for sequence in sequences:
                related_components = keys(sequence.component_refs)
                for milestone in sequence.milestones:
                    related_components |= keys(milestone.component_refs)
                shared = concern.applicability == "in_scope" and not concern.sequence_ids and not ckeys
                related = (sequence.sequence_id in concern.sequence_ids if concern.sequence_ids
                           else bool(ckeys & related_components) or shared)
                if related:
                    sequence.concern_refs.append(concern.concern_id)
                for milestone in sequence.milestones:
                    targeted = any(r.sequence_id == sequence.sequence_id and r.milestone_id == milestone.milestone_id
                                   for r in concern.milestone_refs)
                    if targeted or (not concern.sequence_ids and ckeys & keys(milestone.component_refs)):
                        milestone.concern_refs.append(concern.concern_id)
            if concern.category in _EXECUTION_CATEGORIES or (
                    concern.category == "coverage" and concern.applicability == "in_scope"
                    and not concern.sequence_ids and not ckeys):
                execution.concern_refs.append(concern.concern_id)

    def build(self) -> ctx.TriageContext:
        decisions, deferred = self.records()
        self.build_checks()
        papers, components = self.papers_and_components()
        sequences = self.sequences()
        execution = self.execution()
        requirements = self.requirements()
        concerns = self.concerns(decisions, deferred)
        self.reference_gaps(papers, components, sequences)
        self.attach_concerns(components, sequences, execution, concerns)
        return ctx.TriageContext(
            input_id=self.input.input_id, upstream_triage=self.input.upstream_triage.model_copy(deep=True),
            papers=papers, components=components, sequences=sequences, checks=list(self.checks.values()),
            decision_records=decisions, deferred_records=deferred, concerns=concerns, execution=execution,
            planning_requirements=requirements, evidence=list(self.evidence.values()), preparation_gaps=self.gaps)


def build_triage_context(
    prepared: PreparedTriageInput,
    *,
    reproducibility_input: ReproducibilityInput,
) -> ctx.TriageContext:
    """Project the connector's pinned report into an independent context for this analysis.

    collection first assembles ReproducibilityInput and passes the same PreparedTriageInput
    to this function; input scope/source/commit/snapshot must retain the original report's values.
    execution_constraints and budget_profile are fixed for this round and need not equal
    the upstream policy; collection resolves them and checks applicability.

    Original report decision=reject returns normally, preserving the decision for router repair planning.
    selected_source_sequence_ids=[] returns sequences=[] while retaining fixed-scope
    papers, components, execution materials, original issues, and records for a new scope-based plan.
    Output selected candidates in original report order, fully retaining milestones, dependencies, and variants.

    Raise ValueError for pinned identity conflicts, nonexistent/duplicate selections, or unnameable base objects.
    Missing/ambiguous verification and unresolved references go to preparation_gaps; the upper layer decides whether they block
    agent calls. This function does not perform full upstream or final-plan semantic validation.
    Identical inputs produce repeatable results; no input models are modified and returned mutable submodels are not shared.
    """
    if not isinstance(prepared, PreparedTriageInput):
        raise TypeError("prepared must be a PreparedTriageInput.")
    if not isinstance(reproducibility_input, ReproducibilityInput):
        raise TypeError("reproducibility_input must be a ReproducibilityInput.")
    report = prepared.triage_report
    upstream = prepared.upstream_triage
    if reproducibility_input.upstream_triage != upstream:
        raise ValueError("ReproducibilityInput.upstream_triage differs from the connector's fixed reference.")
    if (report.report_id, report.decision) != (upstream.report_id, upstream.decision):
        raise ValueError("Prepared report identity/decision differs from its fixed reference.")
    for name in ("source_id", "commit_sha", "snapshot_ref", "scope"):
        if getattr(reproducibility_input, name) != getattr(report.triage_input, name):
            raise ValueError(f"ReproducibilityInput.{name} differs from the fixed triage input.")
    if report.suitability_analysis.scope_id != reproducibility_input.scope.scope_id:
        raise ValueError("SuitabilityAnalysis.scope_id differs from the fixed input scope.")
    selected = reproducibility_input.selected_source_sequence_ids
    if len(selected) != len(set(selected)):
        raise ValueError("selected_source_sequence_ids must not contain duplicates.")
    return _Builder(prepared, reproducibility_input).build()


__all__ = ["build_triage_context"]