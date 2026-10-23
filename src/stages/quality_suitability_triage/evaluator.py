"""Deterministic policy evaluation for one workflow-scope triage.


输入为已经完成结构及 analysis 语义校验的对象，以及 stage 解析的固定预算。
本模块不调用 LLM、不读写文件、不重跑上游筛选、不修改分析、不组装 report。

准入依据是实际 CheckRule 及 policy 参数，与现有 report validator 一致：
每一层 reject > review > allow；候选分别判断，失败备选不直接否决其他备选。
当前 contract 没有 borderline/defer 决定枚举；defer 表示保留 unknown 并
生成 DeferredCheck。TriagePolicy 中关于另一种顶层聚合的注释尚未形成
对应字段/validator，不能用该注释覆盖显式 CheckRule.on_fail/on_unknown。

预算使用下面的纯 Python ResolvedBudget / ResourceLimit 适配，不增加 JSON
contract、不规定 budgets.yaml 布局。stage 将 collection.budget_profile 中
已经解析的阶段、资源和单位归一化后传入；不提供默认阈值或无限预算。
每个 limit 是一个阶段内整个选定 scope 的上限，不是跨阶段总和。

调用与 validation/run.py 的 TriageEvaluator Protocol 对接：
    evaluate = functools.partial(evaluate_triage, budget=resolved_budget)
    evaluation = evaluate(
        triage_input=prepared.triage_input,
        quality_analyses=quality_analyses,
        suitability_analysis=suitability_analysis,
    )
stage 随后使用五个返回字段组装 TriageReport；report_id、created_at 和
根级 reason_summary 由 stage 提供。evaluate 可注入最终报告的校验入口。

确定性检查的边界：自然语言范围、硬件可比性及变体是否语义重复仍依赖
有证据的分析。变体计数只合并同一目标上规范化文本相同的 proposed_change；
不能保证识别所有改写。代码不通过关键词重新判断 GPU、物理实验或许可。
"""

from __future__ import annotations

import math
import unicodedata
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar, cast

from pydantic import BaseModel

from src.contracts.models.quality_suitability_triage.ALE_suitability import (
    ExecutionPhase,
    SequentialMilestonesCandidate,
    SuitabilityAnalysis,
    TaskVerificationPotential,
)
from src.contracts.models.quality_suitability_triage.common import (
    BlockingAction,
    CheckResult,
    CheckRule,
    DeferredCheck,
    TriageDecision,
)
from src.contracts.models.quality_suitability_triage.quality_policy import (
    QUALITY_CHECK_PATHS,
)
from src.contracts.models.quality_suitability_triage.report import (
    DecisionReason,
    PaperQualityAnalysis,
    SequenceDecision,
)
from src.contracts.models.quality_suitability_triage.suitability_policy import (
    SUITABILITY_CHECK_PATHS,
)
from src.contracts.models.quality_suitability_triage.triage import TriageInput
from src.contracts.validation.quality_suitability_triage.common import (
    TriageSemanticError,
)


ResourceName = Literal["cpu_cores", "memory", "disk", "wall_time"]
_RESOURCE_UNITS = {
    "cpu_cores": "cores", "memory": "GiB", "disk": "GiB", "wall_time": "seconds",
}


@dataclass(frozen=True)
class ResourceLimit:
    """一个阶段的 scope 总量/峰值上限；单位须与 ResourceEstimate 一致。

    cpu_cores: cores；memory/disk: GiB；wall_time: seconds。
    stage 负责将配置单位归一化，并确认估计和预算的硬件及适用范围可比较。
    不支持在这里把不同阶段的内存峰值相加，或无依据地换算硬件运行时间。
    """

    phase: ExecutionPhase
    resource: ResourceName
    unit: str
    maximum: float

    def __post_init__(self) -> None:
        if self.phase not in {"setup", "experiment", "grading"}:
            raise ValueError(f"Unknown budget phase: {self.phase!r}")
        if self.resource not in _RESOURCE_UNITS or self.unit != _RESOURCE_UNITS[self.resource]:
            raise ValueError(f"Invalid budget resource/unit: {self.resource!r}/{self.unit!r}")
        if (isinstance(self.maximum, bool) or not isinstance(self.maximum, (int, float))
                or not math.isfinite(self.maximum) or self.maximum < 0):
            raise ValueError("A budget maximum must be a finite, non-negative number.")


@dataclass(frozen=True)
class ResolvedBudget:
    """对应实际固定版本预算的运行时适配值；不是新的模型输出。

    profile_ref 必须等于 TriageInput.policy.budget_profile_ref。
    limits 覆盖该 profile 声明需要评估的阶段/资源；配置适用范围由 stage 选择。
    同一 phase/resource 只允许一个上限；不根据空配置推断无限额度。
    """

    profile_ref: str
    limits: tuple[ResourceLimit, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.profile_ref, str) or not self.profile_ref.strip():
            raise ValueError("ResolvedBudget.profile_ref must be non-empty.")
        object.__setattr__(self, "limits", tuple(self.limits))
        if not self.limits or not all(isinstance(item, ResourceLimit) for item in self.limits):
            raise ValueError("ResolvedBudget requires non-empty ResourceLimit records.")
        keys = [(item.phase, item.resource) for item in self.limits]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate phase/resource in resolved budget.")


@dataclass(frozen=True)
class TriageEvaluationResult:
    """实现 validation.report.TriageEvaluation 的五字段接口。"""

    sequence_decisions: tuple[SequenceDecision, ...]
    viable_sequence_ids: tuple[str, ...]
    decision: TriageDecision
    decision_reasons: tuple[DecisionReason, ...]
    deferred_checks: tuple[DeferredCheck, ...]


@dataclass(frozen=True)
class _Target:
    path: str
    rule: CheckRule
    check: CheckResult
    paper_id: str | None
    sequence_id: str | None
    object_ids: tuple[str, ...]


def _field(root: BaseModel, path: str) -> Any:
    value: object = root
    for name in path.split("."):
        if not isinstance(value, BaseModel) or name not in type(value).model_fields:
            raise TypeError(f"Invalid declared contract mapping: {path!r}")
        value = getattr(value, name)
    return value


def _expand(root: BaseModel, path: str) -> Iterator[tuple[CheckResult, tuple[BaseModel, ...]]]:
    """只展开代码中声明的映射，不执行输入中的字符串。"""
    states = [(root, ())]
    for token in path.split("."):
        repeated = token.endswith("[*]")
        name = token[:-3] if repeated else token
        next_states = []
        for value, owners in states:
            child = _field(value, name)
            if repeated:
                next_states.extend((item, (*owners, item)) for item in child)
            else:
                next_states.append((child, owners))
        states = next_states
    for value, owners in states:
        if not isinstance(value, CheckResult):
            raise TypeError(f"Expected CheckResult at {path!r}")
        yield value, owners


def _quality_ids(path: str, owners: tuple[BaseModel, ...], paper_id: str) -> tuple[str, ...]:
    if not owners:
        return (paper_id,)
    item = owners[-1]
    if path.startswith("source_reliability.source_traceability.datasets."):
        return (getattr(item, "dataset_id"),) if getattr(item, "dataset_id") is not None else ()
    if path == "experiment_evaluation_alignments":
        return getattr(item, "experiment_id"), getattr(item, "evaluation_id")
    if path == "paper_code_alignment.checks":
        return ((getattr(item, "component_id"),) if getattr(item, "step_id") is None
                else (getattr(item, "component_id"), getattr(item, "step_id")))
    if path.startswith("experiments."):
        return (getattr(item, "experiment_step_id" if ".experiment_method." in path else "experiment_id"),)
    if path.startswith("evaluations."):
        return (getattr(item, "evaluation_step_id" if ".evaluation_method." in path else "evaluation_id"),)
    raise TypeError(f"Missing quality object-address mapping: {path!r}")


def _targets(
    triage_input: TriageInput,
    quality_analyses: Sequence[PaperQualityAnalysis],
    suitability: SuitabilityAnalysis,
) -> Iterator[_Target]:
    for binding in quality_analyses:
        for path, result_path in QUALITY_CHECK_PATHS.items():
            rule = _field(triage_input.policy.quality, path)
            if not isinstance(rule, CheckRule):
                raise TypeError(f"Expected CheckRule at quality.{path}")
            for check, owners in _expand(binding.analysis, result_path):
                yield _Target(
                    f"quality.{path}", rule, check, binding.paper_id, None,
                    _quality_ids(path, owners, binding.paper_id),
                )
    for path, result_path in SUITABILITY_CHECK_PATHS.items():
        rule = _field(triage_input.policy.suitability, path)
        if not isinstance(rule, CheckRule):
            raise TypeError(f"Expected CheckRule at suitability.{path}")
        for check, owners in _expand(suitability, result_path):
            sequence_id = getattr(owners[0], "sequence_id") if owners else None
            if not owners:
                ids = (triage_input.scope.scope_id,)
            elif path.startswith("task_construction.variants."):
                ids = (getattr(owners[-1], "variant_id"),)
            elif ".milestones." in path:
                ids = (getattr(owners[-1], "milestone_id"),)
            else:
                ids = (cast(str, sequence_id),)
            yield _Target(f"suitability.{path}", rule, check, None, sequence_id, ids)


def _decision(reasons: Sequence[DecisionReason]) -> TriageDecision:
    actions = {item.action for item in reasons}
    return "reject" if "reject" in actions else "review" if "review" in actions else "allow"


@dataclass
class _Evaluation:
    triage_input: TriageInput
    deferred: list[DeferredCheck] = field(default_factory=list)
    _deferred_keys: set[str] = field(default_factory=set)

    def reason(
        self, reasons: list[DecisionReason], path: str, text: str,
        *, ids: tuple[str, ...] = (), paper_id: str | None = None,
        action: BlockingAction | None = None,
    ) -> None:
        effective_action = self.triage_input.policy.on_incomplete if action is None else action
        if effective_action == "none":
            return
        reasons.append(DecisionReason(
            policy_path=path, paper_id=paper_id, object_ids=list(ids),
            action=effective_action,
            reason=text,
        ))

    def apply(self, target: _Target, reasons: list[DecisionReason], *, observations_only: bool = False) -> None:
        rule, check = target.rule, target.check
        if not target.object_ids:
            # 未登记数据材料由质量范围检查统一记录，不编造 dataset_id。
            return
        if check.status == "unknown" and rule.on_unknown == "defer":
            # 延期是交接记录；非必查项也应保留明确配置的后续核验。
            if rule.defer_to is None or not check.pending_checks:
                raise TriageSemanticError([f"{target.path}: defer requires a stage and explicit pending checks"])
            record = DeferredCheck(
                scope_id=self.triage_input.scope.scope_id, check_path=target.path,
                paper_id=target.paper_id, object_ids=list(target.object_ids),
                responsible_stage=rule.defer_to,
                reason=f"{check.scope}: {check.reason}",
                required_evidence=list(dict.fromkeys(check.pending_checks)),
            )
            key = record.model_dump_json()
            if key not in self._deferred_keys:
                self._deferred_keys.add(key)
                self.deferred.append(record)
            return
        if not rule.required:
            return
        if observations_only:
            # Variant probes 是备选；不可用项不单独否决已足够的可行变体。
            return
        action: BlockingAction | None = None
        if check.status == "fail":
            action = rule.on_fail
        elif check.status == "unknown":
            action = "review"
        elif check.status == "not_applicable" and not rule.allow_not_applicable:
            action = self.triage_input.policy.on_incomplete
        if action is not None:
            self.reason(
                reasons, target.path, f"{check.status}: {check.scope}: {check.reason}",
                ids=target.object_ids, paper_id=target.paper_id, action=action,
            )


T = TypeVar("T")


def _index(items: Sequence[T], id_field: str, label: str) -> dict[str, T]:
    result = {}
    for item in items:
        key = getattr(item, id_field)
        if key in result:
            raise TriageSemanticError([f"{label}: duplicate {id_field}={key!r}"])
        result[key] = item
    return result


def _quality_requirements(
    state: _Evaluation, bindings: dict[str, PaperQualityAnalysis], reasons: list[DecisionReason],
) -> None:
    policy = state.triage_input.policy.quality
    for paper_id in state.triage_input.scope.paper_ids:
        binding = bindings.get(paper_id)
        if binding is None:
            state.reason(reasons, "on_incomplete", "The selected paper has no quality analysis.", paper_id=paper_id)
            continue
        analysis = binding.analysis
        for field_name, minimum in (("experiments", policy.min_experiments), ("evaluations", policy.min_evaluations)):
            found = len(getattr(analysis, field_name))
            if found < minimum:
                state.reason(
                    reasons, f"quality.min_{field_name}", f"Found {found}; at least {minimum} required for this paper.",
                    paper_id=paper_id, ids=(paper_id,),
                )
        source = analysis.source_reliability
        origin_policy = policy.source_reliability
        if (origin_policy.implementation_origin_check.required and source.implementation_origin != "unknown"
                and source.implementation_origin not in origin_policy.allowed_implementation_origins):
            state.reason(
                reasons, "quality.source_reliability.allowed_implementation_origins",
                f"Confirmed implementation origin {source.implementation_origin!r} is not allowed.",
                paper_id=paper_id, ids=(paper_id,), action=origin_policy.on_disallowed_origin,
            )
        if any(item.dataset_id is None for item in source.source_traceability.datasets):
            state.reason(
                reasons, "on_incomplete", "Quality analysis reports dataset material without a registered dataset_id.",
                paper_id=paper_id, ids=(paper_id,),
            )
        for experiment in analysis.experiments:
            if policy.experiments.experiment_method.specification_check.required and not experiment.experiment_method:
                state.reason(reasons, "on_incomplete", "Required experiment-step checks have no reported steps.",
                             paper_id=paper_id, ids=(experiment.experiment_id,))
        step_policy = policy.evaluations.evaluation_method
        for evaluation in analysis.evaluations:
            if (step_policy.specification_check.required or step_policy.evaluation_step_rigor.required) and not evaluation.evaluation_method:
                state.reason(reasons, "on_incomplete", "Required evaluation-step checks have no reported steps.",
                             paper_id=paper_id, ids=(evaluation.evaluation_id,))
        if policy.experiment_evaluation_alignments.required:
            pairs = {(item.experiment_id, item.evaluation_id) for item in analysis.experiment_evaluation_alignments}
            linked_experiments = set()
            for evaluation in analysis.evaluations:
                for experiment_id in evaluation.experiment_ids:
                    linked_experiments.add(experiment_id)
                    if (experiment_id, evaluation.evaluation_id) not in pairs:
                        state.reason(reasons, "on_incomplete", "A declared experiment/evaluation relation has no alignment check.",
                                     paper_id=paper_id, ids=(experiment_id, evaluation.evaluation_id))
            for experiment in analysis.experiments:
                if experiment.experiment_id not in linked_experiments:
                    state.reason(reasons, "on_incomplete", "An in-scope experiment has no associated evaluation.",
                                 paper_id=paper_id, ids=(experiment.experiment_id,))
        if policy.paper_code_alignment.checks.required:
            # 必查方面要求组件层面的检查；单个 step 的检查不推定覆盖整个组件。
            covered = {(item.component_kind, item.component_id, item.aspect)
                       for item in analysis.paper_code_alignment.checks if item.step_id is None}
            for kind, components in (("experiment", analysis.experiments), ("evaluation", analysis.evaluations)):
                aspects = getattr(policy.paper_code_alignment.required_aspects, kind)
                for component in components:
                    component_id = getattr(component, f"{kind}_id")
                    missing = [aspect for aspect in aspects if (kind, component_id, aspect) not in covered]
                    if missing:
                        state.reason(
                            reasons, f"quality.paper_code_alignment.required_aspects.{kind}",
                            f"Missing component-level paper/code checks for aspects: {missing!r}.",
                            paper_id=paper_id, ids=(component_id,),
                        )


def _normalise(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _count_variants(sequence: SequentialMilestonesCandidate, allowed_axes: Sequence[str]) -> int:
    seen = set()
    milestones = {item.milestone_id for item in sequence.milestones}
    for probe in sequence.variant_probes:
        if (probe.axis not in allowed_axes or probe.feasibility.status != "pass"
                or not probe.milestone_ids or not set(probe.milestone_ids) <= milestones
                or not probe.verification_idea or not probe.verification_idea.strip()
                or not probe.proposed_change.strip() or not probe.expected_agent_work.strip()):
            continue
        # 更换 ID、轴标签或验证措辞不能让同一改动重复计数。
        seen.add((tuple(sorted(probe.milestone_ids)), _normalise(probe.proposed_change)))
    return len(seen)


def _sequence_requirements(
    state: _Evaluation, sequence: SequentialMilestonesCandidate,
    verification: TaskVerificationPotential | None, reasons: list[DecisionReason],
) -> bool:
    """应用数量和覆盖要求；返回是否存在确定的结构覆盖缺口。"""
    construction = state.triage_input.policy.suitability.task_construction
    sid = sequence.sequence_id
    incomplete = False
    if len(sequence.milestones) < construction.min_milestones:
        state.reason(reasons, "suitability.task_construction.min_milestones",
                     f"Found {len(sequence.milestones)} milestones; at least {construction.min_milestones} required.", ids=(sid,))
        incomplete = True
    if construction.sequence_boundary_clarity.required:
        for name in ("final_outputs", "completion_criteria"):
            if not getattr(sequence, name):
                state.reason(reasons, "on_incomplete", f"The candidate has no {name}.", ids=(sid,))
                incomplete = True
    if construction.variant_potential.required:
        count = _count_variants(sequence, construction.variants.allowed_axes)
        minimum = construction.variants.min_feasible_variants
        if count < minimum:
            state.reason(reasons, "suitability.task_construction.variants.min_feasible_variants",
                         f"Found {count} distinct, allowed probes with feasibility=pass; at least {minimum} required.", ids=(sid,))
            incomplete = True
    if verification is None:
        state.reason(reasons, "on_incomplete", "The candidate has no task_verification record.", ids=(sid,))
        return True
    milestone_map = _index(sequence.milestones, "milestone_id", f"sequence[{sid}].milestones")
    grading_map = _index(verification.milestones, "milestone_id", f"verification[{sid}].milestones")
    extra = sorted(set(grading_map) - set(milestone_map))
    if extra:
        raise TriageSemanticError([f"verification[{sid}]: unknown milestone IDs {extra!r}"])
    final_ids: dict[str, set[str]] = defaultdict(set)
    for ref in sequence.final_outputs:
        final_ids[ref.milestone_id].add(ref.artifact_id)
    for milestone in sequence.milestones:
        mid = milestone.milestone_id
        record = grading_map.get(mid)
        if record is None:
            state.reason(reasons, "on_incomplete", "This milestone has no grading analysis.", ids=(mid,))
            incomplete = True
            continue
        outputs = {item.artifact_id for item in milestone.expected_outputs}
        targets = set(record.target_artifact_ids)
        if targets - outputs:
            raise TriageSemanticError([f"verification[{sid}][{mid}]: grading targets refer to unknown outputs"])
        required = {item.artifact_id for item in milestone.expected_outputs if item.required_for_acceptance}
        required.update(final_ids[mid])
        missing = sorted(required - targets)
        if not targets or missing:
            state.reason(reasons, "on_incomplete",
                         f"Grading-output coverage is incomplete; missing required/final outputs {missing!r}; targets={sorted(targets)!r}.", ids=(mid,))
            incomplete = True
        mode_policy = state.triage_input.policy.suitability.task_verification.milestones
        if (mode_policy.grading_mode_compatibility.required and record.proposed_grading_mode is not None
                and record.proposed_grading_mode not in mode_policy.allowed_grading_modes):
            state.reason(reasons, "suitability.task_verification.milestones.allowed_grading_modes",
                         f"Grading mode {record.proposed_grading_mode!r} is not allowed.", ids=(mid,),
                         action=mode_policy.grading_mode_compatibility.on_fail)
    return incomplete


def _budget_guard(
    state: _Evaluation, analysis: SuitabilityAnalysis, budget: ResolvedBudget,
    reasons: list[DecisionReason],
) -> None:
    """核对可计算的预算信息，不伪造新的 CheckResult 或不受支持的规则路径。

    lower_bound > maximum 是确定超限；若分析仍声称 pass/unknown/N/A，要求
    修正矛盾分析，抛语义错误而不是放行 defer。fail 仍按原 CheckRule 处理。
    upper_bound 超限只说明区间未证明可行，不等于必定超限。

    pass 须有每项预算对应的 phase/scope 整体上界；缺失/跨阈值/仅组件估计
    作为 on_incomplete 的数值覆盖缺口。unknown 可依规则延期，不补造估计。
    component_refs=[] 在本适配中声明该估计覆盖整个 scope 的相应阶段；
    stage/agent 须明确这一约定。组件估计只可发现单项超限，不能证明总量。
    """
    if budget.profile_ref != state.triage_input.policy.budget_profile_ref:
        raise ValueError("Resolved budget does not match policy.budget_profile_ref.")
    rule = state.triage_input.policy.suitability.execution.resource_feasibility
    if not rule.required:
        return
    limits = {(item.phase, item.resource): item for item in budget.limits}
    grouped = defaultdict(list)
    exceeded = []
    uncovered = []
    for estimate in analysis.execution.resource_estimates:
        key = estimate.phase, estimate.resource
        if estimate.unit != _RESOURCE_UNITS[estimate.resource]:
            raise TriageSemanticError([f"execution.resource_estimates: invalid unit for {estimate.resource}"])
        if (estimate.lower_bound is not None and estimate.upper_bound is not None
                and estimate.lower_bound > estimate.upper_bound):
            raise TriageSemanticError(["execution.resource_estimates: lower_bound exceeds upper_bound"])
        grouped[key].append(estimate)
        limit = limits.get(key)
        if limit is None:
            uncovered.append(f"no configured upper limit for {key!r}")
        elif estimate.lower_bound is not None and estimate.lower_bound > limit.maximum:
            exceeded.append(f"{key!r}: lower bound {estimate.lower_bound} > {limit.maximum} {limit.unit}")
    check = analysis.execution.resource_feasibility
    if exceeded and check.status != "fail":
        raise TriageSemanticError([
            "execution.resource_feasibility: numerical lower bounds prove an overrun; "
            f"status={check.status!r} must be corrected instead of deferred: " + "; ".join(exceeded)
        ])
    if check.status != "pass":
        return
    for key, limit in limits.items():
        whole_scope = [item for item in grouped[key] if not item.component_refs]
        if not whole_scope:
            uncovered.append(f"no whole-scope estimate for {key!r}")
        elif any(item.upper_bound is None or item.upper_bound > limit.maximum for item in whole_scope):
            uncovered.append(f"whole-scope upper bound for {key!r} is unknown or exceeds {limit.maximum} {limit.unit}")
    if uncovered:
        state.reason(reasons, "on_incomplete", "Budget feasibility lacks sufficient numerical coverage: "
                     + "; ".join(dict.fromkeys(uncovered)), ids=(state.triage_input.scope.scope_id,))


def evaluate_triage(
    *,
    triage_input: TriageInput,
    quality_analyses: Sequence[PaperQualityAnalysis],
    suitability_analysis: SuitabilityAnalysis,
    budget: ResolvedBudget,
) -> TriageEvaluationResult:
    """应用本次 policy，返回与 report validator 对接的五个决定字段。

    quality_analyses 按 paper_id 绑定，可诚实缺失某篇分析；缺失按 on_incomplete。
    task_verification 按 sequence_id/milestone_id 连接，不依赖列表位置。
    已发现的重复 ID、越界身份及数值矛盾仍是错误，不包装成普通 review/reject。
    完整的结构、证据、引用和 CheckRule 配套校验由调用前的 validation 完成。

    参数型数量/覆盖限制独立应用；关闭某 CheckRule 不关闭 scope 和核心输出
    覆盖要求。variants 的最低数量只在 variant_potential.required 时启用。
    普通 pending_checks 不自动触发延期；所有原输入均保持不变。
    """
    if not isinstance(budget, ResolvedBudget):
        raise TypeError("budget must be a ResolvedBudget loaded for this input.")
    if budget.profile_ref != triage_input.policy.budget_profile_ref:
        raise ValueError("Resolved budget does not match policy.budget_profile_ref.")
    scope = triage_input.scope
    if suitability_analysis.scope_id != scope.scope_id:
        raise TriageSemanticError(["suitability_analysis.scope_id differs from the fixed input scope"])
    if len(scope.paper_ids) != len(set(scope.paper_ids)) or len(scope.dataset_ids) != len(set(scope.dataset_ids)):
        raise TriageSemanticError(["Input scope contains duplicate material IDs"])
    bindings = _index(quality_analyses, "paper_id", "quality_analyses")
    extra_papers = sorted(set(bindings) - set(scope.paper_ids))
    if extra_papers:
        raise TriageSemanticError([f"Quality analyses outside input scope: {extra_papers!r}"])
    ordered_quality = [bindings[pid] for pid in scope.paper_ids if pid in bindings]
    candidates = suitability_analysis.task_construction.sequential_milestone_candidates
    candidate_map = _index(candidates, "sequence_id", "candidate_sequences")
    verification_map = _index(suitability_analysis.task_verification, "sequence_id", "task_verification")
    extra_verification = sorted(set(verification_map) - set(candidate_map))
    if extra_verification:
        raise TriageSemanticError([f"Verification records for unknown sequences: {extra_verification!r}"])
    for child_field, id_field in (("milestones", "milestone_id"), ("variant_probes", "variant_id")):
        _index([item for candidate in candidates for item in getattr(candidate, child_field)], id_field, child_field)

    state = _Evaluation(triage_input)
    root_reasons: list[DecisionReason] = []
    grouped_targets: dict[str | None, list[_Target]] = defaultdict(list)
    for target in _targets(triage_input, ordered_quality, suitability_analysis):
        grouped_targets[target.sequence_id].append(target)
    _budget_guard(state, suitability_analysis, budget, root_reasons)
    for target in grouped_targets[None]:
        state.apply(target, root_reasons)
    _quality_requirements(state, bindings, root_reasons)

    materials = suitability_analysis.materials.requirements
    registered = {item.dataset_id for item in materials if item.kind == "dataset" and item.dataset_id is not None}
    missing_datasets = [did for did in scope.dataset_ids if did not in registered]
    if missing_datasets:
        state.reason(root_reasons, "on_incomplete", f"Selected datasets absent from material inventory: {missing_datasets!r}.")
    if any(item.kind == "dataset" and item.dataset_id is None for item in materials):
        state.reason(root_reasons, "on_incomplete", "New dataset material has not been bound to the fixed upstream scope.")

    decisions = []
    incomplete_candidates = []
    construction = triage_input.policy.suitability.task_construction
    for candidate in candidates:
        sid = candidate.sequence_id
        reasons: list[DecisionReason] = []
        variant_axes = {item.variant_id: item.axis for item in candidate.variant_probes}
        verification = verification_map.get(sid)
        mode_policy = triage_input.policy.suitability.task_verification.milestones
        disallowed_modes = {
            item.milestone_id for item in verification.milestones
            if item.proposed_grading_mode is not None and item.proposed_grading_mode not in mode_policy.allowed_grading_modes
        } if verification is not None else set()
        for target in grouped_targets[sid]:
            if target.path == "suitability.task_construction.variants.feasibility":
                if construction.variant_potential.required and variant_axes[target.object_ids[0]] in construction.variants.allowed_axes:
                    state.apply(target, reasons, observations_only=True)
            elif (target.path == "suitability.task_verification.milestones.grading_mode_compatibility"
                  and target.rule.required and target.object_ids[0] in disallowed_modes):
                # 已知模式不在 allowlist 时由参数规则给出一个原因，不重复记录。
                continue
            else:
                state.apply(target, reasons)
        if _sequence_requirements(state, candidate, verification, reasons):
            incomplete_candidates.append(sid)
        decision = _decision(reasons)
        summary = (
            "All active sequence requirements are satisfied or explicitly deferred."
            if not reasons else f"{decision}: " + "; ".join(item.reason for item in reasons)
        )
        decisions.append(SequenceDecision(
            sequence_id=sid, decision=decision, reason_summary=summary, decision_reasons=reasons,
        ))

    viable = tuple(item.sequence_id for item in decisions if item.decision == "allow")
    minimum = triage_input.policy.suitability.min_viable_sequences
    if not candidates:
        state.reason(root_reasons, "on_incomplete", "No candidate sequences have been reported.")
    elif len(viable) < minimum:
        if incomplete_candidates:
            state.reason(root_reasons, "on_incomplete",
                         f"Only {len(viable)} viable sequences for a minimum of {minimum}; incomplete candidates: {incomplete_candidates!r}.")
        else:
            state.reason(root_reasons, "suitability.min_viable_sequences",
                         f"Only {len(viable)} viable sequences; at least {minimum} required.",
                         action=triage_input.policy.suitability.on_insufficient_viable_sequences)
    return TriageEvaluationResult(
        sequence_decisions=tuple(decisions), viable_sequence_ids=viable,
        decision=_decision(root_reasons), decision_reasons=tuple(root_reasons),
        deferred_checks=tuple(state.deferred),
    )


__all__ = [
    "ResourceLimit", "ResolvedBudget", "TriageEvaluationResult", "evaluate_triage",
]

