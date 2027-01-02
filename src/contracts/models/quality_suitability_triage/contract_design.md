# Quality–suitability–triage contracts 与交接

本阶段对固定来源、commit 和 workflow scope 进行静态质量/适用性分析。论文材料提供方法与实验依据；静态分析通过不表示已经运行实验、修复实现、复现论文结果或完成任务评分器。

| 文件 | 责任 |
| --- | --- |
| `common.py` | 共享类型、原始 `CheckResult`、`CheckRule` 和 `DeferredCheck` |
| `quality_policy.py`、`research_quality.py` | 质量规则及逐论文的 `QualityAnalysis` |
| `suitability_policy.py`、`ALE_suitability.py` | 执行/材料/构造/评分规则及 workflow 的 `SuitabilityAnalysis` |
| `triage.py` | `TriagePolicy`、`TriageScope`、stage 组装的 `TriageInput` |
| `agent_context.py` | `WorkflowContext` 保存工作流与数据索引，`TriageAgentContext` 补充所选论文和当前分析要求 |
| `report.py` | 逐论文绑定、序列决定、准入原因及完整 `TriageReport` |
| `run.py` | 本阶段所有已注册 schema 的导出和模型结构校验 |

## 上游输入

调用方读取固定 `RepoManifest` 和完整 `LicenseGateDecision`，保留文件引用、原始字节哈希、来源身份与 scope。工厂许可准入将 `allow/review` 同等直接放行，对 `reject` 返回跳过记录。许可 `review`、待查项和义务原样保留，但不重新阻断后续分析、构建和复现；质量/适用性结果不能把它们改写为许可事实已核实。triage 自身的 review/reject 保持独立处理规则。

`TriageInput` 保存完整绑定与 policy，供校验、聚合、报告和下游追溯。stage 对每次调用构建 `TriageAgentContext`，仅检查每条论文结果引用的 `evidence` 非空。模型可见当前 workflow、scope、固定版本、仓库和论文身份、数据集索引、manifest 引用与对应分析要求。索引用于匹配额外依赖，选定范围仍由 scope 表达。许可决定、许可策略和上游探测记录留在 stage。

质量分析每次提供一篇论文的身份和材料。适用性分析按 scope 顺序提供多篇论文的身份与材料、执行约束及实际预算。获取失败也保留材料记录。`agent_context.schema.json` 描述裁剪后的输入，分析输出和报告仍使用各自的 schema。

## 分析、聚合与报告

Quality agent 按论文输出 `QualityAnalysis`，stage 用 `PaperQualityAnalysis.paper_id` 绑定；suitability agent 输出固定 workflow scope 的 `SuitabilityAnalysis`。construction 保存候选及 milestones，verification 按 `sequence_id/milestone_id` 关联，保留原始检查与证据。

evaluator 按 policy 生成每条 `SequenceDecision`、根级决定、原因、`viable_sequence_ids` 和 `DeferredCheck`，stage 再组装报告。`allow/review/reject` 均可保存正常 `TriageReport`；agent 调用失败或非法结构仍是运行/验证错误。

`viable_sequence_ids` 恰好列出全部序列级 `allow`，用于 `min_viable_sequences` 计数。它不是所有可以继续分析的候选清单。局部 `review/reject` 不计数，也不直接否决其他备选；根级决定仍由公共规则、覆盖与候选数量等聚合。

## 交给 reproducibility-analysis

| 根级 `TriageReport.decision` | 交接约定 |
| --- | --- |
| `allow` | 继续细化计划，核验相关延期项、待查事项与现有验收依据 |
| `review` | 继续分析缺陷、证据缺口或冲突，形成核验/修复方案 |
| `reject` | 保留原报告及原因，进入 repair 规划，由 router/stage 选择具体对象和动作 |

接收阶段先检查根级决定，再显式选择候选；可以包含待修复的 `review/reject` 候选，不能只读取 `viable_sequence_ids`。`selected_source_sequence_ids=[]` 表示尚未指定，不自动选择全部序列。

交接需按 scope 保留相关原始 `fail/unknown`、带 pending 的 `pass`、`required=False` 的检查、evaluator 独有原因和真实延期记录。`required=False` 影响强制准入，不删除事实；`review` 不等于 `fail`；普通 pending 文本不自动成为 `DeferredCheck`。范围外或归属不明的问题保留来源及说明。

新报告的 `workflow_context` 保存所选 workflow、仓库身份与摘要、manifest 引用和数据集索引。该字段随报告一起固定，旧报告可以缺省。论文身份由原有逐篇质量分析提供。

复现分析的 collection 将这些材料聚合为独立 `TriageContext`，再按路由或规划职责裁剪模型输入。`SequenceContext` 内嵌 milestones，各 milestone 内嵌 verification；checks、原因、延期记录、concerns 与 evidence 集中定义并引用。完整 `TriageReport` 仍是来源依据，所有 JSON Pointer 指向原报告，不随裁剪重新编号。缺失或不能关联的材料记录为准备缺口。

复现分析输出 `ReproducibilityAnalysis`：完整修订后的 `ReproductionPlan`、必填 `plan_changes` 及分析覆盖说明。`IssueResolutionPlan` 保存问题和关闭条件；安排 repair/verify milestone 不表示已经解决问题。

复现分析交接读取报告的 `decision` 并保留各自的规划/修订路由。`TriageStageResult.can_proceed` 要求运行 completed、许可为 allow/review、triage 报告为 allow；不能把这个便捷属性替代复现分析允许处理 triage review/reject 的路由规则。

## 导出与验证

```bash
python -m src.contracts.models.quality_suitability_triage.run
python -m src.contracts.models.quality_suitability_triage.run validate agent_context /path/to/context.json
python -m src.contracts.models.quality_suitability_triage.run validate triage_report /path/to/report.json
```

导出 `triage_policy`、`triage_input`、`agent_context`、`quality_analysis`、`suitability_analysis` 和 `triage_report` 六份 schema。结构校验不代替跨对象引用、证据、范围及聚合结果校验；后者由 `src/contracts/validation/quality_suitability_triage/`、evaluator 和调用方分工处理。
