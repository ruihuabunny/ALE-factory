"""Provided materials and expected artifacts, defined once per plan."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ComponentRef, ContractModel, EvidenceRef, NonEmptyStr, Sha256


class ArtifactSource(ContractModel):
    """已有材料的位置与已知版本；缺少摘要不等于已冻结或已取得材料。"""

    location: NonEmptyStr = Field(description="已有材料的路径或可定位来源；记录位置不证明材料已取得。")
    source_version: NonEmptyStr | None = Field(
        default=None,
        description="来源的已知版本或 release；null 表示未另行标注版本。",
    )
    sha256: Sha256 | None = Field(default=None, description="已有材料的已知内容摘要；null 表示未提供摘要，不表示已冻结或已核验。")


class ArtifactSpec(ContractModel):
    """一个输入材料或预期产物的语义定义，不是执行产物记录。

    provided 表示计划引用已有材料，实际可获得性另行检查；milestone_output
    表示计划产出，不声称文件已存在。source 只记录已有材料，不为未来输出
    编造哈希。实际输出位置、内容摘要、运行记录由后续执行 contract 绑定。

    每个 milestone_output 由一个 milestone 声明产生。即使修改同一路径，
    修改前后也使用不同 artifact_id，显式保留状态变化。content_spec 说明
    格式、字段/维度、单位、变量身份和其他必要约定，不只写文件名。

    intended_exposure 是未来任务包装的意图，不证明访问隔离已实现。
    acceptance 是否必需由 milestone/sequence 的验收引用决定。
    """

    artifact_id: NonEmptyStr = Field(description="在当前 plan.artifacts 中唯一；同一路径修复前后的状态使用不同 ID。")
    kind: Literal[
        "code", "dataset", "model", "configuration", "environment",
        "numerical_result", "diagnostic", "report", "figure", "other",
    ] = Field(
        description="产物的内容类别；诊断与执行记录使用 diagnostic，不能仅按扩展名推断类别。",
    )
    origin: Literal["provided", "milestone_output"] = Field(
        description="provided 为计划引用的已有材料；milestone_output 为后续步骤将生成的产物，不表示已经存在。",
    )
    description: NonEmptyStr
    content_spec: NonEmptyStr = Field(description="说明内容格式、字段或维度、单位及必要约定，使消费者知道应读取什么。")
    format: NonEmptyStr | None = Field(
        default=None,
        description="预期文件或数据格式，如 JSON、CSV、C source；null 表示尚未声明。",
    )
    source: ArtifactSource | None = Field(
        default=None,
        description="已有材料的来源记录；计划输出可为 null，不能为未来产物编造路径或哈希。",
    )
    intended_exposure: Literal["agent_visible", "protected", "undecided"] = Field(
        default="undecided",
        description="agent_visible 为拟向任务 agent 提供，protected 为拟保护，undecided 为尚未确定；不证明隔离已实现。",
    )
    component_refs: list[ComponentRef] = Field(
        default_factory=list,
        description="引用上游质量分析的论文实验/评估组件；按 paper_id 与组件 ID 解析。",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["ArtifactSource", "ArtifactSpec"]
