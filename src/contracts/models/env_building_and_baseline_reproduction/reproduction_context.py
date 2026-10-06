"""A compact execution view of a fixed ReproducibilityReport.

用途：工厂内部的参考复现。工厂 agent 可使用调用方提供的论文、原源码、
原测试、参考答案及 oracle，并在执行预算内反复运行和修复。以所选来源
命题为复现参照；来源与实测冲突时保留差异。无需另行发明独立真值，
oracle.independence=shared_source/unknown 不单独构成拒绝条件。
Artifact.intended_exposure 描述最终任务的可见性意图，不限制工厂读取
其已获准使用的参考材料，也不声明最终隔离已经实现。

本文件只定义 context；由 stage 从固定报告确定性投影，不由 agent 填写。
裁剪函数、文件读取、执行调度和跨对象语义校验放在各自模块。
原始报告与 plan 不改写；本 context 也不重规划、合并问题或生成验收结果。

首版投影约定：
1. 仅从 report.analysis.plan 投影。analysis=null 或没有选中 sequence
   时由输入准备报告缺口，不伪造空的可执行 context。stopped/failed 报告
   仍可含有效的最后版本；保留其状态及待办，不把 completed 当作执行成功。
   pending_result_refs/materials/feedback 的候选、轨迹不并入可执行计划。
2. sequences 是调用方选中的完整序列，保留其全部 milestone、原 ID、
   depends_on、输入生产者、前置条件及验收引用。不得按 kind、purpose
   或 issue.owner_stage 自动删步骤。选择使用最终 plan ID，不使用 triage
   的 source_sequence_refs ID。数组顺序不代替依赖关系。
3. 收集选中序列引用的 target/protocol/artifact/criterion/oracle 定义，
   以及 plan_completion_criteria_refs 和 issues 的关闭条件，递归展开
   这些执行定义的引用。保留原字段值、null、pending、条件和可选性；
   不按关键字摘要 operation、procedure、expected 或 comparison。
   不因某个定义入选而自动调度未选中的 sequence。
4. issues 至少包含 report.open_issue_refs 的全部问题，再补上入选定义
   所引用的其他 issue。deferred_items 和 planning_pending_checks 原样
   保留。不能只靠 sequence 引用遍历、责任阶段或 disposition 过滤待办。
   相似问题保持独立 ID；一次执行可以为多个问题提供证据，但逐项判定关闭。
5. 移出常驻 context 的字段包括 plan_changes、analysis.summary、
   coverage 的说明/证据、component/source lineage、rationale，以及
   issue.source_checks/analysis_check/evidence。保留 issue.handling_reason，
   因为它可能声明“仅当要求版本追溯时”等真实适用条件。
   移出的来源材料通过 source.report_ref 和原对象 ID 回查；不是删除历史。
6. reference_evidence 汇集投影对象被移出的顶层 evidence，并按原 ID
   去重，保留论文页码、源码位置、basis 及 summary。同 ID 不同内容是
   输入一致性问题，不能覆盖。ClaimRef、OracleSpec 等保留的子模型不
   删除自身证据；已在这些子模型完整出现的证据可不再加入该集合。
7. protocols 不携带静态 resource_estimates；它们仍可从固定报告回查。
   实际预算及执行约束由外层 BaselineReproductionInput 解析并提供；
   不把未附带估计解释为零需求/无限预算。保留协议的执行和材料需求。
8. sequence_groups 保留原计划全部组及完整成员，不把未选中的成员从
   all/any 组删除。组引用，以及 issue 的 affected_target_refs 和两种
   milestone refs，按 source.plan_id 的完整计划解析，可以指向未展开
   对象；其他执行定义引用应在本 context 中可解析。
   选中步骤的必需生产者若不在本次执行范围，需外层输入绑定先前执行的
   实际产物及验收证据，否则保持待满足。回查到计划规格不等于取得产物。
9. context 的 sequence/plan completion 条件保持上游含义，不自动降级。
   baseline 的局部复现成功、checker 自检、最终任务隔离分别记录在后续
   结果 contract；只有完成所有适用义务才能给相应整体完成结论。
10. EnvBuildResult、WorkspaceRef/StateRef 和执行预算由外层输入提供。
    环境步骤的复用需要真实状态、产物和检查证据绑定，不在本 context
    中改写为 pass。source.snapshot_ref 是只读来源，不是执行写入目标。

以下新定义只要求字段及基本类型；上述引用闭包、值保真、来源一致性、
依赖完整性和完成范围由后续独立 validation/stage 实现。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import (
    ExecutionRequirement,
    MaterialRequirement,
)
from ..quality_suitability_triage.triage import TriageScope
from ..reproducibility_analysis.acceptance import AcceptanceCriterion, OracleSpec
from ..reproducibility_analysis.artifact import ArtifactSource
from ..reproducibility_analysis.common import (
    SCHEMA_VERSION,
    CheckStatus,
    ContractModel,
    DocumentRef,
    EvidenceRef,
    GitCommitSha,
    MilestoneRef,
    NonEmptyStr,
)
from ..reproducibility_analysis.handoff import DeferredWorkItem, StageStatus
from ..reproducibility_analysis.milestone import MilestoneInput
from ..reproducibility_analysis.protocol import ProtocolAssumption, ProtocolParameter
from ..reproducibility_analysis.sequence import SequenceGroup
from ..reproducibility_analysis.target import ClaimRef


class ReproductionContextSource(ContractModel):
    """由 stage 从固定报告提取的身份和原始范围，不由模型重新推断。"""

    report_ref: DocumentRef = Field(description="完整 ReproducibilityReport 的可解析位置与实际字节 SHA-256。")
    report_id: NonEmptyStr
    input_id: NonEmptyStr = Field(description="上游 report.input.input_id；不是新 baseline 调用的 input_id。")
    plan_id: NonEmptyStr = Field(description="上游 report.analysis.plan.plan_id；与 report_ref 共同绑定该计划版本。")
    source_id: NonEmptyStr
    commit_sha: GitCommitSha
    snapshot_ref: NonEmptyStr = Field(description="固定原源码快照的只读来源；baseline 在外层指定的 workspace 执行。")
    scope: TriageScope = Field(description="原 report.input.scope，保留 workflow、全部论文/数据集及范围说明。")
    report_status: StageStatus = Field(description="原报告终止状态；completed 不代表已复现。")
    stop_reason: NonEmptyStr = Field(description="原停止原因；提前停止不能被裁剪隐藏。")


class ReproductionTargetContext(ContractModel):
    """保留目标边界和具体来源命题，组件映射和修订过程从原报告回查。"""

    target_id: NonEmptyStr
    objective: NonEmptyStr
    target_kind: Literal["paper_result", "method_property", "workflow_behavior"]
    scope: NonEmptyStr = Field(description="目标覆盖条件和边界；方法性质复现不能扩大为整篇论文复现。")
    scope_change_reason: NonEmptyStr | None = Field(description="沿用原值；非空不自动授权扩大范围。")
    claims: list[ClaimRef] = Field(description="原始来源命题及定位，供工厂读取参考依据。")
    protocol_refs: list[NonEmptyStr]
    acceptance_criteria_refs: list[NonEmptyStr]


class ReproductionProtocolContext(ContractModel):
    """保留方法参数、前提、步骤、评价方式与需求；静态资源估计按需回查。

    复用参数和前提子类型，保留 basis/justification、未决问题及条件文字。
    材料的 availability 是上游静态观察，不以 env 构建结果覆盖这里的历史值。
    当前材料和环境是否可用由外层输入及实际检查提供。
    """

    protocol_id: NonEmptyStr
    description: NonEmptyStr
    input_artifact_refs: list[NonEmptyStr]
    parameters: list[ProtocolParameter]
    assumptions: list[ProtocolAssumption]
    procedure: list[NonEmptyStr] = Field(description="完整保留科学过程和方法约定，不能裁成仅有命令名称的列表。")
    evaluation_method: NonEmptyStr
    randomness_controls: list[NonEmptyStr] = Field(description="保留种子、重复和对齐约定；[] 不证明确定性。")
    execution_requirements: list[ExecutionRequirement]
    material_requirements: list[MaterialRequirement]
    schedule_assumptions: NonEmptyStr | None
    pending_issue_refs: list[NonEmptyStr]


class ReproductionArtifactContext(ContractModel):
    """输入材料/计划产物的规格；实际输出位置、版本和哈希由执行结果绑定。"""

    artifact_id: NonEmptyStr
    kind: Literal[
        "code", "dataset", "model", "configuration", "environment",
        "numerical_result", "diagnostic", "report", "figure", "other",
    ]
    origin: Literal["provided", "milestone_output"] = Field(description="已有材料或计划输出；均不单独证明实际可用。")
    description: NonEmptyStr
    content_spec: NonEmptyStr = Field(description="完整保留格式、维度、单位、变量身份及其他内容要求。")
    format: NonEmptyStr | None
    source: ArtifactSource | None = Field(description="原材料位置和已知版本；不能给未来输出编造路径/哈希。")
    intended_exposure: Literal["agent_visible", "protected", "undecided"] = Field(
        description="最终任务包装的可见性意图；agent_visible 指未来解题者，不代表工厂必须隐藏参考答案。",
    )


class ReproductionMilestoneContext(ContractModel):
    """当前 sequence 中一个完整执行步骤，保留其输入与验收关系。

    工厂可以使用参考解反复执行和修复。kind/purpose 不决定步骤是否删除，
    也不表示未来解题 agent 已在答案隔离条件下完成过这个步骤。
    """

    milestone_id: NonEmptyStr = Field(description="原 milestone ID；在所属 sequence 内唯一。")
    objective: NonEmptyStr
    kind: Literal["prepare", "repair", "clarify", "reproduce", "verify", "aggregate"]
    purpose: Literal["reference_preparation", "task_candidate", "both"]
    target_refs: list[NonEmptyStr]
    protocol_refs: list[NonEmptyStr]
    depends_on: list[NonEmptyStr] = Field(description="同一 sequence 的真实前序 milestone ID；保留原依赖。")
    inputs: list[MilestoneInput] = Field(description="保留 artifact、生产者和 required_criteria_refs；不重造同名产物替代消费。")
    precondition_refs: list[NonEmptyStr]
    operation: NonEmptyStr = Field(description="原操作及必要方法约束；修复和核验均为待执行工作。")
    expected_output_refs: list[NonEmptyStr]
    acceptance_criteria_refs: list[NonEmptyStr]
    editable_targets: list[NonEmptyStr] = Field(description="保留原修改范围；[] 不等于可任意修改。")


class ReproductionSequenceContext(ContractModel):
    """一条被选中的完整序列；数组顺序不代替 DAG 和实际产物连续性。"""

    sequence_id: NonEmptyStr = Field(description="最终 plan 的原 sequence ID，与上游 triage 候选 ID 区分。")
    objective: NonEmptyStr
    target_refs: list[NonEmptyStr]
    protocol_refs: list[NonEmptyStr]
    initial_input_refs: list[NonEmptyStr]
    milestones: list[ReproductionMilestoneContext] = Field(
        description="保留该 sequence 全部步骤；原计划为空时保留 [] 并交输入校验处理，不解释为完成。",
    )
    final_output_refs: list[NonEmptyStr]
    completion_criteria_refs: list[NonEmptyStr] = Field(description="原整体验收条件；不由局部通过的数量替代。")


class ReproductionIssueContext(ContractModel):
    """保留每个问题的实际处理义务，移出重复的上游来源检查映射。

    同一根因的不同记录不按名称或共同 criterion 启发式合并；保留原 issue_id，
    支持执行结果逐项回填。owner_stage 是原责任归属，不自动给当前 agent
    分配全部跨阶段工作；handoff/out_of_scope 不等于执行修复已成功。
    affected_target_refs 和两种 milestone refs 在完整 source.plan_id 中解析；
    它们不会自动把未选中的 sequence 加入本次执行。closure_criteria_refs
    的定义则需要随 context 提供，便于保留真实关闭要求和条件。
    """

    issue_id: NonEmptyStr
    category: Literal["defect", "evidence_gap", "conflict", "access_gap", "other"]
    finding: NonEmptyStr = Field(description="原具体问题、影响与已知范围，保留 fail/unknown 事实。")
    action: Literal["repair", "verify", "clarify", "handoff", "out_of_scope"]
    handling_reason: NonEmptyStr = Field(description="保留处置理由及其中的适用条件，不把条件性/可选工作改成必做。")
    owner_stage: NonEmptyStr
    disposition: Literal["open", "resolved_by_analysis", "out_of_scope"] = Field(
        description="原问题状态；resolved_by_analysis 只涉及静态分析命题，不能解释为运行通过。",
    )
    affected_target_refs: list[NonEmptyStr]
    resolving_milestone_refs: list[MilestoneRef]
    blocked_milestone_refs: list[MilestoneRef] = Field(description="须等待问题关闭的步骤；不能用处理问题的步骤替代。")
    closure_criteria_refs: list[NonEmptyStr]
    required_evidence: list[NonEmptyStr] = Field(description="未来关闭问题必须取得的证据，不能作为已取得证据输出。")


class ReproductionContext(ContractModel):
    """供工厂参考复现使用的固定上游执行视图，不含本次执行结果。

    source.report_ref + source.plan_id 定义所有原 ID 的命名空间；sequences
    本身就是本次选择，不另维护一份容易漂移的 selected_sequence_ids。
    根级 definitions 集中保存并供 ID 引用，不在每个 milestone 重复嵌入。

    AcceptanceCriterion、ExpectedOutcome、ComparisonRule 和 OracleSpec
    沿用上游语义：预期、容差、归一化、重复次数和 pending 均保持原值。
    复现得到的 observed、参考产物及 checker 状态写入执行结果，不反写
    这些预期。尚未确定的规格需有依据地确定和记录，不能静默补零或 pass。

    此 context 允许覆盖多阶段的参考准备工作；选择哪些步骤复用前置证据、
    实际执行或继续交接，由 stage 和执行结果明确记录。最终任务是否隔离、
    verifier 完成哪些自检与参考复现结论相互区分，不自动修改原完成条件。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    source: ReproductionContextSource
    objective: NonEmptyStr = Field(description="原 plan.objective；当前实际执行范围由 sequences 明确。")
    planning_coverage: CheckStatus = Field(description="原 analysis.coverage.status；静态规划覆盖，不是执行就绪或复现结论。")
    planning_pending_checks: list[NonEmptyStr] = Field(description="原 analysis.coverage.pending_checks，保留未显式进入 issue 的待查提示。")
    sequences: list[ReproductionSequenceContext] = Field(min_length=1, description="调用方选中的完整最终序列；至少一条，不默认全选。")
    targets: list[ReproductionTargetContext]
    protocols: list[ReproductionProtocolContext]
    artifacts: list[ReproductionArtifactContext]
    oracles: list[OracleSpec] = Field(description="参考依据、适用范围、来源共享情况和定位；允许使用作者实现与论文结果。")
    acceptance_criteria: list[AcceptanceCriterion] = Field(description="所有入选验收及关闭条件的原规格，完整保留预期与比较方式。")
    issues: list[ReproductionIssueContext] = Field(description="全部上游 open 问题及入选定义所引用的其他问题；相似记录不自动合并。")
    sequence_groups: list[SequenceGroup] = Field(description="原计划全部组及完整成员，按 source.plan_id 解析；不能裁短 all/any 的成员。")
    plan_completion_criteria_refs: list[NonEmptyStr] = Field(description="原 plan.completion_criteria_refs；定义随 context 提供，不意味着本次已覆盖整个 plan。")
    deferred_items: list[DeferredWorkItem] = Field(description="原 report.deferred_items；保留实际 blocks_execution，未完成规划不会自动变成可执行步骤。")
    reference_evidence: list[EvidenceRef] = Field(description="被移出对象字段的必要来源定位集合，按原 evidence_id 去重；完整审计链仍在固定报告。")


__all__ = [
    "ReproductionContextSource", "ReproductionTargetContext",
    "ReproductionProtocolContext", "ReproductionArtifactContext",
    "ReproductionMilestoneContext", "ReproductionSequenceContext",
    "ReproductionIssueContext", "ReproductionContext",
]
