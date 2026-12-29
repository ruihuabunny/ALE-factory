"""Deterministic validation of triage policy, scope, and input bindings.

复用同目录 common.py；参数须先通过各自的 Pydantic 结构校验。
可选的许可输入对齐多论文版 LicenseInfo 0.2，不兼容旧的单论文 0.1 接口。

职责：检查 CheckRule 跨字段约束、集合去重，以及 TriageInput 与已加载
manifest / LicenseGateDecision 的来源、版本、workflow 和材料身份绑定。
本模块不检查 TriageReport，不调用 analysis validators，不生成准入决定。

调用方必须先完成的准备工作：
- 从 triage_input 的引用读取原始文件，核对 manifest_sha256，有许可决定时也核对
  license_decision_sha256，再从同一份字节解析模型。
- 确认源码快照实际存在且对应固定 commit；搬移快照时另存本地访问路径，
  不在本函数中 resolve 或改写来源 snapshot_ref。
- 若提供 license gate 已生成的决定，allow/review 同等直接放行。保留原始
  材料覆盖、用途和义务记录，不因许可待查项再次否决已准入的 workflow。
- 解析并固定 policy.budget_profile_ref；解析失败属于准备错误，不能当作
  可延期的资源需求未知，也不能把非空引用字符串当作预算已加载。

本函数比较模型中的绑定声明，不从模型对象重新序列化并计算“原文件哈希”，
也不重新解释许可条款、用途或义务。上述准备条件不能由本模块的成功返回证明。
manifest 和 license_decision 须由 stage 独立加载，不能从 agent/report 内容反推。
输入准备完成后，stage 应保留独立 expected_input，供分析及报告校验使用。

CheckRule.required=False 不免除规则配置自洽性；规则是否参与准入、合法
fail/unknown/N/A 的处理、最低数量和覆盖不足均由 evaluator 按 policy 处理。
许可 gate 的 reject 则不满足进入本阶段的前置条件。
所有函数不修改参数、不执行 I/O。validate_* 入口失败时统一抛 TriageSemanticError。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel

from ...models.quality_suitability_triage.common import CheckRule
from ..repo_discovery import repo_identity_issues
from .common import TriageSemanticError, check_unique, index_unique

if TYPE_CHECKING:
    from ...models.license_gate.common import LicenseGateDecision
    from ...models.quality_suitability_triage.triage import (
        TriageInput,
        TriagePolicy,
        TriageScope,
    )
    from ...models.repo_discovery.repo_discovery_analysis import RepoManifest


def _collect_rule_issues(
    value: BaseModel, path: str, issues: list[str],
) -> None:
    """遍历实际 CheckRule，不依赖手写规则清单，也不执行 policy 路径。"""
    if isinstance(value, CheckRule):
        if value.on_unknown == "defer":
            if value.defer_to is None:
                issues.append(f"{path}.defer_to: required when on_unknown='defer'")
        elif value.defer_to is not None:
            issues.append(f"{path}.defer_to: must be None when on_unknown is not 'defer'")
        return

    for field in type(value).model_fields:
        child = getattr(value, field)
        child_path = f"{path}.{field}"
        if isinstance(child, BaseModel):
            _collect_rule_issues(child, child_path, issues)
        elif isinstance(child, (list, tuple)):
            for i, item in enumerate(child):
                if isinstance(item, BaseModel):
                    _collect_rule_issues(item, f"{child_path}[{i}]", issues)


def _collect_policy_issues(policy: TriagePolicy, issues: list[str]) -> None:
    _collect_rule_issues(policy, "policy", issues)
    quality = policy.quality
    suitability = policy.suitability
    for values, path in (
        (
            quality.source_reliability.allowed_implementation_origins,
            "quality.source_reliability.allowed_implementation_origins",
        ),
        (
            quality.paper_code_alignment.required_aspects.experiment,
            "quality.paper_code_alignment.required_aspects.experiment",
        ),
        (
            quality.paper_code_alignment.required_aspects.evaluation,
            "quality.paper_code_alignment.required_aspects.evaluation",
        ),
        (
            suitability.task_construction.variants.allowed_axes,
            "suitability.task_construction.variants.allowed_axes",
        ),
        (
            suitability.task_verification.milestones.allowed_grading_modes,
            "suitability.task_verification.milestones.allowed_grading_modes",
        ),
    ):
        check_unique(values, f"policy.{path}", issues)
    # 不根据 execution_constraints 强制改写某个 CheckRule.required。
    # 也不因某种 grading mode 可能遇到 N/A 就擅自放宽 allow_not_applicable。
    # 数量下界、枚举及列表非空已经由模型的基础约束校验。


def _collect_scope_issues(
    scope: TriageScope, manifest: RepoManifest, issues: list[str],
) -> None:
    selected_papers = check_unique(scope.paper_ids, "scope.paper_ids", issues)
    selected_datasets = check_unique(scope.dataset_ids, "scope.dataset_ids", issues)
    papers = index_unique(
        manifest.analysis.paper_hints, lambda item: item.paper_id,
        "manifest.analysis.paper_hints", issues,
    )
    datasets = index_unique(
        manifest.analysis.dataset_hints, lambda item: item.dataset_id,
        "manifest.analysis.dataset_hints", issues,
    )
    workflows = index_unique(
        manifest.analysis.candidate_workflows,
        lambda item: item.workflow_info.workflow_id,
        "manifest.analysis.candidate_workflows", issues,
    )
    for field, selected, available in (
        ("paper_ids", selected_papers, papers),
        ("dataset_ids", selected_datasets, datasets),
    ):
        missing = sorted(selected - set(available))
        if missing:
            issues.append(f"scope.{field}: IDs absent from manifest {missing!r}")

    workflow = workflows.get(scope.workflow_id)
    if workflow is None:
        issues.append("scope.workflow_id: absent from manifest")
        return

    # paper_refs 和 dataset_refs 是不同命名空间；不要求其字符串全局唯一。
    for field, refs_field, selected, available in (
        ("paper_ids", "paper_refs", selected_papers, papers),
        ("dataset_ids", "dataset_refs", selected_datasets, datasets),
    ):
        path = f"manifest.workflow[{scope.workflow_id!r}].{refs_field}"
        linked = check_unique(getattr(workflow.workflow_info, refs_field), path, issues)
        unknown = sorted(linked - set(available))
        if unknown:
            issues.append(f"{path}: references absent from manifest {unknown!r}")
        unlinked = sorted(selected - linked)
        if unlinked:
            issues.append(f"scope.{field}: not linked to selected workflow {unlinked!r}")
    # scope 可以缩小至 workflow 的明确子范围；不要求 selected == linked。
    # dataset_ids=[] 只表示当前选择为空，不证明该工作流没有数据依赖。


def _collect_license_binding_issues(
    triage_input: TriageInput,
    manifest: RepoManifest,
    license_decision: LicenseGateDecision,
    issues: list[str],
) -> None:
    decision = license_decision
    info = decision.license_info
    if decision.decision == "reject":
        issues.append("license_decision.decision: reject cannot enter triage")
    # The license gate owns evidence coverage. An admitted review may have no
    # evaluated material scopes yet; identity bindings are checked below.
    check_unique(decision.evaluated_scope, "license_decision.evaluated_scope", issues)

    if info.schema_version != "0.2":
        issues.append(
            "license_decision.license_info.schema_version: requires the multi-paper 0.2 contract"
        )
        return

    path = "license_decision.license_info"
    for field in ("manifest_ref", "manifest_sha256", "commit_sha"):
        if getattr(info, field) != getattr(triage_input, field):
            issues.append(f"{path}.{field}: differs from triage_input.{field}")
    if info.repo_identity.model_dump(mode="json") != manifest.repo_identity.model_dump(mode="json"):
        issues.append(f"{path}.repo_identity: differs from manifest.repo_identity")
    # allow/review both pass admission. Keep coverage_status and pending_checks
    # in the input, but do not turn them into a second license gate here.

    licensed_workflows = check_unique(info.workflow_ids, f"{path}.workflow_ids", issues)
    if triage_input.scope.workflow_id not in licensed_workflows:
        issues.append("scope.workflow_id: not included in the license decision's workflow_ids")

    # 许可决定可以覆盖多个 workflow；本次选择只需被包含，不能要求集合相等。
    for records, id_field, identity_field, hints, selected, group in (
        (
            info.papers, "paper_id", "paper_identity", manifest.analysis.paper_hints,
            triage_input.scope.paper_ids, "papers",
        ),
        (
            info.datasets, "dataset_id", "dataset_identity", manifest.analysis.dataset_hints,
            triage_input.scope.dataset_ids, "datasets",
        ),
    ):
        licensed = index_unique(
            records, lambda item: getattr(item, id_field), f"{path}.{group}", issues,
        )
        # manifest 中的重复 ID 已由 scope 校验报告；索引仍保留第一次记录。
        canonical = {}
        for hint in hints:
            canonical.setdefault(getattr(hint, id_field), hint)
        for selected_id in sorted(set(selected)):
            record = licensed.get(selected_id)
            if record is None:
                # Missing license evidence is retained upstream, not a new
                # admission failure. Any present identity must still match.
                continue
            reference = canonical.get(selected_id)
            if reference is None:
                continue  # scope 校验已报告该 ID 在 manifest 中不存在。
            if getattr(record, identity_field).model_dump(mode="json") != (
                getattr(reference, identity_field).model_dump(mode="json")
            ):
                issues.append(
                    f"{path}.{group}[{selected_id!r}].{identity_field}: "
                    "differs from the fixed manifest identity"
                )
    # 不解析 applicable_scope 的自然语言；用途和义务仍由上游专门核验。


def validate_triage_policy_semantics(policy: TriagePolicy) -> None:
    """配置加载并完成结构校验后调用；检查规则配套关系及策略集合重复。"""
    issues: list[str] = []
    _collect_policy_issues(policy, issues)
    if issues:
        raise TriageSemanticError(issues)


def validate_triage_scope_semantics(
    scope: TriageScope, *, manifest: RepoManifest,
) -> None:
    """选择 scope 时单独检查 ID 和 workflow 关联；不代表许可或输入准备完成。"""
    issues: list[str] = []
    _collect_scope_issues(scope, manifest, issues)
    if issues:
        raise TriageSemanticError(issues)


def license_binding_issues(triage_input: TriageInput) -> list[str]:
    """Check the optional reference pair without loading a license decision."""
    if (triage_input.license_decision_ref is None) != (triage_input.license_decision_sha256 is None):
        return ["license_decision_ref and license_decision_sha256 must be supplied together"]
    return []


def validate_triage_input_semantics(
    triage_input: TriageInput,
    *,
    manifest: RepoManifest,
    license_decision: LicenseGateDecision | None = None,
) -> None:
    """检查已组装输入，包括 policy、scope 和上游绑定；成功返回 None。

    manifest / license_decision 必须来自 stage 已验证哈希的原始文件。
    完整准备条件见模块说明。本函数不接收可以绕过检查的布尔“已验证”开关，
    也不把输入自身的 ref/hash 字符串视为文件存在或内容正确的证明。
    不吞掉调用方的结构解析错误，不将非法输入包装成普通 review/reject。
    """
    issues = repo_identity_issues(manifest.repo_identity, "manifest.repo_identity")
    issues.extend(license_binding_issues(triage_input))
    _collect_policy_issues(triage_input.policy, issues)
    _collect_scope_issues(triage_input.scope, manifest, issues)
    for field, expected in (
        ("source_id", manifest.repo_identity.source_id),
        ("commit_sha", manifest.commit_sha),
        ("snapshot_ref", manifest.snapshot_ref),
    ):
        if getattr(triage_input, field) != expected:
            issues.append(f"triage_input.{field}: differs from manifest")
    if (triage_input.license_decision_ref is None) != (license_decision is None):
        issues.append("license_decision must match the presence of the input license binding")
    elif license_decision is not None:
        _collect_license_binding_issues(triage_input, manifest, license_decision, issues)
    if issues:
        raise TriageSemanticError(issues)


__all__ = [
    "license_binding_issues",
    "validate_triage_policy_semantics",
    "validate_triage_scope_semantics",
    "validate_triage_input_semantics",
]
