"""Expected outcomes, their provenance, and proposed acceptance rules.

这里定义验收规格，不生成 checker、不运行测试、不产生 pass/fail 执行结果。
自然语言或公式字段均作为数据，不通过 eval 或类似机制执行。
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import OracleKind
from ..quality_suitability_triage.suitability_policy import GradingMode
from .common import ContractModel, EvidenceRef, NonEmptyStr


FiniteFloat = Annotated[float, Field(allow_inf_nan=False)]
NonNegativeFloat = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class OracleSpec(ContractModel):
    """预期结果的依据及其限制，不把参考源码自动当作独立真值。

    proposed 表示仍需构造或推导的 oracle；located 表示定位到已有依据，
    不代表已验证正确或可执行。冲突通过 issue 记录。独立性相对于被核验
    的实现和被检验的命题说明，不能仅因放在另一个文件就标 independent。
    """

    oracle_id: NonEmptyStr = Field(description="在当前 plan.oracles 中唯一，供验收条件引用。")
    kind: OracleKind = Field(description="预期结果的依据类型；reference_implementation 不自动意味着独立或正确。")
    description: NonEmptyStr
    availability: Literal["located", "proposed", "unknown"] = Field(
        default="unknown",
        description="located 为已定位依据，proposed 为仍待构造或推导，unknown 为未知；均不代表已执行验证。",
    )
    artifact_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.artifacts 中承载 oracle 的材料；[] 可用于纯数学等无具体产物的依据。",
    )
    independence: Literal["independent", "shared_source", "unknown"] = Field(
        default="unknown",
        description="相对于被核验实现和命题的独立性，由 independence_reason 说明依据；不凭 artifact ID 重合推断独立性。unknown 表示尚未确认。",
    )
    independence_reason: NonEmptyStr = Field(description="说明是否共享实现、数据或推导来源，不能仅用文件位置证明独立性。")
    limitations: list[NonEmptyStr] = Field(default_factory=list, description="已知的适用范围与限制；[] 不构成无局限的保证。")
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.issue_resolutions 的 issue_id，定位 oracle 尚缺的材料、推导或确认工作。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ExpectedOutcome(ContractModel):
    """明确应成立的关系、数值或产物参照，允许仍待确定。

    description 支持矩阵、集合、数学性质等不能用单一 scalar 表示的预期。
    reference_artifact_ref 可引用未来构造的参考产物；此时消费者需要等待
    其产生和验收。scalar_value=null 不表示零；expected 尚未确定时使用
    pending 状态并通过所属 criterion.pending_issue_refs 记录确定办法。
    """

    description: NonEmptyStr = Field(description="应成立的数值、关系、集合或性质；不是运行后的实际观察。")
    determination: Literal["specified", "pending"] = Field(
        description="specified 表示预期已写明；pending 表示尚待确定，去向由所属 criterion 的 pending_issue_refs 记录。",
    )
    scalar_value: bool | int | FiniteFloat | str | None = Field(
        default=None,
        description="可选的标量预期；null 表示未给出标量，不等于零，非标量预期由描述或参考产物表达。",
    )
    reference_artifact_ref: NonEmptyStr | None = Field(
        default=None,
        description="非 null 时引用当前 plan.artifacts 中存在的非空 artifact_id；允许与 target_artifact_refs 重合，也允许沿用历史 attempt 保留到当前计划的产物。具体比较内容与版本由 description、comparison 和 verification_method 说明，不凭 ID 相同判定比较无效。null 表示未绑定；计划产物仍需生成与验收。",
    )
    derivation: NonEmptyStr | None = Field(
        default=None,
        description="预期值或性质的推导说明；null 表示未提供推导，不能据此假定预期成立。",
    )


class ComparisonRule(ContractModel):
    """比较规则的声明。numeric/range/statistical 所需参数须有依据。

    null tolerance 表示未指定，不能由调用方静默替换成零。rule 说明数值
    比较的范数、尺度、相对误差分母、NaN/缺失值处理、统计量等适用内容。
    tolerance_basis 区分来源要求、理论推导和后续校准；未校准不是已稳定。
    """

    kind: Literal["exact", "numeric", "range", "property", "statistical", "rubric"] = Field(
        description="选择精确、数值、区间、性质、统计或 rubric 比较；具体判定方式写入 rule。",
    )
    rule: NonEmptyStr = Field(description="明确比较对象、范数/尺度、边界、缺失值处理或统计判定；公式文本不自动执行。")
    unit: NonEmptyStr | None = Field(default=None, description="被比较量的单位；null 表示未声明，不自动推断为无量纲。")
    normalization: NonEmptyStr | None = Field(
        default=None,
        description="比较前采用的标准化、排序或变量对齐约定；null 表示未声明。",
    )
    absolute_tolerance: NonNegativeFloat | None = Field(
        default=None,
        description="绝对误差容差，单位与被比较量一致；null 表示未指定，不能自动替换成零。",
    )
    relative_tolerance: NonNegativeFloat | None = Field(
        default=None,
        description="相对误差比例，分母与尺度在 rule 中说明；null 表示未指定，不能自动替换成零。",
    )
    lower_bound: FiniteFloat | None = Field(default=None, description="区间比较的下界；开闭性由 rule 说明，null 表示未指定。")
    upper_bound: FiniteFloat | None = Field(default=None, description="区间比较的上界；开闭性由 rule 说明，null 表示未指定。")
    tolerance_basis: NonEmptyStr | None = Field(
        default=None,
        description="容差来自来源要求、理论推导还是后续校准；null 不表示阈值已经可靠。",
    )


class AcceptanceCriterion(ContractModel):
    """某个可观察对象的验收命题；在 plan 中定义一次，由各层引用。

    role 区分前置条件、执行/产物有效性与来源命题的支持情况；观察到与
    论文不一致的结果应如实记录，不能为了让 claim_agreement 通过而改写
    结果。criterion 本身没有执行状态，后续结果 contract 再记录观察与结论。

    verification_method 说明如何取得 observable，required_evidence 说明
    需要保存哪些证据。grading_mode=hybrid 时 aggregation_rule 说明如何
    合并硬检查和判断结果。pending_issue_refs 说明尚缺的规格或核验证据。
    """

    criterion_id: NonEmptyStr = Field(description="在当前 plan.acceptance_criteria 中唯一，供各层验收和前置条件引用。")
    role: Literal["precondition", "artifact_correctness", "protocol_validity", "claim_agreement"] = Field(
        description="区分启动前提、产物正确性、协议有效性和来源命题是否得到支持；本字段不是执行结果。",
    )
    target_artifact_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用当前 plan.artifacts 中被检查的产物；每个 ID 必须非空且可解析，允许与 expected.reference_artifact_ref 或 oracle.artifact_refs 重合。[] 表示未绑定具体产物，不表示验收已完整。",
    )
    observable: NonEmptyStr = Field(description="需要实际取得并检查的量、状态、结构或行为。")
    expected: ExpectedOutcome = Field(description="声明预期及确定程度；不保存执行后的观测值。")
    comparison: ComparisonRule = Field(description="如何将实际观察与预期比较，包括适用的容差与标准化约定。")
    oracle_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.oracles 的 oracle_id；[] 表示未显式绑定依据，不证明判定可靠。",
    )
    verification_method: NonEmptyStr = Field(description="说明如何取得 observable 并实施比较；是验证方案，不是已运行的 checker。")
    grading_mode: GradingMode | None = Field(
        default=None,
        description="hard 为硬检查，llm 为判断，hybrid 为组合；null 表示尚未确定，不自动当作 hard。",
    )
    aggregation_rule: NonEmptyStr | None = Field(
        default=None,
        description="组合硬检查和判断结果的规则；hybrid 时需说明，null 表示未声明。",
    )
    repetitions: int | None = Field(default=None, ge=1, description="计划执行的重复次数；null 表示未指定，不自动等于一次。")
    required_evidence: list[NonEmptyStr] = Field(
        default_factory=list,
        description="验收时需要保存的记录或材料；这是证据要求，不是已取得的证据。",
    )
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用 plan.issue_resolutions 的 issue_id，记录预期、规则或实施条件中仍待解决的事项。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["OracleSpec", "ExpectedOutcome", "ComparisonRule", "AcceptanceCriterion"]
