
"""Stage 6 judge-rubrics writing agent 的输入与输出草案（0.2）。

以调用方选定、已确认的 Stage 5 最终复现结果为本任务的参考 GT，围绕
公开任务实际要求的科研结果编写私有 rubrics。例如 OSQP 主实验评价
Table 5 的汇总指标及结论，不机械地为全部 QP solution 建立数值检查。
GT 是该实验条件下的经验参考，不宣称为所有环境下唯一的数学真值。
最终结果默认占 90%，中间结果的定性与定量部分默认分别占 3% 与 7%；
中间项总占比不超过 10%。容差明确考虑实验不确定性，科学约定差异另行
比较并解释其影响，不能靠放宽容差吸收协议偏差。

本模块仅声明字段、类型、基础约束和判断语义，不读取文件、不评分、
不添加跨字段 validation，也不要求构造可执行 verifier 或进行 verifier 自检。
允许保存部分草案及具体缺口；是否固定、发布由 stage 管理。
参考值、容差、rubrics 和私有来源不直接写入公开 TASK.md。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr


class JudgeRubricsSourceRef(ContractModel):
    """实际材料或产物的位置；不要求 agent 计算 hash。"""

    ref: NonEmptyStr
    pointer: str = Field(
        default="", description="JSON Pointer、章节、表格行列等内部位置；空值表示整份材料。",
    )


class JudgeRubricsReferenceRoot(ContractModel):
    """按需读取的 Stage 5 私有参考目录，不内联完整目录清单。"""

    path: NonEmptyStr
    description: NonEmptyStr = Field(description="所属 repo、最终结果或相关运行记录的用途。")


class JudgeRubricsConstructionInput(ContractModel):
    """Stage 固定的输入；不包含待评 Stage 8 的结果。"""

    schema_version: Literal["0.2"] = "0.2"
    input_id: NonEmptyStr
    task_prompt_ref: JudgeRubricsSourceRef = Field(description="本次公开任务及 completion criteria。")
    stage5_result_ref: JudgeRubricsSourceRef = Field(
        description=(
            "调用方选定的 Stage 5 最终结果入口，或已保存的 FindReproductionResultsResult 私有文件索引。"
            "索引只定位文件，其中 result_files 指向的 Stage 5 实际产物才是 GT／证据来源；"
            "stage 负责后续可读挂载和路径转换，不猜测 latest attempt。"
        ),
    )
    reproducibility_context_ref: JudgeRubricsSourceRef | None = None
    reference_roots: list[JudgeRubricsReferenceRoot] = Field(default_factory=list)
    evaluation_context_ref: JudgeRubricsSourceRef | None = Field(
        default=None,
        description="已知机器、资源、依赖版本及实验条件；同机执行也需说明相关统计口径。",
    )


class JudgeRubricMetric(ContractModel):
    """一个最终或中间结果指标的 Stage 5 GT、实验不确定性与允许偏差。

    曲线定量比较可使用预先固定横轴阈值上的实际数值、归一化面积等汇总量；
    scope 说明对齐、定义、单位及取值方法，GT 引用实际曲线或派生统计产物。
    不要求将全部数值数组内联，也不要求逐个检查所有 solver solutions。
    """

    name: NonEmptyStr = Field(description="指标名称，如某精度档位下的 solver 时间比或成功数量。")
    scope: NonEmptyStr = Field(
        description="表格行列、实例集合、精度、solver、单位及统计口径等可比条件。",
    )
    reference_value: float = Field(allow_inf_nan=False, description="从选定 Stage 5 产物实际提取的值。")
    reference_ref: JudgeRubricsSourceRef = Field(description="定位该 GT 的 Stage 5 产物及内部位置。")
    absolute_tolerance: float = Field(ge=0, allow_inf_nan=False)
    relative_tolerance: float = Field(
        ge=0, allow_inf_nan=False, description="以比例表示，例如 0.10 表示 10%；不用百分数 10。",
    )
    uncertainty_assessment: NonEmptyStr = Field(
        description=(
            "本指标相关的实验不确定性及证据局限，如计时、系统负载、线程调度、"
            "随机种子、重复运行波动或有限样本。区分已观测波动与未测量的可能来源；"
            "说明不确定性如何进入容差设计，不能因同机执行就忽略。"
        ),
    )
    tolerance_basis: NonEmptyStr = Field(
        description=(
            "结合 uncertainty_assessment 解释绝对／相对容差如何覆盖合理实验波动，"
            "同时区分实质性结果差异。可为明确、保守的设计选择；未实测校准时如实注明。"
            "不把单次 Stage 5 结果说成已测得的波动范围，不根据 Stage 8 结果调整，"
            "不通过扩大容差掩盖科学约定的系统性偏差。"
        ),
    )
    candidate_evidence: NonEmptyStr = Field(
        description=(
            "指导 judge 在 candidate 的 reproduction/、报告或相关产物中定位同口径指标；"
            "描述科学含义和识别方法，不为评分新增固定文件名、格式或逐实例解提交要求。"
        ),
    )


class JudgeRubricProtocolCondition(ContractModel):
    """Stage 5 的科学约定及 judge 应如何对照 Stage 8 实际约定。

    构造端只固定参考约定、候选要求与取证方式；Stage 8 的实际设置、差异及
    影响由后续 judge 观察并报告。约定核对归属相关结果项，不另设过程评分组。
    """

    name: NonEmptyStr
    reference_setting: NonEmptyStr = Field(description="Stage 5 实际生效的科学约定及其语义。")
    reference_refs: list[JudgeRubricsSourceRef] = Field(default_factory=list)
    candidate_requirement: NonEmptyStr = Field(description="公开任务要求 Stage 8 遵循的科学语义。")
    comparison_instructions: NonEmptyStr = Field(
        description=(
            "指导 judge 读取 Stage 8 实际设置，对照 Stage 5，报告差异、证据及对相关结果的影响。"
            "例如 Stage 5 用 max_iter=10**9 表达近似不设迭代上限，而 Stage 8 用 4000 截断。"
            "区分科学语义不一致与等价实现，不要求所有实现细节或字面参数逐项相等；"
            "写清违反公开约定如何影响本结果项，不把 candidate 协议偏差当作 judge 故障，"
            "不对所有无关结果施加任意统一 penalty。"
        ),
    )


class JudgeRubricCriterion(ContractModel):
    """一个面向科研结果的判断项，内部可以包含多个数值指标。"""

    criterion_id: NonEmptyStr
    score_group: Literal["final_result", "intermediate_qualitative", "intermediate_quantitative"] = Field(
        description="最终结果、中间结果定性或中间结果定量；按评价对象归组，不按文件类型归组。",
    )
    target_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list, description="定位公开任务中的科学目标或 completion criterion。",
    )
    objective: NonEmptyStr = Field(description="本项要判断的具体科研结果，不机械复制参考操作步骤。")
    weight: float = Field(
        default=1.0, gt=0, allow_inf_nan=False,
        description="仅在所属 score_group 内归一化的相对权重，不改变该组在总分中的预算。",
    )
    reference_summary: NonEmptyStr = Field(
        description="选定 Stage 5 对应结果或结论；定性目标也需有实际参考依据。",
    )
    reference_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list, description="支持该结果、实验约定及解释的 Stage 5 产物位置。",
    )
    metrics: list[JudgeRubricMetric] = Field(
        default_factory=list, description="实际需要比较的最终或中间结果指标；纯定性判断可为空。",
    )
    protocol_conditions: list[JudgeRubricProtocolCondition] = Field(
        default_factory=list, description="判断本科研结果可比性所需的 Stage 5／Stage 8 科学约定对照。",
    )
    evaluation_instructions: NonEmptyStr = Field(
        description=(
            "完整 pass/fail 条件：如何取证、核对相关实验约定、比较指标和判断结论。"
            "每个 metric 均按 abs(candidate-reference) <= absolute_tolerance + "
            "relative_tolerance * abs(reference) 比较；明确本项各条件的组合关系。"
            "同机性能仍按实验不确定性允许预先指定的偏差，不要求复刻参考代码或操作过程。"
            "中间结果评价科学信息和定量吻合程度，不以文件存在、格式或排版代替复现质量。"
            "不因数值接近就忽略实际影响结果的公开实验约定偏差；"
            "不在私有 rubrics 中新增科学任务、固定解题路线或隐含提交接口。"
        ),
    )


class JudgeRubricsScoreAllocation(ContractModel):
    """总分预算；三个份额之和应为 1，中间两组之和不得超过 0.10。

    模型只保留基础字段约束，不增加跨字段 validation。构造时固定各份额，
    中间预算降低时差额交给最终结果；不适用的中间组提前设为 0，不发明产物。
    """

    final_result: float = Field(default=0.90, ge=0.90, le=1, allow_inf_nan=False)
    intermediate_qualitative: float = Field(default=0.03, ge=0, le=0.10, allow_inf_nan=False)
    intermediate_quantitative: float = Field(default=0.07, ge=0, le=0.10, allow_inf_nan=False)


class JudgeRubricsSpec(ContractModel):
    """在 rollout 前固定的私有评分规格；不是运行时 judge 的评测结果。"""

    summary: NonEmptyStr
    criteria: list[JudgeRubricCriterion] = Field(
        default_factory=list, description="按任务结果粒度编写；空列表只是草案，不能自动算通过。",
    )
    score_allocation: JudgeRubricsScoreAllocation = Field(default_factory=JudgeRubricsScoreAllocation)
    scoring_rule: Literal["grouped_weighted_binary"] = Field(
        default="grouped_weighted_binary",
        description=(
            "每项按 evaluation_instructions 判 pass=1 或 fail=0；所有项可判定时，"
            "先在各 score_group 内计算 sum(weight * item_score) / sum(weight)，"
            "再按 score_allocation 加权相加，范围 [0,1]；分项结论与总分分别保存。"
            "份额为零的组不计分；非零份额的组必须有对应 criteria，不能将空组自动算满分。"
            "最终结果默认 90%，中间定性默认 3%、定量默认 7%；中间合计最多 10%。"
            "增加中间项或拆分指标不能突破组预算，同一实际指标不重复记分。"
            "中间项失败只扣该组相应份额，不能清零已取得的最终结果分。"
        ),
    )
    missing_evidence_policy: Literal["fail_affected_criterion"] = Field(
        default="fail_affected_criterion",
        description="Candidate 缺少公开任务要求的必要结果或证据时，对应项 fail，不自动删除该项。",
    )
    judge_error_policy: Literal["unassessable_no_overall_score"] = Field(
        default="unassessable_no_overall_score",
        description=(
            "私有参考缺失、非 candidate 所致的条件不可比、judge 工具故障或 rubric 本身含糊时，"
            "对应项保留 unassessable 及原因，整体不出数值分；不伪装成 candidate 的 fail/pass，"
            "不通过临时放宽容差或剔除该项重新归一化解决。"
            "Candidate 自行违反公开科学约定时按相关 criterion 的既定规则判 fail，"
            "不能借 unassessable 回避评分。"
        ),
    )


class JudgeRubricsConstructionIssue(ContractModel):
    """具体构造缺口；不虚构 GT 或容差来补齐草案。"""

    description: NonEmptyStr
    affected_target_refs: list[JudgeRubricsSourceRef] = Field(default_factory=list)
    source_refs: list[JudgeRubricsSourceRef] = Field(default_factory=list)
    needed_information: NonEmptyStr


class JudgeRubricsConstructionResult(ContractModel):
    """一次 rubrics writing agent 的输出，不能直接当作发布成功或 candidate 得分。"""

    schema_version: Literal["0.2"] = "0.2"
    input_id: NonEmptyStr
    rubrics: JudgeRubricsSpec | None = Field(
        description="允许为 null 或部分草案并保存 issues；stage 负责协调和固定最终版本。",
    )
    issues: list[JudgeRubricsConstructionIssue] = Field(default_factory=list)


__all__ = [
    "JudgeRubricsSourceRef", "JudgeRubricsReferenceRoot",
    "JudgeRubricsConstructionInput", "JudgeRubricMetric", "JudgeRubricProtocolCondition",
    "JudgeRubricCriterion", "JudgeRubricsScoreAllocation", "JudgeRubricsSpec",
    "JudgeRubricsConstructionIssue", "JudgeRubricsConstructionResult",
]
