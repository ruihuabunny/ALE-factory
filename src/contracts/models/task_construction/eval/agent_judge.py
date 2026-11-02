"""Stage 7 verifier 在 Harbor trial 中调用 judge 时使用的输出 contract。

input_id 由调用方绑定到本次 trial 和已固定的 Stage 6 rubrics。
judge 按 criterion 返回判定与候选证据。verifier 负责核对覆盖、数值比较和
按组计分；judge 调用未返回有效结果时，由运行层记录错误。

所有 candidate_evidence 复用 Stage 6 的 {ref, pointer} 结构：ref 相对于
candidate 根目录，pointer 定位文件内的行列、字段或章节。只引用实际检查
过的位置；无法找到证据时可返回空列表，并在相应的说明字段中解释。
"""

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr
from .judge_rubrics import JudgeRubricsSourceRef


class JudgeMetricObservation(ContractModel):
    """对当前 criterion 的一个量化指标取证。"""

    metric_index: int = Field(ge=0, strict=True, description="Stage 6 criterion.metrics 的零基下标。")
    candidate_value: float | None = Field(
        strict=True, allow_inf_nan=False,
        description="候选产物中按 rubric 口径取得的有限数值；无法取得时填 null，并在 note 中说明原因。",
    )
    candidate_evidence: list[JudgeRubricsSourceRef] = Field(description="读数或计算该指标所用的候选证据。")
    note: str = Field(description="必要的取数、单位换算或缺失说明；直接可比的读数可填空字符串。")


class JudgeProtocolObservation(ContractModel):
    """记录候选实验的实际设置及其对当前 criterion 的影响。"""

    condition_index: int = Field(
        ge=0, strict=True, description="Stage 6 criterion.protocol_conditions 的零基下标。",
    )
    observed_setting: NonEmptyStr | None = Field(description="证据支持的实际生效设置；无法确定时填 null。")
    candidate_evidence: list[JudgeRubricsSourceRef] = Field(description="支持实际设置或差异判断的候选证据。")
    impact: NonEmptyStr = Field(description="与参考约定的可比性、对本项的影响，或现有证据无法判定的部分。")


class JudgeCriterionResult(ContractModel):
    """按一个 Stage 6 criterion 的 evaluation_instructions 给出结论。"""

    criterion_id: NonEmptyStr = Field(description="固定 rubrics 中的 criterion_id。")
    verdict: Literal["pass", "fail", "unassessable"] = Field(
        description="按 rubric 判 pass/fail；候选缺少必要证据时判 fail；因私有参考或评测端问题无法判定时填 unassessable。",
    )
    reason: NonEmptyStr = Field(description="结合本项条件和证据解释判定；证据缺失时说明查找位置及缺失原因。")
    candidate_evidence: list[JudgeRubricsSourceRef] = Field(
        description="直接支持定性结论或跨指标判断的候选证据；已有 observation 引用无需重复。",
    )
    metric_observations: list[JudgeMetricObservation] = Field(
        description="每个 rubric metric 记录一次；本项没有 metric 时填 []。",
    )
    protocol_penalty_share: float | None = Field(
        default=None, ge=0, le=1, allow_inf_nan=False, strict=True,
        description="本 criterion 基础贡献中受已确认的 20% 协议扣减影响的份额（0~1）；不能判定时为 null。",
    )
    protocol_observations: list[JudgeProtocolObservation] = Field(
        description="每个 rubric protocol condition 记录一次；本项没有协议条件时填 []。",
    )


class JudgeEvaluationResult(ContractModel):
    """一次 judge 调用的结构化返回，由 verifier 对照固定 rubrics 汇总。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="原样返回本次评测的输入标识。")
    criterion_results: list[JudgeCriterionResult] = Field(
        description="固定 rubrics 中每个 criterion 各返回一次；按 criterion_id 对齐。",
    )


__all__ = [
    "JudgeMetricObservation",
    "JudgeProtocolObservation",
    "JudgeCriterionResult",
    "JudgeEvaluationResult",
]