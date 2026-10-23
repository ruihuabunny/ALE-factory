# src 代码骨架与职责对应

本文按当前 11 个顶层阶段说明代码职责，与项目根目录 README 保持一致；论文关联已并入 repo discovery。
多数骨架文件通过模块 docstring 说明计划职责；部分 docstring 仍保留早期阶段编号和路径，当前文件位置与阶段顺序以下表为准。
**多数阶段仍为骨架；repo discovery 已接通配置读取、search、GitHub 固定快照采集、analysis 和 RepoManifest 保存。模型、prompt 和 schema 沿用现有实现；准入策略与后续 pipeline 尚未接入。**

运行方式：`.venv/bin/python -m src.stages.repo_discovery`，详见 [repo discovery 调用说明](stages/repo_discovery/README.md)。

文件存在不代表阶段执行逻辑已经实现。Discovery 的有效 schema 由 Python 模型按需生成，执行导出前文件可能不存在；其他阶段的 schema 仍有空占位文件。

## 当前代码结构图

箭头表示职责设计中的调用或数据依赖，不表示完整流程已经接通。

```mermaid
flowchart TD
    C["src/cli.py"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    S --> A["src/agents/"]
    S --> V["src/verification/"]
    S --> B["src/sandbox/"]
    S --> E["src/exporters/"]
    A --> I["src/integrations/"]
    A --> R["src/runtime/"]
    V --> B
```

```mermaid
flowchart TD
    CFG["configs/"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    C["src/contracts/"] -.-> S
    C --> J["schemas/"]
    S --> ST["src/storage/"]
    S --> E["src/exporters/"]
    ST --> O["outputs/"]
    E --> O
```

## 三层职责

- `agents/`：负责需要语义判断的分析、方案生成和失败诊断，以及被评测 agent 的调用适配。
- `stages/`：负责输入校验、确定性操作、agent 调用、产物保存、失败阻断和阶段重试。
- `contracts/`：负责定义阶段间交换的结构化数据及其约束，包括运行记录和聚合报告。

许可准入和任务打包由确定性程序完成，不需要调用对应的 LLM agent；`agents/license_decision.py` 当前只是空占位。
`candidate_rollouts` 的 agent 模块是被评测 agent 的适配器；评分由阶段调用私有验证器完成。
`difficulty_quality_filtering` 的 agent 提供诊断和修改建议，最终准入由阶段按配置规则决定。

## 阶段、agent 与 contract 对应表

| 顺序与阶段 | Stage 入口 | Agent | Contract | 计划输出 |
|---|---|---|---|---|
| 01 仓库发现与论文关联 | [repo_discovery/discover.py](stages/repo_discovery/discover.py) | [repo_discovery.py](agents/repo_discovery.py) | [repo_discovery/](contracts/models/repo_discovery/) | Search 输出 `RepoDiscoverySearchResult`，analysis 输出 `RepoDiscoveryAnalysis`；stage 组装 `RepoManifest` 与 `RepoAssessment` |
| 02 许可准入 | [license_gate/hard_license_gate.py](stages/license_gate/hard_license_gate.py) | 无，确定性规则 | [license_decision.py](contracts/models/license_decision.py) | `LicenseDecision` |
| 03 质量与适用性初筛 | [quality_suitability_triage/check_quality_suitability.py](stages/quality_suitability_triage/check_quality_suitability.py) | [quality_suitability_triage.py](agents/quality_suitability_triage.py) | [quality_suitability_triage.py](contracts/models/quality_suitability_triage.py) | `SuitabilityReport` |
| 04 可复现性分析 | [reproducibility_analysis/reproducibility_analysis.py](stages/reproducibility_analysis/reproducibility_analysis.py) | [reproducibility_analysis.py](agents/reproducibility_analysis.py) | [reproducibility_analysis.py](contracts/models/reproducibility_analysis.py) | `ReproductionPlan` |
| 05 环境构建与原始 baseline | [repo_env_building/build_repo_env.py](stages/repo_env_building/build_repo_env.py) | [repo_env_building.py](agents/repo_env_building.py) | [repo_env_building.py](contracts/models/repo_env_building.py) | `EnvironmentManifest` + `SourceBaselineResult` |
| 06 任务挖掘与工作区构建 | [task_mining/propose_tasks.py](stages/task_mining/propose_tasks.py) | [task_mining.py](agents/task_mining.py) | [task_mining.py](contracts/models/task_mining.py) | `TaskSpec[]` / `TaskGraph` + 每个任务的 `TaskWorkspaceManifest` |
| 07 任务变体参考复现 | [reference_reproduction/ref_reproduction_trajectory.py](stages/reference_reproduction/ref_reproduction_trajectory.py) | [reference_reproduction.py](agents/reference_reproduction.py) | [reference_reproduction.py](contracts/models/reference_reproduction.py) | `ReferenceResult` |
| 08 验证器构建 | [verifier_building/build_verifier.py](stages/verifier_building/build_verifier.py) | [verifier_building.py](agents/verifier_building.py) | [verifier_building.py](contracts/models/verifier_building.py) | `VerifierSpec` |
| 09 任务打包 | [task_packaging/package_instance.py](stages/task_packaging/package_instance.py) | 无，确定性装配 | [task_packaging.py](contracts/models/task_packaging.py) | `ALEInstance` |
| 10 候选 agent rollout | [candidate_rollouts/run_rollouts.py](stages/candidate_rollouts/run_rollouts.py) | [candidate_rollouts.py](agents/candidate_rollouts.py) | [candidate_rollouts.py](contracts/models/candidate_rollouts.py) | `RolloutResult[]` |
| 11 难度与质量筛选 | [difficulty_quality_filtering/filter_difficulty_quality.py](stages/difficulty_quality_filtering/filter_difficulty_quality.py) | [difficulty_quality_filtering.py](agents/difficulty_quality_filtering.py) | [difficulty_quality_filtering.py](contracts/models/difficulty_quality_filtering.py) | `DifficultyReport` |

流程按表中顺序推进，每个阶段读取自身需要的全部上游产物，而不只是前一阶段的输出。
Search 与 analysis 是 discovery 阶段内的两个子步骤：search 只读取仓库 README、许可文件和论文元数据；analysis 基于固定快照核验实现、论文关联、数据与 workflow。两者各有 prompt 和输出 contract，都不直接输出准入 `decision`。
第 5 阶段提供原始目标的科学复现证据；第 6 阶段实际构建候选任务工作区；第 7 阶段证明每个变体可解。
`TaskGraph` 需区分一个父任务内部的 milestone 依赖与不同任务变体之间的关系。用于证明一个选定结论的 milestone 链保留在同一端到端 `TaskSpec` 中，不自动拆成独立题目。独立目标或课程变体另建 `TaskSpec`；每个任务版本分别产生初始工作区、参考结果、验证器、rollout 记录和难度报告。
第 9 阶段消费任务定义、初始工作区、环境、参考结果和验证器，生成固定的候选 `ALEInstance`；第 10 阶段基于该包执行 rollout；第 11 阶段结合任务包、参考证据和 rollout 结果完成质检并决定准入。打包时不要求尚未产生的 rollout 成绩或 `DifficultyReport`，后续报告关联同一任务包版本。
任务修改后，重新执行受影响的参考／验证器检查、打包、rollout 与质检；通过最终准入的版本才进入发布任务池。
新增论文、数据或模型资源也需要重新检查许可；初次通过仓库许可准入不代表后续所有资源自动获准。

## 原始 baseline 与任务变体参考执行

| 记录 | 生产方 | 证明内容与复用范围 |
|---|---|---|
| `SourceBaselineResult` | 第 5 阶段，计划定义在 `contracts/models/repo_env_building.py` | 选定原始实验满足科学验收标准；仅在数据源版本、目标实验、数据和环境一致时供多个任务复用 |
| `ReferenceResult` | 第 7 阶段，计划定义在 `contracts/models/reference_reproduction.py` | 特定任务版本及其实际工作区存在成功解；每个变体分别验证 |

第 5 阶段入口在完成环境和 smoke checks 后，调用 [run_source_baseline.py](stages/repo_env_building/run_source_baseline.py) 执行选定的有限实验。安装成功和 smoke checks 不能代替科学复现；也不要求一次复现整篇论文。baseline 的命令、指标、验收依据和结果作为内部证据输入第 6 阶段。

第 7 阶段可以用更强的 agent 或更多搜索预算寻找解，但最终解必须从固定初始工作区出发，在任务允许的运行工具、网络策略和执行资源限制内回放通过。解的执行不能依赖参考执行器独有的额外资源。参考代码、输出和隐藏测试继续保存在评测端。

## Sequential milestone 的阶段职责

以下为 README 层面的设计补充，沿用 11 个顶层阶段和已有 contracts；不表示代码或 schema 已实现。完整方法见[中文设计](../README.zh-CN.md#sequential-milestone-挖掘与逐步复现)与[English design](../README.md#sequential-milestone-mining-and-reproduction)。

优先从论文的一个有界科学结论反向挖掘所需 milestones，例如实验定义、方法实现、主要实验和结论验证。依赖边表达真实的输入输出关系；独立实验可保留 DAG 分支，不为增加步骤数强行串行化。

| 现有阶段 | 对应做法 |
|---|---|
| 01 仓库发现与论文关联 | 定位选定结论及支持它的章节、表格、实验和实现关系。 |
| 03 质量与适用性初筛 | 识别有真实依赖和可检查交付物的目标，分开考虑科学价值、可行性与任务难度。 |
| 04 可复现性分析 | 在 `ReproductionPlan` 中记录 milestone IDs、依赖、输入输出、验收条件、可行性缺口和累计预算。 |
| 05 环境构建与原始 baseline | 按 milestones 执行原始工作流，保存中间证据与实测成本，建立 `SourceBaselineResult`。 |
| 06 任务挖掘与工作区构建 | 将变换后的整条链建成一个父任务，固定起点和可见资源；课程变体单独声明 checkpoint 辅助。 |
| 07 任务变体参考复现 | 使用实际前序产物逐步求解，检查每次衔接、保存 checkpoints，最后从干净起点按任务限制回放整条链。 |
| 08 验证器构建 | 审计逐步产物、跨步骤一致性和最终结论，分别报告部分得分与完整通过；验收失败退回修复。 |
| 09 任务打包 | 将已有参考与验证器证据的候选父任务及内部 milestones 固定为可执行包，分离公开输入与私有参考证据，标记课程／轨迹导出，并将相关变体放入同一数据划分。 |
| 10 候选 agent rollout | 消费第 9 阶段任务包，先做标明条件的局部 probes，再从包内固定起点按总预算进行独立整题 rollout；中途不提供私有 checkpoint。 |
| 11 难度与质量筛选 | 审查同一任务包版本及其参考、验证器与 rollout 证据，分开记录 probe 与整题成绩；结合模型、harness、预算和失败原因决定准入。 |

`ReferenceResult` 计划记录各 milestone 的输入输出引用、真实命令与观察、checkpoint 来源、尝试、干预及完整回放结果。构造阶段可以局部重试，但上游版本变化必须使受影响后继失效；完整回放重新生成中间产物，并使用累计执行预算。参考搜索成本与回放、候选评测成本分开记录。

拼接日志只能形成有索引的 reference workflow。训练轨迹还需要真实且连续的状态、prompts、observations、actions 和上下文交接，满足声明的信息与工具策略。人工修复或 oracle 提示不能被隐藏；证据不足时保留参考记录或重新执行完整 agent rollout。脚本成功回放证明解可执行，不能代替 agent 自主成功轨迹。

局部 checkpoint 评测只用于定位难点或训练，不计入原始起点的整题通过率。milestone 数、局部通过率的乘积以及运行时间均不能代替整题实测难度。验证器检查公开要求对应的产物和一致性，接受满足同一 contract 的替代实现，不要求复制参考代码或无必要的操作顺序。

## 任务工作区构建接口

第 6 阶段先由 agent 提出 `TaskSpec` 和变换方案，再调用 [build_task_workspace.py](stages/task_mining/build_task_workspace.py) 中待实现的 `build_task_workspace(...)`。阶段子步骤负责校验、记录和保存输出；实际文件变换与状态恢复由 [sandbox/workspace.py](sandbox/workspace.py) 承担，环境构建委托 [sandbox/builder.py](sandbox/builder.py)。这些文件均已创建骨架，不增加额外的顶层阶段。

计划在 `contracts/models/task_mining.py` 中定义 `TaskWorkspaceManifest`，至少记录：

| 内容 | 用途 |
|---|---|
| `task_id`、`task_revision` | 绑定具体任务版本 |
| 原始仓库、数据和环境引用 | 确定变换的输入版本 |
| 已应用的变换、参数和产物引用 | 记录模块删除、故障注入、后端迁移等实际改动 |
| 实际任务环境引用 | 绑定候选 agent 真正运行的环境；必要时与原始环境不同 |
| 初始工作区快照与公开资源清单 | 为参考解回放、候选执行和打包提供统一输入 |
| 恢复方法 | 使每次 rollout 从相同初始状态开始 |

迁移类任务可能改变依赖，需要在本步骤构建并验证任务专用环境。参考解回放和候选 rollout 都绑定 manifest 中的实际环境。第 9 阶段引用参考复现已验证的初始工作区与环境；第 10 阶段从包内固定起点运行，第 11 阶段质检同一任务包版本，不能静默重新生成另一份初始状态。

候选 agent 仅获得公开资源。构建工作区或镜像时不得把完整参考仓库、参考运行结果或隐藏测试一并带入。各次 rollout 使用独立工作区，不能继承上一轮或参考执行完成后的状态。

## Schema 与校验的实现边界

| 位置 | 计划职责 |
|---|---|
| `contracts/models/` | 强类型模型的唯一权威定义，继续按现有阶段拆分 |
| 仓库根目录 `schemas/<stage>/*.schema.json` | 从模型生成的交换 schema，不独立手写另一套字段 |
| `contracts/models/common.py` | 共享的 `ArtifactRef`、版本信息和证据引用的设计骨架 |
| `contracts/validation/` | 计划校验工件是否存在、字段是否一致、上游版本是否匹配等跨字段和跨产物约束 |
| `contracts/models/cli.py` | 通过 `STAGE_EXPORTERS` 注册表调用各阶段的导出器，一键导出所有已注册阶段的 schema |
| `contracts/models/repo_discovery/run.py` | 自行维护五个 discovery 顶层模型到文件名的映射和导出逻辑，并校验 search／analysis JSON 的字段、类型与基础约束 |
| `verification/` | 执行解或提交，检查测试、指标、科学不变量与交付要求 |

无需再增加包含全部模型的大 `schema.py`。区分数据格式的 `schema_version` 和具体任务内容的 `task_revision`；任务目标、初始状态或验收标准变化后，需要更新任务版本并重新生成受影响的证据。

Discovery 共享类型位于子包 `contracts/models/repo_discovery/common.py`，search 和 analysis 分别从该模块导入；外层 `contracts/models/common.py` 仍为骨架。`contracts/validation/test_repo_discovery_contracts.py` 已提供离线测试，覆盖模型、schema 导出、配置读取与结构校验入口；跨对象引用、证据一致性和策略等业务语义校验尚未实现。`SourceBaselineResult` 与 `TaskWorkspaceManifest` 对应的 schema 仍为空占位，不能用于校验。

Discovery 子包通过自己的 `run.py` 独立导出 schema；全局 `models/cli.py` 只调度阶段导出器，不重复维护模型注册表。后续阶段实现各自导出函数后，加入 `STAGE_EXPORTERS` 即可纳入全局导出。从项目根目录使用现有 Python 环境执行：

```bash
.venv/bin/python -m src.contracts.models.cli
.venv/bin/python -m src.contracts.models.cli --output-dir /tmp/ale-schemas
.venv/bin/python -m src.contracts.models.repo_discovery.run
.venv/bin/python -m src.contracts.models.repo_discovery.run export --output-dir /tmp/ale-schemas
.venv/bin/python -m src.contracts.models.repo_discovery.run validate-search search.json
.venv/bin/python -m src.contracts.models.repo_discovery.run validate-analysis analysis.json
```

全局 CLI 导出所有已注册阶段；当前仅 discovery 已实现导出器。Discovery 默认命令独立生成 `schemas/repo_discovery/` 下的 `discovery_spec`、`repo_discovery_search`、`repo_discovery_analysis`、`repo_manifest`、`repo_assessment` 五份 `.schema.json` 文件。`--output-dir` 指定 schema 根目录，保留 `repo_discovery/` 子目录。Search 输出版本为 `"0.1"`；DiscoverySpec 和 analysis 侧顶层模型为 `"0.2"`。两个 validate 命令只调用对应模型的 `model_validate_json()`，不核验跨对象引用、证据事实或准入策略，也不启动 agent。

## 批处理与恢复粒度

| 范围 | 运行单位 |
|---|---|
| 第 1–5 阶段 | 数据源版本及选定目标 |
| 第 6 阶段 | 一个数据源派生多个任务与初始工作区 |
| 第 7–11 阶段 | 每个任务版本独立推进 |
| 第 10 阶段内部 | 指定模型和 harness 配置下的各次 rollout |

`RunContext`、`StageRun` 等记录需要明确保存 `source_id`、`task_id`（数据源阶段可为空）、`task_revision`、`stage_name`、`attempt_id`、输入工件版本和配置；rollout 还需绑定目标模型、harness 和执行策略。

通过产物依赖关系决定恢复范围。同源的十个任务中，一个任务失败只阻断该任务及其依赖下游；修改一个任务的验收规则后，旧验证器和旧 rollout 结果不能继续作为当前版本的准入依据。原始 baseline、环境或输入数据改变时，同样使所有受影响的下游证据失效。

阶段声明输入、输出、校验规则和重试策略，由 `pipeline/` 编排；各阶段消费全部必需上游工件。现有按产物类型组织的 `outputs/` 可以保留，路径或 registry 通过上述标识区分记录，避免并发覆盖或错误复用。内部证据与候选可见资源保持独立访问边界。

## 公共文件与运行约定

| 文件 | 目标 |
|---|---|
| [cli.py](cli.py) | 接收命令行参数，计划支持完整流水线、单阶段执行、状态查看、重试和恢复。 |
| [contracts/models/cli.py](contracts/models/cli.py) | 一键导出所有已注册阶段的 schema，支持指定输出根目录；当前调用 discovery 的独立导出器。 |
| [contracts/models/reports.py](contracts/models/reports.py) | 计划定义 `FactoryReport`，聚合产量、准入结果、失败原因、难度与执行成本。 |
| [stages/__init__.py](stages/__init__.py) | 说明所有阶段共有的输入校验、失败处理、重试、版本追踪与私有资源隔离要求。 |
| 各级 `__init__.py` | 包入口或职责说明；discovery 子包已显式导出实现的 contract 类型，其他多数包仍为骨架。 |

每个阶段后续都需要实现：验证输入、输出符合 contract 的产物或 `StageFailure`、记录全部上游产物版本、记录 agent/prompt/toolchain/pipeline 版本、保存判断证据和置信度、支持独立重试，以及在强制准入失败时阻止下游继续执行。
参考实现、预期结果和隐藏测试属于私有资源，不得进入被评测 agent 的公开输入。

## 每个代码文件与文件夹的作用

下面列出 `src/` 内当前文件和子目录，包括 Python 包入口；设计职责不代表对应类型、函数或服务已经实现。根目录的配置、schema 和输出目录见[中文总览](../README.zh-CN.md#项目结构)或[英文总览](../README.md#repository-structure)。

<details>
<summary>入口、说明与子目录</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [README.md](README.md) | 详细代码职责、阶段对应表和 contract 边界 |
| [__init__.py](__init__.py) | 声明 src 包职责：Python 包骨架与代码架构说明；当前不导出运行对象 |
| [agents/](agents/) | 语义分析 agent 与被评测 agent 适配器 |
| [cli.py](cli.py) | 解析命令行请求，调度完整流程、单阶段、状态查看和恢复 |
| [config/](config/) | 已实现 YAML 读取及 discovery 配置校验 |
| [contracts/](contracts/) | 权威数据模型说明、共享记录及 contract 工具 |
| [exporters/](exporters/) | 已验收任务导出及交付格式适配 |
| [integrations/](integrations/) | 仓库、论文和模型服务接口 |
| [pipeline/](pipeline/) | 阶段依赖声明、流程调度与恢复 |
| [runtime/](runtime/) | 已实现的 Codex CLI 调用适配器 |
| [sandbox/](sandbox/) | 环境构建、初始工作区、隔离执行及预算 |
| [stages/](stages/) | 11 个生产阶段及其内部子步骤 |
| [storage/](storage/) | 工件存储及版本化执行、依赖索引 |
| [verification/](verification/) | 科学结果检查、验证器执行与审计 |

</details>

<details>
<summary>agents：语义 agent、候选适配与 prompt</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [agents/__init__.py](agents/__init__.py) | 声明 src/agents 包职责：语义分析 agent 与被评测 agent 适配器；当前不导出运行对象 |
| [agents/candidate_rollouts.py](agents/candidate_rollouts.py) | 适配被评测 agent 与 harness，采集受控执行轨迹 |
| [agents/difficulty_quality_filtering.py](agents/difficulty_quality_filtering.py) | 诊断 rollout 失败原因并提出修改建议，准入由阶段规则决定 |
| [agents/license_decision.py](agents/license_decision.py) | 空占位；许可准入仍由确定性 stage 负责 |
| [agents/prompts/](agents/prompts/) | agent prompt 模板；当前包含 discovery search 与 analysis 两份模板 |
| [agents/prompts/README.md](agents/prompts/README.md) | prompt 版本、输入输出 contract 与上下文可见范围约定 |
| [agents/prompts/repo_discovery/](agents/prompts/repo_discovery/) | Discovery 阶段的两个 prompt 子步骤 |
| [agents/prompts/repo_discovery/repo_discovery_search.md](agents/prompts/repo_discovery/repo_discovery_search.md) | 消费 `DiscoverySpec`（0.2），返回初步候选 `RepoDiscoverySearchResult`（0.1） |
| [agents/prompts/repo_discovery/repo_discovery_analysis.md](agents/prompts/repo_discovery/repo_discovery_analysis.md) | 消费范围配置、固定快照和可选 search 线索，返回 `RepoDiscoveryAnalysis`（0.2） |
| [agents/quality_suitability_triage.py](agents/quality_suitability_triage.py) | 分开评估科研质量与 ALE 任务生产适用性 |
| [agents/reference_reproduction.py](agents/reference_reproduction.py) | 寻找可信成功解，并在任务执行限制内回放验证 |
| [agents/repo_discovery.py](agents/repo_discovery.py) | `search_repository()` 与 `analyze_repository(...)` 调用现有 prompt、schema 和 Codex runner，由 discovery stage 编排 |
| [agents/repo_env_building.py](agents/repo_env_building.py) | 诊断环境与原始 baseline 失败，提出有证据的修复方案 |
| [agents/reproducibility_analysis.py](agents/reproducibility_analysis.py) | 选择复现目标并分析数据、依赖、实验步骤和预算 |
| [agents/task_mining.py](agents/task_mining.py) | 提出任务边界、依赖和变换方案，交由阶段程序构建工作区 |
| [agents/verifier_building.py](agents/verifier_building.py) | 设计科学不变量、指标、隐藏测试和交付检查 |

</details>

<details>
<summary>contracts：数据模型与校验工具</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [contracts/__init__.py](contracts/__init__.py) | 声明 src/contracts 包职责：权威数据模型说明、共享记录及 contract 工具；当前不导出运行对象 |
| [contracts/models/](contracts/models/) | 按阶段组织权威模型；discovery 已实现，其他阶段多为设计骨架 |
| [contracts/models/__init__.py](contracts/models/__init__.py) | 模型包的设计说明；仍保留早期流程描述，尚未导出阶段类型 |
| [contracts/models/candidate_rollouts.py](contracts/models/candidate_rollouts.py) | 描述 RolloutResult：单次候选执行、工件、评分、失败与成本 |
| [contracts/models/common.py](contracts/models/common.py) | 共享工件引用、版本信息和证据记录的设计骨架 |
| [contracts/models/difficulty_quality_filtering.py](contracts/models/difficulty_quality_filtering.py) | 描述 DifficultyReport：实测难度、质量证据和准入决定 |
| [contracts/models/license_decision.py](contracts/models/license_decision.py) | 描述 LicenseDecision：各资源的许可证据、准入决定和要求 |
| [contracts/models/quality_suitability_triage.py](contracts/models/quality_suitability_triage.py) | 描述 SuitabilityReport：科研质量与生产适用性报告 |
| [contracts/models/reference_reproduction.py](contracts/models/reference_reproduction.py) | 描述 ReferenceResult：成功实现、受限回放及私有参考证据 |
| [contracts/models/repo_discovery/](contracts/models/repo_discovery/) | 已实现公共定义、search 六模型和 analysis 模型；包入口显式导出，manifest／assessment 由 stage 组装 |
| [contracts/models/repo_discovery/README.md](contracts/models/repo_discovery/README.md) | 五份 schema 的用途、数据流、职责边界及生成和校验命令 |
| [contracts/models/repo_discovery/__init__.py](contracts/models/repo_discovery/__init__.py) | 显式导出 discovery 公共、search 与 analysis 类型；导入不执行阶段流程 |
| [contracts/models/repo_discovery/common.py](contracts/models/repo_discovery/common.py) | 已实现共享 `DiscoverySpec`、`EvidenceRef`、`ProbeResult`、`PaperIdentity` 等类型 |
| [contracts/models/repo_discovery/repo_discovery_search.py](contracts/models/repo_discovery/repo_discovery_search.py) | 已实现候选仓库、README、许可与论文线索以及 search 结果六个模型 |
| [contracts/models/repo_discovery/repo_discovery_analysis.py](contracts/models/repo_discovery/repo_discovery_analysis.py) | 已实现固定快照的论文、数据、workflow 分析，以及 stage 组装的 manifest／assessment 类型 |
| [contracts/models/repo_discovery/run.py](contracts/models/repo_discovery/run.py) | 本阶段模型注册表、独立 schema 导出与 search／analysis JSON 结构校验入口 |
| [contracts/models/repo_env_building.py](contracts/models/repo_env_building.py) | 描述 EnvironmentManifest 与 SourceBaselineResult：环境及原始实验科学证据 |
| [contracts/models/reports.py](contracts/models/reports.py) | 描述 FactoryReport，汇总产量、拒绝原因、评测质量和执行成本 |
| [contracts/models/reproducibility_analysis.py](contracts/models/reproducibility_analysis.py) | 描述 ReproductionPlan：复现目标、执行步骤和成功标准 |
| [contracts/models/cli.py](contracts/models/cli.py) | 维护阶段导出器注册表并一键导出所有已注册阶段的 schema |
| [contracts/models/task_mining.py](contracts/models/task_mining.py) | 描述 TaskSpec、TaskGraph、TaskWorkspaceManifest：任务定义、依赖及初始状态 |
| [contracts/models/task_packaging.py](contracts/models/task_packaging.py) | 描述 ALEInstance：用于 rollout 与质检的版本化候选任务包及公开、私有资源 |
| [contracts/validation/](contracts/validation/) | 已有 discovery 离线结构测试；跨对象业务语义校验仍待实现 |
| [contracts/validation/__init__.py](contracts/validation/__init__.py) | 校验包的空入口 |
| [contracts/validation/test_repo_discovery_contracts.py](contracts/validation/test_repo_discovery_contracts.py) | 校验模型导出、schema 一致性、配置读取、JSON 结构校验及命令入口 |
| [contracts/validation/test_schema_exports.py](contracts/validation/test_schema_exports.py) | 独立复制 discovery 包导出、全局 CLI、多阶段委派、默认路径与错误处理测试 |
| [contracts/models/verifier_building.py](contracts/models/verifier_building.py) | 描述 VerifierSpec：检查入口、隐藏输入、指标和评分规则 |

</details>

<details>
<summary>stages：11 个阶段与子步骤</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [stages/__init__.py](stages/__init__.py) | 声明 src/stages 包职责：11 个生产阶段及其内部子步骤；当前不导出运行对象 |
| [stages/candidate_rollouts/](stages/candidate_rollouts/) | 第 10 阶段：隔离运行候选 agent 并记录评测结果 |
| [stages/candidate_rollouts/__init__.py](stages/candidate_rollouts/__init__.py) | 声明 src/stages/candidate_rollouts 包职责：第 10 阶段：隔离运行候选 agent 并记录评测结果；当前不导出运行对象 |
| [stages/candidate_rollouts/run_rollouts.py](stages/candidate_rollouts/run_rollouts.py) | 隔离运行候选 agent 并记录评测结果；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/difficulty_quality_filtering/](stages/difficulty_quality_filtering/) | 第 11 阶段：按实测结果执行难度与质量准入 |
| [stages/difficulty_quality_filtering/__init__.py](stages/difficulty_quality_filtering/__init__.py) | 声明 src/stages/difficulty_quality_filtering 包职责：第 11 阶段：按实测结果执行难度与质量准入；当前不导出运行对象 |
| [stages/difficulty_quality_filtering/filter_difficulty_quality.py](stages/difficulty_quality_filtering/filter_difficulty_quality.py) | 按实测结果执行难度与质量准入；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/license_gate/](stages/license_gate/) | 第 2 阶段：按策略执行资源许可准入 |
| [stages/license_gate/__init__.py](stages/license_gate/__init__.py) | 声明 src/stages/license_gate 包职责：第 2 阶段：按策略执行资源许可准入；当前不导出运行对象 |
| [stages/license_gate/hard_license_gate.py](stages/license_gate/hard_license_gate.py) | 按确定性策略校验许可证据、输出准入决定并阻断未通过资源 |
| [stages/quality_suitability_triage/](stages/quality_suitability_triage/) | 第 3 阶段：分别评估科研质量与任务生产适用性 |
| [stages/quality_suitability_triage/__init__.py](stages/quality_suitability_triage/__init__.py) | 声明 src/stages/quality_suitability_triage 包职责：第 3 阶段：分别评估科研质量与任务生产适用性；当前不导出运行对象 |
| [stages/quality_suitability_triage/check_quality_suitability.py](stages/quality_suitability_triage/check_quality_suitability.py) | 分别评估科研质量与任务生产适用性；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/reference_reproduction/](stages/reference_reproduction/) | 第 7 阶段：为每个任务变体寻找并回放成功解 |
| [stages/reference_reproduction/__init__.py](stages/reference_reproduction/__init__.py) | 声明 src/stages/reference_reproduction 包职责：第 7 阶段：为每个任务变体寻找并回放成功解；当前不导出运行对象 |
| [stages/reference_reproduction/ref_reproduction_trajectory.py](stages/reference_reproduction/ref_reproduction_trajectory.py) | 为每个任务变体寻找并回放成功解；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/repo_discovery/](stages/repo_discovery/) | 第 1 阶段：发现候选仓库、固定版本并核验论文关联 |
| [stages/repo_discovery/__init__.py](stages/repo_discovery/__init__.py) | 导出 `discover(...)` 调用接口 |
| [stages/repo_discovery/discover.py](stages/repo_discovery/discover.py) | 编排 search、固定快照采集和 analysis（含论文关联），组装并保存已有 RepoManifest，记录逐仓库失败 |
| [stages/repo_discovery/collection.py](stages/repo_discovery/collection.py) | GitHub URL 解析、安全解压及 README／依赖／许可文件清单采集 |
| [stages/repo_env_building/](stages/repo_env_building/) | 第 5 阶段：构建数据源环境并验证原始 baseline |
| [stages/repo_env_building/__init__.py](stages/repo_env_building/__init__.py) | 声明 src/stages/repo_env_building 包职责：第 5 阶段：构建数据源环境并验证原始 baseline；当前不导出运行对象 |
| [stages/repo_env_building/build_repo_env.py](stages/repo_env_building/build_repo_env.py) | 构建数据源环境并验证原始 baseline；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/repo_env_building/run_source_baseline.py](stages/repo_env_building/run_source_baseline.py) | 第 5 阶段子步骤：执行并验收选定原始实验 |
| [stages/reproducibility_analysis/](stages/reproducibility_analysis/) | 第 4 阶段：选择有限的科学复现目标并制定计划 |
| [stages/reproducibility_analysis/__init__.py](stages/reproducibility_analysis/__init__.py) | 声明 src/stages/reproducibility_analysis 包职责：第 4 阶段：选择有限的科学复现目标并制定计划；当前不导出运行对象 |
| [stages/reproducibility_analysis/reproducibility_analysis.py](stages/reproducibility_analysis/reproducibility_analysis.py) | 选择有限的科学复现目标并制定计划；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/task_mining/](stages/task_mining/) | 第 6 阶段：挖掘任务变体并实际构建初始工作区 |
| [stages/task_mining/__init__.py](stages/task_mining/__init__.py) | 声明 src/stages/task_mining 包职责：第 6 阶段：挖掘任务变体并实际构建初始工作区；当前不导出运行对象 |
| [stages/task_mining/build_task_workspace.py](stages/task_mining/build_task_workspace.py) | 第 6 阶段子步骤：调用沙箱构建任务初始状态并登记 manifest |
| [stages/task_mining/propose_tasks.py](stages/task_mining/propose_tasks.py) | 挖掘任务变体并实际构建初始工作区；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [stages/task_packaging/](stages/task_packaging/) | 第 9 阶段：将已有参考与验证器证据的候选任务打包并隔离公开与私有资源 |
| [stages/task_packaging/__init__.py](stages/task_packaging/__init__.py) | 声明 src/stages/task_packaging 包职责：第 9 阶段：将已有参考与验证器证据的候选任务打包并隔离公开与私有资源；当前不导出运行对象 |
| [stages/task_packaging/package_instance.py](stages/task_packaging/package_instance.py) | 确定性装配候选任务包，核对参考与验证器证据版本，隔离公开任务与私有评测资源 |
| [stages/verifier_building/](stages/verifier_building/) | 第 8 阶段：构建并审计科学结果验证器 |
| [stages/verifier_building/__init__.py](stages/verifier_building/__init__.py) | 声明 src/stages/verifier_building 包职责：第 8 阶段：构建并审计科学结果验证器；当前不导出运行对象 |
| [stages/verifier_building/build_verifier.py](stages/verifier_building/build_verifier.py) | 构建并审计科学结果验证器；负责输入校验、工具与 agent 调用、产物保存和失败处理 |

</details>

<details>
<summary>基础层：config、runtime、pipeline、integrations、sandbox、verification、storage、exporters</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [config/config_loader.py](config/config_loader.py) | 已实现 `read_yaml()` 和 `load_discovery_spec()`；用模型校验 YAML discovery 配置 |
| [exporters/__init__.py](exporters/__init__.py) | 声明 src/exporters 包职责：已验收任务导出及交付格式适配；当前不导出运行对象 |
| [exporters/ale.py](exporters/ale.py) | 依据实际下游规范转换 ALE 交付格式 |
| [exporters/internal.py](exporters/internal.py) | 导出已验收的内部任务包、清单及分离的资源 |
| [integrations/__init__.py](integrations/__init__.py) | 声明 src/integrations 包职责：仓库、论文和模型服务接口；当前不导出运行对象 |
| [integrations/github.py](integrations/github.py) | 获取固定版本的仓库元数据、代码快照和资源证据 |
| [integrations/model_client.py](integrations/model_client.py) | 统一模型调用、结构化输出候选、调用成本和失败记录 |
| [integrations/papers.py](integrations/papers.py) | 提取论文标识并获取版本化论文与研究材料 |
| [pipeline/__init__.py](pipeline/__init__.py) | 声明 src/pipeline 包职责：阶段依赖声明、流程调度与恢复；当前不导出运行对象 |
| [pipeline/runner.py](pipeline/runner.py) | 编排数据源准备、任务派生和各任务的独立评测 |
| [pipeline/stages.py](pipeline/stages.py) | 声明阶段入口、输入输出、执行粒度、依赖和重试条件 |
| [pipeline/state.py](pipeline/state.py) | 管理尝试状态、依赖失效、重试和恢复范围 |
| [runtime/__init__.py](runtime/__init__.py) | Runtime 包的空入口 |
| [runtime/codex_runner.py](runtime/codex_runner.py) | 已实现 `run_codex()`：调用 Codex CLI、保存日志和结果，处理超时及失败；由 discovery agent 调用 |
| [sandbox/__init__.py](sandbox/__init__.py) | 声明 src/sandbox 包职责：环境构建、初始工作区、隔离执行及预算；当前不导出运行对象 |
| [sandbox/builder.py](sandbox/builder.py) | 构建可复现的数据源环境和必要的任务专用环境 |
| [sandbox/resources.py](sandbox/resources.py) | 将时间、算力、网络和访问策略转换为后端执行限制 |
| [sandbox/runner.py](sandbox/runner.py) | 在指定隔离上下文中执行受限命令并采集运行证据 |
| [sandbox/workspace.py](sandbox/workspace.py) | 应用任务变换，固定初始工作区，并创建隔离恢复副本 |
| [storage/__init__.py](storage/__init__.py) | 声明 src/storage 包职责：工件存储及版本化执行、依赖索引；当前不导出运行对象 |
| [storage/artifacts.py](storage/artifacts.py) | 存取版本化工件并区分公开资源和内部参考证据 |
| [storage/registry.py](storage/registry.py) | 持久化 source、task revision、attempt 和工件依赖索引 |
| [verification/__init__.py](verification/__init__.py) | 声明 src/verification 包职责：科学结果检查、验证器执行与审计；当前不导出运行对象 |
| [verification/audit.py](verification/audit.py) | 通过参考解、错误样例、重复执行和隔离检查审计评测可靠性 |
| [verification/checks.py](verification/checks.py) | 评估交付文件、科学不变量、数值指标和资源要求 |
| [verification/runner.py](verification/runner.py) | 运行私有验证器并将结果绑定到提交和任务版本 |

</details>

## 命名约定

阶段目录、agent 文件与 contract 文件使用同一阶段名；许可准入沿用已有的 `contracts/models/license_decision.py`，对应 `stages/license_gate/`。
阶段入口保留现有动词命名形式，例如 `discover.py`、`propose_tasks.py`。

已统一的旧名称：

- `quality_stability_triage` → `quality_suitability_triage`
- `reproducibiliy_analysis` → `reproducibility_analysis`
- `difficulity_quality_filtering` → `difficulty_quality_filtering`

环境和实例 contract 分别命名为 `EnvironmentManifest`、`ALEInstance`，schema 占位文件已统一为 `schemas/repo_env_building/environment_manifest.schema.json` 和 `schemas/task_packaging/ale_instance.schema.json`，对应输出目录为 `outputs/environment_manifest/` 和 `outputs/ale_instance/`。

原始 baseline 和任务工作区新增 `schemas/repo_env_building/source_baseline_result.schema.json`、`schemas/task_mining/task_workspace_manifest.schema.json`，以及同名的 `outputs/` 子目录。输出目录当前只含 `.gitkeep`；schema 仍为空占位文件。

## 实现顺序与工程准备

先用一个人工选择的数据源和一个任务跑通 contracts、原始 baseline、工作区构建、参考解回放、验证器、任务打包、rollout 和质检，再扩展为批处理与自动发现。

当前沿用 `src/` 包布局。尚无 `pyproject.toml`；未来若迁移到 `src/ale_factory/`，需同步更新导入和文档路径。已实现的 discovery 模型与配置读取依赖 Pydantic 2 和 PyYAML，运行命令使用现有 `.venv`。

后续完善 `.gitignore`，排除生成日志、下载数据、镜像和私有参考产物；运行产物放在配置的存储位置，Git 仅保留小型 `task_examples/`。`outputs/`、`task_examples/` 和根目录 `tests/` 当前只含占位文件；`configs/repo_discovery.yaml` 已有可读取的配置，其他配置仍为占位。Discovery 的离线测试位于 `src/contracts/validation/test_repo_discovery_contracts.py`。
