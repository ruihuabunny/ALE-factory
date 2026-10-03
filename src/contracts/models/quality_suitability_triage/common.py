"""Shared types and check contracts for quality_suitability_triage.

本文件保存基础模型、共享类型和枚举、CheckResult、CheckRule、规则工厂及
DeferredCheck。它不导入本阶段的 policy 或分析模块，避免循环依赖。

SuitabilityPolicy 与 ExecutionConstraints 定义于 suitability_policy.py；
质量规则定义于 quality_policy.py。两个 policy 模块复用这里的基础类型，
triage.py 再组合完整 TriagePolicy，本模块不反向导入它们。

本文件仅定义字段、类型和基础约束。跨字段一致性、证据条件、ID 引用及
覆盖检查交给 src/contracts/validation/quality_suitability_triage/；
准入决定由 stage 的 evaluator 计算，不在模型中添加语义验证装饰器。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..repo_discovery.common import EvidenceRef


SCHEMA_VERSION = Literal["0.1"]


NonEmptyStr = Annotated[str, Field(min_length=1)]


Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


GitCommitSha = Annotated[str, Field(pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")]


CheckStatus = Literal["pass", "fail", "unknown", "not_applicable"]


TriageDecision = Literal["allow", "review", "reject"]


BlockingAction = Literal["none", "review", "reject"]


DeferredStage = Literal["reproducibility_analysis"]


KnownImplementationOrigin = Literal["author", "third_party", "mixed"]


ImplementationOrigin = Literal["author", "third_party", "mixed", "unknown"]


AlignmentAspect = Literal[
    "mathematical_formulation",
    "computational_algorithm",
    "assumption",
    "data_processing",
    "experiment_setup",
    "metric_definition",
    "baseline_definition",
    "ground_truth",
    "output_definition",
    "reported_result_traceability",
]


class ContractModel(BaseModel):
    """本阶段共享的基础配置。"""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_default=True,
    )


class CheckResult(ContractModel):
    """限定范围的检查结果；不直接表示最终准入决定。

    pass/fail 需要支持证据；unknown 需要明确的待查事项。pass 可以保留
    scope 之外的后续执行检查，pending_checks 非空不自动阻断准入。
    not_applicable 的适用性理由写入 reason；它是否可接受由 policy 决定。
    本地校验不能证明证据真实或论证成立，也不能代替完整的语义验证。
    """

    status: CheckStatus
    scope: NonEmptyStr = Field(description="检查命题、对象及实际覆盖范围。")
    reason: NonEmptyStr = Field(description="结论依据、限制或不适用理由。")
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[NonEmptyStr] = Field(default_factory=list)


class CheckRule(ContractModel):
    """一个检查项如何参与准入；不是检查结果。

    required=False 只关闭本项的强制准入，不关闭输出结构、ID 引用及证据
    自洽性校验，也不允许伪造 pass。非必查项的 fail/N/A 不阻断准入；
    unknown 在 on_unknown='defer' 时仍生成交接记录，配置为 review 时
    仅保留分析结果。required=True 时：
    - pass 满足本项规则；fail 使用 on_fail；unknown 使用 on_unknown。
    - not_applicable 只有适用性成立且 allow_not_applicable=True 才可接受，
      否则按 TriagePolicy.on_incomplete 处理，不把它改写为事实上的 fail。
    - 检查覆盖不足按 on_incomplete 处理，不能把漏报自动当作可延期的 unknown。
    defer 保留 unknown，由 evaluator 生成 DeferredCheck；它只允许继续
    后续分析，不代表已经满足实验执行或任务发布条件。review 同样可在
    整体报告允许交接时进入 reproducibility_analysis，但不等同于 defer，
    也不自动生成 DeferredCheck。非必查项的事实及 pending_checks 仍须保留。

    未显式配置时，必查项默认 fail -> reject、unknown -> review；非必查项
    默认 fail -> none、unknown -> defer。defer_to 在延期时默认使用
    reproducibility_analysis，其他情况默认为 None。显式参数始终保留，
    包括显式 defer_to=None；不自洽的组合仍由 policy semantic validation
    报错。none 表示不产生阻断原因，不能作为 DecisionReason 写入报告。
    默认工厂依赖前序字段，required 和 on_unknown 必须保持在依赖项之前。
    """

    required: bool = True
    on_fail: BlockingAction = Field(
        default_factory=lambda data: "reject" if data["required"] else "none"
    )
    on_unknown: Literal["review", "defer"] = Field(
        default_factory=lambda data: "review" if data["required"] else "defer"
    )
    allow_not_applicable: bool = False
    defer_to: DeferredStage | None = Field(
        default_factory=lambda data: (
            "reproducibility_analysis" if data["on_unknown"] == "defer" else None
        )
    )


def _coverage_rule() -> CheckRule:
    return CheckRule(on_fail="review")


def _deferred_rule() -> CheckRule:
    return CheckRule(on_unknown="defer", defer_to="reproducibility_analysis")




class DeferredCheck(ContractModel):
    """evaluator 为规则允许延期的 unknown 生成的交接记录，保存于 TriageReport。

    check_path 是规则路径，不是自然语言，也不应交给 eval 执行；如
    quality.experiments.method_rigor 或 suitability.execution.resource_feasibility。
    object_ids 使用结果中已有的对象 ID；其命名空间由检查路径/结果类型确定，
    scope_id 将它们绑定到输入范围。跨论文的质量检查必须同时指定 paper_id。
    evaluator 还须验证规则确实允许 defer、负责阶段与规则一致、目标结果确实
    为 unknown。allow/review/reject 报告均可向 reproducibility_analysis
    交接相关公共项及显式选中候选的延期项；reject 进入 repair 规划，
    不改写原决定或关闭检查。下游仍须收集
    相关原始 fail/unknown、带 pending 的 pass 和可选检查；本清单不是全部
    待处理问题的替代品，不能因已有计划就声称完成核验。
    """

    scope_id: NonEmptyStr
    check_path: Annotated[
        str, Field(pattern=r"^(?:quality|suitability)\.[A-Za-z_][A-Za-z0-9_.]*$")
    ]
    paper_id: NonEmptyStr | None = None
    object_ids: list[NonEmptyStr] = Field(min_length=1)
    responsible_stage: DeferredStage
    reason: NonEmptyStr
    required_evidence: list[NonEmptyStr] = Field(min_length=1)


