"""The semantic representation of a workflow reproduction plan."""

from __future__ import annotations

from pydantic import Field

from .acceptance import AcceptanceCriterion, OracleSpec
from .artifact import ArtifactSpec
from .common import SCHEMA_VERSION, ContractModel, NonEmptyStr
from .issues import IssueResolutionPlan
from .protocol import ReproductionProtocol
from .sequence import MilestoneSequence, SequenceGroup
from .target import ReproductionTarget


class ReproductionPlan(ContractModel):
    """一个固定 workflow scope 的完整修订计划；由分析产物绑定具体输入。

    这里保存本轮最终计划，包括保留的对象及新增/修改的对象；不能只输出
    变动部分。ReproducibilityAnalysis.plan_changes 单独记录相对上游的
    净变换，执行方直接消费本对象，不需要先应用变更日志才能重建计划。

    targets/protocols/artifacts/oracles/acceptance_criteria/issue_resolutions
    分别集中定义一次，其他位置通过 ID 引用。sequences 持有 milestone；
    sequence_groups 表达候选之间的 all/any 关系。所有组及计划级 completion
    criteria 共同定义完成要求；它们不是当前已经完成的状态。
    completion_criteria_refs 只表达选定组合共有的整体条件；某条备选专有
    产物的验收放在该 sequence 内，不能因此强制运行 any 组的所有备选。

    空集合允许保存材料不足或尚无法形成计划的分析，不能解释为无依赖、
    无问题或可执行；ReproducibilityAnalysis.coverage/summary 说明缺口。
    全部输入目标都需要被实际计划覆盖，不能靠删去困难目标获得完成结论。
    新产生的 artifact ID 在整个计划内唯一，备选序列的不同输出分别编号。
    本对象不保存实测资源、修复成功标记、rollout、reward 或 checkpoint。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    plan_id: NonEmptyStr = Field(description="本份完整计划的标识；与 workflow_id、上游 report_id 分开。")
    objective: NonEmptyStr
    targets: list[ReproductionTarget] = Field(
        default_factory=list,
        description="本轮复现目标的集中定义；[] 表示未形成目标，不表示无需完成目标。",
    )
    protocols: list[ReproductionProtocol] = Field(
        default_factory=list,
        description="协议的集中定义，其他对象通过 protocol_id 引用。",
    )
    artifacts: list[ArtifactSpec] = Field(
        default_factory=list,
        description="已有材料及计划产物的集中定义，artifact_id 在本计划内唯一。",
    )
    oracles: list[OracleSpec] = Field(default_factory=list, description="验收依据的集中定义；[] 不证明所有验收都不需要依据。")
    acceptance_criteria: list[AcceptanceCriterion] = Field(
        default_factory=list,
        description="目标、步骤、序列和问题关闭条件共同引用的验收规格，不含执行结果。",
    )
    sequences: list[MilestoneSequence] = Field(
        default_factory=list,
        description="最终完整的序列定义，包括保留及新增/修改的对象；不能只输出变更部分。",
    )
    sequence_groups: list[SequenceGroup] = Field(
        default_factory=list,
        description="全部需满足的序列组，由各组声明 all/any；[] 不表示整体计划已完成。",
    )
    completion_criteria_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="引用本计划 acceptance_criteria 的 criterion_id，仅列各适用方案共有的整体验收条件。",
    )
    issue_resolutions: list[IssueResolutionPlan] = Field(
        default_factory=list,
        description="问题事实及其处理/关闭方案的集中定义；[] 不自动证明上游相关问题已解决。",
    )


__all__ = ["ReproductionPlan"]
