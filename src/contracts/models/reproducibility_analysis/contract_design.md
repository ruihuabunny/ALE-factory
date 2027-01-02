# reproducibility-analysis contract 草稿


## 1. 核心层级

| 模型 | 责任 |
| --- | --- |
| `ReproductionPlan` | 固定 workflow scope 的整体方案和对象目录 |
| `MilestoneSequence` | 一个明确目标的完整依赖图、起点、终点与整体验收 |
| `MilestonePlan` | 一步工作的输入、前置条件、操作、输出与局部验收 |

`ReproductionPlan.sequences` 持有序列，序列通过 `milestones` 持有步骤。
target、protocol、artifact、oracle、criterion、issue 的定义集中在 plan，其他位置通过 ID 引用。
这种组织方式保留类型化对象，同时减少在每个 milestone 下反复嵌入同一份材料和规则。

## 2. 文件与阅读顺序

| 文件 | 内容 |
| --- | --- |
| `common.py` | 复用公共类型；文档、上游序列/步骤、当前步骤、上游检查引用 |
| `artifact.py` | `ArtifactSource`、`ArtifactSpec` |
| `acceptance.py` | `OracleSpec`、`ExpectedOutcome`、`ComparisonRule`、`AcceptanceCriterion` |
| `target.py` | `ClaimRef`、`ReproductionTarget` |
| `protocol.py` | 参数、假设与 `ReproductionProtocol` |
| `milestone.py` | 输入产物绑定与 `MilestonePlan` |
| `sequence.py` | `MilestoneSequence`、`SequenceGroup` |
| `issues.py` | `IssueResolutionPlan` |
| `changes.py` | `PlanChange`、旧/新对象引用及变更类型 |
| `plan.py` | 整体 `ReproductionPlan` |
| `input.py` | 上游报告引用与 `ReproducibilityInput` |
| `context.py` | collection 聚合的独立 `TriageContext` 输入视图 |
| `report.py` | agent 的 `ReproducibilityAnalysis` 与 stage 的 `ReproducibilityReport` |
| `handoff.py` | stage 终止状态、未整合候选引用、延期工作和错误摘要 |
| `run.py` | 顶层 schema 的导出与模型结构校验 |
| `__init__.py` | 显式导出本包模型 |
| `prompt_context.py` | 从交接记录提取规划和路由各自需要的字段 |

审阅时可先看 `artifact.py`、`acceptance.py`，再看 `milestone.py`、`sequence.py`、`plan.py`。
输入和报告外壳可以最后调整。
本轮重点审阅 `changes.py`、`report.py` 及第 9 节的修订示例。

## 3. 分析与执行的边界

本阶段定义怎样复现、修复和核验，记录实际完成的静态材料核对。
未来的运行记录再保存真实命令、产物路径与哈希、检查结果、资源测量和 checkpoint。

- `ArtifactSpec.origin=milestone_output` 声明将生成的产物，不代表已经存在。
- `AcceptanceCriterion` 表达验收命题，不带执行后的 pass/fail。
- `ResourceEstimate` 继续表示有依据的静态区间估计。
- `IssueResolutionPlan.disposition=open` 表示尚待处理，安排了步骤仍然是 open。
- `ReproducibilityAnalysis.coverage=pass` 只说明其声明范围内的分析完整性。
- `ReproducibilityAnalysis.plan_changes` 说明本轮怎样修订计划，不表示修改过源码或完成修复。

`run.py` 导出已注册的顶层 schema，并支持模型结构校验。collection、agent、
stage 和语义验证已接入；未新增阶段级准入 policy 或 `ready/reject` 聚合规则。
agent 的分析输出 schema 不承担运行报告职责。

每个已启动且能完成持久化的 workflow 在终止时均输出 `reproducibility_report.json`，
包括 router stop、重复任务触发 no progress、调用/轮数/时间预算耗尽，以及捕获到的异常。
收尾由 stage 确定性执行，不额外调用 finalizer，也不突破 agent 预算。

- `status` / `stop_reason` 记录真实终止状态；仅 `completed` 表示当前材料的规划完成。
- `analysis` 为最后通过全局语义校验的版本；尚未得到时为 `null`，不制造空的成功计划。
- `pending_result_refs` 保留已通过局部校验的 available/stale 候选、实际内容 hash 和原 base。
  旧 analysis 之后产生的候选也必须交接；拒绝或重复结果只保留诊断，不作为可执行方案。
- `deferred_items` 逐项交接未完成规划、未解决反馈和待整合候选，包含来源文件/hash/pointer、
  责任 stage、后续动作、关闭条件及是否阻塞执行。context/materials/feedback 快照保留实际材料。
- `open_issue_refs` 引用已有 plan 内全部 open issue，复用其 `owner_stage`、阻塞步骤和验收要求，
  不再复制一份问题事实。完成规划仍可有待执行的 open issues。
- `failed` / `cancelled` 报告带 `error`；原异常继续抛出，并携带 `reproducibility_stage_result`，
  batch 用它保存报告索引，同时保留真实失败/取消状态。未启动的准备失败不伪造 workflow 报告。

stage 5 `repo_env_building` 应先读取报告状态及待办，再消费已规划的执行问题。
尚未整合或有冲突的规划仍由 `reproducibility_analysis` 负责，处理前不能直接执行相关候选。
本次不增加自动跨进程 resume 或 stage 5 调度器。报告与引用文件须一同保留，接收方读取时核对 hash。
不可写磁盘或强制杀进程时只能依赖此前已落盘的审计材料，不能保证终止报告。

报告语义由 `validation/reproducibility_analysis/semantics.py` 检查，结构/绑定与调用入口位于
该 validation 目录的 `run.py`。旧版报告缺少这些必填交接字段，不能据其存在推断已完成；
需要重新运行或从历史运行材料显式迁移，不能默认为 completed。

## 4. 输入与上游衔接

`ReproducibilityInput` 是调用方组装的固定输入，包含：

- 上游报告的引用、SHA-256、report ID 和原始 decision；
- source ID、commit、快照与复用的 `TriageScope`；
- 明确选定的上游候选 sequence IDs；
- 当前实际采用的 `ExecutionConstraints` 和固定预算文件引用；
- 本次分析的补充要求。

输入不嵌入完整 `TriageReport`。调用方仍需解析引用并实际向 agent 提供材料；
仅把文件路径写进 JSON 不能算已读取上游内容。

`allow`、`review`、`reject` 均可继续分析；`reject` 进入 repair 规划，保留原始决定与问题。
`unknown` 是 check status，不是第四种报告 decision。
`selected_source_sequence_ids=[]` 表示尚未指定候选，不自动代表全选。

上述 review/reject 路由针对 triage 决定。许可准入单独采用 `allow/review` 同等直接放行、`reject` 跳过；不从许可 review 或附带待查项生成实验 hard/precondition、blocked milestone 或规划缺口。所有规划、修订、router 和 finalizer 调用统一追加 [许可准入规则](../../../agents/prompts/shared/license_admission.md)，原许可事实保留。

收集上游问题时需要读取相关的原始 quality/suitability checks、deferred checks 和原因。
`required=False` 只影响强制准入，不删除事实；只读取 `decision_reasons` 会遗漏这些问题。
问题按选定 target 的相关性处理，范围外问题也保留来源及不适用理由。

### 上游路由与裁剪视图

上游 `TriageReport` 与 `SequenceDecision` 采用三种整体决定均可交接的约定，
整体 `reject` 进入 repair 规划。`viable_sequence_ids` 仍只含序列级 `allow`，
用于上游计数；本阶段显式选择可包含 `review/reject` 候选，不能只依赖该列表。

`TriageContext` 由 collection 聚合，按 `triage_context.schema.json` 归档并用于校验。新报告的 `workflow_context` 携带 Stage 3 原有的 workflow、仓库身份、摘要、数据集索引和 manifest 引用。实际范围由固定 scope 和选定候选确定。旧报告缺省时继续使用原有论文、组件和执行材料，无需重读 discovery 或许可文件。
`SequenceContext` 内嵌 `MilestoneContext`，其内嵌 `VerificationContext`；
checks、concerns、原因、延期记录和 evidence 在各自目录定义并引用。
所有来源 JSON Pointer 指向完整原报告；来源绑定及预算内容由调用方实际解析。
`preparation_gaps` 保留缺失或无法关联的材料，不伪造 verification 或事实状态。

模型另收固定的 `ReproducibilityInput`，其中保留报告引用、范围和本次执行约束。以下两种视图仅在调用时生成。

- `routing_context.schema.json` 描述 `RoutingAgentContext`。路由读取选中的序列和步骤、依赖、未决检查、原决定原因与延期项。范围外问题仍保存在完整交接记录中。
- `agent_context.schema.json` 描述 `ReproducibilityAgentContext`。规划、修复和归并保留检查原文、完整组件、方案和证据。evidence 是以 context_evidence_id 为键的字典。证据出现位置和问题分组过程保存在完整交接记录中。

## 5. target 与 protocol

`ReproductionTarget.target_kind` 有三个值：

| 值 | 目标含义 |
| --- | --- |
| `paper_result` | 重建明确的论文实验结果 |
| `method_property` | 核验方法的数学/计算性质 |
| `workflow_behavior` | 核验固定工作流的局部行为 |

每个 target 保存 scope、已有组件引用与具体来源命题。
实验有效性与来源命题是否得到支持分别表达；得到相反结论也必须如实记录。
提出 scope 变更需要说明，但说明本身不等于已获准扩展。

`ReproductionProtocol` 固定输入、参数、假设、过程、评估方法和随机性控制。
它复用上游 `ExecutionRequirement`、`MaterialRequirement`、`ResourceEstimate`，
记录还缺哪些材料或证据，不重复定义另一套资源单位与预算阈值。
并发假设用 `schedule_assumptions` 表达，备选方案的 wall time 不累计相加。

## 6. artifact 与 acceptance

同一个 artifact 在 plan 中定义一次，其语义由 `content_spec` 描述。
文件路径之外，需要明确适用的字段、格式、单位、变量身份、维度等内容。
修改同一路径产生的新状态使用新 artifact ID，避免下游无法分辨输入版本。

验收规则由以下对象组成：

| 对象 | 要回答的问题 |
| --- | --- |
| `OracleSpec` | 依据是什么、在哪里、是否独立、有哪些限制？ |
| `ExpectedOutcome` | 应得到什么值、关系、性质或参考产物？ |
| `ComparisonRule` | 按什么规则比较，容差和标准化依据是什么？ |
| `AcceptanceCriterion` | 检查哪个 observable、怎样取得它、要保存什么证据？ |

expected/tolerance 尚未确定时明确保留 pending issue。
`null` 不自动变为 0；参考实现与独立数学依据不能自动视为相同的证据等级。
`intended_exposure=protected` 是任务包装意图，不代表真实的文件隔离已实现。

target/plan 层的验收只引用各适用方案共有的条件。
某条备选产物专有的验收放入对应 sequence，避免 any 组被隐式变成 all。

## 7. milestone 与 sequence 的具体关系

以局部“构造检测夹具，再复用夹具做割检查”的计划为例：

| 对象 | 草稿中的表达 |
| --- | --- |
| 已有源码材料 | `ArtifactSpec(artifact_id="source", origin="provided", ...)` |
| 第一步的夹具 | `ArtifactSpec(artifact_id="fixture", origin="milestone_output", ...)` |
| 第二步的检查产物 | `ArtifactSpec(artifact_id="cut_audit", origin="milestone_output", ...)` |
| 第一步 | `milestone_id="m1"`，输入 source，输出 fixture |
| 第二步 | `milestone_id="m2"`，`depends_on=["m1"]`，消费 fixture |
| 第二步输入绑定 | `artifact_ref="fixture"`，`producer_milestone_id="m1"` |
| 消费前要求 | 输入的 `required_criteria_refs` 引用 fixture 必须满足的条件 |
| 序列终点 | `final_output_refs=["cut_audit"]`，另有整体 completion criteria |

这里的省略号用于说明结构，不是完整可执行示例。

`depends_on` 表达先后关系，输入引用表达真正的产物依赖。
执行阶段应绑定前序验收通过的真实产物，而不是另造一个同名文件。
列表顺序只是展示顺序，依赖决定允许的执行顺序；独立节点可以并发。

`MilestonePlan.kind` 描述 prepare/repair/clarify/reproduce/verify/aggregate。
`purpose` 区分 reference_preparation、task_candidate、both。
环境准备等工厂内部工作不自动成为最终训练/评测任务。

每条序列的 `source_sequence_refs`、每步的 `source_milestone_refs` 只记录来源 lineage，
包括未发生实质变化的对象。`rationale` 解释当前对象的设计目的与边界。
拆分、合并、新增、修订等变更操作及其理由集中写入 `analysis.plan_changes`，
不在各层 `rationale` 重复保存变更日志。消费者不得仅凭来源引用推断发生了什么修改。

第一版仅支持 sequence 内的产物依赖。共享必需中间状态的步骤放在同一
sequence 内，组成分支 DAG；跨序列主要表达备选或独立的共同组成部分。

### 多序列组合

`SequenceGroup.completion_mode` 显式表达：

- `any`：组内是可替代方案，至少完成一条即可满足该组目标。
- `all`：组内各条共同构成目标，全部完成才满足该组目标。

计划中的所有 groups 都是必需的，第一版每条 sequence 只属于一个 group。
一个计划仅有一条 sequence 时，也放入一个单成员 group，保持组合语义一致。
这只定义计划关系，不自动选择或执行候选。

## 8. 问题处理与关闭条件

`IssueResolutionPlan` 保留上游 `SourceCheckRef`，通过 report ID 与 JSON Pointer
定位事实记录，另存规则路径和原始 check status。review 不会被自动解释成 fail。
同一根因可关联多项检查，后续由若干 milestone 共同处理。

| action | 适用情形 |
| --- | --- |
| `repair` | 已确认的实现、配置或材料缺陷 |
| `verify` | 尚缺运行、数值、资源等证据 |
| `clarify` | 文档、论文、代码或参考值之间的冲突 |
| `handoff` | 需要其他阶段处理，并保留责任阶段与所需证据 |
| `out_of_scope` | 与选定目标无关，明确保留理由 |

`resolving_milestone_refs` 指向处理问题的步骤；`blocked_milestone_refs` 指向
问题解决前不能开始的步骤；`closure_criteria_refs` 和 `required_evidence` 定义关闭条件。
不能因为写好了修复计划就标记 resolved。

`PlanChange.issue_refs` 单向引用 `plan.issue_resolutions` 中的 issue ID；
issue 不再反向保存一份 change ID 列表。issue 中的 milestone 引用一律指向最终 plan，
不使用 change ID 代替执行步骤，也不引用已经删除的旧 milestone。

`resolved_by_analysis` 仅用于本阶段静态证据已经解决的命题，并用
`analysis_check` 记录范围和证据；资源实测、修复成功等仍由未来执行结果确认。

## 9. repair 的输出格式

一次分析同时输出最终完整计划和净变更记录：

| 字段 | 内容 |
| --- | --- |
| `analysis.plan` | 修订后的完整方案，包括保留的对象与新增/修改的对象 |
| `analysis.plan_changes` | 上游候选到最终方案的 `PlanChange` 列表 |
| `analysis.plan.issue_resolutions` | 问题事实、处置方案、负责步骤与关闭条件 |

从概念上看，`R(上游候选, issues, constraints) = (完整新计划, changes)`。
执行方直接使用新计划，不必先运行 patch 才能得到可读取的方案。

### 变更与修复步骤的区别

- `PlanChange` 修改计划的表达，例如插入修复步骤、拆分序列、调整产物依赖。
- `MilestonePlan.kind="repair"` 声明未来实际修改代码、配置或材料的工作。
- `IssueResolutionPlan` 规定问题关闭条件，写出了上述两者仍不能声称问题已解决。

一个 repair milestone 应明确待修复输入、operation、修复后的新产物及验收。
修改同一路径也使用不同的前后 artifact ID；修复结果可以由该步骤的验收或后续 verify 步骤核验。

### before 与 after 的命名空间

`SourcePlanObjectRef` 包含 `report_id`、`result_pointer`、`object_kind` 和可空的 `object_id`。
本版 before 只引用本轮 `input.upstream_triage` 绑定的固定上游报告，版本由输入 SHA-256 确定。
JSON Pointer 始终相对于完整报告，不相对于之后可能构造的裁剪视图。
上游无 ID 的验收文字等片段使用 pointer 定位，`object_id=null`，不编造 ID。

`PlanObjectRef` 包含 `object_kind`、`object_id` 和可空的 `sequence_id`。
after 只引用本轮 `analysis.plan` 的最终对象；milestone 必须带所属 sequence ID，
其他对象的 ID 在 plan 对应集合内解析。criterion 对应 `acceptance_criteria`，
sequence_group 对应 `sequence_groups`，plan 类型引用根 `plan_id`。

旧/新引用均不重复嵌入完整对象。变更列表是相对同一上游基准的净差异，
没有隐含的 patch 顺序，也不把本轮中间草稿写成 before。
当前不提供以上一轮 ReproductionPlan 为基准的通用补丁 API。

### operation 语义

| operation | before → after | 用途 |
| --- | --- | --- |
| `add` | 0 → 1 或多个 | 新增步骤、序列或相关计划对象 |
| `revise` | 1 → 1 | 修改同一角色对象的计划内容 |
| `split` | 1 → 多个 | 拆分 milestone 或 sequence |
| `merge` | 多个 → 1 | 合并 milestone 或 sequence |
| `remove` | 1 或多个 → 0 | 删除不再适用的对象并保留原因 |
| `relink` | 1 → 1 | 修改对象的依赖、输入绑定、协议/验收引用或组关系 |

`revise`、`relink` 的前后角色相同；`split`、`merge` 的全部端点也保持同类。
before/after 是一项变更的整体对象集合，不是按数组下标配对的批处理。
拆分/合并的父对象不要求再为其中每个无独立变化的子对象重复生成 change。
真正新增或变化的共享对象及其最终引用仍需在完整 plan 中定义清楚。
删除不能消除必须完成的目标、验收要求或未关闭的问题。

正常的 schema 投影、ID 规范化不单独记录为实质变更；否则会将所有建模步骤
误作 repair。没有关联 issue 的合理计划扩展可以填写 `issue_refs=[]`，但必须说明 reason。

### 示例：为原实验步骤补上修复与验证

假设上游 `seq_original` 只有 `seq_original.m_run`，分析发现参数解析缺陷。
最终 `seq_repaired` 包含以下步骤（示意 ID，不对应真实运行证据）：

| 最终 milestone | 工作 | depends_on |
| --- | --- | --- |
| `m_fix` | 修改参数解析，产生 `repaired_code` | `[]` |
| `m_check` | 检查正常与边界输入，产生 `repair_check_record` | `["m_fix"]` |
| `m_run` | 使用已验证的代码运行原实验 | `["m_fix", "m_check"]` |

`m_run` 同时声明修复代码的生产依赖和检查记录的依赖，输入绑定分别指向实际产物。

可记录两个 add，分别加入修复/验证步骤及其新产物，再记录一个 relink。
下面是一条完整的 `PlanChange` 示意；它不是完整的分析结果，实际输出还需要
包含上述最终 plan 对象、对应 issue、协议和验收条件：

```json
{
  "change_id": "change_relink_run",
  "issue_refs": ["issue_argument_parser"],
  "operation": "relink",
  "before_refs": [
    {
      "report_id": "triage-example",
      "result_pointer": "/suitability_analysis/task_construction/sequential_milestone_candidates/0/milestones/0",
      "object_kind": "milestone",
      "object_id": "seq_original.m_run"
    }
  ],
  "after_refs": [
    {
      "object_kind": "milestone",
      "object_id": "m_run",
      "sequence_id": "seq_repaired"
    }
  ],
  "reason": "原实验步骤改为消费 repaired_code，并等待 m_check 对修复结果的核验；原实验目标保持原范围。",
  "evidence": []
}
```

该 issue 的 `resolving_milestone_refs` 可以包含 `m_fix` 和 `m_check`，
`blocked_milestone_refs` 包含 `m_run`，`closure_criteria_refs` 指向修复验收规则。
即使这些计划已写完，issue.disposition 仍为 `open`，直到后续获得实际关闭证据。

### 本轮接口变化

新增 `changes.py` 及 `ReproducibilityAnalysis.plan_changes` 必填列表；无实质变化时显式传 `[]`。
旧草稿 JSON 若缺少这个字段，需要由调用方按真实分析补充，不自动把遗漏解释为无变化。
保留现有 source/rationale 字段名，收窄它们的职责；没有引入 validator 或自动迁移代码。

## 10. 接入与依赖

模型已位于 `src/contracts/models/reproducibility_analysis/`。本包依赖项目现有的：

- `quality_suitability_triage.common`：基础模型、证据、状态与字符串/摘要类型；
- `quality_suitability_triage.ALE_suitability`：组件引用、执行/材料需求与资源估计；
- `quality_suitability_triage.suitability_policy`：执行约束与 grading mode；
- `quality_suitability_triage.triage`：`TriageScope`。

`context.py` 另复用上游论文/数据集身份、质量组件材料及 `DecisionReason`
等类型。若今后将共享类型移到跨阶段 common 包，应同步相关导入及 schema。
本说明按 2026-09-29 的 `reproducibility-analysis` 分支接口整理；contract
已定义不代表对应 collection、validator 或 stage 已执行。
