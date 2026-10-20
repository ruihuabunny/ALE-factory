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

投影约定：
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
4. issues 包含完整计划全部 open 问题，再补上入选定义所引用的
   out_of_scope 记录。resolved_by_analysis 不保留正文；被保留定义引用
   的已解决 ID 放入 resolved_issue_refs，按固定报告定位，不重新派发。
   deferred_items 和 planning_pending_checks 原样保留。不能只靠
   sequence 引用遍历或责任阶段过滤未解决问题。
   相似问题保持独立 ID；一次执行可以为多个问题提供证据，但逐项判定关闭。
5. 移出常驻 context 的字段包括 plan_changes、analysis.summary、
   coverage 的说明/证据；sequence/milestone 的 rationale 和未解决
   issue.analysis_check 原样保留，后者不表示本阶段已执行通过。
   component_refs、source_sequence_refs、source_milestone_refs 和
   issue.source_checks 保留原值；其中 paper_id 是逐对象的论文绑定，
   不能用 source.scope.paper_ids 的总清单替代，也不能假定一个 workflow
   只对应一篇论文。共享对象可有多个论文绑定，不拆开共享执行 DAG。
   保留 issue.handling_reason，
   因为它可能声明“仅当要求版本追溯时”等真实适用条件。
   移出的来源材料通过 source.report_ref 和原对象 ID 回查；不是删除历史。
6. reference_evidence 汇集投影对象被移出的顶层 evidence，并按原 ID
   去重；各对象的 evidence_refs 保留原对象到这些证据的关联，不能只剩
   一份无归属的证据集合。保留论文页码、源码位置、basis 及 summary。同 ID 不同内容是
   输入一致性问题，不能覆盖。ClaimRef、OracleSpec 等保留的子模型不
   删除自身证据；已在这些子模型完整出现的证据可不再加入该集合。
7. protocols 保留静态 resource_estimates、执行和材料需求，以及其中
   的原组件绑定；估计不是已测消耗。实际预算及执行约束由外层
   BaselineReproductionInput 解析并提供，不从静态估计自动推定。
8. sequence_groups 保留原计划全部组及完整成员，不把未选中的成员从
   all/any 组删除。组引用，以及 issue 的 affected_target_refs 和两种
   milestone refs，按 source.plan_id 的完整计划解析，可以指向未展开
   对象；其他执行定义引用应在本 context 中可解析。
   选中步骤的必需生产者若不在本次执行范围，需外层输入绑定先前执行的
   实际产物及验收证据，否则保持待满足。回查到计划规格不等于取得产物。
9. context 的 sequence/plan completion 条件保持上游含义，不自动降级。
   baseline 的局部复现成功、checker 自检、最终任务隔离分别记录在后续
   结果 contract；只有完成所有适用义务才能给相应整体完成结论。
10. workflow、repositories 和 sequence_repository_bindings 由调用方从固定
    workflow 定义冻结，明确所有 repo 来源、工作区内路径及多论文关系。
    它们不是 agent 推断的依赖，也不能把 source 的单个来源三元组当作完整目录。
    EnvBuildResult、WorkspaceRef/StateRef 和执行预算由外层输入提供。
    环境步骤的复用需要真实状态、产物和检查证据绑定，不在本 context
    中改写为 pass。source.snapshot_ref 是只读来源，不是执行写入目标。

schema_version=0.3 要求 workflow、完整 repo 目录及 sequence 绑定显式存在，
并保留 0.2 的多论文来源与证据关联。旧版本必须按固定报告和调用方提供的
完整 workflow 定义迁移，不能补空数组或凭单个来源推断其他 repo。

以下新定义只要求字段及基本类型；上述保留约定由投影器负责执行。
projection validation 仅检查实际保留的引用可解析到存在且非空的对象，
不要求裁剪前后的正文、ID 列表顺序、证据集合或覆盖范围逐项相等。
context 内部引用闭包、依赖关系和后续执行完成条件由各自 validation/stage 检查。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import (
    ExecutionRequirement,
    MaterialRequirement,
    ResourceEstimate,
)
from ..quality_suitability_triage.triage import TriageScope
from ..reproducibility_analysis.acceptance import AcceptanceCriterion, OracleSpec
from ..reproducibility_analysis.artifact import ArtifactSource
from ..reproducibility_analysis.common import (
    CheckResult,
    CheckStatus,
    ComponentRef,
    ContractModel,
    DocumentRef,
    EvidenceRef,
    GitCommitSha,
    MilestoneRef,
    NonEmptyStr,
    SourceCheckRef,
    SourceMilestoneRef,
    SourceSequenceRef,
)
from ..reproducibility_analysis.handoff import DeferredWorkItem, StageStatus
from ..reproducibility_analysis.input import TriageReportRef
from ..reproducibility_analysis.milestone import MilestoneInput
from ..reproducibility_analysis.protocol import ProtocolAssumption, ProtocolParameter
from ..reproducibility_analysis.sequence import SequenceGroup
from ..reproducibility_analysis.target import ClaimRef
from ..workspace import WorkflowRef
from .env_inspection import EnvRepositoryRef, SequenceRepositoryBinding


class ReproductionContextSource(ContractModel):
    """固定上游报告及计划的来源，不表示 workflow 只有一个执行 repo。

    source_id/commit_sha/snapshot_ref 保留报告的原始 provenance；实际全部
    执行 repo 由 ReproductionContext.repositories 绑定，不能强制每个 repo
    都匹配此三元组。跨独立报告的计划合并不由此 contract 隐式完成。
    """

    report_ref: DocumentRef = Field(description="完整 ReproducibilityReport 的可解析位置与实际字节 SHA-256。")
    report_id: NonEmptyStr
    upstream_triage: TriageReportRef = Field(description="原 report.input.upstream_triage；限定 source checks、候选 sequence/milestone 和 deferred_checks 的报告命名空间。")
    triage_context_ref: DocumentRef = Field(description="原 report.context_ref；按需取得上游论文/组件/数据集定义，不把局部 ID 当全局身份。")
    input_id: NonEmptyStr = Field(description="上游 report.input.input_id；不是新 baseline 调用的 input_id。")
    plan_id: NonEmptyStr = Field(description="上游 report.analysis.plan.plan_id；与 report_ref 共同绑定该计划版本。")
    source_id: NonEmptyStr = Field(description="上游报告原始来源的稳定 source_id，保留 provenance；不是 workspace 身份，也不替代完整 repositories 目录。")
    commit_sha: GitCommitSha
    snapshot_ref: NonEmptyStr = Field(description="固定原源码快照的只读来源；baseline 在外层指定的 workspace 执行。")
    scope: TriageScope = Field(description="原 report.input.scope，保留 workflow、全部论文/数据集及范围说明。")
    report_status: StageStatus = Field(description="原报告终止状态；completed 不代表已复现。")
    stop_reason: NonEmptyStr = Field(description="原停止原因；提前停止不能被裁剪隐藏。")


class ReproductionTargetContext(ContractModel):
    """保留目标边界、来源命题及逐论文组件映射；修订过程从原报告回查。"""

    target_id: NonEmptyStr
    objective: NonEmptyStr
    target_kind: Literal["paper_result", "method_property", "workflow_behavior"]
    scope: NonEmptyStr = Field(description="目标覆盖条件和边界；方法性质复现不能扩大为整篇论文复现。")
    scope_change_reason: NonEmptyStr | None = Field(description="沿用原值；非空不自动授权扩大范围。")
    claims: list[ClaimRef] = Field(description="原始来源命题及定位，供工厂读取参考依据。")
    component_refs: list[ComponentRef] = Field(description="原目标的全部论文/组件/步骤绑定；允许跨多篇论文，不按 component_id 单独去重。")
    protocol_refs: list[NonEmptyStr]
    acceptance_criteria_refs: list[NonEmptyStr]
    evidence_refs: list[NonEmptyStr] = Field(description="原对象顶层 evidence 的 ID，正文在 reference_evidence 中；[] 仅表示原对象未提供。")


class ReproductionProtocolContext(ContractModel):
    """保留方法参数、前提、步骤、评价方式、需求及资源估计中的来源关联。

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
    resource_estimates: list[ResourceEstimate] = Field(description="原静态估计及其中的组件/证据绑定；不作为本阶段实际预算或已测消耗。")
    schedule_assumptions: NonEmptyStr | None
    pending_issue_refs: list[NonEmptyStr]
    evidence_refs: list[NonEmptyStr] = Field(description="原协议顶层证据 ID；参数、前提和需求子模型仍保留自身完整证据。")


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
    component_refs: list[ComponentRef] = Field(description="原材料关联的论文/组件/步骤；共享材料的多个来源全部保留。")
    evidence_refs: list[NonEmptyStr] = Field(description="原材料规格的顶层证据 ID，引用 reference_evidence。")


class ReproductionMilestoneContext(ContractModel):
    """当前 sequence 中一个完整执行步骤，保留其输入与验收关系。

    工厂可以使用参考解反复执行和修复。kind/purpose 不决定步骤是否删除，
    也不表示未来解题 agent 已在答案隔离条件下完成过这个步骤。
    """

    milestone_id: NonEmptyStr = Field(description="原 milestone ID；在所属 sequence 内唯一。")
    source_milestone_refs: list[SourceMilestoneRef] = Field(description="原上游步骤的完整命名空间；不改成当前 plan 的步骤 ID。")
    objective: NonEmptyStr
    kind: Literal["prepare", "repair", "clarify", "reproduce", "verify", "aggregate"]
    purpose: Literal["reference_preparation", "task_candidate", "both"]
    rationale: NonEmptyStr = Field(description="原步骤的设计目的和适用边界；与 operation 一同原样保留。")
    target_refs: list[NonEmptyStr]
    protocol_refs: list[NonEmptyStr]
    component_refs: list[ComponentRef] = Field(description="原步骤对应的全部论文/实验/评估组件；同名 exp_1 等按 paper_id 区分。")
    depends_on: list[NonEmptyStr] = Field(description="同一 sequence 的真实前序 milestone ID；保留原依赖。")
    inputs: list[MilestoneInput] = Field(description="保留 artifact、生产者和 required_criteria_refs；不重造同名产物替代消费。")
    precondition_refs: list[NonEmptyStr]
    operation: NonEmptyStr = Field(description="原操作及必要方法约束；修复和核验均为待执行工作。")
    expected_output_refs: list[NonEmptyStr]
    acceptance_criteria_refs: list[NonEmptyStr]
    editable_targets: list[NonEmptyStr] = Field(description="保留原修改范围；[] 不等于可任意修改。")
    evidence_refs: list[NonEmptyStr] = Field(description="原步骤顶层证据 ID，引用 reference_evidence。")


class ReproductionSequenceContext(ContractModel):
    """一条被选中的完整序列；数组顺序不代替 DAG 和实际产物连续性。"""

    sequence_id: NonEmptyStr = Field(description="最终 plan 的原 sequence ID，与上游 triage 候选 ID 区分。")
    source_sequence_refs: list[SourceSequenceRef] = Field(description="原候选的 report_id/sequence_id 绑定；不根据名称或单篇论文重猜来源。")
    objective: NonEmptyStr
    rationale: NonEmptyStr = Field(description="原序列的目标组织和范围说明，不按单篇论文重新摘要。")
    target_refs: list[NonEmptyStr]
    protocol_refs: list[NonEmptyStr]
    initial_input_refs: list[NonEmptyStr]
    milestones: list[ReproductionMilestoneContext] = Field(
        description="保留该 sequence 全部步骤；原计划为空时保留 [] 并交输入校验处理，不解释为完成。",
    )
    final_output_refs: list[NonEmptyStr]
    completion_criteria_refs: list[NonEmptyStr] = Field(description="原整体验收条件；不由局部通过的数量替代。")
    evidence_refs: list[NonEmptyStr] = Field(description="原序列顶层证据 ID，引用 reference_evidence。")


class ReproductionIssueContext(ContractModel):
    """保留每个问题的实际处理义务及逐论文来源检查映射。

    同一根因的不同记录不按名称或共同 criterion 启发式合并；保留原 issue_id，
    支持执行结果逐项回填。owner_stage 是原责任归属，不自动给当前 agent
    分配全部跨阶段工作；handoff/out_of_scope 不等于执行修复已成功。
    affected_target_refs 和两种 milestone refs 在完整 source.plan_id 中解析；
    它们不会自动把未选中的 sequence 加入本次执行。closure_criteria_refs
    的定义则需要随 context 提供，便于保留真实关闭要求和条件。
    """

    issue_id: NonEmptyStr
    source_checks: list[SourceCheckRef] = Field(description="原问题的全部来源检查，包括 paper_id、object_ids、report_id 与 pointer；空 paper_id 不推断为第一篇论文。")
    category: Literal["defect", "evidence_gap", "conflict", "access_gap", "other"]
    finding: NonEmptyStr = Field(description="原具体问题、影响与已知范围，保留 fail/unknown 事实。")
    action: Literal["repair", "verify", "clarify", "handoff", "out_of_scope"]
    handling_reason: NonEmptyStr = Field(description="保留处置理由及其中的适用条件，不把条件性/可选工作改成必做。")
    owner_stage: NonEmptyStr
    disposition: Literal["open", "out_of_scope"] = Field(
        description="原未解决/范围外状态；已解决问题仅按需保留在 resolved_issue_refs，不携带正文。",
    )
    analysis_check: CheckResult | None = Field(description="原静态分析检查及证据关联；不表示本阶段已执行或复现通过。")
    affected_target_refs: list[NonEmptyStr]
    resolving_milestone_refs: list[MilestoneRef]
    blocked_milestone_refs: list[MilestoneRef] = Field(description="须等待问题关闭的步骤；不能用处理问题的步骤替代。")
    closure_criteria_refs: list[NonEmptyStr]
    required_evidence: list[NonEmptyStr] = Field(description="未来关闭问题必须取得的证据，不能作为已取得证据输出。")
    evidence_refs: list[NonEmptyStr] = Field(description="原问题顶层证据 ID，引用 reference_evidence；保留逐问题的证据归属。")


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

    schema_version: Literal["0.3"] = "0.3"
    workflow: WorkflowRef = Field(description="本次执行唯一绑定的固定 workflow 定义及全部论文范围；与 workspace、inspection、build 沿用同一绑定。")
    repositories: list[EnvRepositoryRef] = Field(min_length=1, description="该 workflow 完整的固定 repo 目录，含各自源码版本、repo_path 和多论文绑定；辅助 repo 可无论文归属。")
    sequence_repository_bindings: list[SequenceRepositoryBinding] = Field(min_length=1, description="完整覆盖所选 sequence 的 repo 绑定，可一条 sequence 使用多个 repo，也可多个 sequence 共享 repo；不从 source 的单个三元组推断。")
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
    issues: list[ReproductionIssueContext] = Field(description="全部上游 open 问题，以及入选定义仍引用的 out_of_scope 记录；不包含 resolved_by_analysis 正文，相似未解决问题不合并。")
    resolved_issue_refs: list[NonEmptyStr] = Field(description="保留定义仍引用的已解决 issue ID；只提供 source.report_ref/source.plan_id 内的定位，不携带正文、不重新进入 repair。")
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
