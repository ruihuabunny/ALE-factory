# ALE-factory

[English](README.md) | 简体中文

**从真实科研工作流中规模化生产 Agent Last Exam（ALE）风格任务的工厂。**

ALE-factory 将论文、科研代码仓库、基准数据和专业软件环境，转化为长时程、可执行、可自动验证的 agent 任务。

> 核心不是批量编写孤立的问题，而是将真实专家工作转译成可复用的 agent 环境。

## 项目动机

高质量 agent 任务的人工编写成本很高。一篇论文及其配套仓库，往往已经包含了任务作者原本需要从零构建的大量专家信息：

- 问题定义与领域背景；
- 方法或算法；
- 实验方案；
- 代码、配置与依赖；
- 数据集或 benchmark instances（基准实例）；
- 预期的表格、图像、指标与科学结论；
- 真实的软件工作流。

ALE-factory 将每个可复现的科研项目作为一个**种子环境（seed environment）**：挖掘项目工作流，运行可信参考版本，再将其转化为一个或多个具备隐藏参考结果和硬验证机制的任务。

商用或需要许可证的专业软件，例如 Gurobi、MOSEK、CPLEX、MATLAB、COMSOL、ANSYS 和专业 EDA 工具，可以提供真实的专业软件使用场景，但并非必要条件。只要工作流可执行、多步骤、具有领域知识要求且可验证，纯开源技术栈同样可以产生高质量任务。

## 核心设计原则

“复现这篇论文”通常范围过大、成本过高，且结果不够稳定，不适合直接作为一条任务。

因此，ALE-factory 将**论文复现视为任务生成器，而不是一条任务**：

论文 + 仓库 + 数据 + 软件 → 可复现科研工作流 → 拆解与变换 → 一组边界明确的 agent 任务。

例如，一篇优化论文可以产生以下任务：

1. 复现指定表格或规模扩展曲线；
2. 实现论文某一章节描述的方法；
3. 补全缺失的预处理或求解器集成模块；
4. 修复因 API 或依赖变更而失效的实验；
5. 复现消融实验；
6. 将工作流迁移到另一种求解器；
7. 在留出基准实例上评估方法；
8. 将实验扩展到新的规模或分布外参数区域；
9. 诊断正确性或性能退化。

真实项目提供**真实性**；受控的任务变换与变异提供**规模化能力**。

面向长时程复现任务，优先挖掘**一个选定科学结论及支撑它的依赖式 milestones**，将整条链保留为一个端到端任务；单独的 milestone 可以派生为课程训练变体。论文中确实独立的目标仍可形成独立任务。具体方法见[Sequential milestone 挖掘与逐步复现](#sequential-milestone-挖掘与逐步复现)：步骤更多本身不代表达到 ALE 难度。

## 项目结构

当前分支已实现 repo discovery 的 Codex runner、GitHub client、强类型模型、配置加载和 schema 导出；多数阶段与 agent 仍为骨架。论文关联已并入 discovery，以下按当前 11 阶段设计和实际文件结构说明职责。图中箭头表示预期调用与产物流向，尚未端到端接通。

### 代码模块关系

```mermaid
flowchart TD
    C["src/cli.py"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    S --> A["src/agents/"]
    S --> V["src/verification/"]
    S --> B["src/sandbox/"]
    S --> E["src/exporters/"]
    S --> I["src/integrations/"]
    A --> I
    A --> R["src/runtime/"]
    V --> B
```

`src/runtime/` 是供各阶段 agent 复用的执行适配层，负责调用 Codex、Claude Code，以及通过 MCP 调用工具或服务。`src/agents/` 组织任务上下文、prompt 和预期输出；`src/runtime/` 管理具体后端的启动、超时、日志、失败状态和结果返回；`src/integrations/` 提供 GitHub、论文等外部资源接口；`src/pipeline/` 负责多阶段调度。

当前分支已实现 `src/runtime/codex_runner.py`：通过子进程调用 `codex exec`，传入 prompt、工作区与输出 schema，保存事件日志、stderr、运行元数据和最终 JSON，并支持超时清理及可选的输出校验回调。当前实现使用 Codex CLI；Claude Code 和直接 MCP 调用适配属于该层后续扩展，尚未实现。Repo discovery agent 和 stage 仍为骨架，图中的调用关系尚未端到端接通。

### Contract 与产物流向

```mermaid
flowchart TD
    CFG["configs/"] --> L["src/config/"]
    L --> P["src/pipeline/"]
    P --> S["src/stages/"]
    C["src/contracts/models/"] -.-> S
    C -.-> L
    C --> J["schemas/"]
    S --> ST["src/storage/"]
    S --> E["src/exporters/"]
    ST --> O["outputs/"]
    E --> O
```

### 当前实现与待完成部分

生产流程现为 **11 个阶段**。论文识别与 repo–paper 关联归入 `repo_discovery`，`RepoManifest` 已包含结构化论文身份、关系与证据；不再设置独立 paper-linking stage，也不再规划单独的 `PaperManifest` 输出。许可准入仍由第 2 阶段负责。

| 组件 | 当前实现 | 待完成部分 |
|---|---|---|
| `src/config/config_loader.py` | `read_yaml(...)` 读取键值映射，`load_discovery_spec(...)` 校验 `DiscoverySpec`；示例 YAML 使用 0.2 和整数年份列表 | 阶段调度尚未接通 |
| `src/contracts/models/repo_discovery/` | 公共类型、search 六模型、analysis 的论文／数据集／workflow 分析；`RepoManifest` 与 `RepoAssessment` 由 stage 组装 | 接通 agent、stage 与跨对象语义校验 |
| `src/contracts/models/repo_discovery/run.py` 与 `models/cli.py` | Discovery 独立维护五个模型的注册表和导出逻辑；全局 CLI 调用已注册的阶段导出器 | 随其他阶段模型实现，补齐并注册各自的导出器 |
| `src/integrations/github.py` | `GitHubClient.get_repository(...)`、`resolve_commit(...)` 和 `download_snapshot(...)` 分别获取元数据、完整 commit SHA 和 `.tar.gz` 快照 | 该 client 尚未实现仓库搜索、快照解压与扫描 |
| `src/runtime/codex_runner.py` | 执行一次 Codex CLI 调用，处理超时、日志、最终 JSON 解析及可选校验回调 | 接通 discovery agent；Claude Code 与直接 MCP 适配仍待扩展 |
| `src/agents/repo_discovery.py` 及其 prompts | 已有 `search_repository()` 与 `analyze_repository(...)` 骨架；两个 prompt 分别对应 search／analysis 的 contract 和读取边界 | 两个函数体均为 `...`，实际 agent 执行尚未接通 |
| `src/stages/` 与 `src/pipeline/` | 已有 11 个阶段目录；阶段执行与调度仍为骨架 | 实现采集、论文关联、策略判断、保存、重试及端到端执行 |
| `src/contracts/validation/` | 已有 discovery contracts、schema 导出与 JSON 结构校验的离线回归测试 | 跨对象语义校验与阶段边界校验尚未实现 |

`DiscoverySpec.venues` 必填且非空，`publication_years` 要求整数列表；示例 YAML 已采用正确列表写法及版本 "0.2"。Venue 与年份共同约束同一篇论文的同一发表版本，线索不能直接证明匹配。年份为空表示没有年份限制，subjects 为空表示没有显式主题门槛：

```yaml
publication_years: [2020, 2021, 2022, 2023, 2024, 2025]
```

独立 paper-linking agent、stage、contract 模块和输出目录已删除。`schemas/paper_linking/paper_manifest.schema.json` 仍是一个**已废弃的空占位文件**，不代表有效阶段。部分源码骨架的 docstring 仍沿用历史路径与阶段编号；本 README 和 `src/README.md` 描述当前流程。

### 文件与文件夹用途索引

| 文件／文件夹 | 作用 |
|---|---|
| [.gitignore](.gitignore) | Git 忽略规则：根目录虚拟环境、`__pycache__/` 和 Python 字节码 |
| [README.md](README.md) | 英文项目设计、结构图和文件用途索引 |
| [README.zh-CN.md](README.zh-CN.md) | 中文项目设计、结构图和文件用途索引 |
| [configs/](configs/) | 已有 discovery 示例配置；流水线、模型与预算配置仍为空占位 |
| [requirement.lock](requirement.lock) | Python 3.12 环境冻结的依赖版本，包含 pydantic、PyYAML、httpx、tenacity、typer |
| [outputs/](outputs/) | 按产物类型组织的生产输出目录 |
| [schemas/](schemas/) | 按阶段分组的交换格式：discovery 文件可按需生成，其他阶段仍为空占位 |
| [src/](src/) | Python 包骨架与代码架构说明 |
| [task_examples/](task_examples/) | 小型精选可运行任务示例的预留位置 |
| [tests/](tests/) | 后续流水线、评测检查的预留位置；discovery contract 检查位于 `src/contracts/validation/` |

<details>
<summary>入口、说明与子目录</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [src/README.md](src/README.md) | 代码架构说明、当前 11 阶段职责与模块索引 |
| [src/__init__.py](src/__init__.py) | 声明 src 包职责：Python 包骨架与代码架构说明；当前不导出运行对象 |
| [src/agents/](src/agents/) | 语义分析 agent 与被评测 agent 适配器 |
| [src/cli.py](src/cli.py) | 解析命令行请求，调度完整流程、单阶段、状态查看和恢复 |
| [src/config/](src/config/) | 配置读取与强类型输入构建 |
| [src/config/config_loader.py](src/config/config_loader.py) | 读取 YAML 并通过 `DiscoverySpec.model_validate(...)` 校验 |
| [src/contracts/](src/contracts/) | 权威数据模型说明、共享记录及 contract 工具 |
| [src/exporters/](src/exporters/) | 已验收任务导出及交付格式适配 |
| [src/integrations/](src/integrations/) | 仓库、论文和模型服务接口 |
| [src/pipeline/](src/pipeline/) | 阶段依赖声明、流程调度与恢复 |
| [src/runtime/](src/runtime/) | Codex、Claude Code、MCP 等调用的共享执行适配层；当前已实现 Codex CLI runner |
| [src/sandbox/](src/sandbox/) | 环境构建、初始工作区、隔离执行及预算 |
| [src/stages/](src/stages/) | 11 个生产阶段及其内部子步骤 |
| [src/storage/](src/storage/) | 工件存储及版本化执行、依赖索引 |
| [src/verification/](src/verification/) | 科学结果检查、验证器执行与审计 |

</details>

<details>
<summary>agents：语义 agent、候选适配与 prompt</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [src/agents/__init__.py](src/agents/__init__.py) | 声明 src/agents 包职责：语义分析 agent 与被评测 agent 适配器；当前不导出运行对象 |
| [src/agents/candidate_rollouts.py](src/agents/candidate_rollouts.py) | 适配被评测 agent 与 harness，采集受控执行轨迹 |
| [src/agents/difficulty_quality_filtering.py](src/agents/difficulty_quality_filtering.py) | 诊断 rollout 失败原因并提出修改建议，准入由阶段规则决定 |
| [src/agents/license_decision.py](src/agents/license_decision.py) | 空占位文件；许可准入规则仍由 license-gate stage 负责 |
| [src/agents/prompts/](src/agents/prompts/) | Agent prompt 模板，已有 discovery search 与 analysis 内容 |
| [src/agents/prompts/README.md](src/agents/prompts/README.md) | prompt 版本、输入输出 contract 与上下文可见范围约定 |
| [src/agents/prompts/repo_discovery/repo_discovery_search.md](src/agents/prompts/repo_discovery/repo_discovery_search.md) | Search prompt：输出 `RepoDiscoverySearchResult`（0.1），只读 README、许可文件与论文元数据 |
| [src/agents/prompts/repo_discovery/repo_discovery_analysis.md](src/agents/prompts/repo_discovery/repo_discovery_analysis.md) | Analysis prompt：输出 `RepoDiscoveryAnalysis`（0.2），在固定快照重新核验 search 线索 |
| [src/agents/quality_suitability_triage.py](src/agents/quality_suitability_triage.py) | 分开评估科研质量与 ALE 任务生产适用性 |
| [src/agents/reference_reproduction.py](src/agents/reference_reproduction.py) | 寻找可信成功解，并在任务执行限制内回放验证 |
| [src/agents/repo_discovery.py](src/agents/repo_discovery.py) | Discovery agent 入口，包含尚未实现的 `search_repository()` 与 `analyze_repository(...)` 函数 |
| [src/agents/repo_env_building.py](src/agents/repo_env_building.py) | 诊断环境与原始 baseline 失败，提出有证据的修复方案 |
| [src/agents/reproducibility_analysis.py](src/agents/reproducibility_analysis.py) | 选择复现目标并分析数据、依赖、实验步骤和预算 |
| [src/agents/task_mining.py](src/agents/task_mining.py) | 提出任务边界、依赖和变换方案，交由阶段程序构建工作区 |
| [src/agents/verifier_building.py](src/agents/verifier_building.py) | 设计科学不变量、指标、隐藏测试和交付检查 |

</details>

<details>
<summary>contracts：数据模型与校验工具</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [src/contracts/__init__.py](src/contracts/__init__.py) | Contracts 包入口，当前为空，无运行导出 |
| [src/contracts/models/](src/contracts/models/) | 权威 Pydantic 模型与其他阶段模型骨架 |
| [src/contracts/models/__init__.py](src/contracts/models/__init__.py) | 模型包职责说明，当前无运行导出 |
| [src/contracts/models/candidate_rollouts.py](src/contracts/models/candidate_rollouts.py) | 描述 RolloutResult：单次候选执行、工件、评分、失败与成本 |
| [src/contracts/models/common.py](src/contracts/models/common.py) | 跨阶段公共类型骨架；discovery 公共定义位于子包 `repo_discovery/common.py` |
| [src/contracts/models/difficulty_quality_filtering.py](src/contracts/models/difficulty_quality_filtering.py) | 描述 DifficultyReport：实测难度、质量证据和准入决定 |
| [src/contracts/models/license_decision.py](src/contracts/models/license_decision.py) | 描述 LicenseDecision：各资源的许可证据、准入决定和要求 |
| [src/contracts/models/quality_suitability_triage.py](src/contracts/models/quality_suitability_triage.py) | 描述 SuitabilityReport：科研质量与生产适用性报告 |
| [src/contracts/models/reference_reproduction.py](src/contracts/models/reference_reproduction.py) | 描述 ReferenceResult：成功实现、受限回放及私有参考证据 |
| [src/contracts/models/repo_discovery/](src/contracts/models/repo_discovery/) | Discovery contracts 包及显式导出 |
| [src/contracts/models/repo_discovery/README.md](src/contracts/models/repo_discovery/README.md) | 五份 schema 的用途、生产方与消费方，以及生成和校验命令 |
| [src/contracts/models/repo_discovery/common.py](src/contracts/models/repo_discovery/common.py) | 公共基类、DiscoverySpec、证据、论文身份、状态与 ProbeResult 的单一定义 |
| [src/contracts/models/repo_discovery/repo_discovery_search.py](src/contracts/models/repo_discovery/repo_discovery_search.py) | 六个 search 模型，输出独立使用版本 0.1 |
| [src/contracts/models/repo_discovery/repo_discovery_analysis.py](src/contracts/models/repo_discovery/repo_discovery_analysis.py) | Analysis 输出及其分析模型，stage 组装的 manifest、assessment |
| [src/contracts/models/repo_discovery/run.py](src/contracts/models/repo_discovery/run.py) | 维护 discovery 模型到文件名的映射，独立导出五份 schema，并校验 search／analysis JSON 结构 |
| [src/contracts/models/repo_env_building.py](src/contracts/models/repo_env_building.py) | 描述 EnvironmentManifest 与 SourceBaselineResult：环境及原始实验科学证据 |
| [src/contracts/models/reports.py](src/contracts/models/reports.py) | 描述 FactoryReport，汇总产量、拒绝原因、评测质量和执行成本 |
| [src/contracts/models/reproducibility_analysis.py](src/contracts/models/reproducibility_analysis.py) | 描述 ReproductionPlan：复现目标、执行步骤和成功标准 |
| [src/contracts/models/cli.py](src/contracts/models/cli.py) | 调用各阶段自己的导出器，一键导出所有已注册阶段的 schema；当前注册 discovery |
| [src/contracts/models/task_mining.py](src/contracts/models/task_mining.py) | 描述 TaskSpec、TaskGraph、TaskWorkspaceManifest：任务定义、依赖及初始状态 |
| [src/contracts/models/task_packaging.py](src/contracts/models/task_packaging.py) | 描述 ALEInstance：用于 rollout 与质检的版本化候选任务包及公开、私有资源 |
| [src/contracts/validation/](src/contracts/validation/) | Contract 回归测试；跨字段、跨产物的语义校验尚未实现 |
| [src/contracts/validation/__init__.py](src/contracts/validation/__init__.py) | 空的 validation 包入口 |
| [src/contracts/validation/test_repo_discovery_contracts.py](src/contracts/validation/test_repo_discovery_contracts.py) | 公共导出、共享类型、配置加载、schema 导出及结构校验 CLI 的离线测试 |
| [src/contracts/validation/test_schema_exports.py](src/contracts/validation/test_schema_exports.py) | 独立复制 discovery 包导出、全局 CLI、多阶段委派、默认路径与错误处理测试 |
| [src/contracts/models/verifier_building.py](src/contracts/models/verifier_building.py) | 描述 VerifierSpec：检查入口、隐藏输入、指标和评分规则 |

</details>

<details>
<summary>stages：11 个阶段与子步骤</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [src/stages/__init__.py](src/stages/__init__.py) | 声明 src/stages 包职责：11 个生产阶段及其内部子步骤；当前不导出运行对象 |
| [src/stages/candidate_rollouts/](src/stages/candidate_rollouts/) | 第 10 阶段：隔离运行候选 agent 并记录评测结果 |
| [src/stages/candidate_rollouts/__init__.py](src/stages/candidate_rollouts/__init__.py) | 声明 src/stages/candidate_rollouts 包职责：第 10 阶段：隔离运行候选 agent 并记录评测结果；当前不导出运行对象 |
| [src/stages/candidate_rollouts/run_rollouts.py](src/stages/candidate_rollouts/run_rollouts.py) | 隔离运行候选 agent 并记录评测结果；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/difficulty_quality_filtering/](src/stages/difficulty_quality_filtering/) | 第 11 阶段：按实测结果执行难度与质量准入 |
| [src/stages/difficulty_quality_filtering/__init__.py](src/stages/difficulty_quality_filtering/__init__.py) | 声明 src/stages/difficulty_quality_filtering 包职责：第 11 阶段：按实测结果执行难度与质量准入；当前不导出运行对象 |
| [src/stages/difficulty_quality_filtering/filter_difficulty_quality.py](src/stages/difficulty_quality_filtering/filter_difficulty_quality.py) | 按实测结果执行难度与质量准入；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/license_gate/](src/stages/license_gate/) | 第 2 阶段：按策略执行资源许可准入 |
| [src/stages/license_gate/__init__.py](src/stages/license_gate/__init__.py) | 声明 src/stages/license_gate 包职责：第 2 阶段：按策略执行资源许可准入；当前不导出运行对象 |
| [src/stages/license_gate/hard_license_gate.py](src/stages/license_gate/hard_license_gate.py) | 按确定性策略校验许可证据、输出准入决定并阻断未通过资源 |
| [src/stages/quality_suitability_triage/](src/stages/quality_suitability_triage/) | 第 3 阶段：分别评估科研质量与任务生产适用性 |
| [src/stages/quality_suitability_triage/__init__.py](src/stages/quality_suitability_triage/__init__.py) | 声明 src/stages/quality_suitability_triage 包职责：第 3 阶段：分别评估科研质量与任务生产适用性；当前不导出运行对象 |
| [src/stages/quality_suitability_triage/check_quality_suitability.py](src/stages/quality_suitability_triage/check_quality_suitability.py) | 分别评估科研质量与任务生产适用性；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/reference_reproduction/](src/stages/reference_reproduction/) | 第 7 阶段：为每个任务变体寻找并回放成功解 |
| [src/stages/reference_reproduction/__init__.py](src/stages/reference_reproduction/__init__.py) | 声明 src/stages/reference_reproduction 包职责：第 7 阶段：为每个任务变体寻找并回放成功解；当前不导出运行对象 |
| [src/stages/reference_reproduction/ref_reproduction_trajectory.py](src/stages/reference_reproduction/ref_reproduction_trajectory.py) | 为每个任务变体寻找并回放成功解；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/repo_discovery/](src/stages/repo_discovery/) | 第 1 阶段：仓库发现、版本固定与论文关联；执行逻辑待实现 |
| [src/stages/repo_discovery/__init__.py](src/stages/repo_discovery/__init__.py) | Discovery 阶段骨架说明，标明 `RepoManifest` 与 `RepoAssessment` 输出；无运行导出 |
| [src/stages/repo_discovery/discover.py](src/stages/repo_discovery/discover.py) | 计划组织搜索、采集、分析与论文关联，汇总 `RepoManifest` 和准入评估；当前仍为职责骨架 |
| [src/stages/repo_env_building/](src/stages/repo_env_building/) | 第 5 阶段：构建数据源环境并验证原始 baseline |
| [src/stages/repo_env_building/__init__.py](src/stages/repo_env_building/__init__.py) | 声明 src/stages/repo_env_building 包职责：第 5 阶段：构建数据源环境并验证原始 baseline；当前不导出运行对象 |
| [src/stages/repo_env_building/build_repo_env.py](src/stages/repo_env_building/build_repo_env.py) | 构建数据源环境并验证原始 baseline；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/repo_env_building/run_source_baseline.py](src/stages/repo_env_building/run_source_baseline.py) | 第 5 阶段子步骤：执行并验收选定原始实验 |
| [src/stages/reproducibility_analysis/](src/stages/reproducibility_analysis/) | 第 4 阶段：选择有限的科学复现目标并制定计划 |
| [src/stages/reproducibility_analysis/__init__.py](src/stages/reproducibility_analysis/__init__.py) | 声明 src/stages/reproducibility_analysis 包职责：第 4 阶段：选择有限的科学复现目标并制定计划；当前不导出运行对象 |
| [src/stages/reproducibility_analysis/reproducibility_analysis.py](src/stages/reproducibility_analysis/reproducibility_analysis.py) | 选择有限的科学复现目标并制定计划；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/task_mining/](src/stages/task_mining/) | 第 6 阶段：挖掘任务变体并实际构建初始工作区 |
| [src/stages/task_mining/__init__.py](src/stages/task_mining/__init__.py) | 声明 src/stages/task_mining 包职责：第 6 阶段：挖掘任务变体并实际构建初始工作区；当前不导出运行对象 |
| [src/stages/task_mining/build_task_workspace.py](src/stages/task_mining/build_task_workspace.py) | 第 6 阶段子步骤：调用沙箱构建任务初始状态并登记 manifest |
| [src/stages/task_mining/propose_tasks.py](src/stages/task_mining/propose_tasks.py) | 挖掘任务变体并实际构建初始工作区；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/task_packaging/](src/stages/task_packaging/) | 第 9 阶段：将已有参考与验证器证据的候选任务打包并隔离公开与私有资源 |
| [src/stages/task_packaging/__init__.py](src/stages/task_packaging/__init__.py) | 声明 src/stages/task_packaging 包职责：第 9 阶段：将已有参考与验证器证据的候选任务打包并隔离公开与私有资源；当前不导出运行对象 |
| [src/stages/task_packaging/package_instance.py](src/stages/task_packaging/package_instance.py) | 确定性装配候选任务包，核对参考与验证器证据版本，隔离公开任务与私有评测资源 |
| [src/stages/verifier_building/](src/stages/verifier_building/) | 第 8 阶段：构建并审计科学结果验证器 |
| [src/stages/verifier_building/__init__.py](src/stages/verifier_building/__init__.py) | 声明 src/stages/verifier_building 包职责：第 8 阶段：构建并审计科学结果验证器；当前不导出运行对象 |
| [src/stages/verifier_building/build_verifier.py](src/stages/verifier_building/build_verifier.py) | 构建并审计科学结果验证器；负责输入校验、工具与 agent 调用、产物保存和失败处理 |

</details>

<details>
<summary>基础层：pipeline、runtime、integrations、sandbox、verification、storage、exporters</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [src/exporters/__init__.py](src/exporters/__init__.py) | 声明 src/exporters 包职责：已验收任务导出及交付格式适配；当前不导出运行对象 |
| [src/exporters/ale.py](src/exporters/ale.py) | 依据实际下游规范转换 ALE 交付格式 |
| [src/exporters/internal.py](src/exporters/internal.py) | 导出已验收的内部任务包、清单及分离的资源 |
| [src/integrations/__init__.py](src/integrations/__init__.py) | 声明 src/integrations 包职责：仓库、论文和模型服务接口；当前不导出运行对象 |
| [src/integrations/github.py](src/integrations/github.py) | 已实现仓库元数据、commit 解析和源码归档下载接口 |
| [src/integrations/model_client.py](src/integrations/model_client.py) | 统一模型调用、结构化输出候选、调用成本和失败记录 |
| [src/integrations/papers.py](src/integrations/papers.py) | 论文元数据与材料获取骨架；合并后供 discovery 使用，文件内旧关联阶段注释待同步 |
| [src/pipeline/__init__.py](src/pipeline/__init__.py) | 声明 src/pipeline 包职责：阶段依赖声明、流程调度与恢复；当前不导出运行对象 |
| [src/pipeline/runner.py](src/pipeline/runner.py) | 编排数据源准备、任务派生和各任务的独立评测 |
| [src/pipeline/stages.py](src/pipeline/stages.py) | 阶段依赖、输入输出和重试策略骨架；文件注释仍为旧 12 阶段编号，待按本文 11 阶段同步 |
| [src/pipeline/state.py](src/pipeline/state.py) | 管理尝试状态、依赖失效、重试和恢复范围 |
| [src/runtime/codex_runner.py](src/runtime/codex_runner.py) | 执行一次 Codex CLI 任务，管理超时和日志；成功返回最终 JSON 路径，失败抛出带日志位置的异常；支持可选输出校验回调 |
| [src/runtime/__init__.py](src/runtime/__init__.py) | 空的 runtime 包入口 |
| [src/sandbox/__init__.py](src/sandbox/__init__.py) | 声明 src/sandbox 包职责：环境构建、初始工作区、隔离执行及预算；当前不导出运行对象 |
| [src/sandbox/builder.py](src/sandbox/builder.py) | 构建可复现的数据源环境和必要的任务专用环境 |
| [src/sandbox/resources.py](src/sandbox/resources.py) | 将时间、算力、网络和访问策略转换为后端执行限制 |
| [src/sandbox/runner.py](src/sandbox/runner.py) | 在指定隔离上下文中执行受限命令并采集运行证据 |
| [src/sandbox/workspace.py](src/sandbox/workspace.py) | 应用任务变换，固定初始工作区，并创建隔离恢复副本 |
| [src/storage/__init__.py](src/storage/__init__.py) | 声明 src/storage 包职责：工件存储及版本化执行、依赖索引；当前不导出运行对象 |
| [src/storage/artifacts.py](src/storage/artifacts.py) | 存取版本化工件并区分公开资源和内部参考证据 |
| [src/storage/registry.py](src/storage/registry.py) | 持久化 source、task revision、attempt 和工件依赖索引 |
| [src/verification/__init__.py](src/verification/__init__.py) | 声明 src/verification 包职责：科学结果检查、验证器执行与审计；当前不导出运行对象 |
| [src/verification/audit.py](src/verification/audit.py) | 通过参考解、错误样例、重复执行和隔离检查审计评测可靠性 |
| [src/verification/checks.py](src/verification/checks.py) | 评估交付文件、科学不变量、数值指标和资源要求 |
| [src/verification/runner.py](src/verification/runner.py) | 运行私有验证器并将结果绑定到提交和任务版本 |

</details>

<details>
<summary>configs：四个配置文件</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [configs/budgets.yaml](configs/budgets.yaml) | 模型调用及沙箱资源预算的空配置占位 |
| [configs/models.yaml](configs/models.yaml) | 工厂 agent 与被评测模型、harness 设置的空配置占位 |
| [configs/pipeline.yaml](configs/pipeline.yaml) | 数据源选择、启用阶段和执行策略的空配置占位 |
| [configs/repo_discovery.yaml](configs/repo_discovery.yaml) | DiscoverySpec 0.2 示例：venue、整数发表年份列表、主题、可选 seeds 和候选上限 |

</details>

<details>
<summary>schemas 与 outputs：逐项 schema、输出目录及占位文件</summary>

Discovery 的五份 JSON Schema 可由模型按需生成，映射和运行命令见下文“Schema 的唯一权威定义”。下表列出这些生成文件的导出路径，执行导出前文件可能不存在。其他阶段仍为空占位，各输出目录仅有 `.gitkeep`，表中描述的是预期产物。旧 paper-linking schema 不再列为有效产物。

| Schema 文件 | 输出目录与占位文件 | 对应数据的作用 |
|---|---|---|
| [schemas/task_packaging/ale_instance.schema.json](schemas/task_packaging/ale_instance.schema.json) | [outputs/ale_instance/](outputs/ale_instance/); [outputs/ale_instance/.gitkeep](outputs/ale_instance/.gitkeep) | ALEInstance 输出目录：供 rollout 与质检使用、区分公开和私有资源的候选任务包 |
| [schemas/difficulty_quality_filtering/difficulty_report.schema.json](schemas/difficulty_quality_filtering/difficulty_report.schema.json) | [outputs/difficulty_report/](outputs/difficulty_report/); [outputs/difficulty_report/.gitkeep](outputs/difficulty_report/.gitkeep) | DifficultyReport 输出目录：有效 rollout 统计与任务准入决定 |
| [schemas/repo_env_building/environment_manifest.schema.json](schemas/repo_env_building/environment_manifest.schema.json) | [outputs/environment_manifest/](outputs/environment_manifest/); [outputs/environment_manifest/.gitkeep](outputs/environment_manifest/.gitkeep) | EnvironmentManifest 输出目录：固定环境、依赖、安装方式和资源策略 |
| [schemas/license_gate/license_decision.schema.json](schemas/license_gate/license_decision.schema.json) | [outputs/license_decision/](outputs/license_decision/); [outputs/license_decision/.gitkeep](outputs/license_decision/.gitkeep) | LicenseDecision 输出目录：按资源记录的准入决定及附带要求 |
| [schemas/reference_reproduction/reference_result.schema.json](schemas/reference_reproduction/reference_result.schema.json) | [outputs/reference_result/](outputs/reference_result/); [outputs/reference_result/.gitkeep](outputs/reference_result/.gitkeep) | ReferenceResult 输出目录：任务成功解及私有回放证据 |
| `schemas/repo_discovery/discovery_spec.schema.json` | 输入配置，无 agent 输出目录 | `DiscoverySpec` 0.2 输入格式 |
| `schemas/repo_discovery/repo_discovery_search.schema.json` | Search 输出；尚无单独输出目录 | `RepoDiscoverySearchResult` 0.1 初步线索 |
| `schemas/repo_discovery/repo_assessment.schema.json` | Stage 输出；尚无单独输出目录 | `RepoAssessment` 0.2 策略判断 |
| `schemas/repo_discovery/repo_discovery_analysis.schema.json` | Agent 分析输出；尚无单独的输出目录 | `RepoDiscoveryAnalysis` schema 导出；agent 分析由 stage 汇入 manifest |
| `schemas/repo_discovery/repo_manifest.schema.json` | [outputs/repo_manifest/](outputs/repo_manifest/); [outputs/repo_manifest/.gitkeep](outputs/repo_manifest/.gitkeep) | `RepoManifest`：固定仓库身份、分析和来源证据；analysis 已包含结构化论文身份、关系及证据 |
| [schemas/reproducibility_analysis/reproduction_plan.schema.json](schemas/reproducibility_analysis/reproduction_plan.schema.json) | [outputs/reproduction_plan/](outputs/reproduction_plan/); [outputs/reproduction_plan/.gitkeep](outputs/reproduction_plan/.gitkeep) | ReproductionPlan 输出目录：选定实验、命令、指标和资源假设 |
| [schemas/candidate_rollouts/rollout_result.schema.json](schemas/candidate_rollouts/rollout_result.schema.json) | [outputs/rollout_result/](outputs/rollout_result/); [outputs/rollout_result/.gitkeep](outputs/rollout_result/.gitkeep) | RolloutResult 输出目录：一次候选执行的工件、评分、失败情况和成本 |
| [schemas/repo_env_building/source_baseline_result.schema.json](schemas/repo_env_building/source_baseline_result.schema.json) | [outputs/source_baseline_result/](outputs/source_baseline_result/); [outputs/source_baseline_result/.gitkeep](outputs/source_baseline_result/.gitkeep) | SourceBaselineResult 输出目录：原始实验结果与科学验收证据 |
| [schemas/quality_suitability_triage/suitability_report.schema.json](schemas/quality_suitability_triage/suitability_report.schema.json) | [outputs/suitability_report/](outputs/suitability_report/); [outputs/suitability_report/.gitkeep](outputs/suitability_report/.gitkeep) | SuitabilityReport 输出目录：分开记录科研质量与 ALE 适用性评估 |
| [schemas/task_mining/task_spec.schema.json](schemas/task_mining/task_spec.schema.json) | [outputs/task_spec/](outputs/task_spec/); [outputs/task_spec/.gitkeep](outputs/task_spec/.gitkeep) | TaskSpec 输出目录：任务目标、公开输入、交付要求和验收标准 |
| [schemas/task_mining/task_workspace_manifest.schema.json](schemas/task_mining/task_workspace_manifest.schema.json) | [outputs/task_workspace_manifest/](outputs/task_workspace_manifest/); [outputs/task_workspace_manifest/.gitkeep](outputs/task_workspace_manifest/.gitkeep) | TaskWorkspaceManifest 输出目录：已应用变换、实际环境、初始状态和恢复方法 |
| [schemas/verifier_building/verifier_spec.schema.json](schemas/verifier_building/verifier_spec.schema.json) | [outputs/verifier_spec/](outputs/verifier_spec/); [outputs/verifier_spec/.gitkeep](outputs/verifier_spec/.gitkeep) | VerifierSpec 输出目录：可执行检查、隐藏输入、数值标准和评分策略 |

</details>

<details>
<summary>task_examples 与 contract 检查</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [task_examples/.gitkeep](task_examples/.gitkeep) | 保留空的示例目录，目前尚无任务示例 |
| [src/contracts/validation/test_repo_discovery_contracts.py](src/contracts/validation/test_repo_discovery_contracts.py) | 导入、配置、schema 导出与 search／analysis 结构校验的聚焦检查 |
| [src/contracts/validation/test_schema_exports.py](src/contracts/validation/test_schema_exports.py) | 阶段导出器独立性与全局导出调度检查 |

在项目根目录执行 `.venv/bin/python -m unittest src.contracts.validation.test_repo_discovery_contracts src.contracts.validation.test_schema_exports -v` 运行这些检查。

</details>

当前阶段输入输出与实现边界以本 README 的阶段表和实现状态为准；[src/README.md](src/README.md) 保留早期架构说明，旧编号与路径尚待迁移。Discovery 包入口显式导出公共 contract 类型，无执行副作用；已有示例配置、loader 和聚焦测试，其余配置与任务示例仍为占位。

## 拟议生产流程

```mermaid
flowchart TD
    A["发现论文与代码仓库"] --> B["原始科研资源包"]
    B --> C["原始项目 baseline 执行"]
    C --> D{"原始 baseline 通过？"}
    D -- 否 --> X["拒绝或修复数据源"]
    D -- 是 --> E["工作流挖掘"]
    E --> F["任务拆解"]
    F --> G["任务变换与变异"]
    G --> H["构建任务初始工作区"]
    H --> I["任务变体参考复现与验证器"]
    I --> P["打包候选 ALE 实例"]
    P --> J["前沿模型多次 rollout"]
    J --> K{"质量与难度验收通过？"}
    K -- 否 --> L["修改或丢弃任务"]
    K -- 是 --> M["ALE 风格任务族"]
```

## Agent workflow 与强类型 contracts

规模化的瓶颈并不只是如何更快地阅读论文，而是如何将异构科研资源稳定地编译成 agent 环境。因此，ALE-factory 应被设计为一个**多阶段编译系统**，而不是让单个“大 agent”拿到仓库 URL 后一路自由发挥，直到输出一条 ALE 任务。

生产流程拆分为 11 个职责明确的阶段。第 1 阶段统一承担仓库发现与论文关联，其余阶段连续编号：

| 阶段 | 核心职责 | 强类型输出 |
|---|---|---|
| 1. 仓库发现与论文关联 | 搜索并固定候选仓库和论文版本，核验 repo–paper 关系及 venue／年份范围，收集需求证据并初筛明确不兼容的 workflow | `RepoManifest`（包含结构化论文信息与 agent 分析）+ `RepoAssessment` |
| 2. 许可准入 | 判断论文、代码、数据、模型和生成产物是否可以使用及再分发 | `LicenseDecision` |
| 3. 质量与适用性初筛 | 分开评估科研质量与生产适用性；优先选择有真实 milestone 依赖、边界明确且结果可验收的目标 | `SuitabilityReport` |
| 4. 可复现性分析 | 判断策略内可行性，从选定结论反向拆解 milestones，明确验收检查、累计资源估计及待执行验证的证据 | `ReproductionPlan` |
| 5. 环境构建与原始 baseline | 固定依赖并通过环境检查，按 milestone 复现原始实验链，保存私有中间证据与实测成本 | `EnvironmentManifest` + `SourceBaselineResult` |
| 6. 任务挖掘与工作区构建 | 挖掘包含依赖式 milestones 的有界父任务，执行变换并固定干净起点；课程变体单独声明 | `TaskSpec[]` / `TaskGraph` + 每个任务的 `TaskWorkspaceManifest` |
| 7. 任务变体参考复现 | 逐个复现变换后的 milestones，验证衔接与 checkpoint，再从初始状态按任务限制回放完整解 | `ReferenceResult` |
| 8. 验证器构建 | 检查 milestone 产物、跨步骤一致性及最终科学结论，区分部分得分与完整通过，并接受有效替代实现 | `VerifierSpec` |
| 9. 任务打包 | 将通过参考复现与验证器检查的候选任务装配为版本化可执行包，固定任务、初始工作区、环境、验证器及公开／私有资源边界 | `ALEInstance` |
| 10. 候选 agent rollout | 消费已打包的 `ALEInstance`，用标明条件的 milestone probes 初筛，再从包内固定起点按总预算进行独立完整尝试 | `RolloutResult[]` |
| 11. 难度与质量筛选 | 审查同一版本的任务包、参考／验证器证据与 rollout 结果，依据绑定模型、harness、推理强度和预算的有效证据接受、修改或拒绝 | `DifficultyReport` |

```mermaid
flowchart TD
    A["仓库发现与论文关联"] --> B["许可准入"]
    B --> D["质量与适用性初筛"]
    D --> E["可复现性分析"]
    E --> F["环境构建与原始 baseline"]
    F --> G["任务挖掘与工作区构建"]
    G --> H["任务变体参考复现"]
    H --> I["验证器构建"]
    I --> J["任务打包：候选 ALE 实例"]
    J --> K["候选 agent rollout"]
    K --> L["难度与质量筛选"]
```

### 仓库发现：search、analysis 与 stage 组装

第 1 阶段负责候选搜索、固定仓库版本、识别论文，以及核验选定论文版本与仓库实现的关联。`PaperIdentity` 已记录标题、DOI／arXiv、URL、版本、作者、venue 和年份；`CandidatePaper` 保存身份状态、范围匹配及 `RepoPaperRelation`，分别表达实现范围、来源和核验状态。这些对象及证据已通过 `RepoManifest.analysis.paper_hints` 保存，未知与冲突保持明确。

Contracts 区分 search、analysis 与 stage 组装职责。`RepoDiscoverySearchResult` 包含仓库 README、许可文件及论文元数据页面提供的初步线索；`RepoDiscoveryAnalysis` 在固定快照上分析并重新核验 search 声明。`RepoManifest` 组合分析、确定性仓库身份、采集信息和 `DiscoverySpec` 快照；`RepoAssessment` 保存仓库／workflow 检查与绑定策略的决定。Agent／stage 调度和业务语义判断逻辑仍待实现。

`repo_discovery_search` 与 `repo_discovery_analysis` 是第 1 阶段内部的两个子步骤，生产流程仍为 11 个阶段。两次 agent 调用之间，由调用方核验仓库身份、去重并准备固定快照。Search 结果为 analysis 提供线索，不能直接证明另一 commit 上的事实。

已知论文信息和关联证据通过 `RepoManifest` 交给许可准入、质量初筛和可复现性分析。未知或冲突的关联保留在 discovery 的证据与待核验事项中，不再交给已删除的阶段。Discovery 不授予许可准入，不证明科研质量或运行成功；第 2 阶段核验相关论文、代码、数据、权重等资源，第 3 阶段评估质量与适用性，第 4 阶段选择并规划科学复现目标。

### 确定性程序优先，仅在需要判断时使用 agent

凡是能够确定性完成的操作，都应实现为 parser、规则或可执行检查。仓库元数据、commit SHA、许可文件、依赖文件、测试、Dockerfile、论文标识符、checksum 和 benchmark 输出，不应由语言模型反复重新解释。

agent 更适合承担不可避免的语义判断：

- 判断仓库和论文的实际贡献；
- 区分官方实现、作者实现和第三方复现；
- 将科研质量与 ALE 适用性分开；
- 选择有意义的复现目标；
- 挖掘真实的任务边界与任务图；
- 提出保持原始语义的任务变换；
- 诊断参考执行或候选执行失败的原因；
- 为领域专用科学结果设计验证逻辑。

这种分工能够降低成本与方差，并使 agent 的判断过程可以审计。

### 阶段间 contract

每个阶段只接收已通过验证的强类型产物，并输出新的强类型产物。各 agent 通过 contracts 通信，而不是互相传递无结构总结。阶段读取所有必需的上游产物，不限于前一阶段的输出。

数据源级的 `EnvironmentManifest` 和 `SourceBaselineResult` 共同输入任务挖掘。每个候选任务先实际构建为 `TaskWorkspaceManifest`，再执行参考复现。参考解验收与打包使用同一版本的任务定义与初始工作区。第 9 阶段将已验证资源装配为 `ALEInstance`，第 10 阶段消费该任务包，第 11 阶段结合相同版本的任务包、参考证据与 rollout 结果质检；其余产物依赖见上面的阶段表。

Schema 按 11 个当前阶段组织。下图包含导出命令生成的五份 discovery 文件，其他阶段仍为空占位。最后的遗留 `paper_linking/` 已废弃，不计入生产阶段：

```text
schemas/
    repo_discovery/
        discovery_spec.schema.json
        repo_discovery_search.schema.json
        repo_discovery_analysis.schema.json
        repo_manifest.schema.json
        repo_assessment.schema.json
    license_gate/
        license_decision.schema.json
    quality_suitability_triage/
        suitability_report.schema.json
    reproducibility_analysis/
        reproduction_plan.schema.json
    repo_env_building/
        environment_manifest.schema.json
        source_baseline_result.schema.json
    task_mining/
        task_spec.schema.json
        task_workspace_manifest.schema.json
    reference_reproduction/
        reference_result.schema.json
    verifier_building/
        verifier_spec.schema.json
    task_packaging/
        ale_instance.schema.json
    candidate_rollouts/
        rollout_result.schema.json
    difficulty_quality_filtering/
        difficulty_report.schema.json
    paper_linking/
        paper_manifest.schema.json
```

每个阶段必须：

1. 在执行前验证全部必需输入；
2. 输出满足 schema 的产物，或输出强类型失败记录；
3. 保留数据源标识及全部上游产物版本；
4. 记录所使用的 agent、prompt、toolchain 和 pipeline 版本；
5. 对涉及判断的字段给出置信度、证据和未解决假设；
6. 支持独立重试，无需重启整个 workflow；
7. 在强制准入项失败时阻止下游继续执行。

这样可以使故障局部化并保持可审计性：环境损坏、数据源质量差、许可无效、任务描述有缺陷、验证器错误和任务本身确实困难，必须能够被明确区分。

### 准入策略与分阶段核验证据

第一版生产策略接收 **CPU-only、纯计算实验、资源有上限、结果可自动验证的任务**。这是 ALE-factory 的初期生产约束，不代表官方 ALE benchmark 的准入规则或领域范围。Discovery 已有部分需求与评估字段；以下完整 gate、策略执行及实测证据链仍待实现。

准入分为三个粒度：**母 repo、选定实验或工作流、生成后的具体任务版本**。第 1、4、10 阶段分别承担初筛、可行性判断和最终难度准入；第 2 阶段继续负责许可准入，第 5、7、8 阶段提供关闭对应 gate 所需的执行与验证证据。失败只阻断受影响的对象及其依赖下游，其他可用实验和同源任务可以独立推进。

#### 第一版生产准入条件

| 条件 | 第一版必须满足的要求 | 核验所需信息 |
|---|---|---|
| 纯计算执行 | 选定工作流可以在 sandbox 中通过代码完成，无需重新采样、操作实体仪器、开展湿实验或其他人工实验步骤。 | 工作流步骤；外部输入及其获取方式；必需硬件与人工介入。 |
| CPU-only 执行 | 选定原始实验、任务解回放、候选 agent 的实验代码和 verifier 均无需 GPU。repo 其他部分存在可选 GPU 代码，不影响符合条件的实验准入。 | CPU 执行入口与依赖配置；加速器要求；指定 CPU 环境中的运行日志。 |
| 资源有界 | 环境准备、原始 baseline、任务执行和验证均有明确资源预算；CPU-only 也必须满足生产预算。 | 各适用环节的 CPU 核数、峰值内存、磁盘与资源大小、实际耗时、超时限制和实测成本。 |
| 环境可重建 | 必要软件可在支持的 Linux 容器环境中运行，依赖可固定，安装与状态恢复可重复。 | OS 与架构、依赖版本、安装命令、镜像或环境引用、安装日志与 reset 检查。 |
| 输入与服务可用 | 必要数据和权重能在准备阶段获取并固定版本；任务执行和验证无需人工登录、临时申请权限、付费 API 调用或不断变化的实时服务。 | 资源清单、版本与大小、访问条件、下载与准备步骤，以及无需实时服务的可行执行路径。 |
| 使用许可符合策略 | 代码、论文、数据、权重、依赖和打包产物满足配置的使用与分发策略。 | 各资源的来源和许可证据，以及适用的 `LicenseDecision`；仓库许可证不能代替外部资源的许可判断。 |
| 成功可观测且稳定 | 有边界明确的目标、预期交付物和可执行验收规则，重复评测具有足够稳定性。 | 指标、有依据的数值容差或精确检查、科学不变量、种子与重复运行策略、verifier 检查及重复执行结果。 |
| 已证明可解 | 选定工作流有通过验证的 baseline 或修复结果；每个派生任务均有在自身限制内成功回放的参考解。 | 必要时的原始失败与修复证据、`SourceBaselineResult` 和逐任务的 `ReferenceResult`。 |
| 实质工作与难度达标 | 变换后的任务包含有意义的专家工作，并达到指定目标 agent 下配置的难度区间。 | 公开工作区与捷径检查；所需理解、实现和调试步骤；有效 rollout 数、成功次数、失败诊断与成本。 |

物理、化学、生物仍属于可接收领域：数值模拟、对给定实验数据的计算分析可以符合条件；必须重新合成材料或培养细胞才能完成的目标不符合第一版策略。按选定执行路径筛选，不按学科名称排除。

GPU 限制针对实验执行与评测；工厂或候选 agent 的模型推理使用单独预算。必要资源可以一次性预置，但必须记录获取方式、权限、大小和准备成本，不能漏算每次 rollout 隐含的准备开销。需要 GPU 训练的 repo 可以派生 CPU 推理或算法实验任务，前提是该目标独立满足准入要求。记录实际复现的结论、配置和规模；缩小规模后重新核验结果，交付时明确范围，不能称为完整复现原始训练实验。

资源上限应由版本化策略配置，后续落实到 `configs/budgets.yaml` 和 `configs/pipeline.yaml`；这些配置文件当前仍为占位。实际生产运行前必须设定具体上限，此处不预设通用运行时间、内存或 rollout 阈值。

#### 各阶段职责与必须收集的核验信息

| 阶段／产物 | 必须收集或读取的信息 | Gate 决定与后续交接 |
|---|---|---|
| 1. `repo_discovery`／`RepoManifest` + `RepoAssessment` | 仓库身份与固定 commit；论文标识、版本、venue／年份、补充材料和实现关联证据；相关 README、代码、依赖和许可文件；可用工作流；文档声明的 CPU/GPU、实体实验、数据、服务和平台要求及逐项来源证据。 | 在证据支持的最小粒度排除明确不兼容的候选；未知项保留到后续核验。这里只完成静态初筛，不证明已运行成功，也不授予许可准入。 |
| 2. `license_gate`／`LicenseDecision` | 相关资源清单、逐资源许可条款、预期使用／分发方式和未解决权限。 | 执行强制许可策略；后续新增或替换资源需要回到此 gate 核验，必需权限未解决时阻止使用。 |
| 3. `quality_suitability_triage`／`SuitabilityReport` | 仓库与论文证据、方法清晰度、工作流相关性、预计可验证性，以及明显的可行性或成本风险。 | 分开评估科研质量和生产适用性；未确定的运行要求交给第 4 阶段，论文声誉不能代替实测难度。 |
| 4. `reproducibility_analysis`／`ReproductionPlan` | 选定实验／工作流 ID 与精确目标；论文到代码的对应关系；可能的任务类型；必要数据与依赖；有序命令；预期输出、指标与容差；种子；资源估计；已知故障与修复假设；待验证项目。 | 判断是否存在策略内可执行方案、是否进入修复调查，或是否存在已确认阻碍；为第 5 阶段列出具体检查。资源估计和 README 声明在执行验证前仍属未证实信息。 |
| 5. `repo_env_building`／`EnvironmentManifest` + `SourceBaselineResult` | 第 4 阶段方案与待验证项；实际 CPU-only 安装、输入访问、reset／smoke 结果、有界原始实验执行、科学指标、资源测量以及失败／修复日志。 | 用实测确认或推翻可行性判断；安装成功或 smoke test 通过不能代替科学复现。失败的数据源可进入下文的有界修复路径。 |
| 6–8. 任务构建、参考复现与验证器构建／`TaskSpec`、`TaskWorkspaceManifest`、`ReferenceResult`、`VerifierSpec` | 精确任务变换与初始状态；公开输入和允许工具；私有参考隔离；任务预算；参考解成功回放；verifier 接受正确输出并拒绝有代表性的错误；状态恢复与稳定性证据。 | 证明这个具体任务在策略内可解、可验；重新核验变化后的依赖、资源和预算，不能由原始 repo 通过自动推定变体通过。 |
| 9. `task_packaging`／`ALEInstance` | 已验证的任务定义、初始工作区、环境、参考结果、验证器、资源边界及其精确版本。 | 装配并固定可执行候选任务包，检查资源完整性和引用一致性；最终难度与质量准入仍待后续评估。 |
| 10. `candidate_rollouts`／`RolloutResult[]` | 第 9 阶段的 `ALEInstance` 及固定任务／工作区／环境／验证器版本；模型与 harness 配置；工具与网络策略；试验种子和预算；结果、日志、成本与失败类别。 | 产生有效实测观察；区分基础设施／验证器故障和有效的候选任务失败，无效尝试仍保留用于诊断与成本统计。 |
| 11. `difficulty_quality_filtering`／`DifficultyReport` | 被评测的 `ALEInstance` 版本、当前上游准入决定、原始与任务参考证据、verifier 健康情况、全部 rollout 结果、有效次数、成功次数／成功率、失败诊断、执行成本和版本化准入策略。 | 做最终任务级质量与难度准入：通过、要求修改／补验、分配其他难度档，或从当前任务池排除。不能因为成功率低而放行缺少强制证据的任务。 |

`DifficultyReport` 是第 11 阶段的输出，发生在任务生成和第 10 阶段 rollout 之后。Discovery、初筛或可复现性分析中的难度判断都只是预估；计算开销大、母 repo 复杂，不能直接证明 agent task 困难。

#### 复现与修复任务需要不同的证据

| 任务类型 | 允许的初始状态 | 发布前必须具备的证据 |
|---|---|---|
| 复现（Reproduce） | 数据源包含边界明确的结果及足够的重建材料。 | 成功的原始 baseline 与成功的任务参考解回放，二者均按明确结果验收。 |
| 修复／诊断（Repair / Diagnose） | 选定初始实现、配置、依赖集成或环境可以存在故障。 | 可重复的初始失败、独立明确的预期行为、已验证的修复，以及能区分损坏和修复状态的 verifier。候选得到损坏状态，修复方案作为私有参考证据保留。 |
| 补全／迁移／扩展等变换 | 任务初始状态可以不同于正常原始工作流，也可以初始不通过。 | 任务专属目标、工作区和环境，以及重新验证成功的参考解回放；仅有原始 baseline 不足以证明可解。 |

对于天然损坏的数据源，第 4 阶段记录故障假设和有界修复计划，第 5 阶段保留原始失败并验证修复后的 baseline；第 6 阶段再从已记录的损坏快照构建修复任务，第 7 阶段必须从该快照出发，在任务限制内成功回放修复。agent 环境本身仍须能够启动，并提供尝试修复所需工具。若始终无法证明存在有效结果，应保留待验证或拒绝，不能把未解决的故障直接发布成难题。

#### 分开保存事实、策略与决定

下表描述全流程所需的信息。Discovery 已实现其中部分模型字段；其他阶段的完整记录、策略计算与语义校验仍待实现，不代表新增顶层 stage。

| 信息 | 计划内容 |
|---|---|
| 判断对象与溯源 | `source_id`、固定 commit、`experiment_id` 或工作流 ID，以及适用时的 `task_id`、`task_revision`；`scope = repo / experiment / task`。 |
| 观察事实 | `requires_gpu`、`requires_physical_experiment`、`requires_login_at_runtime`、`requires_live_service_at_runtime`、环境／数据要求，以及估计或实测资源用量。Discovery 需求标志支持 `true / false / null`，其中 `null` 表示未知；README 没写限制，不能据此填成 `false`。 |
| 证据 | 仓库路径／URL 与版本、论文位置、工件／日志／测量引用及采集时间。Discovery 使用 `observed / declared / inferred` 标记证据依据；`observed` 表示直接观察材料，不等于实验运行成功。实测证据由后续执行产物承载，涉及判断时保留未决假设及适用的置信度。 |
| 应用策略 | 策略 ID／版本、允许执行配置、资源上限、必查项和目标 agent 难度档；策略变化不修改已观察的数据源事实。 |
| 检查与决定 | 当前 `ProbeResult.status` 为 `pass / fail / unknown / not_applicable`；`WorkflowAssessment.decision` 与 `RepoAssessment.decision` 为 `proceed / reject / needs_review`，绑定理由、证据与策略。第 11 阶段最终任务决定由其独立 contract 定义。 |
| 后续动作 | 缺失证据、下一项检查及负责阶段，或范围明确的修改／修复请求。 |
| 证据有效版本 | 上游产物及环境／验证器版本；输入变化后使受影响的决定与下游证据失效。 |

`pass` 表示一个检查项通过；`proceed` 表示按当前策略可进入后续步骤，均不代表最终发布获准。`unknown` 与 `needs_review` 保留待核验事项，不能满足强制 gate。`reject` 在当前策略下阻断指定对象及其依赖产物，并保留理由。本文其他位置的 `needs_validation` 是后续流程的概念性待核验状态，不是当前 discovery contract 的有效枚举值。

一个任务未达到当前难度区间，不必否定整个母 repo；可以修改任务或转入另一个已配置的任务池，其他实验与任务变体仍独立判断。

### 原始 baseline 与任务变体 reference

两类执行记录分别证明不同的事实：

| 记录 | 证明内容 | 复用边界 |
|---|---|---|
| `SourceBaselineResult` | 选定的原始实验能运行，并满足科学结果的验收标准 | 使用同一数据源版本、实验、数据和环境的任务 |
| `ReferenceResult` | 一个经过变换的具体任务存在可运行的成功解 | 一个任务版本及其已构建的工作区 |

第 5 阶段在安装和 smoke checks 后执行原始 baseline；仅通过 smoke check 不代表科学复现成功。baseline 针对选定的有限实验，不要求复现整篇论文。第 6 阶段依据这些证据挖掘并构建任务，第 7 阶段分别验证所有变体。这样明确区分挖掘前的原始复现与变换后的任务复现。

可信 agent 可以花更多预算寻找解，但最终解必须从固定的任务工作区出发，在任务允许的运行工具、网络策略和执行资源限制内回放通过。执行该解不能依赖只有参考执行器才具备的额外访问权限。隐藏测试和预期输出仍由评测端持有。

### Sequential milestone 挖掘与逐步复现

**设计状态：** 本方法扩展现有 11 个阶段及其计划中的 contracts。目前只补充文档设计，milestone 执行、checkpoint 管理与轨迹导出尚未实现。

#### 从科学结论反向挖掘依赖

仓库发现、质量初筛与可复现性分析共同选择一个边界明确的科学结论，反向追踪建立该结论所需的证据；第 6 阶段将已验证的原始工作流变换为包含明确 milestone 依赖的任务。例如：

| Milestone | 必须产出的内容 | 依赖与验收证据 |
|---|---|---|
| M1：定义实验 | 处理后的输入、数学形式和固定评测协议 | 核验维度、假设、数据划分及输入来源 |
| M2：实现方法 | 可执行算法或修复后的组件 | 消费 M1 的输入，满足其规格与科学不变量 |
| M3：复现主要实验 | 实际计算的指标、结果表格和执行记录 | 按 M1 的协议运行 M2 的真实实现 |
| M4：建立选定结论 | baseline／消融对比及有证据支持的结论 | 从已记录实验得出比较结果，并执行必要对照 |

优先保留真实的前后产物依赖。无关任务的堆叠，或更长的下载与现成脚本执行序列，并不足以形成目标难度。存在真实分支时保留 DAG，按依赖顺序执行，不强行串行化独立实验。终点是选定结论，不要求覆盖整篇论文所有主张。若实际证据不支持该结论，应修订目标或拒绝，不能为了“复现成功”制造一致结果。

一个端到端父任务 `TaskSpec` 持有 milestone 图和最终交付目标；milestones 是任务内部工作单元，不自动拆成独立 benchmark 题目。可另外派生从明确提供的前序 checkpoint 开始的课程任务，每个变体拥有自己的任务身份、初始工作区和评测条件。公开说明写清目标、必要交付物与相关约束；工厂内部的详细求解计划和私有中间答案不随之公开。

#### 按顺序复现，再验证完整执行

第 5 阶段按计划中的 milestones 执行原始工作流，建立 `SourceBaselineResult`；第 7 阶段对每个变换后的任务重新逐步复现。原始 baseline 成功不能直接证明移除或修复组件后的任务可解。

1. 从固定任务工作区和环境开始，每个 milestone 执行前核对声明的输入与验收条件。
2. 使用前序步骤实际产生且已验证的产物执行当前步骤，保存命令、patch、观察、输出、输入／输出工件引用、种子、检查结果、耗时和资源使用。
3. checkpoint 必须绑定来源任务版本、环境、前序产物版本和验证状态。构造时可从兼容 checkpoint 局部重试，记录失败尝试、额外提示、人工修复和仅参考执行器可见的信息。
4. 上游产物或规则改变后，使受影响的下游 checkpoints 与结果失效，重新执行这些后继步骤再复用整条链。
5. 最后一个 milestone 完成后，从原始初始状态按任务允许的工具与执行资源回放完整解，重新生成中间产物，不向回放导入私有参考 checkpoint。第 8 阶段使用最终验证器审计这份证据，失败则退回修复。

整题使用累计执行预算；到达 milestone 不重置已配置的时间、token 或工具调用上限。参考解搜索与构造成本、最终回放成本、候选 rollout 成本分别记录。逐步检查辅助构造，最终验证器负责确认整题验收。完整通过要求满足已声明的必需交付物、科学约束和最终结果标准，不能用较高的 milestone 平均分代替；满足这些要求的替代实现与执行顺序应被接受。

#### 区分 reference workflow 与 agent trajectory

逐步构造会得到有价值的 **reference workflow**，包括 checkpoints 和修复历史。可以把各段日志合并为带索引的构造记录，但这不自动构成一次成功的自主 rollout。

合并后的执行记录必须保证边界状态兼容、前序产物真实且所有干预可追溯。脚本回放可以证明解能执行，但不能证明 agent 自己找到了该解。导出 agent 训练轨迹还要求真实的 prompts、observations、actions 与上下文交接，且只使用声明的信息和工具策略。不能伪造衔接，也不能静默删除 oracle 提示。无法确认这些条件时，保留各段作为参考证据，或重新运行一次完整 agent rollout；有辅助的课程轨迹单独标记。

#### 低成本初筛与整题难度校准

参考解与验证器验收并完成第 9 阶段打包后，第 10–11 阶段采用两层评估：

- **Milestone probes：** 明确提供的起始 checkpoint、提示和小预算，定位理解、实现与集成难点。这是初筛或课程测量；局部失败或短预算超时不能代表端到端难度。
- **完整 rollouts：** 对有潜力的父任务，从干净初始状态按固定且充足的总预算重复评测。记录模型及版本、harness、推理强度、上下文／工具策略、有效试验数、完整通过率、部分得分、milestone 进展、失败原因与成本。过程中不补发参考 checkpoint。

不能将各 milestone 的局部通过率相乘，充当整题通过率：错误、恢复与上下文会沿链累积。输入或验证器故障与有效的 agent 失败分开诊断。依赖深度和运行时间可以作为描述信息，但都不能证明达到 ALE 难度；若与 ALE 评测比较，必须注明 benchmark 版本、任务范围和使用的预算。

#### 在现有 contracts 中传递 milestone 证据

以下是已有记录的计划扩展，不代表新增 schema 实现，也不新增生产阶段。

| 现有记录 | 需要承载的 milestone 信息 |
|---|---|
| `ReproductionPlan` | 选定结论、论文证据、milestone ID 与依赖、输入输出、验收条件、可行性缺口和预计累计预算 |
| `SourceBaselineResult` | 原始 milestone 执行证据、中间产物、验证状态和实测成本 |
| `TaskSpec` / `TaskGraph` + `TaskWorkspaceManifest` | 父任务及 milestone 归属、变换后的依赖、公开可见范围、固定起点／reset 策略和单独声明的课程 checkpoint |
| `ReferenceResult` | 各 milestone 的尝试与 checkpoint 来源链、干预记录、完整回放证据，以及 reference workflow／真实 agent rollout 的类型区别 |
| `VerifierSpec` | 逐步检查、跨步骤一致性、最终结果条件，以及分开的部分得分／完整通过规则 |
| `RolloutResult` / `DifficultyReport` | probe／完整运行模式、提供的辅助、配置及总预算、milestone 进展、端到端结果、失败诊断与成本 |
| `ALEInstance` | 待评测的候选父任务、milestone 图、匹配的验证器与证据版本，以及分离的公开输入、私有参考证据和标记清楚的可选课程／轨迹导出 |

第 9 阶段将整题作为一个评测单元打包。参考 checkpoints 默认私有，只有单独的课程变体可明确公开前序 checkpoint。父任务、milestone 变体和相关变异应分配到同一数据划分，避免训练中的 checkpoint 或中间答案泄漏到对应评测任务。

### 实际构建任务工作区

第 6 阶段通过 `build_task_workspace.py` 子步骤负责确定性的 `build_task_workspace(...)` 操作，并调用 `src/sandbox/workspace.py` 与 `builder.py`。挖掘 agent 提出变换方案，阶段程序实际应用变换、检查文件与环境，并输出 `TaskWorkspaceManifest`。这些模块当前仅包含 Goal 等职责说明；它仍是第 6 阶段内部步骤，不新增顶层阶段。

该 manifest 记录任务 ID 与版本、原始数据源和环境引用、已应用的变换及参数、实际任务环境、固定的初始工作区、公开资源清单和恢复方法。被扣留的参考资源保存在评测端，不进入候选 agent 的工作区或镜像。

迁移任务可能需要与原始 baseline 不同的依赖，因此需要时应构建并验证任务专用环境。每次 rollout 从同一初始状态开始，参考复现成功后的工作区不能成为候选 agent 的起点。第 9 阶段打包直接引用参考复现已验证的初始工作区与环境；第 10 阶段每次 rollout 都从包内固定起点恢复，第 11 阶段的质检决定绑定实际评测的同一任务包版本。

### Schema 的唯一权威定义

| 位置 | 计划职责 |
|---|---|
| `src/contracts/models/` | 数据模型的权威定义，按阶段模块及 `repo_discovery/` 子包组织 |
| `schemas/<stage>/*.schema.json` | 按生产阶段分组、从上述模型生成的交换格式 |
| `src/contracts/models/common.py` | 跨阶段公共类型骨架；本阶段公共定义在 `repo_discovery/common.py` |
| `src/contracts/validation/` | 跨字段、跨产物的一致性校验 |
| `src/contracts/models/repo_discovery/run.py` | 在阶段包内部维护 discovery 模型到文件名的映射和 schema 导出逻辑 |
| `src/contracts/models/cli.py` | 维护阶段导出器注册表，一键导出所有已注册阶段的 schema |
| `src/verification/` | 执行提交并检查科学结果 |

不要分别手写 Python 字段定义和 JSON Schema。现有 contracts 已按阶段拆分，无需再维护一个包含所有模型的大 `schema.py`。`schema_version` 与 `task_revision` 分开管理：任务内容或验收标准改变后，即使数据格式不变，也应使受影响的下游证据失效。

`repo_discovery/run.py` 自行维护 `SCHEMA_MODELS` 注册表和 `export_schemas(...)` 实现，仅使用本包的模型。全局 `models/cli.py` 通过 `STAGE_EXPORTERS` 注册表调用各阶段的导出器，不重复维护模型映射；后续阶段实现各自导出器后，在此注册。在仓库根目录使用现有 Python 环境执行：

```bash
source .venv/bin/activate
python -m src.contracts.models.cli
python -m src.contracts.models.cli --output-dir /tmp/ale-schemas
python -m src.contracts.models.repo_discovery.run
python -m src.contracts.models.repo_discovery.run export --output-dir /tmp/ale-schemas
python -m src.contracts.models.repo_discovery.run validate-search /path/to/search.json
python -m src.contracts.models.repo_discovery.run validate-analysis /path/to/analysis.json
```

全局 CLI 导出所有已注册阶段的 schema；当前仅 discovery 已实现导出器，因此生成以下五份文件。Discovery 入口无子命令时独立导出这五份 schema。两种入口均默认写入仓库的 `schemas/`，通过 `--output-dir` 可指定其他 schema 根目录，并保留 `repo_discovery/` 子目录；阶段入口的该选项需放在 `export` 后。

| 模型 | 导出路径 | schema_version |
|---|---|---|
| `DiscoverySpec` | `schemas/repo_discovery/discovery_spec.schema.json` | 0.2 |
| `RepoDiscoverySearchResult` | `schemas/repo_discovery/repo_discovery_search.schema.json` | 0.1 |
| `RepoDiscoveryAnalysis` | `schemas/repo_discovery/repo_discovery_analysis.schema.json` | 0.2 |
| `RepoManifest` | `schemas/repo_discovery/repo_manifest.schema.json` | 0.2 |
| `RepoAssessment` | `schemas/repo_discovery/repo_assessment.schema.json` | 0.2 |

公共子模型通过生成的 `$defs` 引用，无独立 schema 文件。Search 只读取 README、许可文件和论文元数据，返回初步线索；analysis 在固定快照上重新核验相关结论。`RepoDiscoveryAnalysis` 是 agent 输出，`RepoManifest` 与 `RepoAssessment` 由 stage 组装。

两个 validate 命令调用对应模型的 `model_validate_json()` 做结构校验，失败时返回非零状态；不会运行 agent、访问网络或加载配置。跨对象 ID 引用、去重和候选上限、证据一致性、输入范围匹配与策略决定等语义校验仍待 `src/contracts/validation/` 和 stage 实现。`load_discovery_spec(...)` 可独立加载示例 YAML；其他阶段 schema 仍为空占位，旧 paper-linking 占位不参与导出。

在仓库根目录运行已有的 contract 离线回归测试：

```bash
.venv/bin/python -m unittest src.contracts.validation.test_repo_discovery_contracts src.contracts.validation.test_schema_exports -v
```

### 批处理身份、重试与产物存储

| 范围 | 执行单位 |
|---|---|
| 第 1–5 阶段 | 数据源版本及选定复现目标 |
| 第 6 阶段 | 一个数据源产生多个任务定义及初始工作区 |
| 第 7–11 阶段 | 每个任务版本独立推进 |
| 第 10 阶段内部 | 每个目标 agent 配置下的各次 rollout |

执行记录必须包含 `source_id`、`task_id`（数据源阶段可为空）、`task_revision`、`stage_name`、`attempt_id`，以及输入产物版本和相关配置。rollout 记录还需要绑定被评测模型和 harness。具体的强类型执行记录模型仍待实现。

持久化产物依赖关系，使一个变体失败时仅阻断其下游，同源的其他任务和已成功的数据源准备工作仍可复用。任务、环境或验证器改变后，使受影响的参考结果、评测或打包证据失效，并从最早受影响的阶段恢复。第 9 阶段依据当前版本的参考与验证器证据打包；第 11 阶段结合该任务包版本及匹配的 rollout 证据决定最终准入。任务内容变化后，需要重新打包并评测。

现有按产物类型划分的 `outputs/` 可以保留，但路径或索引必须区分 source、task、revision 和 attempt，并保持内部参考产物对候选 agent 不可访问。大型下载、日志、镜像和参考输出放在运行存储中；Git 仓库仅在 `task_examples/` 保留小型精选示例。

### 论文质量不等于 ALE 适用性

论文质量与 ALE 适用性必须使用不同字段表示。一篇重要论文可能因为需要专有数据、极端算力、主观评价或耗时一个月且不稳定的实验而不适合 ALE。反过来，一篇科研贡献相对普通，但仓库完整、指标客观、执行路径可复现的论文，可能是非常好的原材料。

因此，适用性报告应保存结构化证据，例如：

```yaml
research_quality:
  venue_quality: 0.9
  method_clarity: 0.8
  experimental_completeness: 0.9

ale_suitability:
  reproducible: true
  objective_metrics: true
  machine_checkable_outputs: true
  proprietary_data_required: false
  proprietary_api_required: false
  extreme_compute_required: false
  implementation_alignment: 0.95
```

工厂主要根据 `ale_suitability` 进行筛选，同时保留科研质量信号，用于数据源排序和数据集分析。

### 参考复现与验证器分离

可信参考复现器可以使用更强模型、更长上下文、更多工具、网络访问以及人工 fallback。它的目标是证明任务可解，并生成参考输出、指标、日志和一份成功 patch。

验证器不能要求：

```text
candidate_patch == reference_patch
```

它应执行候选方案，并检查测试、科学不变量、数值指标、交付产物、隐藏输入、资源约束和多次运行统计。当多种实现满足同一个可观测 contract 时，验证器必须接受它们。

### 经验难度校准

难度应针对指定目标 agent 实测，而不是根据论文声誉或代码规模推测。对于每条候选任务，工厂需要记录模型、harness、工具策略、rollout 次数、成功次数、失败类别和执行成本。

第 11 阶段按[分阶段准入要求](#准入策略与分阶段核验证据)核验当前任务版本。成功率分母使用有效候选评测；基础设施中断和验证器错误需要诊断并补跑，不能算作任务困难的证据。报告保留总尝试数、有效数、无效数及各自成本；在健康且配置正确的环境中，由候选解导致的超时可以属于有效失败。准入前必须有足够的有效试验满足配置策略。

如果准入要求为 4–8 次 rollout 且最多成功 1 次，可以记录为：

```yaml
difficulty:
  evaluated_model: target-model
  harness_version: v0.1
  rollouts: 8
  successes: 1
  pass_rate: 0.125
  accepted: true
```

每次 rollout 都成功的任务，对目标难度区间而言过于简单。0 次成功也不能自动视为好题：它可能确实很难，也可能是环境损坏、信息不足或根本不可解。0-success 任务必须先通过可信参考复现，并接受额外的环境和验证器检查。

### ALE instance 打包 contract

第 9 阶段在 rollout 和最终质检准入前生成可执行候选任务包，公开任务资源与私有真值保持分离：

```yaml
task_id: ale_example_000173
schema_version: "0.1"
task_revision: 1
source_baseline_ref: "<validated-source-baseline>"
task_workspace_ref: "<reference-validated-task-workspace-manifest>"

source:
  repository:
    url: https://github.com/owner/project
    commit: "<frozen-commit>"
    license: Apache-2.0
  paper:
    title: "<paper-title>"
    identifier: "<doi-or-arxiv-id>"

environment:
  image: "<immutable-image-reference>"
  setup: "<versioned-setup-spec>"
  network: disabled
  resource_limits:
    cpu: 16
    memory_gb: 32
    time_seconds: 1800

task:
  instruction: "<bounded-research-task>"
  workspace: /workspace/project
  allowed_tools: [shell, python, git]

private:
  reference_result: "<private-reference>"
  hidden_tests: "<private-tests>"

verifier:
  type: compound
  checks:
    - unit_tests
    - numerical_metric
    - scientific_invariant
    - artifact_check

provenance:
  pipeline_version: v0.1
  task_miner_version: v0.1
  verifier_builder_version: v0.1
  generated_at: "<timestamp>"
```

Rollout 统计和最终 `DifficultyReport` 在第 10–11 阶段生成，并关联到这个固定任务包版本，不作为第 9 阶段打包的前置输入。任务包在通过适用的质量与难度策略前保持候选状态。

provenance 是强制字段，因为数据发现规则、prompt、模型、环境构建器、任务挖掘器和验证器的变化，都可能改变数据质量。

### 开发策略

先选一组人工挑选的 repository–paper pair 和一个边界明确的任务，端到端实现 contracts、原始 baseline、任务工作区、参考解回放、验证器、任务打包、候选 rollout 和质检。随后扩展到约 20–30 组高质量资源作为 development set，验证阶段校验、失败路径、重试和恢复。只有工厂稳定后，才扩展到数百或数千个项目。在下游 contracts 尚不可靠时就收集巨量仓库，只会形成原料库存，而不是可用的 ALE 数据。

保留 `agents/`、`stages/`、`contracts/models/`、`contracts/validation/`、`runtime/` 和 `integrations/` 的职责分工。当前沿用 `src/` 包布局，已有 `requirement.lock`、discovery 示例配置与 loader；`.gitignore` 已排除根目录虚拟环境和 Python 缓存。增加 `pyproject.toml`、按需迁移包布局和排除生成的运行产物仍属后续工作。

因此，该项目的三个核心研究问题是：

1. **Workflow：** 如何将科研资源编译为可执行的 agent 任务？
2. **Contracts：** 专用 agent 如何可靠协作、从失败中恢复并保持可审计？
3. **验证与校准：** 如何证明任务正确、可解、非平凡，并处于预期难度区间？

workflow 与 contracts 决定 ALE 数据能否批量生产；验证器质量与经验难度校准决定最终数据是否真正有价值。


以下七小节按生产活动展开说明，不是另一套 stage 编号；实际阶段以 11 阶段表为准。

### 1. 数据源发现

候选数据源包括：

- 配有公开或内部可访问仓库的论文；
- 复现资源包与 artifact evaluation（研究产物评测）资源包；
- 包含可执行 baseline 的 benchmark suites；
- 使用专业软件或需许可证软件的项目；
- 开源科学计算与工程技术栈；
- 版本化的数据集、配置和已报告实验输出。

是否使用需许可证的软件，可作为发现真实专业工作流的排序信号，但不应作为强制准入条件。

### 2. 数据源准入

按照[准入策略与分阶段核验证据](#准入策略与分阶段核验证据)，区分发现阶段候选、已验证实验和可发布任务。发布前必须通过选定策略的全部强制条件，不能把条件当作针对整个 repo 的“满足大部分即可”清单。

- **发现阶段候选：** 来源与版本固定，存在合理的计算工作流，记录需求证据和明确未知项；许可批准仍由第 2 阶段负责。
- **已验证实验：** 资源许可与可用性通过、CPU-only 执行、Linux 环境可重建、实测资源符合预算、科学结果明确，并有正常 baseline 或已验证修复。
- **可发布任务：** 初始工作区固定，公开信息充分，包含实质工作且没有暴露答案捷径，有成功的逐任务参考解回放、稳定的私有验证，以及配置目标区间内的实测难度。

原始 baseline 可以通过一条命令运行，并仍为任务变换提供有用素材。初始损坏的 repo 可以进入有界修复调查；未解决的原始故障不能直接进入发布任务池。准入和排除均针对明确的 repo、实验或任务粒度。

### 3. 原始科研资源包

每个接受的数据源都固定为一个版本化资源包：

| 路径 | 内容 |
|---|---|
| `raw_bundle/paper/` | 论文材料 |
| `raw_bundle/repository/` | 仓库快照 |
| `raw_bundle/data_or_instances/` | 数据或问题实例 |
| `raw_bundle/environment_spec/` | 环境定义 |
| `raw_bundle/software_and_license_metadata/` | 软件与许可元数据 |
| `raw_bundle/reference_commit.json` | 参考代码提交记录 |
| `raw_bundle/provenance.json` | 来源与溯源信息 |

必须记录 commit、数据集、依赖、随机种子、硬件假设与软件版本，使任务生成过程可审计，并避免上游项目的静默更新改变任务。

### 4. 原始 baseline 复现

在任务变换前，由第 5 阶段的可信执行器运行选定的原始工作流，产出 `SourceBaselineResult`，并记录：

- 成功执行的命令与中间状态；
- 输出文件及其 schema；
- 数值指标与容差；
- 可行性与约束检查结果；
- 运行时间与资源消耗；
- 表格、图像、日志和 checkpoints；
- 环境与依赖信息。

这些产物构成数据源级的**私有参考证据**，对被评测 agent 保持不可访问。它们不能代替每个任务变换后由第 7 阶段产生的 `ReferenceResult`。

### 5. 工作流挖掘与任务拆解

工厂从论文、仓库和参考运行中提取工作流图，例如：

环境配置 → 数据准备 → 模型／算法实现 → 软件或求解器集成 → 实验执行 → 分析与产物生成。

选取支撑某个结论的有界子图作为一个候选父任务，将真实的前后产物依赖保留为内部 milestones，不将整条链展平成无关任务。第 7 阶段按顺序复现这些 milestones，并验证完整执行。单独 milestone 任务是可选、明确标明辅助条件的课程变体；checkpoint、轨迹和评测规则见[Sequential milestone 挖掘与逐步复现](#sequential-milestone-挖掘与逐步复现)。

### 6. 任务变换

通常不应将完整原始仓库未经变换地交给 agent，否则许多任务会退化为安装依赖并运行作者提供的复现脚本。

候选变换包括：

| 变换 | 示例 |
|---|---|
| 复现（Reproduce） | 复现一张表、一幅图或一项基准结果 |
| 修复（Repair） | 修复实现、配置、环境或 API 集成问题 |
| 补全（Complete） | 根据论文描述实现被移除的模块 |
| 迁移（Port） | 替换求解器、库、后端或文件格式 |
| 扩展（Extend） | 在新数据、实例、规模或参数区域上运行 |
| 诊断（Diagnose） | 定位并修复数值或性能退化 |
| 消融（Ablate） | 移除或替换组件并复现对比结果 |
| 泛化（Generalize） | 将方法应用于留出或分布外样例 |

变换必须保留原始专家工作流的语义，不应为了增加难度而引入真实从业者不会遇到的人为复杂性。

### 7. 通过变异规模化生成任务族

种子任务验证通过后，可通过受控变异产生相关任务族：

- 替换数据集或基准实例族；
- 改变问题规模或稀疏性；
- 转向分布外参数区域；
- 移除预处理、建模或算法组件；
- 更换求解器或软件后端；
- 迁移 API 或依赖版本；
- 注入真实的正确性或性能故障；
- 改变资源限制；
- 留出配置、实例或实验分支。

每次变异都需要重新运行参考实现并校准验证器。不能仅因为变异后的任务在语法上有效，就将其纳入任务池。

## 任务单元

目标数据单元是 **environment + task + verifier**，而不是传统的 prompt-answer pair。

```yaml
id: example-task-id

source:
  paper: paper.pdf
  repository: owner/project
  commit: "<frozen-commit>"
  provenance: provenance.json

environment:
  os: ubuntu
  cpu: 16
  memory_gb: 32
  software:
    - python
    - gurobi
  network: disabled
  time_limit_seconds: 1800

task:
  instruction: >
    实现论文第 4.2 节描述的算法，并复现基准实例族 X 的指定结果。
  resources:
    - paper.pdf
    - starter_repo/
    - instances/

private:
  - complete_reference_implementation/
  - reference_outputs/
  - expected_metrics.json
  - verifier/

grading:
  output_schema: exact
  feasibility: required
  relative_objective_error: 1.0e-4
  runtime_limit_seconds: 600
```

以上 schema 为暂定设计。后续应支持确定性评分、必要时的 judge 评分、来源追踪、资源限制，以及从同一种子项目派生的多种任务变体。

## 沙箱设计

生成的沙箱可以暴露以下资源：

| 路径 | 内容 |
|---|---|
| `sandbox/TASK.md` | 任务说明 |
| `sandbox/paper.pdf` | 论文 |
| `sandbox/starter_repo/model.py` | 起始模型代码 |
| `sandbox/starter_repo/solver.py` | 不完整或含故障的求解器代码 |
| `sandbox/starter_repo/configs/` | 配置文件 |
| `sandbox/data_or_instances/` | 数据或问题实例 |
| `sandbox/allowed_tools/` | 允许使用的工具 |

评测端保留以下私有内容：

| 路径 | 内容 |
|---|---|
| `private/complete_repo/` | 完整参考仓库 |
| `private/reference_outputs/` | 参考输出 |
| `private/expected_metrics.json` | 预期指标 |
| `private/hidden_tests/` | 隐藏测试 |
| `private/verifier/` | 验证器 |

agent 应获得完成任务所需的全部信息，但不能获得完整参考实现、直接生成答案的脚本、隐藏测试样例或参考输出。

## 验证机制

验证应围绕可观测的结果，而不是检查提交代码是否与论文或参考实现相似。

优先采用以下硬检查：

- 必需文件与输出 schema；
- 单元测试与集成测试；
- 在合理容差内的数值输出；
- 解的可行性与约束满足情况；
- 目标函数值或最优性差距；
- 预测指标或科学计算指标；
- 交付产物有效性；
- 隐藏输入上的执行结果；
- 运行时间与内存限制；
- 无法避免随机性时，多个随机种子下的稳健性。

验证器设计是核心瓶颈。应优先选择具有明确可执行语义、支持确定性或基于容差检查的领域。

## 难度课程

| 等级 | 环境变换 | 主要能力 |
|---|---|---|
| 1 | 完整仓库，复现一个边界明确的实验 | 环境配置与执行 |
| 2 | 缺失实验脚本或配置 | 论文理解与工作流重建 |
| 3 | 核心模块部分缺失 | 算法实现与集成 |
| 4 | 新数据集、实例族、后端或 OOD 区域 | 泛化与调试 |
| 5 | 仅有部分仓库，agent 根据论文构建大部分流程 | 长时程专家科研工作 |

难度应通过实验测量，而不是预先假定。需要对候选任务进行多次前沿模型 rollout，并结合成功率、轨迹质量、执行成本和失败模式多样性进行校准与筛选。

Milestone 图还提供一个课程维度：从明确给定的前序 checkpoint 开始，逐渐扩大需要完成的后续工作流，最终从原始初始状态评测整条链。这些变体分别测量难度，并保留在同一数据划分；milestones 更多或辅助更少不保证某个通过率。

## 质量验收

任务只有通过全部适用的验收项，才能进入发布池：

1. **可溯源：** 记录数据源、commit、资源与许可。
2. **参考有效：** 可信实现能够成功运行。
3. **隔离：** 私有参考结果与隐藏测试不可访问。
4. **可解：** 沙箱中包含全部必要信息。
5. **非平凡：** 不能通过调用已暴露的答案脚本直接完成。
6. **可验证：** 成功条件与重要失败模式可以机器检查。
7. **稳定：** 在固定环境中重复执行可靠。
8. **执行策略与成本可控：** 选定工作流为纯计算实验，可在支持的 CPU-only Linux 环境运行，执行时无需人工获取权限或依赖实时服务，且准备、执行和验证均满足明确预算。
9. **难度达标：** 多次模型 rollout 将任务定位在目标难度区间。
10. **真实：** 变换后的任务仍具有专家工作的代表性。

这些 gate 按[各阶段负责的证据](#准入策略与分阶段核验证据)逐步关闭。第 9 阶段先打包已有参考与验证器证据的候选任务。第 11 阶段的 `DifficultyReport` 必须引用实际评测的同一任务包版本、当前准入决定和执行证据；仅已接受版本进入发布任务池。缺失强制证据时保持 `needs_validation`，不能视为通过。

## 答案泄漏与数据污染控制

公开仓库会带来走捷径和 benchmark 数据污染风险。评测任务可能需要：

- 禁用网络的沙箱；
- 固定版本并经过变换的仓库快照；
- 移除直接生成答案的脚本与已有产物；
- 留出项目、commit、实例或私有扩展；
- 相似性与来源检查；
- 按项目族划分训练集和评测集；
- 私有任务变换与隐藏测试。

公开项目任务仍可用于训练、原型开发和验证器开发。对评测可信度要求较高的场景，应采用更严格的留出与保密控制。

## 主要失败模式

### 无法复现

缺失数据、未报告随机种子、依赖老化、硬件假设和说明不完整，都会导致复现失败。参考复现失败后，应拒绝该数据源或进入独立修复流程，而不是自动发布任务。

### 答案泄漏

仓库可能已包含完整答案或一键复现路径。工厂必须对环境进行变换，并确认 agent 无法绕过预期工作。

### 验证过弱

仅匹配文字、代码风格或表面产物并不足够。应尽可能通过可执行语义和隐藏样例进行评测。

### 随机性失控

随机性会使参考结果和任务难度不稳定。必要时应固定种子、重复试验，并基于置信区间或稳健聚合指标评分。

### 许可约束

论文、代码、数据、模型和商用软件具有各自的使用权限。需要按数据源和生成任务分别追踪许可与再分发元数据。

## 首个聚焦领域：优化

优化是合适的起点，因为它同时具备可执行的数学定义、成熟的基准实例、专业软件和硬数值验证。

候选种子资源组合为：

**运筹学／优化论文 + GitHub 实现 + Gurobi／MOSEK／COPT／CPLEX／OSQP／SCS + 基准实例。**

基于这些资源运行参考实现并生成 private truth，再构造复现、修复、补全、迁移或扩展任务，最终以可行性、目标值、最优性差距和运行时间进行验证。

候选任务族包括求解器集成、数学模型恢复、预处理与 presolve、算法组件实现、实验复现、版本迁移、规模扩展分析，以及性能退化诊断。

后续可扩展到 ML systems、科学计算、控制、通信、EDA、计算生物学、地理空间分析等具有可执行专家工作流的领域。

## 与合成任务生成的关系

ALE-factory 可以融合两类互补数据源：

| 来源 | 主要优势 | 主要局限 |
|---|---|---|
| 合成生成器 | 规模大、控制精确、变异成本低、参考真值明确 | 可能缺乏真实工作流 |
| 真实科研项目 | 专业场景真实、长时程、依赖与失败模式真实 | 复现和许可成本较高 |

混合课程可以使用合成任务实现规模化与可控覆盖，同时使用科研复现环境提供真实专家工作流。

## 开发路线图

### 阶段 1 — 优化领域 MVP

- 定义任务、环境、溯源和验证器 schema；
- 选择少量可复现的优化项目；
- 固定原始资源包并建立参考执行流程；
- 为每个项目生成一个边界明确的任务族；
- 构建确定性数值验证器；
- 验证沙箱隔离与泄漏防护。

### 阶段 2 — 半自动化工厂

- 从论文与仓库提取实验目标；
- 从参考执行轨迹挖掘工作流图；
- 提出任务边界与变换方案；
- 自动打包沙箱；
- 使用模型执行结果校准难度；
- 保存拒绝原因与任务生成谱系。

### 阶段 3 — 多领域规模化

- 增加领域专用的变换库与验证器；
- 在部署条件允许时支持需许可证的专业软件；
- 构建留出项目与变异任务池；
- 比较不同模型规模和 agent harness 下的规模扩展表现；
- 生产混合训练数据与抗污染评测集。

## 当前状态

本仓库处于设计与初步实现阶段，当前流程为 **11 个阶段**，论文关联已归入 `repo_discovery`。已实现 Codex CLI runner、GitHub 元数据／commit／快照接口、独立 search／analysis contracts、公共类型、两个对应 prompt、DiscoverySpec 0.2 YAML loader，以及五份 schema 的统一导出和 JSON 结构校验。Analysis 已包含结构化论文、数据集、workflow 与证据，manifest 和 assessment 保持 stage 组装职责。

Discovery search／analysis 函数体、stage 调度、业务语义校验和后续生产阶段尚未接通。旧 paper-linking schema 及部分历史源码 docstring 仍待迁移。ALE exporter 仍为骨架，格式兼容性以实际下游交付规范为准。
