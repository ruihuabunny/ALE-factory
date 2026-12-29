"""Semantic-validation entry points for quality_suitability_triage.


与 models/.../run.py 的结构解析/schema 导出入口分开；这里不读写文件、不
加载配置、不调用 LLM、不生成报告，也不提供一个缺少上游上下文的 JSON CLI。

前置条件：所有模型已经过结构校验；stage 已从固定原始字节验证上游哈希，
加载 manifest 和可选的许可决定，确认源码快照并解析固定预算。
expected_input 必须是调用 agent 前保留的独立输入，不能取自待验证 report。
本入口不能证明文件存在、许可条款解释正确或自然语言证据真实。

两种调用方式：
1. 生成报告：validate_triage_analyses_semantics -> evaluator -> stage 组装报告
   -> report.validate_triage_report_semantics(expected_evaluation=刚算出的结果)。
2. 校验已组装报告：validate_quality_suitability_triage_semantics，一次按依赖
   顺序校验输入、analysis，重算 evaluator 输出，再校验报告。

evaluate 是调用方注入的确定性 evaluator；不从 validation 反向导入 stages。
预算依赖可由 stage 用闭包/partial 绑定；必须对应 expected_input 的固定预算。
不要注入从 report 复制决定的 lambda。evaluator 尚未接入时，不能宣称已完成
最终报告的准入正确性校验；仍可分别调用现有输入与 analysis validators。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol

from .common import TriageSemanticError, check_unique
from .report import TriageEvaluation, validate_triage_report_semantics
from .research_quality import validate_quality_analysis_semantics
from .suitability import validate_suitability_analysis_semantics
from .triage import validate_triage_input_semantics

if TYPE_CHECKING:
    from ...models.license_gate.common import LicenseGateDecision
    from ...models.quality_suitability_triage.ALE_suitability import SuitabilityAnalysis
    from ...models.quality_suitability_triage.report import PaperQualityAnalysis, TriageReport
    from ...models.quality_suitability_triage.triage import TriageInput
    from ...models.repo_discovery.repo_discovery_analysis import RepoManifest


class TriageEvaluator(Protocol):
    """由 stage 适配其 evaluator；返回值满足 TriageEvaluation 的五字段接口。"""

    def __call__(
        self, *, triage_input: TriageInput,
        quality_analyses: Sequence[PaperQualityAnalysis],
        suitability_analysis: SuitabilityAnalysis,
    ) -> TriageEvaluation: ...


def validate_triage_analyses_semantics(
    *, expected_input: TriageInput, manifest: RepoManifest,
    license_decision: LicenseGateDecision | None = None,
    quality_analyses: Sequence[PaperQualityAnalysis],
    suitability_analysis: SuitabilityAnalysis,
) -> None:
    """验证 evaluator 的输入，允许诚实表达的 incomplete/fail/unknown。

    先验证上游绑定；再检查逐篇绑定和全部质量分析；仅在这些依赖合法后
    检查 suitability。每个阶段汇总可独立检查的问题，失败后不进入依赖阶段。
    缺少一篇未被引用的分析不是非法引用；evaluator 必须用 on_incomplete
    处理。已有 ComponentRef 指向缺失分析则由 suitability validator 报错。
    """
    validate_triage_input_semantics(
        expected_input, manifest=manifest, license_decision=license_decision,
    )
    issues: list[str] = []
    paper_ids = check_unique((item.paper_id for item in quality_analyses),
                             "quality_analyses.paper_id", issues)
    extra = sorted(paper_ids - set(expected_input.scope.paper_ids))
    if extra:
        issues.append(f"quality_analyses: paper IDs outside expected_input scope {extra!r}")
    for i, binding in enumerate(quality_analyses):
        try:
            validate_quality_analysis_semantics(
                binding.analysis, paper_id=binding.paper_id,
                expected_input=expected_input, manifest=manifest,
            )
        except TriageSemanticError as exc:
            issues.extend(f"quality_analyses[{i}] (paper_id={binding.paper_id!r}): {issue}"
                          for issue in exc.issues)
    if issues:
        raise TriageSemanticError(issues)
    validate_suitability_analysis_semantics(
        suitability_analysis, expected_input=expected_input,
        quality_analyses=quality_analyses,
    )


def validate_quality_suitability_triage_semantics(
    report: TriageReport, *, expected_input: TriageInput, manifest: RepoManifest,
    license_decision: LicenseGateDecision | None = None, evaluate: TriageEvaluator,
) -> None:
    """完整的语义校验入口；不接收跳过 evaluator 的开关。

    任何结构/语义错误仍是错误，不包装成普通 review/reject。
    evaluator 的程序异常、资源/准备异常原样传播，不用 broad except 掩盖。
    向 evaluator 提供深拷贝，避免其误修改原始报告或可信输入。
    原分析、报告和 expected_input 都保持不变；成功返回 None。
    """
    if report.triage_input.model_dump(mode="json") != expected_input.model_dump(mode="json"):
        raise TriageSemanticError([
            "report.triage_input: differs from independent expected_input",
        ])
    validate_triage_analyses_semantics(
        expected_input=expected_input, manifest=manifest, license_decision=license_decision,
        quality_analyses=report.quality_analyses,
        suitability_analysis=report.suitability_analysis,
    )
    expectation = evaluate(
        triage_input=expected_input.model_copy(deep=True),
        quality_analyses=[item.model_copy(deep=True) for item in report.quality_analyses],
        suitability_analysis=report.suitability_analysis.model_copy(deep=True),
    )
    validate_triage_report_semantics(
        report, expected_input=expected_input, expected_evaluation=expectation,
    )


__all__ = [
    "TriageEvaluator",
    "validate_triage_analyses_semantics",
    "validate_quality_suitability_triage_semantics",
]
