# src 代码骨架与职责对应

按照项目 README 的 12 个生产阶段组织代码，沿用现有 Python 文件的职责划分。
每个代码文件通过模块 docstring 写明目标；阶段入口、agent 和 contract 文件进一步说明输入输出、职责或数据内容，以及对应模块。
**当前只创建文件骨架和目标说明，尚未实现运行逻辑、类型定义、schema 校验或模型调用。** 文中的类型名均为待实现的 contract。

当前骨架保留 12 个顶层阶段，已补齐原始 baseline 执行、任务工作区构建、共享 contract 工具和各基础层文件。所有 Python 文件（含 `__init__.py`）都用模块 docstring 写明 `Goal`；相关旧文件的输入输出说明已同步。文件存在不代表类型或功能已经实现，schema 仍为空占位文件。

## 三层职责

- `agents/`：负责需要语义判断的分析、方案生成和失败诊断，以及被评测 agent 的调用适配。
- `stages/`：负责输入校验、确定性操作、agent 调用、产物保存、失败阻断和阶段重试。
- `contracts/`：负责定义阶段间交换的结构化数据及其约束，包括运行记录和聚合报告。

许可准入和任务打包由确定性程序完成，因此不设置对应的 LLM agent 文件。
`candidate_rollouts` 的 agent 模块是被评测 agent 的适配器；评分由阶段调用私有验证器完成。
`difficulty_quality_filtering` 的 agent 提供诊断和修改建议，最终准入由阶段按配置规则决定。

## 阶段、agent 与 contract 对应表

| 顺序与阶段 | Stage 入口 | Agent | Contract | 计划输出 |
|---|---|---|---|---|
| 01 仓库发现 | [repo_discovery/discover.py](stages/repo_discovery/discover.py) | [repo_discovery.py](agents/repo_discovery.py) | [repo_discovery.py](contracts/repo_discovery.py) | `RepoManifest` |
| 02 许可准入 | [license_gate/hard_license_gate.py](stages/license_gate/hard_license_gate.py) | 无，确定性规则 | [license_decision.py](contracts/license_decision.py) | `LicenseDecision` |
| 03 论文关联 | [paper_linking/link_paper.py](stages/paper_linking/link_paper.py) | [paper_linking.py](agents/paper_linking.py) | [paper_linking.py](contracts/paper_linking.py) | `PaperManifest` |
| 04 质量与适用性初筛 | [quality_suitability_triage/check_quality_suitability.py](stages/quality_suitability_triage/check_quality_suitability.py) | [quality_suitability_triage.py](agents/quality_suitability_triage.py) | [quality_suitability_triage.py](contracts/quality_suitability_triage.py) | `SuitabilityReport` |
| 05 可复现性分析 | [reproducibility_analysis/reproducibility_analysis.py](stages/reproducibility_analysis/reproducibility_analysis.py) | [reproducibility_analysis.py](agents/reproducibility_analysis.py) | [reproducibility_analysis.py](contracts/reproducibility_analysis.py) | `ReproductionPlan` |
| 06 环境构建与原始 baseline | [repo_env_building/build_repo_env.py](stages/repo_env_building/build_repo_env.py) | [repo_env_building.py](agents/repo_env_building.py) | [repo_env_building.py](contracts/repo_env_building.py) | `EnvironmentManifest` + `SourceBaselineResult` |
| 07 任务挖掘与工作区构建 | [task_mining/propose_tasks.py](stages/task_mining/propose_tasks.py) | [task_mining.py](agents/task_mining.py) | [task_mining.py](contracts/task_mining.py) | `TaskSpec[]` / `TaskGraph` + 每个任务的 `TaskWorkspaceManifest` |
| 08 任务变体参考复现 | [reference_reproduction/ref_reproduction_trajectory.py](stages/reference_reproduction/ref_reproduction_trajectory.py) | [reference_reproduction.py](agents/reference_reproduction.py) | [reference_reproduction.py](contracts/reference_reproduction.py) | `ReferenceResult` |
| 09 验证器构建 | [verifier_building/build_verifier.py](stages/verifier_building/build_verifier.py) | [verifier_building.py](agents/verifier_building.py) | [verifier_building.py](contracts/verifier_building.py) | `VerifierSpec` |
| 10 候选 agent rollout | [candidate_rollouts/run_rollouts.py](stages/candidate_rollouts/run_rollouts.py) | [candidate_rollouts.py](agents/candidate_rollouts.py) | [candidate_rollouts.py](contracts/candidate_rollouts.py) | `RolloutResult[]` |
| 11 难度与质量筛选 | [difficulty_quality_filtering/filter_difficulty_quality.py](stages/difficulty_quality_filtering/filter_difficulty_quality.py) | [difficulty_quality_filtering.py](agents/difficulty_quality_filtering.py) | [difficulty_quality_filtering.py](contracts/difficulty_quality_filtering.py) | `DifficultyReport` |
| 12 任务打包 | [task_packaging/package_instance.py](stages/task_packaging/package_instance.py) | 无，确定性装配 | [task_packaging.py](contracts/task_packaging.py) | `ALEInstance` |

流程按表中顺序推进，每个阶段读取自身需要的全部上游产物，而不只是前一阶段的输出。
第 6 阶段提供原始目标的科学复现证据；第 7 阶段实际构建候选任务工作区；第 8 阶段证明每个变体可解。
`TaskGraph` 在任务变体参考执行前按依赖关系展开为逐项 `TaskSpec`；每个任务变体分别产生初始工作区、参考结果、验证器、rollout 记录和难度报告。
任务修改后，需要重新执行受影响的下游阶段，通过验收后才能打包。
新增论文、数据或模型资源也需要重新检查许可；初次通过仓库许可准入不代表后续所有资源自动获准。

## 原始 baseline 与任务变体参考执行

| 记录 | 生产方 | 证明内容与复用范围 |
|---|---|---|
| `SourceBaselineResult` | 第 6 阶段，计划定义在 `contracts/repo_env_building.py` | 选定原始实验满足科学验收标准；仅在数据源版本、目标实验、数据和环境一致时供多个任务复用 |
| `ReferenceResult` | 第 8 阶段，定义位置仍为 `contracts/reference_reproduction.py` | 特定任务版本及其实际工作区存在成功解；每个变体分别验证 |

第 6 阶段入口在完成环境和 smoke checks 后，调用 [run_source_baseline.py](stages/repo_env_building/run_source_baseline.py) 执行选定的有限实验。安装成功和 smoke checks 不能代替科学复现；也不要求一次复现整篇论文。baseline 的命令、指标、验收依据和结果作为内部证据输入第 7 阶段。

第 8 阶段可以用更强的 agent 或更多搜索预算寻找解，但最终解必须从固定初始工作区出发，在任务允许的运行工具、网络策略和执行资源限制内回放通过。解的执行不能依赖参考执行器独有的额外资源。参考代码、输出和隐藏测试继续保存在评测端。

## 任务工作区构建接口

第 7 阶段先由 agent 提出 `TaskSpec` 和变换方案，再调用 [build_task_workspace.py](stages/task_mining/build_task_workspace.py) 中待实现的 `build_task_workspace(...)`。阶段子步骤负责校验、记录和保存输出；实际文件变换与状态恢复由 [sandbox/workspace.py](sandbox/workspace.py) 承担，环境构建委托 [sandbox/builder.py](sandbox/builder.py)。这些文件均已创建骨架，不增加第 13 个顶层阶段。

计划在 `contracts/task_mining.py` 中定义 `TaskWorkspaceManifest`，至少记录：

| 内容 | 用途 |
|---|---|
| `task_id`、`task_revision` | 绑定具体任务版本 |
| 原始仓库、数据和环境引用 | 确定变换的输入版本 |
| 已应用的变换、参数和产物引用 | 记录模块删除、故障注入、后端迁移等实际改动 |
| 实际任务环境引用 | 绑定候选 agent 真正运行的环境；必要时与原始环境不同 |
| 初始工作区快照与公开资源清单 | 为参考解回放、候选执行和打包提供统一输入 |
| 恢复方法 | 使每次 rollout 从相同初始状态开始 |

迁移类任务可能改变依赖，需要在本步骤构建并验证任务专用环境。参考解回放和候选 rollout 都绑定 manifest 中的实际环境。第 12 阶段引用已评测的工作区与环境，不能静默重新生成另一份初始状态。

候选 agent 仅获得公开资源。构建工作区或镜像时不得把完整参考仓库、参考运行结果或隐藏测试一并带入。各次 rollout 使用独立工作区，不能继承上一轮或参考执行完成后的状态。

## Schema 与校验的实现边界

| 位置 | 计划职责 |
|---|---|
| `contracts/*.py` | 强类型模型的唯一权威定义，继续按现有阶段拆分 |
| 仓库根目录 `schemas/*.schema.json` | 从模型生成的交换 schema，不独立手写另一套字段 |
| `contracts/common.py` | 共享的 `ArtifactRef`、版本信息和证据引用 |
| `contracts/validation.py` | 校验工件是否存在、字段是否一致、上游版本是否匹配等跨字段和跨产物约束 |
| `contracts/schema_export.py` | 从已实现模型导出 JSON Schema，维护类型到文件名的映射 |
| `verification/` | 执行解或提交，检查测试、指标、科学不变量与交付要求 |

无需再增加包含全部模型的大 `schema.py`。区分数据格式的 `schema_version` 和具体任务内容的 `task_revision`；任务目标、初始状态或验收标准变化后，需要更新任务版本并重新生成受影响的证据。

`common.py`、`validation.py` 和 `schema_export.py` 已有带 Goal 的骨架。`SourceBaselineResult` 与 `TaskWorkspaceManifest` 对应的 `source_baseline_result.schema.json`、`task_workspace_manifest.schema.json` 已创建为空占位文件；模型实现后由导出工具生成有效 schema，当前不能用于校验。

## 批处理与恢复粒度

| 范围 | 运行单位 |
|---|---|
| 第 1–6 阶段 | 数据源版本及选定目标 |
| 第 7 阶段 | 一个数据源派生多个任务与初始工作区 |
| 第 8–12 阶段 | 每个任务版本独立推进 |
| 第 10 阶段内部 | 指定模型和 harness 配置下的各次 rollout |

`RunContext`、`StageRun` 等记录需要明确保存 `source_id`、`task_id`（数据源阶段可为空）、`task_revision`、`stage_name`、`attempt_id`、输入工件版本和配置；rollout 还需绑定目标模型、harness 和执行策略。

通过产物依赖关系决定恢复范围。同源的十个任务中，一个任务失败只阻断该任务及其依赖下游；修改一个任务的验收规则后，旧验证器和旧 rollout 结果不能继续作为当前版本的准入依据。原始 baseline、环境或输入数据改变时，同样使所有受影响的下游证据失效。

阶段声明输入、输出、校验规则和重试策略，由 `pipeline/` 编排；各阶段消费全部必需上游工件。现有按产物类型组织的 `outputs/` 可以保留，路径或 registry 通过上述标识区分记录，避免并发覆盖或错误复用。内部证据与候选可见资源保持独立访问边界。

## 公共文件与运行约定

| 文件 | 目标 |
|---|---|
| [cli.py](cli.py) | 接收命令行参数，计划支持完整流水线、单阶段执行、状态查看、重试和恢复。 |
| [contracts/run.py](contracts/run.py) | 定义 `RunContext`、`StageRun`、`StageFailure`、`PipelineRun`，按 source、task revision、stage 和 attempt 保存运行记录及依赖关系。 |
| [contracts/reports.py](contracts/reports.py) | 定义 `FactoryReport`，聚合产量、准入结果、失败原因、难度与执行成本。 |
| [stages/__init__.py](stages/__init__.py) | 说明所有阶段共有的输入校验、失败处理、重试、版本追踪与私有资源隔离要求。 |
| 各级 `__init__.py` | 标明 Python 包的职责与入口；当前不导出尚未实现的类型或函数。 |

每个阶段后续都需要实现：验证输入、输出符合 contract 的产物或 `StageFailure`、记录全部上游产物版本、记录 agent/prompt/toolchain/pipeline 版本、保存判断证据和置信度、支持独立重试，以及在强制准入失败时阻止下游继续执行。
参考实现、预期结果和隐藏测试属于私有资源，不得进入被评测 agent 的公开输入。

## 基础模块文件与 Goal

以下文件均已创建 docstring 骨架，各基础包的 `__init__.py` 也说明包职责，不导入或导出未实现对象。

| 文件 | Goal |
|---|---|
| [contracts/common.py](contracts/common.py) | 定义共享工件引用、版本和证据记录 |
| [contracts/validation.py](contracts/validation.py) | 校验阶段边界的数据和跨产物一致性 |
| [contracts/schema_export.py](contracts/schema_export.py) | 从唯一权威模型生成 JSON Schema |
| [pipeline/stages.py](pipeline/stages.py) | 声明 12 个阶段的输入、输出、执行粒度、依赖与重试条件 |
| [pipeline/runner.py](pipeline/runner.py) | 编排数据源准备、任务派生和独立任务评测 |
| [pipeline/state.py](pipeline/state.py) | 管理状态、重试、版本失效和恢复范围 |
| [integrations/github.py](integrations/github.py) | 获取固定版本的仓库元数据和科研代码资源 |
| [integrations/papers.py](integrations/papers.py) | 获取论文标识、版本和研究材料 |
| [integrations/model_client.py](integrations/model_client.py) | 统一工厂 agent 的模型调用、结构化输出与调用成本记录 |
| [sandbox/builder.py](sandbox/builder.py) | 构建数据源环境及必要的任务专用环境 |
| [sandbox/workspace.py](sandbox/workspace.py) | 应用任务变换并固定、恢复初始工作区 |
| [sandbox/runner.py](sandbox/runner.py) | 在隔离环境内运行受预算约束的命令并记录证据 |
| [sandbox/resources.py](sandbox/resources.py) | 将资源、网络和访问策略转换为执行限制 |
| [verification/runner.py](verification/runner.py) | 使用私有验证器评估特定提交并绑定版本 |
| [verification/checks.py](verification/checks.py) | 检查交付文件、科学不变量、指标及资源要求 |
| [verification/audit.py](verification/audit.py) | 通过参考解、错误样例和隔离检查审计验证器可靠性 |
| [storage/registry.py](storage/registry.py) | 持久化 source、task、attempt 和工件依赖索引 |
| [storage/artifacts.py](storage/artifacts.py) | 存取版本化工件，区分公开资源与内部证据 |
| [exporters/internal.py](exporters/internal.py) | 导出通过验收的内部任务包和资源清单 |
| [exporters/ale.py](exporters/ale.py) | 按实际提供的下游 ALE schema 转换交付格式 |
| [stages/repo_env_building/run_source_baseline.py](stages/repo_env_building/run_source_baseline.py) | 在第 6 阶段验证选定原始实验的科学结果 |
| [stages/task_mining/build_task_workspace.py](stages/task_mining/build_task_workspace.py) | 在第 7 阶段构建并登记具体任务的初始工作区 |

[agents/prompts/README.md](agents/prompts/README.md) 说明后续版本化 prompt 的存放和上下文要求；目前尚无可执行 prompt 模板。`exporters/ale.py` 的骨架不代表已经兼容任何官方 ALE 格式，实际映射取决于交付方提供的 schema。

## 命名约定

阶段目录、agent 文件与 contract 文件使用同一阶段名；许可准入沿用已有的 `contracts/license_decision.py`，对应 `stages/license_gate/`。
阶段入口保留现有动词命名形式，例如 `discover.py`、`link_paper.py`、`propose_tasks.py`。

已统一的旧名称：

- `quality_stability_triage` → `quality_suitability_triage`
- `reproducibiliy_analysis` → `reproducibility_analysis`
- `difficulity_quality_filtering` → `difficulty_quality_filtering`

环境和实例 contract 分别命名为 `EnvironmentManifest`、`ALEInstance`，schema 占位文件已统一为 `schemas/environment_manifest.schema.json` 和 `schemas/ale_instance.schema.json`，对应输出目录为 `outputs/environment_manifest/` 和 `outputs/ale_instance/`。

原始 baseline 和任务工作区新增 `schemas/source_baseline_result.schema.json`、`schemas/task_workspace_manifest.schema.json`，以及同名的 `outputs/` 子目录。输出目录当前只含 `.gitkeep`；schema 仍为空占位文件。

## 实现顺序与工程准备

先用一个人工选择的数据源和一个任务跑通 contracts、原始 baseline、工作区构建、参考解回放、验证器、rollout 和打包，再扩展为批处理与自动发现。

当前沿用 `src/` 包布局。后续实现阶段再增加 `pyproject.toml` 并迁移到 `src/ale_factory/`，届时统一更新导入和文档路径；此次骨架补齐不增加依赖或打包配置。

后续完善 `.gitignore`，排除生成日志、下载数据、镜像和私有参考产物；运行产物放在配置的存储位置，Git 仅保留小型 `task_examples/`。当前未生成运行产物，配置文件、示例目录和测试目录仍为占位。
