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

## 项目结构

仓库沿用现有 `src/` 布局，已建立 Python 文档骨架。每个 Python 文件（包括包的 `__init__.py`）都声明 `Goal`，阶段、agent、contract 和基础模块还说明计划输入、输出与职责。这些文件尚未实现可调用阶段、数据模型、schema 校验或外部服务。

| 路径 | 当前内容与预期职责 |
|---|---|
| [src/cli.py](src/cli.py) | 完整运行、单阶段、状态查询和恢复的 CLI 入口骨架 |
| [src/agents/](src/agents/) | 语义分析 agent 与被评测 agent 适配器；[prompts/](src/agents/prompts/README.md) 说明后续版本化 prompt 的存放约定 |
| [src/stages/](src/stages/) | 12 个阶段入口，以及原始 baseline、任务工作区构建子步骤 |
| [src/contracts/](src/contracts/) | 按阶段组织的数据模型说明，共享记录、语义校验和 schema 导出骨架 |
| [src/pipeline/](src/pipeline/) | 阶段定义、流程编排、持久化状态与恢复 |
| [src/integrations/](src/integrations/) | GitHub、论文获取和模型调用接口 |
| [src/sandbox/](src/sandbox/) | 环境构建、初始工作区、隔离执行和资源策略 |
| [src/verification/](src/verification/) | 验证器执行、科学结果检查与可靠性审计 |
| [src/storage/](src/storage/) | 工件数据、身份、版本索引和依赖记录 |
| [src/exporters/](src/exporters/) | 内部任务包导出，以及对实际下游 ALE contract 的格式适配 |
| [schemas/](schemas/) | 空 JSON Schema 占位文件，后续从已实现模型生成有效 schema |
| [configs/](configs/) | pipeline、model、budget 的空配置占位文件 |
| [outputs/](outputs/) | 按产物类型组织的目录，目前仅含 `.gitkeep` |
| [task_examples/](task_examples/) 与 [tests/](tests/) | 首个示例和后续实现检查的预留位置 |

两个阶段子步骤分别为第 6 阶段的 [run_source_baseline.py](src/stages/repo_env_building/run_source_baseline.py) 和第 7 阶段的 [build_task_workspace.py](src/stages/task_mining/build_task_workspace.py)。共享 contract 工具为 [common.py](src/contracts/common.py)、[validation.py](src/contracts/validation.py)、[schema_export.py](src/contracts/schema_export.py)。完整阶段对应表和基础模块文件 Goal 见 [src/README.md](src/README.md)。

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
    I --> J["前沿模型多次 rollout"]
    J --> K{"质量与难度验收通过？"}
    K -- 否 --> L["修改或丢弃任务"]
    K -- 是 --> M["ALE 风格任务族"]
```

## Agent workflow 与强类型 contracts

规模化的瓶颈并不只是如何更快地阅读论文，而是如何将异构科研资源稳定地编译成 agent 环境。因此，ALE-factory 应被设计为一个**多阶段编译系统**，而不是让单个“大 agent”拿到仓库 URL 后一路自由发挥，直到输出一条 ALE 任务。

生产流程拆分为职责明确的阶段：

| 阶段 | 核心职责 | 强类型输出 |
|---|---|---|
| 1. 仓库发现 | 搜索候选仓库并收集客观元数据 | `RepoManifest` |
| 2. 许可准入 | 判断代码、数据、模型和生成产物是否可以使用及再分发 | `LicenseDecision` |
| 3. 论文关联 | 确认官方论文、版本、会议、补充材料及代码实现关系 | `PaperManifest` |
| 4. 质量与适用性初筛 | 分开评估科研质量与 ALE 数据生产适用性 | `SuitabilityReport` |
| 5. 可复现性分析 | 找出值得复现的表格、图像、算法、指标和实验 | `ReproductionPlan` |
| 6. 环境构建与原始 baseline | 固定依赖，通过安装检查，并复现选定的原始实验 | `EnvironmentManifest` + `SourceBaselineResult` |
| 7. 任务挖掘与工作区构建 | 提出边界明确的任务，执行变换，并固定每个任务的初始工作区 | `TaskSpec[]` / `TaskGraph` + 每个任务的 `TaskWorkspaceManifest` |
| 8. 任务变体参考复现 | 为每个变体取得成功解，并在该任务的执行限制内回放 | `ReferenceResult` |
| 9. 验证器构建 | 验证科学结果，而不是要求候选 patch 与参考 patch 相同 | `VerifierSpec` |
| 10. 候选 agent rollout | 在隔离环境中多次运行目标 agent | `RolloutResult[]` |
| 11. 难度与质量筛选 | 估计经验难度、诊断失败并接受、修改或拒绝任务 | `DifficultyReport` |
| 12. 打包 | 将通过验收的公开与私有资源固定为可发布单元 | `ALEInstance` |

```mermaid
flowchart TD
    A["仓库发现"] --> B["许可准入"]
    B --> C["论文关联"]
    C --> D["质量与适用性初筛"]
    D --> E["可复现性分析"]
    E --> F["环境构建与原始 baseline"]
    F --> G["任务挖掘与工作区构建"]
    G --> H["任务变体参考复现"]
    H --> I["验证器构建"]
    I --> J["候选 agent rollout"]
    J --> K["难度与质量筛选"]
    K --> L["版本化 ALE 实例"]
```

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

数据源级的 `EnvironmentManifest` 和 `SourceBaselineResult` 共同输入任务挖掘。每个候选任务先实际构建为 `TaskWorkspaceManifest`，再执行参考复现。参考解验收、候选 rollout 和打包使用同一版本的任务定义与初始工作区，其余产物依赖见上面的阶段表。

目标生成 schema 目录为：

```text
schemas/
    repo_manifest.schema.json
    license_decision.schema.json
    paper_manifest.schema.json
    suitability_report.schema.json
    reproduction_plan.schema.json
    environment_manifest.schema.json
    source_baseline_result.schema.json
    task_spec.schema.json
    task_workspace_manifest.schema.json
    verifier_spec.schema.json
    reference_result.schema.json
    rollout_result.schema.json
    difficulty_report.schema.json
    ale_instance.schema.json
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

### 原始 baseline 与任务变体 reference

两类执行记录分别证明不同的事实：

| 记录 | 证明内容 | 复用边界 |
|---|---|---|
| `SourceBaselineResult` | 选定的原始实验能运行，并满足科学结果的验收标准 | 使用同一数据源版本、实验、数据和环境的任务 |
| `ReferenceResult` | 一个经过变换的具体任务存在可运行的成功解 | 一个任务版本及其已构建的工作区 |

第 6 阶段在安装和 smoke checks 后执行原始 baseline；仅通过 smoke check 不代表科学复现成功。baseline 针对选定的有限实验，不要求复现整篇论文。第 7 阶段依据这些证据挖掘并构建任务，第 8 阶段分别验证所有变体。这样明确区分挖掘前的原始复现与变换后的任务复现。

可信 agent 可以花更多预算寻找解，但最终解必须从固定的任务工作区出发，在任务允许的运行工具、网络策略和执行资源限制内回放通过。执行该解不能依赖只有参考执行器才具备的额外访问权限。隐藏测试和预期输出仍由评测端持有。

### 实际构建任务工作区

第 7 阶段通过 `build_task_workspace.py` 子步骤负责确定性的 `build_task_workspace(...)` 操作，并调用 `src/sandbox/workspace.py` 与 `builder.py`。挖掘 agent 提出变换方案，阶段程序实际应用变换、检查文件与环境，并输出 `TaskWorkspaceManifest`。这些模块当前仅包含 Goal 等职责说明；它仍是第 7 阶段内部步骤，不新增顶层阶段。

该 manifest 记录任务 ID 与版本、原始数据源和环境引用、已应用的变换及参数、实际任务环境、固定的初始工作区、公开资源清单和恢复方法。被扣留的参考资源保存在评测端，不进入候选 agent 的工作区或镜像。

迁移任务可能需要与原始 baseline 不同的依赖，因此需要时应构建并验证任务专用环境。每次 rollout 从同一初始状态开始，参考复现成功后的工作区不能成为候选 agent 的起点。打包直接引用已评测的工作区与环境，避免重新构建出不同的任务。

### Schema 的唯一权威定义

| 位置 | 计划职责 |
|---|---|
| `src/contracts/*.py` | 数据模型的权威定义，保留现有按阶段拆分的方式 |
| `schemas/*.schema.json` | 从上述模型生成的交换格式 |
| `src/contracts/common.py` | 共享的工件引用、版本信息和证据引用 |
| `src/contracts/validation.py` | 跨字段、跨产物的一致性校验 |
| `src/contracts/schema_export.py` | 生成交换 schema，并维护模型到文件名的映射 |
| `src/verification/` | 执行提交并检查科学结果 |

不要分别手写 Python 字段定义和 JSON Schema。现有 contracts 已按阶段拆分，无需再维护一个包含所有模型的大 `schema.py`。`schema_version` 与 `task_revision` 分开管理：任务内容或验收标准改变后，即使数据格式不变，也应使受影响的下游证据失效。

上述 helper 模块已创建带 Goal 的骨架。schema 命名已统一为 `environment_manifest.schema.json` 与 `ale_instance.schema.json`，对应输出目录为 `outputs/environment_manifest/` 和 `outputs/ale_instance/`。`source_baseline_result.schema.json`、`task_workspace_manifest.schema.json` 及对应输出目录也已创建。所有 schema 文件仍为空占位文件，尚未实现生成和校验。

### 批处理身份、重试与产物存储

| 范围 | 执行单位 |
|---|---|
| 第 1–6 阶段 | 数据源版本及选定复现目标 |
| 第 7 阶段 | 一个数据源产生多个任务定义及初始工作区 |
| 第 8–12 阶段 | 每个任务版本独立推进 |
| 第 10 阶段内部 | 每个目标 agent 配置下的各次 rollout |

执行记录必须包含 `source_id`、`task_id`（数据源阶段可为空）、`task_revision`、`stage_name`、`attempt_id`，以及输入产物版本和相关配置。rollout 记录还需要绑定被评测模型和 harness。现有 `RunContext`、`StageRun`、`StageFailure` 与 `PipelineRun` 设计承载这些记录。

持久化产物依赖关系，使一个变体失败时仅阻断其下游，同源的其他任务和已成功的数据源准备工作仍可复用。任务、环境或验证器改变后，使受影响的参考结果、评测或打包证据失效，并从最早受影响的阶段恢复。第 12 阶段只接受与当前产物版本绑定且通过验收的证据。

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

### 最终 ALE instance contract

打包后的数据单元需要严格隔离公开任务资源与私有真值：

```yaml
task_id: ale_example_000173
schema_version: "0.1"
task_revision: 1
source_baseline_ref: "<validated-source-baseline>"
task_workspace_ref: "<evaluated-task-workspace-manifest>"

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

difficulty:
  evaluated_model: "<model-id>"
  rollouts: 8
  successes: 1

provenance:
  pipeline_version: v0.1
  task_miner_version: v0.1
  verifier_builder_version: v0.1
  generated_at: "<timestamp>"
```

provenance 是强制字段，因为数据发现规则、prompt、模型、环境构建器、任务挖掘器和验证器的变化，都可能改变数据质量。

### 开发策略

先选一组人工挑选的 repository–paper pair 和一个边界明确的任务，端到端实现 contracts、原始 baseline、任务工作区、参考解回放、验证器、候选 rollout 和打包。随后扩展到约 20–30 组高质量资源作为 development set，验证阶段校验、失败路径、重试和恢复。只有工厂稳定后，才扩展到数百或数千个项目。在下游 contracts 尚不可靠时就收集巨量仓库，只会形成原料库存，而不是可用的 ALE 数据。

保留[代码架构说明](src/README.md)中的 `agents/`、`stages/`、`contracts/` 分工。当前骨架沿用 `src/` 包布局；增加 `pyproject.toml`、迁移到 `src/ale_factory/`、在 `.gitignore` 中排除生成的运行产物，留到后续实现阶段处理。当前未增加依赖或可执行配置。

因此，该项目的三个核心研究问题是：

1. **Workflow：** 如何将科研资源编译为可执行的 agent 任务？
2. **Contracts：** 专用 agent 如何可靠协作、从失败中恢复并保持可审计？
3. **验证与校准：** 如何证明任务正确、可解、非平凡，并处于预期难度区间？

workflow 与 contracts 决定 ALE 数据能否批量生产；验证器质量与经验难度校准决定最终数据是否真正有价值。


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

数据源进入工厂前，应满足以下大部分条件：

- [ ] 项目包含有意义的可执行工作流。
- [ ] 预期输出明确，或可以通过参考执行获得。
- [ ] 关键结果可以自动检查。
- [ ] 环境可以复现或封装进沙箱。
- [ ] 任务包含多个相互依赖的步骤。
- [ ] 完成任务需要非平凡的领域或软件知识。
- [ ] 工作流不能简化为运行一条现成命令。
- [ ] 数据和软件可在相应许可范围内使用。
- [ ] 可信参考实现在固定环境下运行成功。

无法通过参考复现的数据源，不得进入正式任务池。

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

在任务变换前，由第 6 阶段的可信执行器运行选定的原始工作流，产出 `SourceBaselineResult`，并记录：

- 成功执行的命令与中间状态；
- 输出文件及其 schema；
- 数值指标与容差；
- 可行性与约束检查结果；
- 运行时间与资源消耗；
- 表格、图像、日志和 checkpoints；
- 环境与依赖信息。

这些产物构成数据源级的**私有参考证据**，对被评测 agent 保持不可访问。它们不能代替每个任务变换后由第 8 阶段产生的 `ReferenceResult`。

### 5. 工作流挖掘与任务拆解

工厂从论文、仓库和参考运行中提取工作流图，例如：

环境配置 → 数据准备 → 模型／算法实现 → 软件或求解器集成 → 实验执行 → 分析与产物生成。

选取一个边界明确的子图作为候选任务。任务边界既要保留有意义的长时程工作流，也要使执行成本和验证复杂度可控。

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

## 质量验收

任务只有通过全部适用的验收项，才能进入发布池：

1. **可溯源：** 记录数据源、commit、资源与许可。
2. **参考有效：** 可信实现能够成功运行。
3. **隔离：** 私有参考结果与隐藏测试不可访问。
4. **可解：** 沙箱中包含全部必要信息。
5. **非平凡：** 不能通过调用已暴露的答案脚本直接完成。
6. **可验证：** 成功条件与重要失败模式可以机器检查。
7. **稳定：** 在固定环境中重复执行可靠。
8. **成本可控：** 时间与资源需求适合目标评测场景。
9. **难度达标：** 多次模型 rollout 将任务定位在目标难度区间。
10. **真实：** 变换后的任务仍具有专家工作的代表性。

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

本仓库目前处于设计与代码骨架阶段。12 个生产阶段及其 agent、contract、两个阶段子步骤和基础模块均已建立文件并写明 Goal。运行逻辑、强类型模型、schema 生成、模型调用和端到端执行尚未实现。随着真实种子项目被复现并转化为经过验证的任务族，接口与 schema 将继续演进。ALE exporter 目前仅为骨架，格式兼容性需要以实际下游交付规范为准。
