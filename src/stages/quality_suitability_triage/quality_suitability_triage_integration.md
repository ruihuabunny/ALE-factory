# Quality–Suitability–Triage Stage 集成说明

本文说明 `src/stages/quality_suitability_triage/` 的实际集成过程，按 **contracts → schemas 与结构校验 → connectors → collection → agents → stage 集成、语义校验与 batch** 展开。

本文已随 `reproducibility-analysis` 的并发实现更新（基于 `f259599`）。
并发配置、依赖边界和运行方式见 [并发执行说明](concurrency.md)。验证使用离线
集成测试和真实本地子进程，不调用在线模型；实际加速比尚需使用真实任务测量。

## 1. 阶段目标与处理粒度

本阶段消费 repo discovery 和 license gate 已生成的产物，针对一个固定的 **workflow scope** 完成研究质量与 ALE 任务适用性分析，输出一份 `TriageReport`。

处理粒度分为三层：

| 层次 | 处理单位 | 主要产物 |
| --- | --- | --- |
| Research quality | scope 中的每篇论文，结合当前 workflow 与源码 | `QualityAnalysis`，随后绑定为 `PaperQualityAnalysis` |
| ALE suitability | 一个完整 workflow scope，结合全部逐篇质量分析 | `SuitabilityAnalysis` |
| Triage | 同一个 scope 下的公共检查和各备选里程碑序列 | `TriageReport` |

同一篇论文参与不同 workflow 时，质量分析仍须对应各自的 scope。Suitability 中的多个 milestone sequences 是备选方案，每个方案单独判断；一个备选被拒绝，不直接否决其他备选。

这一阶段执行静态阅读与分析，识别任务构建、变体和评分的潜力。它不会在此安装目标项目依赖、运行目标实验或完成 reference reproduction；`allow` 表示当前规则允许继续推进，并不证明已复现或已测得 agent 难度。

下面是运行时数据流。Contracts 和 schemas 为其中的输入、分析与报告提供结构约束。

```mermaid
flowchart TD
    U["Discovery manifest 与 license decision"] --> C["Connectors 与 collection"]
    P["Policy、预算、源码与论文材料"] --> C
    C --> G{"许可是否 reject？"}
    G -->|是| K["SkippedTriageInput 与运行记录"]
    G -->|否| Q["逐篇 quality agent 与语义校验"]
    G -->|否| D["Scope suitability 研究草稿"]
    Q --> S["Suitability 引用绑定与语义校验"]
    D --> S
    S --> E["确定性 evaluator"]
    E --> R["组装并校验 TriageReport"]
    R --> H["结合上游许可计算 can_proceed"]
```

## 2. Contracts：先固定规则、事实与最终报告的边界

Contract 位于 `src/contracts/models/quality_suitability_triage/`。它们定义字段、类型和基础约束，供配置、agent 输出与阶段产物共同使用。

| 文件 | 主要内容 | 集成职责 |
| --- | --- | --- |
| `common.py` | `ContractModel`、`CheckResult`、`CheckRule`、共享枚举、`DeferredCheck` | 统一检查结果和规则的表示 |
| `quality_policy.py` | `QualityPolicy`、`QUALITY_CHECK_PATHS` | 定义质量准入要求及规则到结果字段的映射 |
| `suitability_policy.py` | `SuitabilityPolicy`、`ExecutionConstraints`、`SUITABILITY_CHECK_PATHS` | 定义适用性、执行、任务构建和评分要求 |
| `research_quality.py` | `QualityAnalysis` 及实验、评估、论文—代码对齐模型 | 表达单篇论文的分析事实 |
| `ALE_suitability.py` | `SuitabilityAnalysis`、候选序列、里程碑、变体与评分潜力 | 表达整个 scope 的适用性事实 |
| `triage.py` | `TriagePolicy`、`TriageScope`、`TriageInput` | 固定本次规则、范围与来源绑定 |
| `report.py` | `PaperQualityAnalysis`、`DecisionReason`、`SequenceDecision`、`TriageReport` | 保存逐篇分析及 evaluator 的决定 |
| `run.py` | 顶层模型注册、schema 导出与 JSON 结构解析 | 提供 contract 的工具入口 |

### 2.1 Policy 与分析结果分离

`CheckResult` 记录某个明确范围内的事实判断：

- `status`：`pass`、`fail`、`unknown` 或 `not_applicable`。
- `scope`、`reason`：实际检查的命题及判断理由。
- `evidence`、`pending_checks`：证据和待查事项。

`CheckRule` 规定该判断如何参与准入：`required`、`on_fail`、`on_unknown`、`allow_not_applicable` 和 `defer_to`。

因此，agent 输出检查结果；evaluator 读取 policy 后计算准入影响。合法的 `fail` 或 `unknown` 可以通过结构与语义校验，再由规则产生 `review`、`reject` 或允许延期。

### 2.2 TriageInput 固定本次分析范围

`TriageInput` 包含：

- 上游 `manifest_ref`、`license_decision_ref` 及各自的 SHA-256。
- `source_id`、`commit_sha`、`snapshot_ref`。
- `scope`：一个 `workflow_id`、选定的 `paper_ids`、`dataset_ids`、`scope_id` 与范围说明。
- `policy`：本次实际使用的完整 `TriagePolicy`。

这些信息使输出能够追溯到确定的上游文件、源码版本和策略。`TriageInput` 本身不包含完整 manifest、论文 PDF 或实际预算内容；这些上下文通过 collection 的准备结果一并传递。

### 2.3 分析与报告保持不同职责

`QualityAnalysis` 不直接包含最终准入决定，也没有作为绑定键的顶层 `paper_id`。Stage 在校验后用 `PaperQualityAnalysis(paper_id=..., analysis=...)` 建立明确关联。

`SuitabilityAnalysis.scope_id` 绑定本次 scope，包含 execution、materials、task construction、task verification 和 coverage。

`TriageReport` 保存完整 `triage_input`、逐篇质量分析、适用性分析，以及 evaluator 产生的五类结果：

1. `sequence_decisions`。
2. `viable_sequence_ids`。
3. 根级 `decision`。
4. 根级 `decision_reasons`。
5. `deferred_checks`。

`report_id`、`created_at` 和根级 `reason_summary` 由 stage 提供。运行错误、跳过状态和批次计数保存在运行记录中。

## 3. Schemas 与结构校验

### 3.1 从模型导出顶层 schema

`models/quality_suitability_triage/run.py` 的 `CONTRACT_MODELS` 注册以下模型：

| 注册名 | 模型 | 文件 |
| --- | --- | --- |
| `triage_policy` | `TriagePolicy` | `triage_policy.schema.json` |
| `triage_input` | `TriageInput` | `triage_input.schema.json` |
| `agent_context` | `TriageAgentContext` | `agent_context.schema.json` |
| `quality_analysis` | `QualityAnalysis` | `quality_analysis.schema.json` |
| `suitability_analysis` | `SuitabilityAnalysis` | `suitability_analysis.schema.json` |
| `triage_report` | `TriageReport` | `triage_report.schema.json` |

`export_schemas()` 调用各模型的 `model_json_schema(mode="validation")`，写入 `schemas/quality_suitability_triage/`。嵌套模型进入各 schema 的 `$defs`，通过 `$ref` 引用；无需为每个子模型生成独立文件。

在开发仓库根目录执行：

```bash
python -m src.contracts.models.quality_suitability_triage.run export --output-dir schemas
```

省略子命令也会导出本阶段的所有已注册 schema。修改 contract 后，应重新导出对应 schema，使 agent 使用的磁盘文件与 Python 模型保持一致。

### 3.2 结构约束在什么位置生效

| 位置 | 结构解析方式 |
| --- | --- |
| 配置加载 | `TriagePolicy.model_validate(...)` |
| 读取上游产物 | `RepoManifest.model_validate_json(...)`、`LicenseGateDecision.model_validate_json(...)` |
| 组装本阶段输入 | 构造 `TriageScope`、`TriageInput` |
| 裁剪模型输入 | stage 用 `TriageAgentContext.from_selection(...)`，独立调用可用 `from_inputs(...)` |
| 调用 agent | 将对应 analysis schema 传给 `run_codex` |
| 解析 agent 输出 | `output_validator=...model_validate_json`，返回后再次解析结果文件 |
| 组装正式报告 | 构造 `TriageReport(...)` |

也可以单独解析一个已保存的 contract JSON：

```bash
python -m src.contracts.models.quality_suitability_triage.run validate triage_report /absolute/path/to/triage_report.json
```

这里的结构校验依据 Pydantic 模型，检查字段、类型、枚举与基础约束。**导出 schema 不等于执行了业务语义校验；JSON 能解析也不等于其引用、覆盖和决定正确。** 该入口不负责判断论文身份是否匹配、组件 ID 是否存在或最终决定是否符合 policy。

## 4. Connectors：读取并连接上游 stages

三个 connector 将已验证的上游产物和本地工作区转换为当前阶段可使用的对象。它们不重跑 discovery 初筛或 license evaluator，但仍进行文件结构解析和本次新增的选择、路径检查。

### 4.1 connect_repo_discovery.py

`connect_repo_discovery()` 从指定 manifest 的同一份原始字节解析 `RepoManifest` 并计算 SHA-256，然后：

1. 按 `workflow_id` 选择一个 workflow。
2. 选择该 workflow 已关联的论文和数据集。
3. 构造 `TriageScope`。
4. 返回 `PreparedRepoDiscoveryInput`，保留完整 manifest、选定 workflow、论文和数据集对象，并生成供各次分析和报告共用的 `workflow_context`。数据集索引保留所有已登记条目，选中范围由 `scope.dataset_ids` 指定。

`paper_ids=None`、`dataset_ids=None` 表示使用全部关联材料；显式列表可选择子集。缩小材料范围必须提供非空 `description`。当前 contract 要求至少一篇论文，因而 `paper_ids=[]` 不合法；`dataset_ids=[]` 仅表示选定列表为空，不能证明不存在数据依赖。

完整上游对象中的 probes、证据与待查事项会继续传给后续分析。

### 4.2 connect_license_gate.py

`connect_license_gate()` 读取原始许可文件，解析 `LicenseGateDecision` 并计算文件哈希，返回 `PreparedLicenseGateInput`。

`passes_license_filter()` 的实际行为是：

| 上游许可决定 | 是否进入 triage 分析 |
| --- | --- |
| `allow` | 是 |
| `review` | 是，保留原决定与待查项 |
| `reject` | 否，collection 返回 skipped |

许可 `review` 与 `allow` 在工厂准入上同等直接放行，原始许可事实和待查记录保留。`can_proceed` 仍独立检查运行状态和 triage 自身的决定。

### 4.3 connect_ale_workspace.py

`connect_ale_workspace()` 根据 manifest 的 `snapshot_ref` 和配置的 `snapshot_root` 定位源码与论文缓存。`PROJECT_ROOT` 指向包含 `src`、`configs` 等内容的内层开发仓库；默认外置工作区位于其旁边的 `ALE-factory-workspaces/repo-discovery`。

| 路径 | 用途 |
| --- | --- |
| `<snapshot_root>/<run>/<candidate>/snapshot/<archive-root>` | 目标源码 `source_dir` |
| `<snapshot_root>/<run>/<candidate>/papers/` | 当前 candidate 的论文缓存 `papers_dir` |

同一 candidate 的多个 workflow 共用论文缓存，各 workflow 的分析运行记录独立保存。

Connector 检查目录是否存在、布局和路径边界是否符合要求，不通过寻找 `.git` 或扫描历史 runs 猜测源码位置，也不重建缺失快照。路径存在检查不证明快照内容仍与 `commit_sha` 完全一致。

## 5. Collection：拼接输入与准备材料

`collection.py` 的入口是：

```python
collect_triage_input(...) -> PreparedTriageInput | SkippedTriageInput
```

其执行过程如下：

1. 以开发仓库根目录解析相对路径。
2. 调用 discovery 和 license connectors。
3. 核对许可结果与 manifest 的 `manifest_sha256`、`commit_sha`、`source_id`，并确认选定 workflow 在许可结果内。
4. 若许可为 `reject`，立即返回 `SkippedTriageInput`。
5. 用来源、哈希、scope 和 policy 构造 `TriageInput`。
6. 检查 `local_pdfs` 只包含当前选定论文的 ID。
7. 通过 `budget_loader(policy.budget_profile_ref)` 加载实际预算并保存独立 JSON 快照。
8. 连接 ALE workspace；此处传入 `create_papers_dir=False`。
9. 使用 `src/integrations/papers.py` 的 `PaperClient.prepare_paper()` 逐篇准备材料。
10. 返回完整 `PreparedTriageInput`。

许可 reject 的 collection 路径不会加载预算、连接 workspace 或准备论文。独立 batch 的全局配置预检会先加载预算，因此不能将这个短路行为理解为整个 batch 在所有情况下都不读取预算。

### 5.1 PreparedTriageInput 包含什么

| 字段 | 内容 | 后续用途 |
| --- | --- | --- |
| `triage_input` | 正式输入 contract | 固定 scope、来源与 policy |
| `discovery` | 完整 manifest 和选定对象 | 为 agent 提供上游上下文，为 validator 提供参照 |
| `license_gate` | 完整许可决定及文件绑定 | 保留许可状态、义务与待查项 |
| `workspace` | 源码路径与论文缓存路径 | 提供材料访问位置 |
| `budget_profile` | 实际加载的预算内容 | 传给 suitability，并转换为 evaluator 预算 |
| `paper_materials` | 全部选定论文的准备记录 | 按 `paper_id` 定位论文和材料缺口 |

`PreparedTriageInput` 是 stage 内部 dataclass，不是新增的对外 JSON contract。Prepared 只表示采集流程完成；不表示论文全部可读或候选已经获准。

论文的 `ready`、`needs_resolution`、`failed` 状态全部保留。获取失败的论文不会从 scope 中静默删除；文件配置和程序异常则直接抛出。

### 5.2 Collection 拼数据，agent 拼 prompt

Collection 不生成 prompt、不调用 LLM、不生成报告。它返回结构化的输入和材料上下文。

`write_paper_materials()` 由 stage 调用，将本 workflow 的材料索引写入运行目录中的 `paper_materials.json`。论文缓存与源码快照继续保持独立。

## 6. Agents：两个 substage 分别工作

`src/agents/quality_suitability_triage.py` 提供两个入口：

| 函数 | 调用次数 | 额外输入 | 输出 |
| --- | --- | --- | --- |
| `analyze_research_quality()` | 每篇选定论文一次 | 当前 `paper_id` | `QualityAnalysis` |
| `analyze_ale_suitability()` | 并行时两次，串行时一次 | 实际预算，定稿时提供草稿与已校验分析，串行时提供已校验分析 | `SuitabilityAnalysis` |

两个 agent 接收 `context: TriageAgentContext`、对应的论文材料和源码访问路径。`_agent_inputs()` 复用 connector 的 `workflow_context` 和已选论文，为每次调用复制所需内容并附上对应分析要求。调用前，`validate_agent_context()` 仅检查每条 `workflow_info.paper_result_refs` 引用的 `evidence` 非空。允许没有论文结果引用。完整 manifest、许可决定和 `TriageInput` 由 stage 保留，用于校验与追溯。

### 6.1 Prompt 与 schema 的配对

| Substage | Prompt | 输出 schema |
| --- | --- | --- |
| Quality | `src/agents/prompts/quality_suitability_triage/research_quality.md` | `quality_analysis.schema.json` |
| Suitability | `src/agents/prompts/quality_suitability_triage/ALE_suitability.md` | `suitability_analysis.schema.json` |

`_build_prompt()` 将模板与本次结构化输入拼接。Quality 显式指定当前唯一论文；suitability 的 `draft` 模式仅接收固定范围及材料/预算，`finalize` 模式同时接收草稿和已校验的逐篇分析绑定列表。原有 `full` 模式保留用于串行执行。

质量分析仅附当前论文的身份与材料。适用性分析附所有选定论文的身份与材料。并行模式下，适用性草稿与逐篇质量分析并发，定稿等待全部论文分析通过校验。

### 6.2 模型运行边界

两个入口均通过 `run_codex()` 调用模型，设置 `sandbox="read-only"`、`skip_git_repo_check=True`，并传入对应的 Pydantic `output_validator`。

`source_dir` 是目标源码，`workspace` 是 Codex 运行目录，`run_dir` 是调用日志位置，三者职责不同。源码证据相对于 `source_dir`；论文通过材料记录中的绝对路径读取。

Agent 负责 prompt、模型调用和输出结构解析。输出语义校验、规则聚合、报告组装由 stage 完成。模型或结构解析异常直接传播，不替换成虚构的 `unknown` 分析。

## 7. Stage：串联分析、校验、决定与报告

`quality_suitability_triage.py` 的业务入口直接消费 collection 的返回值：

```python
run_quality_suitability_triage(
    prepared,
    *,
    runtime_config=None,
    budget_resolver=resolve_budget_profile,
) -> TriageStageResult
```

业务输入只有 `prepared`；stage 不重新读取上游文件或重新准备论文。

### 7.1 单份执行顺序

1. 深拷贝准备结果，解析 runtime，检查输出目录位于源码快照和论文缓存之外。
2. 创建独立的 `quality-suitability-*` 运行目录并写入 `run.json`。
3. 若为 `SkippedTriageInput`，保存许可决定与跳过原因，返回 `status="skipped"`，不生成报告。
4. 保留独立 `expected_input`，校验 policy 和 scope。
5. 将实际预算转换成 `ResolvedBudget`，保存输入、上游上下文、预算与材料索引。
6. `_run_analyses()` 并发启动 `_run_quality()` 与 scope suitability 草稿；quality 内按 `max_quality_workers` 有界并发论文，逐篇语义校验，并按 `scope.paper_ids` 原顺序保存绑定列表。
7. 两路汇合后，将草稿、全部已校验 quality 和原预算交给 suitability finalization，绑定真实组件/步骤 ID 并核验依赖质量的判断，然后执行原有语义校验。`parallel_analyses=false` 时使用原串行 quality → full suitability 路径。
8. 调用 `evaluate_triage()`，获得确定性聚合结果。
9. 构造 `TriageReport`，对照独立输入和 evaluator 输出校验最终报告。
10. 校验通过后写入 `triage_report.json`，更新运行记录并返回结果。

Stage 中质量检查发现合法的 `fail` 不会自动中止 quality→suitability 流程；这些事实保留到 evaluator。结构、引用或执行异常则会中断本次运行。

### 7.2 语义校验的实际接入点

语义校验位于 `src/contracts/validation/quality_suitability_triage/`。

| 函数 | 当前 stage 中的调用位置 | 主要检查 |
| --- | --- | --- |
| `validate_triage_policy_semantics()` | agent 前 | 规则组合、枚举列表等配置自洽性 |
| `validate_triage_scope_semantics()` | agent 前 | scope 与 manifest 中 workflow、材料的关联 |
| `validate_quality_analysis_semantics()` | 每篇 quality 返回后 | 论文/仓库身份、组件与步骤 ID、证据字段和内部一致性 |
| `validate_suitability_analysis_semantics()` | suitability 返回后 | scope、质量组件引用、序列依赖、产物及评分关系 |
| `validate_triage_report_semantics()` | evaluator 与报告组装后 | 报告绑定、原因与延期定位，以及五类决定字段与 evaluator 的一致性 |

`validation/.../run.py` 另提供 `validate_triage_analyses_semantics()` 和 `validate_quality_suitability_triage_semantics()`，用于组合校验、注入 evaluator 并重新核对完整报告。**当前单份 stage 采用上述分步调用，并未调用这个统一入口，也未直接调用 `validate_triage_input_semantics()`。** 上游文件配对检查在 collection 中完成。

最终报告校验使用调用 agent 前保留的 `expected_input` 和刚刚独立计算的 `expected_evaluation`，不从待校验报告自身复制决定作为参照。

这些 Python validators 检查可确定的引用与自洽性；自然语言命题是否真实、证据是否充分和科学论证是否成立，仍依赖分析质量。

### 7.3 Evaluator：按 policy 计算决定

`evaluator.py` 的 `evaluate_triage()` 不调用 LLM、不读写文件、不组装报告。它接收已校验的输入、两类分析和固定预算。

它利用 `QUALITY_CHECK_PATHS` 与 `SUITABILITY_CHECK_PATHS` 展开检查对象，应用 `CheckRule`，并补充数量、覆盖、评分模式和预算等参数规则。

| 情况 | 处理方式 |
| --- | --- |
| `required=False` | 不作为该检查项的强制准入条件；仍需满足结构和引用自洽性 |
| `pass` | 满足该检查项 |
| `fail` | 按 `on_fail` 形成阻断原因 |
| `unknown` | 按 `on_unknown` 进入 review，或生成合法的 `DeferredCheck` |
| `not_applicable` | 按规则判断是否允许；不允许时按 `on_incomplete` 处理 |
| 缺少必要分析、覆盖或候选 | 按对应覆盖/数量规则处理，不自动视为 pass 或可延期 unknown |

公共质量、执行、材料等检查作用于根级报告；任务构建和 verification 检查作用于对应候选序列。同一层阻断动作按 `reject > review > allow` 聚合。

`viable_sequence_ids` 包含局部决定为 allow 的候选，并结合 `min_viable_sequences` 参与根级判断。它可以在根级 review/reject 时仍然非空，因此下游不能只看该列表。

`defer` 不是第四种最终决定，也不会将 unknown 改成 pass。普通 `pending_checks` 文本不自动生成延期记录。

### 7.4 预算的两种表示

Suitability agent 接收完整的原始 `budget_profile`；evaluator 接收 `resolve_budget_profile()` 转换得到的 `ResolvedBudget`。

当前默认 resolver 要求 `profile_ref` 与 policy 一致，且存在非空 `limits`。每条 limit 使用 `phase`、`resource`、`unit`、`maximum`：

| 维度 | 当前支持值 |
| --- | --- |
| Phase | `setup`、`experiment`、`grading` |
| Resource/unit | `cpu_cores/cores`、`memory/GiB`、`disk/GiB`、`wall_time/seconds` |

默认实现要求规范单位，不自动换算其他单位，也不提供无限预算。这里的实验/评分资源上限与 `runtime.timeout_s` 不同；后者是每次 agent 调用的超时。

### 7.5 输出与失败记录

| 相对于单份 run_dir 的路径 | 内容 |
| --- | --- |
| `run.json` | 当前 phase、运行状态、上游绑定、runtime、错误和 `can_proceed` |
| `upstream_license_decision.json` | 原许可决定；skipped 路径也保存 |
| `triage_input.json`、`upstream_manifest.json` | 本次固定输入与上游上下文 |
| `budget_profile.json`、`resolved_budget.json` | 原预算与 evaluator 预算 |
| `paper_materials.json` | 当前 workflow 的材料索引 |
| `quality/0001/paper.json` | 序号目录对应的论文 ID |
| `quality/0001/analysis.raw.json` | 已通过结构解析、尚待语义校验的质量输出 |
| `quality/0001/agent/` | 对应模型调用产物 |
| `quality_analyses.json` | 累计已通过语义校验的论文绑定列表 |
| `suitability_draft.raw.json`、`suitability_draft/agent/` | 并发研究草稿与轨迹，仅是中间产物 |
| `suitability_analysis.raw.json`、`suitability_analysis.json` | 语义校验前后的适用性分析 |
| `suitability/agent/` | 适用性模型调用产物 |
| `triage_report.json` | 组装并通过最终校验的正式报告 |

除 skipped 路径外，产物会随运行推进逐步出现；失败运行不保证存在全部文件。这里的 `.raw.json` 已是 Pydantic 解析后的输出，不是未经解析的模型原始文本。

运行异常记录为 `failed` 后重新抛出；中断记录为 `cancelled`。已产生的诊断产物保留，不生成替代性的准入报告。

### 7.6 completed、decision 与 can_proceed

`TriageStageResult.status="completed"` 表示流程成功产生合法报告，其业务决定仍可能是 allow、review 或 reject。

真正可继续的条件是：

```python
status == "completed"
and license_decision.decision in {"allow", "review"}
and report is not None
and report.decision == "allow"
```

许可 review 加 triage allow 时，`can_proceed` 为 true；许可原 decision 仍为 review。triage 自身的 review/reject 不会因许可放行而变成 allow。下游持久化交接时保留完整许可上下文。

## 8. 配置入口与 batch 处理

### 8.1 配置与单份入口

`src/config/config_loader.py` 的 `load_quality_suitability_triage_config()` 从 YAML/JSON 中取出 `runtime`，将其余顶层字段解析成 `TriagePolicy`。配置不能再额外包一层 `policy:`。

| 配置部分 | 使用方 |
| --- | --- |
| 顶层 policy 字段 | validators、agents、evaluator |
| `runtime.collection` | connectors 与 collection 的路径、scope 和材料参数 |
| `runtime.budget_profile` | `load_budget_profile()` 读取预算文件 |
| 其他 runtime 字段 | stage 和模型运行器 |

单份 `main()` 负责 loader→collection→run 的连接。填写 `runtime.collection` 中的 `manifest_path`、`license_decision_path`、`workflow_id`、`scope_id` 后运行：

```bash
python -m src.stages.quality_suitability_triage.quality_suitability_triage --config /absolute/path/to/triage_config.yaml
```

仓库模板中这四项仍为 null，不能直接当作已配置好的单份任务。可以使用 batch 或 manual check 为某个 workflow 生成的 `triage_config.yaml`。

### 8.2 Batch 从 license batch 展开 workflows

`batch.py` 的入口为 `run_quality_suitability_triage_batch()`。它消费明确指定的一份 license gate `batch.json`，不扫描历史运行目录。

执行过程：

1. `load_batch_config()` 解析 policy、runtime、collection 可选参数和固定预算，提前发现全局配置错误。
2. `_expand_jobs()` 读取已结束的上游批次，将每个 completed license job 的 `workflow_ids` 展开成独立 `TriageJob`；上游失败项保留为 `upstream_failures`。
3. 创建 `quality-suitability-batch-*` 目录，保存有效配置、预算和上游批次原始文件。
4. 按顺序为每个 workflow 创建 job 目录与独立 scope ID，写入可单独重跑的 `triage_config.yaml`。
5. 核对批次索引与实际许可文件的决定、workflow 集合；调用 collection 后再次检查许可文件哈希是否变化。
6. 顺序完成 collection，避免不同 workflow 同时写共享的论文材料缓存；随后按 `max_workflow_workers` 并发调用同一套单份 stage，所有 workflow 共用 `max_codex_processes` 配额。
7. 每项完成、跳过或失败后，由主线程更新本批次 `batch.json`。`items` 保留输入顺序，各 job 有独立目录和 scope ID。

并发调度不自动重试。单项准备/运行异常写入该 job 的 `error.json` 和 `traceback.log`，只取消本 workflow 的其余调用，其他 workflow 继续。批次中断先取消共享 runner，再等待线程退出并记录排队项的取消状态。全局配置或批次索引错误直接终止。

批量配置中的四个来源/scope 字段由上游展开生成，应省略或保留 null；不能给 batch 固定填写另一个 workflow 的这四项。可选材料过滤参数会应用到每个 workflow。

```bash
python -m src.stages.quality_suitability_triage.batch --config configs/_shared/quality_suitability_triage.yaml --license-batch /absolute/path/to/license-gate-batch/batch.json
```

也可以在批量配置中设置 `runtime.license_batch`；显式 CLI 参数优先。该字段由 batch 消费，不应直接传给单份 stage 的 runtime。

### 8.3 Batch 运行索引与正式业务结果

批次 `batch.json` 记录各 job 的来源、workflow、scope、配置、运行目录、报告引用、业务决定、跳过原因和错误，并统计：

- `counts`：preparing、queued、running、completed、skipped、failed、cancelled。
- `decision_counts`：正式报告中的 allow、review、reject。
- `can_proceed_count`：同时满足许可与 triage 准入条件的数量。
- `upstream_failed_count`：保留的上游失败数量。

正式业务结果仍是各 workflow 的 `TriageReport`。批次 completed 不要求所有报告都是 allow；执行成功与业务准入分别统计。

| 退出码 | 单份 stage | 独立 batch |
| --- | --- | --- |
| `0` | 可继续 | 全部任务可继续 |
| `1` | 执行异常 | 执行错误或保留的上游失败 |
| `2` | triage review | 存在 completed 但不可继续的任务，且无更高优先级错误/reject |
| `3` | triage reject | 存在 triage reject，且无执行错误 |
| `4` | skipped | 空批次或存在 skipped，且无上述更高优先级结果 |
| `130` | — | batch 中断 |

上游许可 reject 会形成 skipped，不会伪造一个 triage reject 报告。

### 8.4 前三个 stages 的连贯性检查

`scripts/manual_checks/manual_check_first_three_stages.py` 用于检查 discovery→license batch→collection→triage 的连贯性：

```bash
python scripts/manual_checks/manual_check_first_three_stages.py --check-only
python scripts/manual_checks/manual_check_first_three_stages.py --discovery-run /absolute/path/to/discovery/run.json --license-batch /absolute/path/to/license/batch.json
```

manual check 的第三阶段调用同一个 triage batch 入口，并用 `result_validator=check_triage` 逐项核对输入绑定、论文顺序、许可状态及落盘报告。YAML 中的并发配置同时作用于 batch 和前三阶段联调。

Manual check 的成功标准也不同：至少产生一份完整报告且无执行/衔接错误即可，合法的 review/reject 不算执行失败。`--check-only` 只检查配置、入口和静态文件可用性。

## 9. 阅读当前实现时需要保留的边界

1. **以实际代码导入为准。** `common.py`、`triage.py` 的部分说明仍保留 suitability policy 尚待迁移的旧文字；当前 `SuitabilityPolicy` 和 `ExecutionConstraints` 已由 `suitability_policy.py` 定义并导入。
2. **许可准入与其他阶段判断分开。** 许可 allow/review 始终同等放行；`can_proceed` 另要求运行 completed 且 triage 为 allow。许可的待查记录继续保存，不能据此重设许可门槛；triage review/reject 仍由下游各自的规划/修订规则处理。
3. **统一 validation 入口存在，不代表 stage 已调用它。** 当前集成采用逐步校验，collection 负责新增的上游配对检查。文档中的调用顺序对应实际实现。
4. **输入绑定和静态分析都有边界。** 哈希绑定固定的是读取的文件；workspace connector 不核验源码快照内容完整性。Python validators 不证明自然语言证据真实，静态资源估计也不是运行实测。
5. **延期事项有归属。** 下游只应接收整体获准报告中的公共延期项，以及实际选中序列对应的延期项，不能无条件执行报告中的整张清单。

这一集成结构将各层责任明确分配：contract 固定交换结构，schema 支撑生成与解析，connectors 连接来源，collection 准备输入，agents 提供有证据的分析，validators 检查自洽性，evaluator 应用规则，stage 与 batch 管理执行和产物。
