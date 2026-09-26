"""Deterministic semantic validation for one paper's QualityAnalysis.


与同目录 common.py 一起使用。入口参数先经过 Pydantic 结构校验。

expected_input 是 connector 在调用 agent 前保留的独立输入快照；manifest
须由 stage 按该输入的引用和原始字节哈希验证后加载。本函数不读取文件、
不重新计算哈希、不校验 license gate 决定，也不能从模型对象证明快照存在。
本次单论文对象通过调用方的 paper_id 绑定到这个固定 workflow scope。

来源身份按固定 manifest 比较。补充观察写入检查及证据；若需修改规范身份，
应显式更新上游输入，不能让 agent 在原绑定下静默替换论文、仓库或数据版本。
dataset_id=None 可以记录新发现的未登记材料，但不能声称数据覆盖已经完成。

准入行为以 CheckRule 为准。合法 fail/unknown/not_applicable 不直接抛错；
required、on_fail、on_unknown、allow_not_applicable、最低数量、必查方面及
allowed_implementation_origins 均留给 evaluator 处理。本函数不生成 decision
或 DeferredCheck，不将 unknown 改写为 pass，也不因 required=False 跳过自洽性。

局限：assessment_scope 和 CheckResult.scope 是自然语言，本函数不证明范围
描述真实、不判断方法严谨性或证据充分性，也不能识别未被结构化列出的遗漏。
检查条目可以针对同一组件/aspect 或实验—评估对提出不同命题，因此不简单按
这些组合去重；evaluator 计算覆盖时须按实际目标去重，不能按条目数计数。
"""

from __future__ import annotations

from collections.abc import Iterable

from ...models.quality_suitability_triage.research_quality import (
    EvaluationDesign,
    ExperimentSpec,
    QualityAnalysis,
)
from ...models.quality_suitability_triage.triage import TriageInput
from ...models.repo_discovery.repo_discovery_analysis import RepoManifest
from .common import (
    TriageSemanticError,
    check_unique,
    collect_check_and_evidence_issues,
    index_unique,
)


def _check_input_binding(
    analysis: QualityAnalysis,
    paper_id: str,
    expected_input: TriageInput,
    manifest: RepoManifest,
    issues: list[str],
) -> None:
    """检查本分析需要的来源和范围绑定；完整输入准备仍由 triage validator 负责。"""
    scope = expected_input.scope
    source = analysis.source_reliability.source_traceability
    source_path = "analysis.source_reliability.source_traceability"

    for field, expected in (
        ("source_id", manifest.repo_identity.source_id),
        ("commit_sha", manifest.commit_sha),
        ("snapshot_ref", manifest.snapshot_ref),
    ):
        if getattr(expected_input, field) != expected:
            issues.append(f"expected_input.{field}: differs from manifest")

    selected_papers = check_unique(scope.paper_ids, "expected_input.scope.paper_ids", issues)
    selected_datasets = check_unique(scope.dataset_ids, "expected_input.scope.dataset_ids", issues)
    papers = index_unique(
        manifest.analysis.paper_hints, lambda item: item.paper_id,
        "manifest.analysis.paper_hints", issues,
    )
    datasets = index_unique(
        manifest.analysis.dataset_hints, lambda item: item.dataset_id,
        "manifest.analysis.dataset_hints", issues,
    )
    workflows = index_unique(
        manifest.analysis.candidate_workflows, lambda item: item.workflow_info.workflow_id,
        "manifest.analysis.candidate_workflows", issues,
    )

    for kind, selected, available in (
        ("paper_ids", selected_papers, papers),
        ("dataset_ids", selected_datasets, datasets),
    ):
        missing = sorted(selected - set(available))
        if missing:
            issues.append(f"expected_input.scope.{kind}: IDs absent from manifest {missing!r}")

    workflow = workflows.get(scope.workflow_id)
    if workflow is None:
        issues.append("expected_input.scope.workflow_id: absent from manifest")
    else:
        for kind, selected, refs in (
            ("paper_ids", selected_papers, workflow.workflow_info.paper_refs),
            ("dataset_ids", selected_datasets, workflow.workflow_info.dataset_refs),
        ):
            extra = sorted(selected - set(refs))
            if extra:
                issues.append(
                    f"expected_input.scope.{kind}: not linked to the selected workflow {extra!r}"
                )

    if paper_id not in selected_papers:
        issues.append(f"paper_id: {paper_id!r} is outside expected_input.scope.paper_ids")
    paper = papers.get(paper_id)
    if paper is None:
        issues.append(f"paper_id: {paper_id!r} is absent from manifest")
    elif source.paper.model_dump(mode="json") != paper.paper_identity.model_dump(mode="json"):
        issues.append(f"{source_path}.paper: differs from manifest identity for {paper_id!r}")
    if source.repo.model_dump(mode="json") != manifest.repo_identity.model_dump(mode="json"):
        issues.append(f"{source_path}.repo: differs from manifest.repo_identity")

    identified = [item for item in source.datasets if item.dataset_id is not None]
    reported_ids = check_unique(
        (item.dataset_id for item in identified), f"{source_path}.datasets.dataset_id", issues,
    )
    unregistered = False
    for i, record in enumerate(source.datasets):
        path = f"{source_path}.datasets[{i}]"
        if record.dataset_id is None:
            unregistered = True
            continue
        if record.dataset_id not in selected_datasets:
            issues.append(f"{path}.dataset_id: outside the fixed input scope")
        reference = datasets.get(record.dataset_id)
        if reference is None:
            issues.append(f"{path}.dataset_id: absent from manifest")
        elif record.dataset.model_dump(mode="json") != reference.dataset_identity.model_dump(mode="json"):
            issues.append(f"{path}.dataset: differs from manifest identity for {record.dataset_id!r}")

    # 多论文 workflow 不要求每篇质量分析重复全部数据集。这里只用 manifest
    # 中已明确关联本篇论文且被 scope 选中的数据集判断可机械识别的覆盖缺口；
    # paper_refs 为空等关联未知的材料，仍需整个 scope 的覆盖检查进一步处理。
    expected_datasets = {
        dataset_id for dataset_id in selected_datasets
        if dataset_id in datasets and paper_id in datasets[dataset_id].paper_refs
    }
    missing_datasets = sorted(expected_datasets - reported_ids)
    coverage = source.dataset_coverage.status
    if (missing_datasets or unregistered) and coverage in ("pass", "not_applicable"):
        issues.append(
            f"{source_path}.dataset_coverage: status={coverage!r} contradicts "
            f"missing selected datasets {missing_datasets!r} or unregistered material"
        )
    if source.datasets and coverage == "not_applicable":
        issues.append(f"{source_path}.dataset_coverage: N/A contradicts listed in-scope datasets")


def _step_owners(
    groups: Iterable[ExperimentSpec | EvaluationDesign],
    *,
    group_path: str,
    group_id_field: str,
    steps_field: str,
    step_id_field: str,
    issues: list[str],
) -> dict[str, str]:
    """步骤 ID 在本篇的全部同类组件中唯一；实验与评估步骤使用不同命名空间。"""
    owners: dict[str, str] = {}
    first_paths: dict[str, str] = {}
    for g, group in enumerate(groups):
        for s, step in enumerate(getattr(group, steps_field)):
            step_id = getattr(step, step_id_field)
            path = f"{group_path}[{g}].{steps_field}[{s}].{step_id_field}"
            if step_id in owners:
                issues.append(f"{path}: duplicate ID {step_id!r}; first at {first_paths[step_id]}")
            else:
                owners[step_id] = getattr(group, group_id_field)
                first_paths[step_id] = path
    return owners


def _check_contradictions(
    records: Iterable,
    *,
    step_ids: set[str],
    status: str,
    path: str,
    check_path: str,
    issues: list[str],
) -> None:
    """允许同一步骤的不同陈述互相矛盾；不判断自然语言命题本身的真假。"""
    for i, record in enumerate(records):
        for side in ("left", "right"):
            statement = getattr(record, side)
            if statement.step_id not in step_ids:
                issues.append(f"{path}[{i}].{side}.step_id: not a step of this component")
        if record.left.model_dump(mode="json") == record.right.model_dump(mode="json"):
            issues.append(f"{path}[{i}]: the two contradiction statements are identical")
        if i == 0 and status in ("pass", "not_applicable"):
            issues.append(f"{check_path}: status={status!r} contradicts recorded inconsistencies")


def _check_components(analysis: QualityAnalysis, issues: list[str]) -> None:
    experiments = index_unique(
        analysis.experiments, lambda item: item.experiment_id, "analysis.experiments", issues,
    )
    evaluations = index_unique(
        analysis.evaluations, lambda item: item.evaluation_id, "analysis.evaluations", issues,
    )
    experiment_steps = _step_owners(
        analysis.experiments, group_path="analysis.experiments",
        group_id_field="experiment_id", steps_field="experiment_method",
        step_id_field="experiment_step_id", issues=issues,
    )
    evaluation_steps = _step_owners(
        analysis.evaluations, group_path="analysis.evaluations",
        group_id_field="evaluation_id", steps_field="evaluation_method",
        step_id_field="evaluation_step_id", issues=issues,
    )

    for i, experiment in enumerate(analysis.experiments):
        path = f"analysis.experiments[{i}]"
        _check_contradictions(
            experiment.inconsistent_experiment_steps,
            step_ids={step.experiment_step_id for step in experiment.experiment_method},
            status=experiment.paper_method_vs_implementation.status,
            path=f"{path}.inconsistent_experiment_steps",
            check_path=f"{path}.paper_method_vs_implementation", issues=issues,
        )
        _check_contradictions(
            experiment.inconsistent_experiment_steps,
            step_ids={step.experiment_step_id for step in experiment.experiment_method},
            status=experiment.paper_method_vs_documentation.status,
            path=f"{path}.inconsistent_experiment_steps",
            check_path=f"{path}.paper_method_vs_documentation", issues=issues,
        )
        _check_contradictions(
            experiment.inconsistent_experiment_steps,
            step_ids={step.experiment_step_id for step in experiment.experiment_method},
            status=experiment.documentation_vs_implementation.status,
            path=f"{path}.inconsistent_experiment_steps",
            check_path=f"{path}.documentation_vs_implementation", issues=issues,
        )


    for i, evaluation in enumerate(analysis.evaluations):
        path = f"analysis.evaluations[{i}]"
        linked_experiments = check_unique(evaluation.experiment_ids, f"{path}.experiment_ids", issues)
        for experiment_id in sorted(linked_experiments - set(experiments)):
            issues.append(f"{path}.experiment_ids: unknown experiment {experiment_id!r}")
        for s, step in enumerate(evaluation.evaluation_method):
            step_path = f"{path}.evaluation_method[{s}].experiment_step_ids"
            refs = check_unique(step.experiment_step_ids, step_path, issues)
            for step_id in sorted(refs):
                owner = experiment_steps.get(step_id)
                if owner is None:
                    issues.append(f"{step_path}: unknown experiment step {step_id!r}")
                elif owner not in linked_experiments:
                    issues.append(
                        f"{step_path}: step {step_id!r} belongs to undeclared experiment {owner!r}"
                    )
        _check_contradictions(
            evaluation.inconsistent_evaluation_steps,
            step_ids={step.evaluation_step_id for step in evaluation.evaluation_method},
            status=evaluation.evaluation_consistency.status,
            path=f"{path}.inconsistent_evaluation_steps",
            check_path=f"{path}.evaluation_consistency", issues=issues,
        )

    for i, alignment in enumerate(analysis.experiment_evaluation_alignments):
        path = f"analysis.experiment_evaluation_alignments[{i}]"
        if alignment.experiment_id not in experiments:
            issues.append(f"{path}.experiment_id: unknown experiment")
        evaluation = evaluations.get(alignment.evaluation_id)
        if evaluation is None:
            issues.append(f"{path}.evaluation_id: unknown evaluation")
        elif alignment.experiment_id not in evaluation.experiment_ids:
            issues.append(f"{path}.experiment_id: not declared by the referenced evaluation")

    for i, check in enumerate(analysis.paper_code_alignment.checks):
        path = f"analysis.paper_code_alignment.checks[{i}]"
        components = experiments if check.component_kind == "experiment" else evaluations
        steps = experiment_steps if check.component_kind == "experiment" else evaluation_steps
        if check.component_id not in components:
            issues.append(f"{path}.component_id: unknown {check.component_kind}")
        if check.step_id is not None and steps.get(check.step_id) != check.component_id:
            issues.append(f"{path}.step_id: not a step of the referenced component")
        if check.assessment.status in ("pass", "fail"):
            for field in ("paper_statement", "code_observation", "paper_evidence", "code_evidence"):
                if not getattr(check, field):
                    issues.append(f"{path}.{field}: required for a resolved paper-code assessment")


def validate_quality_analysis_semantics(
    analysis: QualityAnalysis,
    *,
    paper_id: str,
    expected_input: TriageInput,
    manifest: RepoManifest,
) -> None:
    """检查单篇质量分析的绑定、引用及内部一致性。

    analysis 是 agent 的已解析输出。paper_id、expected_input 和 manifest
    由调用方保留并提供，不能从 agent 输出反推它们来充当可信参照。
    三个模型参数均应先通过各自的 Pydantic 校验；完整的输入/许可准备还须
    由 stage 执行，不能用本函数代替。

    一次收集所有能够继续检查的问题，统一抛出 TriageSemanticError；成功
    返回 None。输入对象保持不变；成功仅说明本文件已实现的约束通过。
    """
    issues: list[str] = []
    _check_input_binding(analysis, paper_id, expected_input, manifest, issues)
    collect_check_and_evidence_issues(analysis, issues)
    source = analysis.source_reliability
    if source.implementation_origin == "unknown" and source.implementation_origin_check.status == "pass":
        issues.append(
            "analysis.source_reliability.implementation_origin_check: "
            "pass cannot confirm implementation_origin='unknown'"
        )
    _check_components(analysis, issues)
    if issues:
        raise TriageSemanticError(issues)


__all__ = ["validate_quality_analysis_semantics"]