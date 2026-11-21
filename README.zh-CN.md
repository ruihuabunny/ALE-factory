# ALE-factory

> **实现状态更新（2026-11-03）：** Stage 6 的 prompt → finder → rubrics 主链和并行环境整理、Stage 7 Harbor 导出及独立 judge 入口已接通。当前主线为私有 Stage 5 GT 与固定 rubrics 的 agent-judge 评测；许可与 verifier 运行故障仍在修复。实际入口与状态见下文；折叠的历史架构说明不定义当前 contract。

[English](README.md) | 简体中文

**从真实科研工作流中规模化生产 Agent Last Exam（ALE）风格任务的工厂。**

ALE-factory 将论文、科研代码仓库、基准数据和专业软件环境，转化为长时程、可执行、可自动验证的 agent 任务。

> 核心不是批量编写孤立的问题，而是将真实专家工作转译成可复用的 agent 环境。

## 源码许可证

ALE-factory 自研源码采用 [PolyForm Noncommercial License 1.0.0](LICENSE)。署名及第三方声明见 [NOTICE](NOTICE)。如需单独的商业授权，请联系项目维护者。第三方材料和单独分发的任务包适用各自随附的条款。

## 项目动机

高质量 agent 任务的人工编写成本很高。一篇论文及其配套仓库，往往已经包含了任务作者原本需要从零构建的大量专家信息：

- 问题定义与领域背景；
- 方法或算法；
- 实验方案；
- 代码、配置与依赖；
- 数据集或 benchmark instances（基准实例）；
- 预期的表格、图像、指标与科学结论；
- 真实的软件工作流。

ALE-factory 将每个可复现的科研项目作为一个**种子环境（seed environment）**：识别并复现完整科学工作流，为每个选定工作流构建原生任务，复用原仓库已有的数据集和测试用例，保留私有参考证据并采用基于结果的验证。

商用或需要许可证的专业软件，例如 Gurobi、MOSEK、CPLEX、MATLAB、COMSOL、ANSYS 和专业 EDA 工具，可以提供真实的专业软件使用场景，但并非必要条件。只要工作流可执行、多步骤、具有领域知识要求且可验证，纯开源技术栈同样可以产生高质量任务。

## 核心设计原则

ALE-factory 以真实科学复现工作流为来源，构建**完整工作流、长时程的 agent 任务**。一条任务不自动以单个 milestone、一张表格或一次孤立代码修改为边界。主要任务单位是**一个可复现工作流及其全部必要 milestone 依赖图**，包括达到科学终点所需的分支和集成步骤。

当前构建路径是根据成功的原始复现生成**原生完整工作流任务**。将整个工作流的 milestones 转译为 agent 可见的目标和有意义的交付要求，同时隐藏参考实现步骤和私有中间答案。初始工作区必须确实要求 agent 完成工作，不能暴露已完成结果或私有参考解。

使用原仓库**已有的数据集、基准实例、配置和测试**覆盖选定工作流。同一任务可以包含多组已有 cases；cases 提供验收覆盖，不单独计作长时程任务。Stage 6 固定公开目标、candidate 起点与私有参考 rubrics，Stage 7 打包环境和评测材料；当前路径不强制划分 hidden tests。

**暂缓 variants construction：** 人工数值变更、刻意删除代码／组件和故障注入均不属于当前第 6 阶段范围。初期专注于将成功复现的工作流及其已有用例转化为可执行任务。

**长时程来自相互依赖的决策，而不只是运行时间长或 milestone 数量多。** 初始任务应要求 agent 沿真实的产物依赖进行规划、实现、调试、集成、实验执行和故障恢复。真实分支保留为 DAG，不为无关操作虚构顺序依赖。

## 当前实现

当前工作分支：[`verifier`](https://github.com/ruihuabunny/ALE-factory/tree/verifier)。

当前评测路径以选定 Stage 5 的最终复现结果作为私有参考 GT。Stage 6 固定公开任务与私有 rubrics，Stage 7 导出 Harbor task，Stage 8 执行 candidate 并在独立 verifier 环境调用 judge。Stage 9 仍承担后续难度与质量筛选的目标职责。

| 组件 | 已实现行为 | 入口或产物 |
|---|---|---|
| Stage 6 agent 主链 | Task prompt writing → reproduction-result finder → rubrics writing | [task_construction.py](src/agents/task_construction.py)、[eval_construction.py](src/stages/task_construction/eval/eval_construction.py) |
| 环境整理支路 | 提供 `env_inspection_path` 时与主链并行；只读内联 inspection/build context，返回文件正文，不构建镜像或检查许可 | [collect_harbor_environment.py](src/stages/task_construction/collect_harbor_environment.py) |
| Taskspace 构造产物 | 保存 agent 回执、公开 `candidate/TASK.md`、私有 `verifier/find_reproduction_results.json` 与 `verifier/judge_rubrics.json`；写入环境文件并合并 TOML environment 表 | `taskspaces/<workflow_id>/<task_id>/construction_manifest.json` |
| Agent runtime 日志 | Stage 传入运行目录，共享 runner 为各 agent 调用创建 codex-… 子目录，记录 prompt、事件、stderr、元数据和返回结果 | manifest.run_dir 下 `calls/<agent>/codex-…/`，默认位于代码仓库 `runs/` 下 |
| Stage 6 batch | 按 YAML 输入顺序处理任务，分别记录结果和失败 | [batch.py](src/stages/task_construction/batch.py)、[task_construction.yaml](configs/osqp/task_construction.yaml) |
| Stage 7 export | 将已构造且已收集环境的 taskspace 打包为 Harbor 0.25.0 的 Linux、单步 Dockerfile task | [harbor_export/batch.py](src/stages/harbor_export/batch.py)、[导出指南](docs/stage7_harbor_export.md) |
| Candidate 与 verifier 隔离 | Candidate 只取得公开起点；最终 `/workspace/candidate` 产物送入持有私有参考材料的独立 verifier | [package.py](src/stages/harbor_export/package.py) |
| 许可路径与 verifier 预检 | 已加入项目许可路径的 Dockerfile ENV 要求、共享 verifier 策略和无模型预检；batch 包装脚本可先预检再调用 Harbor | [环境整理 prompt](src/agents/prompts/task_construction/collect_env_requirement_as_harbor.md)、[verifier_runtime.py](src/stages/harbor_export/verifier_runtime.py) |
| Judge 与程序计分 | Judge 返回逐项 verdict、观测和证据；Python 核对覆盖、重算容差比较，并按固定 rubric 权重和协议扣减汇总 | [verifier.py](src/stages/harbor_export/verifier.py)、[scoring.py](src/stages/harbor_export/scoring.py) |

Candidate repo 使用 Discovery 原始 snapshot 的独立副本；Stage 5 的复现代码、结果与私有 GT 留在 reference。各 candidate repo 的 `reproduction/` 是结果入口，正常源码位置和其他目录的产物也可取证。当前构造不强制划分 hidden cases、不生成 variants、不要求专用 hard-verifier contract 或固定数值提交接口。

环境结果的 `environment_config` 是 **TOML 字符串**，不是任意 JSON 对象。下列路径相对于 `<taskspaces_root>/<workflow_id>/<task_id>/`：Stage 将 `files` 写入 `environment/`，将返回结果副本保存到 `records/construction/<invocation_id>/environment/agent_result.json`，并在 manifest 记录产物路径。这些是 taskspace 构造产物与业务回执；Stage 7 按清单将配方纳入 candidate 镜像的构建上下文。环境配方已收集不代表镜像构建成功或 solver license 已可用。

Agent runtime 日志另存于 stage 的 `run_dir`，不在上述 taskspace 产物目录。单任务直调的默认根为 `<project>/runs/task_construction/<workflow_id>/<task_id>/<invocation_id>/`；batch 未覆盖时为 `<output_root>/batch-…/job-0001/run/`，默认 output_root 是 `<project>/runs/task_construction/`。各调用位于 `calls/task_prompt`、`calls/finder`、`calls/rubrics` 或 `calls/environment` 下的 `codex-…/`，包含 `prompt.txt`、`output_schema.json`、`events.jsonl`、`stderr.log`、运行元数据 `run.json` 和成功时的 `result.json`。实际根目录以 manifest 的 `run_dir` 为准；taskspace 中同名的 `run.json` 是构造业务回执。

## 运行 Stage 6 与 Harbor 导出

在仓库根目录运行，提前准备对应 Python 环境和私有基础镜像。每篇论文的 `configs/<paper>/` 顶层有七份阶段配置，从 `repo_discovery.yaml` 到 `harbor_export.yaml`。`_presets/` 存放 S1–S5 联调入口和适用的论文专用预算、重试配置。共享策略和跨论文批次配置位于 `configs/_shared/`。

新跑一轮时，在该论文的 `task_construction.yaml` 绑定选定的 Stage 4/5 产物，再把生成的 construction manifest 填入 `harbor_export.yaml`。已有运行的配置保留了相应绑定。相对路径以仓库根目录为基准，执行时需要对应的运行产物和同级的 `ALE-factory-workspaces`。

```bash
python scripts/manual_checks/manual_check_first_five_stages.py --config configs/osqp/_presets/first_five_stages.yaml --check-only
python -m src.stages.task_construction.batch --config configs/osqp/task_construction.yaml
uv venv --python 3.12 .venv-harbor
uv pip install --python .venv-harbor/bin/python -r requirements-harbor.txt
.venv-harbor/bin/python -m src.stages.harbor_export.batch --config configs/osqp/harbor_export.yaml
```

Exporter 写出 `batch.json`、`tasks/`，有任务导出成功时还生成 `rollout_job.yaml` 与 `run_rollout.sh`。导出不构建镜像、不初始化许可、不调用模型。对 CLI 打印的 job 路径，先检查生效配置并 dry-run：

```bash
JOB='/replace/with/printed/batch-xxxx/rollout_job.yaml'
.venv-harbor/bin/harbor run -c "$JOB" --print-config
.venv-harbor/bin/harbor run -c "$JOB" --dry-run
```

正式评测使用当前 Harbor task/job 接入；准备好认证与环境后，以 `.venv-harbor/bin/harbor run -c "$JOB"` 执行。可先单独运行 verifier_runtime 的无模型预检；exporter 生成的 `<batch>/run_rollout.sh` 只是“预检后调用 Harbor”的可选包装。预检不验证 solver license；judge 前的内部检查保存为 `sandbox_preflight.log`。旧任务更新、补评和 AppArmor 配置见[导出指南](docs/stage7_harbor_export.md)。

仓库根目录的 [`run_candidate_rollout.sh`](run_candidate_rollout.sh) 是早期 candidate rollout smoke：复制公开 candidate 后用 sbx 直接执行 Codex，没有完整 Harbor 批处理、artifact 交接与独立 verifier 评分编排。用户所确认跑通的是这条 smoke 路径，其自动化和隔离程度低于当前 Harbor 接入；不要与 exporter 生成的 `<batch>/run_rollout.sh` 混用名称或运行状态。Smoke 日志默认保存在 `ALE-factory-workspaces/rollouts/rollout-…/`，与 Stage 6 的 runs 日志和 Harbor trial 日志分开。

当前示例的 rollout 是 `openai/gpt-6.1-sol`、effort 为 `max`；judge 是 `gpt-6.1-sol`、effort 为 `high`。Candidate 认证、verifier 认证与 solver license 分别配置；可选的 `ALE_JUDGE_AUTH_B64` 只提供 verifier 的 Codex 认证，不配置 candidate 登录或 solver 许可，变量值不能提交到 Git。真实 trial 启动及参考附件配置见[导出指南](docs/stage7_harbor_export.md)。

有效评测在 trial 的 verifier 日志中写出 `judge_result.json`、`score_breakdown.json`、`evaluation_status.json` 和 `reward.json`。Candidate 失败可以正常得到零分；评测错误或无法判定不能当作 candidate 零分。数值比较由代码复核，科研结果的 verdict 仍遵循固定 rubric 的 evaluation instructions。

## 当前状态

截至 2026-11-03，早期 candidate rollout smoke 已跑通；当前 OSQP 的 Harbor 路径已有导出、配置检查、dry-run 和真实 trial 启动记录。两条路径分别记录状态：现有信息尚未确认完整 Harbor `scored` 状态与有效 reward，不能用 smoke 成功代替正式评测通过。

`verifier` 分支已合入项目约定的 Gurobi/MOSEK 许可路径配置，以及共享 verifier 运行策略、预检和 `run_rollout.sh`，无需重复应用此前两份补丁。这些 Harbor 代码的合入与早期 smoke 的运行成功是不同状态；旧导出任务更新、Harbor 实际评分和新服务器兼容性分别核对。需要写文件或重跑科研实验的取证，仍须明确只读 judge 的执行安排。

下一步先核对一条任务的完整科学评分证据，处理剩余许可或评测问题，保存有效结果，再扩大任务池。服务器迁移应同时处理选定 workspaces、taskspaces、私有参考产物与运行记录，并检查宿主路径；仅 clone 源码仓库不能迁移完整实验。

## 历史架构参考

<details>
<summary>展开早期架构说明与目录索引</summary>

> 以下保留早期设计、目录清单和实现状态，包含已经被替代的 hidden-case 与 hard-verifier 方案，以及当时的待实现描述。当前实现以本文前面的状态说明和实际源码为准；这些历史内容不构成当前运行要求。

## 项目结构

当前分支已实现 repo discovery 的 Codex runner、GitHub client、强类型模型、配置加载和 schema 导出；多数阶段与 agent 仍为骨架。论文关联已并入 discovery。以下目录索引保留现有源码路径，并将职责映射到 9 阶段目标设计；它是历史实现清单，不代表对当前分支进行过新的实现审计。图中箭头表示预期调用与产物流向，尚未端到端接通。

### 实现迁移说明

本次是**目标架构的文档更新**，不代表代码迁移已完成。在后续明确重构前，`src/stages/task_mining/`、`src/stages/reference_reproduction/`、`src/agents/task_mining.py`、`src/agents/reference_reproduction.py`、`schemas/task_mining/` 和 `schemas/reference_reproduction/` 等路径可以继续保留。它们在本文中标为**现有遗留骨架／未来第 6 阶段迁移对象**，不能据此认为合并后的第 6 阶段已实现。

### 代码模块关系

```mermaid
flowchart TD
    C["src/cli.py"] --> P["src/pipeline/"]
    P --> S["src/stages/"]
    S --> A["src/agents/"]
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

生产流程现为 **9 个阶段**。论文识别与 repo–paper 关联归入 `repo_discovery`，`RepoManifest` 已包含结构化论文身份、关系与证据；不再设置独立 paper-linking stage，也不再规划单独的 `PaperManifest` 输出。许可准入仍由第 2 阶段负责。

| 组件 | 当前实现 | 待完成部分 |
|---|---|---|
| `src/config/config_loader.py` | `read_yaml(...)` 读取键值映射，`load_discovery_spec(...)` 校验 `DiscoverySpec`；示例 YAML 使用 0.2 和整数年份列表 | 阶段调度尚未接通 |
| `src/contracts/models/repo_discovery/` | 公共类型、search 六模型、analysis 的论文／数据集／workflow 分析；`RepoManifest` 与 `RepoAssessment` 由 stage 组装 | 接通 agent、stage 与跨对象语义校验 |
| `src/contracts/models/repo_discovery/run.py` 与 `models/cli.py` | Discovery 独立维护五个模型的注册表和导出逻辑；全局 CLI 调用已注册的阶段导出器 | 随其他阶段模型实现，补齐并注册各自的导出器 |
| `src/integrations/github.py` | `GitHubClient.get_repository(...)`、`resolve_commit(...)` 和 `download_snapshot(...)` 分别获取元数据、完整 commit SHA 和 `.tar.gz` 快照 | 该 client 尚未实现仓库搜索、快照解压与扫描 |
| `src/runtime/codex_runner.py` | 执行一次 Codex CLI 调用，处理超时、日志、最终 JSON 解析及可选校验回调 | 接通 discovery agent；Claude Code 与直接 MCP 适配仍待扩展 |
| `src/agents/repo_discovery.py` 及其 prompts | 已有 `search_repository()` 与 `analyze_repository(...)` 骨架；两个 prompt 分别对应 search／analysis 的 contract 和读取边界 | 两个函数体均为 `...`，实际 agent 执行尚未接通 |
| `src/stages/` 与 `src/pipeline/` | 现有阶段模块仍保留独立的任务挖掘和参考复现遗留路径 | 将两套遗留构建骨架迁入计划中的第 6 阶段，完善调度与端到端验证 |
| `src/contracts/validation/` | 已有 discovery contracts、schema 导出与 JSON 结构校验的离线回归测试 | 跨对象语义校验与阶段边界校验尚未实现 |

`DiscoverySpec.venues` 必填且非空，`publication_years` 要求整数列表；示例 YAML 已采用正确列表写法及版本 "0.2"。Venue 与年份共同约束同一篇论文的同一发表版本，线索不能直接证明匹配。年份为空表示没有年份限制，subjects 为空表示没有显式主题门槛：

```yaml
publication_years: [2020, 2021, 2022, 2023, 2024, 2025]
```

独立 paper-linking agent、stage、contract 模块和输出目录已删除。`schemas/paper_linking/paper_manifest.schema.json` 仍是一个**已废弃的空占位文件**，不代表有效阶段。部分源码骨架的 docstring 和其他文档仍沿用历史路径与阶段编号；本 README 描述更新后的目标流程。

### 文件与文件夹用途索引

| 文件／文件夹 | 作用 |
|---|---|
| [.gitignore](.gitignore) | Git 忽略规则：根目录虚拟环境、`__pycache__/` 和 Python 字节码 |
| [README.md](README.md) | 英文项目设计、结构图和文件用途索引 |
| [README.zh-CN.md](README.zh-CN.md) | 中文项目设计、结构图和文件用途索引 |
| [configs/](configs/) | 按论文组织的实验配置及共享策略 |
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
| [src/README.md](src/README.md) | 代码架构说明与模块索引；历史阶段编号待单独迁移 |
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
| [src/stages/](src/stages/) | 面向 9 阶段目标架构的阶段模块与遗留骨架 |
| [src/storage/](src/storage/) | 工件存储及版本化执行、依赖索引 |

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
| [src/agents/reference_reproduction.py](src/agents/reference_reproduction.py) | 遗留骨架／未来第 6 阶段迁移对象。寻找可信成功解，并在任务执行限制内回放验证 |
| [src/agents/repo_discovery.py](src/agents/repo_discovery.py) | Discovery agent 入口，包含尚未实现的 `search_repository()` 与 `analyze_repository(...)` 函数 |
| [src/agents/repo_env_building.py](src/agents/repo_env_building.py) | 诊断环境与原始 baseline 失败，提出有证据的修复方案 |
| [src/agents/reproducibility_analysis.py](src/agents/reproducibility_analysis.py) | 选择复现目标并分析数据、依赖、实验步骤和预算 |
| [src/agents/task_mining.py](src/agents/task_mining.py) | 遗留骨架／未来第 6 阶段迁移对象。计划职责：构建完整工作流任务，明确交付物、依赖与科学成功条件，交由阶段程序构建工作区 |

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
| [src/contracts/models/reference_reproduction.py](src/contracts/models/reference_reproduction.py) | 遗留骨架／未来第 6 阶段迁移对象。描述 ReferenceResult：成功实现、受限回放及私有参考证据 |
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
| [src/contracts/models/task_mining.py](src/contracts/models/task_mining.py) | 遗留骨架／未来第 6 阶段迁移对象。计划职责：描述完整工作流的 TaskSpec、TaskGraph，以及任务求解前初始状态的 TaskWorkspaceManifest |
| [src/contracts/models/task_packaging.py](src/contracts/models/task_packaging.py) | 描述 ALEInstance：用于 rollout 与质检的版本化候选任务包及公开、私有资源 |
| [src/contracts/validation/](src/contracts/validation/) | Contract 回归测试；跨字段、跨产物的语义校验尚未实现 |
| [src/contracts/validation/__init__.py](src/contracts/validation/__init__.py) | 空的 validation 包入口 |
| [src/contracts/validation/test_repo_discovery_contracts.py](src/contracts/validation/test_repo_discovery_contracts.py) | 公共导出、共享类型、配置加载、schema 导出及结构校验 CLI 的离线测试 |
| [src/contracts/validation/test_schema_exports.py](src/contracts/validation/test_schema_exports.py) | 独立复制 discovery 包导出、全局 CLI、多阶段委派、默认路径与错误处理测试 |

</details>

<details>
<summary>stages：目标职责与遗留子步骤</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [src/stages/__init__.py](src/stages/__init__.py) | 声明 src/stages 包职责：面向 9 阶段目标架构的阶段模块与遗留骨架；当前不导出运行对象 |
| [src/stages/candidate_rollouts/](src/stages/candidate_rollouts/) | 第 8 阶段：隔离运行候选 agent 并记录评测结果 |
| [src/stages/candidate_rollouts/__init__.py](src/stages/candidate_rollouts/__init__.py) | 声明 src/stages/candidate_rollouts 包职责：第 8 阶段：隔离运行候选 agent 并记录评测结果；当前不导出运行对象 |
| [src/stages/candidate_rollouts/run_rollouts.py](src/stages/candidate_rollouts/run_rollouts.py) | 隔离运行候选 agent 并记录评测结果；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/difficulty_quality_filtering/](src/stages/difficulty_quality_filtering/) | 第 9 阶段：按实测结果执行难度与质量准入 |
| [src/stages/difficulty_quality_filtering/__init__.py](src/stages/difficulty_quality_filtering/__init__.py) | 声明 src/stages/difficulty_quality_filtering 包职责：第 9 阶段：按实测结果执行难度与质量准入；当前不导出运行对象 |
| [src/stages/difficulty_quality_filtering/filter_difficulty_quality.py](src/stages/difficulty_quality_filtering/filter_difficulty_quality.py) | 按实测结果执行难度与质量准入；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/license_gate/](src/stages/license_gate/) | 第 2 阶段：按策略执行资源许可准入 |
| [src/stages/license_gate/__init__.py](src/stages/license_gate/__init__.py) | 声明 src/stages/license_gate 包职责：第 2 阶段：按策略执行资源许可准入；当前不导出运行对象 |
| [src/stages/license_gate/hard_license_gate.py](src/stages/license_gate/hard_license_gate.py) | 按确定性策略校验许可证据、输出准入决定并阻断未通过资源 |
| [src/stages/quality_suitability_triage/](src/stages/quality_suitability_triage/) | 第 3 阶段：分别评估科研质量与任务生产适用性 |
| [src/stages/quality_suitability_triage/__init__.py](src/stages/quality_suitability_triage/__init__.py) | 声明 src/stages/quality_suitability_triage 包职责：第 3 阶段：分别评估科研质量与任务生产适用性；当前不导出运行对象 |
| [src/stages/quality_suitability_triage/check_quality_suitability.py](src/stages/quality_suitability_triage/check_quality_suitability.py) | 分别评估科研质量与任务生产适用性；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/reference_reproduction/](src/stages/reference_reproduction/) | 遗留骨架／未来第 6 阶段迁移对象。第 6 阶段：为每个任务按需寻找并回放成功解 |
| [src/stages/reference_reproduction/__init__.py](src/stages/reference_reproduction/__init__.py) | 遗留骨架／未来第 6 阶段迁移对象。声明 src/stages/reference_reproduction 包职责：第 6 阶段：为每个任务按需寻找并回放成功解；当前不导出运行对象 |
| [src/stages/reference_reproduction/ref_reproduction_trajectory.py](src/stages/reference_reproduction/ref_reproduction_trajectory.py) | 遗留骨架／未来第 6 阶段迁移对象。为每个任务按需寻找并回放成功解；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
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
| [src/stages/task_mining/](src/stages/task_mining/) | 遗留骨架／未来第 6 阶段迁移对象。第 6 阶段：构建完整工作流任务并实际准备初始工作区 |
| [src/stages/task_mining/__init__.py](src/stages/task_mining/__init__.py) | 遗留骨架／未来第 6 阶段迁移对象。声明 src/stages/task_mining 包职责：第 6 阶段：构建完整工作流任务并实际准备初始工作区；当前不导出运行对象 |
| [src/stages/task_mining/build_task_workspace.py](src/stages/task_mining/build_task_workspace.py) | 遗留骨架／未来第 6 阶段迁移对象。第 6 阶段子步骤：调用沙箱构建任务初始状态并登记 manifest |
| [src/stages/task_mining/propose_tasks.py](src/stages/task_mining/propose_tasks.py) | 遗留骨架／未来第 6 阶段迁移对象。构建完整工作流任务并实际准备初始工作区；负责输入校验、工具与 agent 调用、产物保存和失败处理 |
| [src/stages/task_packaging/](src/stages/task_packaging/) | 第 7 阶段：将已有参考与验证器证据的候选任务打包并隔离公开与私有资源 |
| [src/stages/task_packaging/__init__.py](src/stages/task_packaging/__init__.py) | 声明 src/stages/task_packaging 包职责：第 7 阶段：将已有参考与验证器证据的候选任务打包并隔离公开与私有资源；当前不导出运行对象 |
| [src/stages/task_packaging/package_instance.py](src/stages/task_packaging/package_instance.py) | 确定性装配候选任务包，核对参考与验证器证据版本，隔离公开任务与私有评测资源 |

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
| [src/pipeline/stages.py](src/pipeline/stages.py) | 阶段依赖、输入输出和重试策略骨架；文件注释仍为旧 12 阶段编号，待按本文 9 阶段同步 |
| [src/pipeline/state.py](src/pipeline/state.py) | 管理尝试状态、依赖失效、重试和恢复范围 |
| [src/runtime/codex_runner.py](src/runtime/codex_runner.py) | 执行一次 Codex CLI 任务，管理超时和日志；成功返回最终 JSON 路径，失败抛出带日志位置的异常；支持可选输出校验回调 |
| [src/runtime/__init__.py](src/runtime/__init__.py) | 空的 runtime 包入口 |
| [src/sandbox/__init__.py](src/sandbox/__init__.py) | 声明 src/sandbox 包职责：环境构建、初始工作区、隔离执行及预算；当前不导出运行对象 |
| [src/sandbox/builder.py](src/sandbox/builder.py) | 构建可复现的数据源环境和必要的任务专用环境 |
| [src/sandbox/resources.py](src/sandbox/resources.py) | 将时间、算力、网络和访问策略转换为后端执行限制 |
| [src/sandbox/runner.py](src/sandbox/runner.py) | 在指定隔离上下文中执行受限命令并采集运行证据 |
| [src/sandbox/workspace.py](src/sandbox/workspace.py) | 准备任务材料，固定初始工作区，并创建隔离恢复副本 |
| [src/storage/__init__.py](src/storage/__init__.py) | 声明 src/storage 包职责：工件存储及版本化执行、依赖索引；当前不导出运行对象 |
| [src/storage/artifacts.py](src/storage/artifacts.py) | 存取版本化工件并区分公开资源和内部参考证据 |
| [src/storage/registry.py](src/storage/registry.py) | 持久化 source、task revision、attempt 和工件依赖索引 |

</details>

<details>
<summary>configs：四个配置文件</summary>

| 文件／文件夹 | 作用 |
|---|---|
| [configs/_shared/budgets.yaml](configs/_shared/budgets.yaml) | 共享 CPU 实验资源预算 |
| [configs/_shared/models.yaml](configs/_shared/models.yaml) | 工厂 agent 与被评测模型、harness 设置的空配置占位 |
| [configs/_shared/pipeline.yaml](configs/_shared/pipeline.yaml) | 数据源选择、启用阶段和执行策略的空配置占位 |
| [configs/osqp/repo_discovery.yaml](configs/osqp/repo_discovery.yaml) | DiscoverySpec 0.2 示例：venue、整数发表年份列表、主题、可选 seeds 和候选上限 |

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
| [schemas/reference_reproduction/reference_result.schema.json](schemas/reference_reproduction/reference_result.schema.json) | [outputs/reference_result/](outputs/reference_result/); [outputs/reference_result/.gitkeep](outputs/reference_result/.gitkeep) | 遗留骨架／未来第 6 阶段迁移对象。ReferenceResult 输出目录：任务成功解及私有回放证据 |
| `schemas/repo_discovery/discovery_spec.schema.json` | 输入配置，无 agent 输出目录 | `DiscoverySpec` 0.2 输入格式 |
| `schemas/repo_discovery/repo_discovery_search.schema.json` | Search 输出；尚无单独输出目录 | `RepoDiscoverySearchResult` 0.1 初步线索 |
| `schemas/repo_discovery/repo_assessment.schema.json` | Stage 输出；尚无单独输出目录 | `RepoAssessment` 0.2 策略判断 |
| `schemas/repo_discovery/repo_discovery_analysis.schema.json` | Agent 分析输出；尚无单独的输出目录 | `RepoDiscoveryAnalysis` schema 导出；agent 分析由 stage 汇入 manifest |
| `schemas/repo_discovery/repo_manifest.schema.json` | [outputs/repo_manifest/](outputs/repo_manifest/); [outputs/repo_manifest/.gitkeep](outputs/repo_manifest/.gitkeep) | `RepoManifest`：固定仓库身份、分析和来源证据；analysis 已包含结构化论文身份、关系及证据 |
| [schemas/reproducibility_analysis/reproduction_plan.schema.json](schemas/reproducibility_analysis/reproduction_plan.schema.json) | [outputs/reproduction_plan/](outputs/reproduction_plan/); [outputs/reproduction_plan/.gitkeep](outputs/reproduction_plan/.gitkeep) | ReproductionPlan 输出目录：选定实验、命令、指标和资源假设 |
| [schemas/candidate_rollouts/rollout_result.schema.json](schemas/candidate_rollouts/rollout_result.schema.json) | [outputs/rollout_result/](outputs/rollout_result/); [outputs/rollout_result/.gitkeep](outputs/rollout_result/.gitkeep) | RolloutResult 输出目录：一次候选执行的工件、评分、失败情况和成本 |
| [schemas/repo_env_building/source_baseline_result.schema.json](schemas/repo_env_building/source_baseline_result.schema.json) | [outputs/source_baseline_result/](outputs/source_baseline_result/); [outputs/source_baseline_result/.gitkeep](outputs/source_baseline_result/.gitkeep) | SourceBaselineResult 输出目录：原始实验结果与科学验收证据 |
| [schemas/quality_suitability_triage/suitability_report.schema.json](schemas/quality_suitability_triage/suitability_report.schema.json) | [outputs/suitability_report/](outputs/suitability_report/); [outputs/suitability_report/.gitkeep](outputs/suitability_report/.gitkeep) | SuitabilityReport 输出目录：分开记录科研质量与 ALE 适用性评估 |
| [schemas/task_mining/task_spec.schema.json](schemas/task_mining/task_spec.schema.json) | [outputs/task_spec/](outputs/task_spec/); [outputs/task_spec/.gitkeep](outputs/task_spec/.gitkeep) | 遗留骨架／未来第 6 阶段迁移对象。TaskSpec 输出目录：任务目标、公开输入、交付要求和验收标准 |
| [schemas/task_mining/task_workspace_manifest.schema.json](schemas/task_mining/task_workspace_manifest.schema.json) | [outputs/task_workspace_manifest/](outputs/task_workspace_manifest/); [outputs/task_workspace_manifest/.gitkeep](outputs/task_workspace_manifest/.gitkeep) | 遗留骨架／未来第 6 阶段迁移对象。TaskWorkspaceManifest 输出目录：工作区准备、实际环境、初始状态和恢复方法 |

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

目标阶段边界以本 README 的阶段表为准；[src/README.md](src/README.md)、其他文档和源码 docstring 可能保留历史编号，不属于本次 README 同步范围。本文实现清单属于历史记录，未对当前分支重新审计。Discovery 包入口显式导出公共 contract 类型，无执行副作用；已有示例配置、loader 和聚焦测试，其余配置与任务示例仍为占位。

## 拟议生产流程

```mermaid
flowchart TD
    A["仓库发现与论文关联"] --> B["许可准入"]
    B --> C["质量与适用性初筛"]
    C --> D["可复现性分析"]
    D --> E["环境构建与原始 baseline"]
    E --> F["长时程任务与验证器联合构建"]
    F --> G["任务打包"]
    G --> H["候选 agent rollout"]
    H --> I["难度与质量筛选"]
```

目标流程共有 **9 个生产阶段**。**第 6 阶段联合构造长时程任务、公开提交接口、初始工作区与可执行 verifier。** 任务设计与验证器设计在同一阶段内迭代，根据共同确定的接口和实测评测行为定稿公开 prompt。第 7 阶段打包已验收的任务／verifier 版本，第 8 阶段执行 candidate rollout，第 9 阶段进行难度与质量筛选。

## Agent workflow 与强类型 contracts

规模化的瓶颈并不只是如何更快地阅读论文，而是如何将异构科研资源稳定地编译成 agent 环境。因此，ALE-factory 应被设计为一个**多阶段编译系统**，而不是让单个“大 agent”拿到仓库 URL 后一路自由发挥，直到输出一条 ALE 任务。

目标流程包含 **9 个职责明确的生产阶段**：

| 阶段 | 核心职责 | 计划中的强类型输出／证据 |
|---|---|---|
| **1. 仓库发现与论文关联** | 搜索并固定仓库和论文，核验关联、范围及前置条件 | `RepoManifest`、`RepoAssessment` |
| **2. 许可准入** | 对全部必需资源执行使用与再分发许可策略 | `LicenseDecision` |
| **3. 质量与适用性初筛** | 分开评估科研质量与下游任务生产适用性 | `SuitabilityReport` |
| **4. 可复现性分析** | 确定一个完整、可复现的科学工作流，明确 milestone／sequence 依赖、范围、预期结果与证据缺口 | `ReproductionPlan` |
| **5. 环境构建与原始 baseline** | 按 repo 构建独立环境并执行原始工作流，保存成功的 milestone sequences、产物、状态及实际结果 | `EnvironmentManifest`、`SourceBaselineResult` 及现有执行记录 |
| **6. 长时程任务与验证器联合构建（Long-Horizon Task and Verifier Construction）** | 联合构造完整工作流任务、求解前工作区、公开提交接口和经过审计的结果验证器；选择已有公开／隐藏 cases，复用适用的第 5 阶段参考，并同步修订 prompt 与评测 | `TaskSpec` / `TaskGraph`、`TaskWorkspaceManifest`、`VerifierSpec`、用例划分、构建来源链、私有参考证据和验证器审计结果 |
| **7. 任务打包** | 将已验收的公开任务／初始工作区及私有评测资源固定为版本化候选包 | `ALEInstance` |
| **8. 候选 agent rollout** | 从同一固定初始状态执行独立的被评测 agent 尝试，记录端到端结果、预算与失败 | `RolloutResult[]` |
| **9. 难度与质量筛选** | 依据有效 rollout 及 verifier／reference 证据，接受、修改或拒绝具体任务版本 | `DifficultyReport` |

上述输出名称描述**计划中的逻辑职责**。本次 README 更新不迁移对应源码模块，也不修改现有 schema 版本。

### 仓库发现：search、analysis 与 stage 组装

第 1 阶段负责候选搜索、固定仓库版本、识别论文，以及核验选定论文版本与仓库实现的关联。`PaperIdentity` 已记录标题、DOI／arXiv、URL、版本、作者、venue 和年份；`CandidatePaper` 保存身份状态、范围匹配及 `RepoPaperRelation`，分别表达实现范围、来源和核验状态。这些对象及证据已通过 `RepoManifest.analysis.paper_hints` 保存，未知与冲突保持明确。

Contracts 区分 search、analysis 与 stage 组装职责。`RepoDiscoverySearchResult` 包含仓库 README、许可文件及论文元数据页面提供的初步线索；`RepoDiscoveryAnalysis` 在固定快照上分析并重新核验 search 声明。`RepoManifest` 组合分析、确定性仓库身份、采集信息和 `DiscoverySpec` 快照；`RepoAssessment` 保存仓库／workflow 检查与绑定策略的决定。Agent／stage 调度和业务语义判断逻辑仍待实现。

`repo_discovery_search` 与 `repo_discovery_analysis` 是第 1 阶段内部的两个子步骤，生产流程仍为 9 个阶段。两次 agent 调用之间，由调用方核验仓库身份、去重并准备固定快照。Search 结果为 analysis 提供线索，不能直接证明另一 commit 上的事实。

已知论文信息和关联证据通过 `RepoManifest` 交给许可准入、质量初筛和可复现性分析。未知或冲突的关联保留在 discovery 的证据与待核验事项中，不再交给已删除的阶段。Discovery 不授予许可准入，不证明科研质量或运行成功；第 2 阶段核验相关论文、代码、数据、权重等资源，第 3 阶段评估质量与适用性，第 4 阶段选择并规划科学复现目标。

### 确定性程序优先，仅在需要判断时使用 agent

凡是能够确定性完成的操作，都应实现为 parser、规则或可执行检查。仓库元数据、commit SHA、许可文件、依赖文件、测试、Dockerfile、论文标识符、checksum 和 benchmark 输出，不应由语言模型反复重新解释。

agent 更适合承担不可避免的语义判断：

- 判断仓库和论文的实际贡献；
- 区分官方实现、作者实现和第三方复现；
- 将科研质量与 ALE 适用性分开；
- 选择有意义的复现目标；
- 挖掘真实的任务边界与任务图；
- 明确完整工作流任务的边界、起始材料与交付要求；
- 诊断参考执行或候选执行失败的原因；
- 为领域专用科学结果设计验证逻辑。

这种分工能够降低成本与方差，并使 agent 的判断过程可以审计。

### 阶段间 contract

每个阶段只接收已通过验证的强类型产物，并输出新的强类型产物。各 agent 通过 contracts 通信，而不是互相传递无结构总结。阶段读取所有必需的上游产物，不限于前一阶段的输出。

第 4 阶段的 `ReproductionPlan` 与第 5 阶段的环境、原始 baseline 证据，共同输入第 6 阶段，用于构建原生完整工作流任务。每个候选任务先实际构建为 `TaskWorkspaceManifest`，再执行任务专属可行性回放。留出 cases 来自原仓库已有数据集或实例。可复用适用的第 5 阶段参考结果；仅在所选 cases 或起始状态未被覆盖时补充参考运行。第 6 阶段先共同确定公开输入／输出和提交约定，再编写最终 prompt。参考解验收、验证器审计与打包使用同一版本的任务定义与初始工作区。第 7 阶段将已验证资源装配为 `ALEInstance`，第 8 阶段消费该任务包，第 9 阶段结合相同版本的任务包、参考证据与 rollout 结果质检；其余产物依赖见上面的阶段表。

以下 schema 布局保留历史模块名称，尚未迁移为 9 阶段目标结构。`task_mining/`、`reference_reproduction/` 与 `verifier_building/` 保留遗留名称，其逻辑职责现归联合构造的第 6 阶段。本次 README 更新不修改 schema 名称或版本；最后的遗留 `paper_linking/` 已废弃，不计入生产阶段：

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

准入分为三个粒度：**母 repo、选定实验或工作流、生成后的具体任务版本**。第 1、4、9 阶段分别承担初筛、可行性规划和最终难度准入；第 2 阶段负责许可准入，第 5 阶段提供原始执行证据，第 6 阶段联合构造任务、提交接口、参考材料与经过审计的 verifier，第 7 阶段固定候选包，再由第 8 阶段执行 rollouts。失败只阻断受影响的对象及其依赖下游，其他可用实验和同源任务可以独立推进。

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
| 已证明可解 | 选定工作流有通过验证的 baseline 或修复结果，构建后的任务有适用于其初始状态、科学要求和执行限制的参考证据。边界未改变的原生任务可复用适用的第 5 阶段证据；能力或要求改变时，由第 6 阶段获取任务专属证据。 | 原始失败／修复证据、`SourceBaselineResult`、初始状态来源，以及需要时的任务专属参考证据。 |
| 实质工作与难度达标 | 原生完整工作流任务包含有意义的专家工作，并达到指定目标 agent 下配置的难度区间。 | 公开工作区与捷径检查；所需理解、实现和调试步骤；有效 rollout 数、成功次数、失败诊断与成本。 |

物理、化学、生物仍属于可接收领域：数值模拟、对给定实验数据的计算分析可以符合条件；必须重新合成材料或培养细胞才能完成的目标不符合第一版策略。按选定执行路径筛选，不按学科名称排除。

GPU 限制针对实验执行与评测；工厂或候选 agent 的模型推理使用单独预算。必要资源可以一次性预置，但必须记录获取方式、权限、大小和准备成本，不能漏算每次 rollout 隐含的准备开销。需要 GPU 训练的 repo 可以派生 CPU 推理或算法实验任务，前提是该目标独立满足准入要求。记录实际复现的结论、配置和规模；缩小规模后重新核验结果，交付时明确范围，不能称为完整复现原始训练实验。

资源上限由版本化预算配置管理。`configs/_shared/budgets.yaml` 提供共享 CPU 实验预算，各论文的专用预算位于对应目录。按实际实验设定上限。

#### 各阶段职责与必须收集的核验信息

| 阶段／产物 | 必须收集或读取的信息 | Gate 决定与后续交接 |
|---|---|---|
| 1. `repo_discovery`／`RepoManifest` + `RepoAssessment` | 仓库身份与固定 commit；论文标识、版本、venue／年份、补充材料和实现关联证据；相关 README、代码、依赖和许可文件；可用工作流；文档声明的 CPU/GPU、实体实验、数据、服务和平台要求及逐项来源证据。 | 在证据支持的最小粒度排除明确不兼容的候选；未知项保留到后续核验。这里只完成静态初筛，不证明已运行成功，也不授予许可准入。 |
| 2. `license_gate`／`LicenseDecision` | 相关资源清单、逐资源许可条款、预期使用／分发方式和未解决权限。 | 执行强制许可策略；后续新增或替换资源需要回到此 gate 核验，必需权限未解决时阻止使用。 |
| 3. `quality_suitability_triage`／`SuitabilityReport` | 仓库与论文证据、方法清晰度、工作流相关性、预计可验证性，以及明显的可行性或成本风险。 | 分开评估科研质量和生产适用性；未确定的运行要求交给第 4 阶段，论文声誉不能代替实测难度。 |
| 4. `reproducibility_analysis`／`ReproductionPlan` | 选定实验／工作流 ID 与精确目标；论文到代码的对应关系；可能的任务类型；必要数据与依赖；有序命令；预期输出、指标与容差；种子；资源估计；已知故障与修复假设；待验证项目。 | 判断是否存在策略内可执行方案、是否进入修复调查，或是否存在已确认阻碍；为第 5 阶段列出具体检查。资源估计和 README 声明在执行验证前仍属未证实信息。 |
| 5. `repo_env_building`／`EnvironmentManifest` + `SourceBaselineResult` | 第 4 阶段方案与待验证项；实际 CPU-only 安装、输入访问、reset／smoke 结果、有界原始实验执行、科学指标、资源测量以及失败／修复日志。 | 用实测确认或推翻可行性判断；安装成功或 smoke test 通过不能代替科学复现。失败的数据源可进入下文的有界修复路径。 |
| 6. 长时程任务与验证器联合构建／`TaskSpec`、`TaskGraph`、`TaskWorkspaceManifest`、`VerifierSpec`、私有参考与审计证据 | 选定工作流与 DAG、求解前状态、适用 baseline 或任务专属回放、已有公开／隐藏 cases、科学目标、公开提交约定、私有比较规则、可重复性及有效替代实现。 | 联合建立可解性与可执行验证；先确定公开接口，再定稿 prompt。核验 hidden case 参考，运行已知正确及有意义的故障对照，同步修订任务／接口／verifier；向打包交付相互匹配的任务、工作区、验证器与证据。 |
| 7. `task_packaging`／`ALEInstance` | 已验收任务定义、初始工作区、环境、参考结果、verifier、资源边界及匹配版本。 | 装配并固定可执行候选任务包；最终难度与质量准入保持待定。 |
| 8. `candidate_rollouts`／`RolloutResult[]` | 第 7 阶段的 `ALEInstance` 及固定任务／工作区／环境／验证器版本；模型与 harness 配置、工具／网络策略、试验种子与预算、结果、日志、成本和失败类别。 | 产生有效实测观察；区分基础设施／验证器故障与有效 candidate 失败，保留无效尝试用于诊断与成本统计。 |
| 9. `difficulty_quality_filtering`／`DifficultyReport` | 实际评测的任务包版本、当前准入决定、原始／任务参考证据、verifier 状态、全部 rollout 结果、有效试验数、成功率、失败诊断、成本与准入策略。 | 依据匹配的任务包与 rollout 证据，接受、要求修订／重验、调整难度池或拒绝当前任务版本。 |

`DifficultyReport` 是第 9 阶段的输出，发生在任务生成和第 8 阶段 rollout 之后。Discovery、初筛或可复现性分析中的难度判断都只是预估；计算开销大、母 repo 复杂，不能直接证明 agent task 困难。

#### 复现与修复任务需要不同的证据

| 任务类型 | 允许的初始状态 | 发布前必须具备的证据 |
|---|---|---|
| 原生完整工作流任务 | 可重复的求解前工作区提供足够信息，使 agent 完成选定工作流且无法直接取得答案。 | 任务边界未改变时可复用适用的第 5 阶段 baseline 证据；移除必要能力或改变求解要求时，由第 6 阶段补充任务专属可行性证据。第 6 阶段同时依据相同的公开任务与提交接口构建并审计 verifier。 |
| 修复／诊断（Repair / Diagnose） | 选定初始实现、配置、依赖集成或环境可以存在故障。 | 可重复的初始失败、独立明确的预期行为、已验证的修复，以及能区分损坏和修复状态的 verifier。候选得到损坏状态，修复方案作为私有参考证据保留。 |
| 实验性扩展／分布变化／求解器迁移 | 第一版生产策略暂缓纳入。 | 必须先通过独立执行和适当证据建立新的科学 ground truth，才能考虑准入。 |

对于天然损坏的数据源，第 4 阶段记录故障假设和有界修复计划，第 5 阶段保留原始失败并验证修复后的 baseline；第 6 阶段再从已记录的损坏快照构建完整工作流修复任务，并从同一快照出发，在任务限制内成功回放修复。agent 环境本身仍须能够启动，并提供尝试修复所需工具。若始终无法证明存在有效结果，应保留待验证或拒绝，不能把未解决的故障直接发布成难题。

#### 分开保存事实、策略与决定

下表描述全流程所需的信息。Discovery 已实现其中部分模型字段；其他阶段的完整记录、策略计算与语义校验仍待实现，不代表新增顶层 stage。

| 信息 | 计划内容 |
|---|---|
| 判断对象与溯源 | `source_id`、固定 commit、`experiment_id` 或工作流 ID，以及适用时的 `task_id`、`task_revision`；`scope = repo / experiment / task`。 |
| 观察事实 | `requires_gpu`、`requires_physical_experiment`、`requires_login_at_runtime`、`requires_live_service_at_runtime`、环境／数据要求，以及估计或实测资源用量。Discovery 需求标志支持 `true / false / null`，其中 `null` 表示未知；README 没写限制，不能据此填成 `false`。 |
| 证据 | 仓库路径／URL 与版本、论文位置、工件／日志／测量引用及采集时间。Discovery 使用 `observed / declared / inferred` 标记证据依据；`observed` 表示直接观察材料，不等于实验运行成功。实测证据由后续执行产物承载，涉及判断时保留未决假设及适用的置信度。 |
| 应用策略 | 策略 ID／版本、允许执行配置、资源上限、必查项和目标 agent 难度档；策略变化不修改已观察的数据源事实。 |
| 检查与决定 | 当前 `ProbeResult.status` 为 `pass / fail / unknown / not_applicable`；`WorkflowAssessment.decision` 与 `RepoAssessment.decision` 为 `proceed / reject / needs_review`，绑定理由、证据与策略。第 9 阶段最终任务决定由其独立 contract 定义。 |
| 后续动作 | 缺失证据、下一项检查及负责阶段，或范围明确的修改／修复请求。 |
| 证据有效版本 | 上游产物及环境／验证器版本；输入变化后使受影响的决定与下游证据失效。 |

`pass` 表示一个检查项通过；`proceed` 表示按当前策略可进入后续步骤，均不代表最终发布获准。`unknown` 与 `needs_review` 保留待核验事项，不能满足强制 gate。`reject` 在当前策略下阻断指定对象及其依赖产物，并保留理由。本文其他位置的 `needs_validation` 是后续流程的概念性待核验状态，不是当前 discovery contract 的有效枚举值。

一个任务未达到当前难度区间，不必否定整个母 repo；可以修改任务或转入另一个已配置的任务池，其他实验与任务仍独立判断。

### 原始 baseline 与任务参考证据

原始复现与任务构建保留不同的执行证据：

| 记录 | 证明内容 | 复用边界 |
|---|---|---|
| 第 5 阶段 `SourceBaselineResult` 及执行记录 | 选定原始工作流能运行并满足科学成功条件 | 同一数据源版本、工作流、数据及各 repo 环境；只有仍覆盖原生任务的起始状态与要求时才能复用 |
| 第 6 阶段私有构建／参考证据（遗留 `ReferenceResult` 骨架） | 从构建后的初始状态进行任务专属重建、修复或回放，证明可行性 | 一个任务版本、初始工作区、环境及执行策略 |

第 5 阶段在安装和 smoke checks 后负责原始复现；仅通过 smoke check 不代表科学复现成功。第 6 阶段负责原生完整工作流任务的构建，包括必要的任务专属参考执行。选定工作流无需覆盖整篇论文，但任务必须保留该工作流的全部必要 milestones 和依赖。

任务边界未变时，原生任务可复用适用的第 5 阶段证据；若初始状态构建移除了必要能力或改变了求解要求，第 6 阶段必须补充可行性证据。需要时的任务专属参考回放，必须从候选 agent 将获得的同一初始状态开始。最终解在任务允许的工具、网络策略和资源限制内执行，不能依赖仅参考执行器可访问的资源。

参考执行证明存在一种有效解。第 6 阶段内部保留验证器构建与审计职责，并与任务／接口设计协同；回放成功本身不能证明 verifier 有效，也不是实测难度结论。

### 第 6 阶段：长时程任务与验证器联合构建

[早期 Stage 6 构建计划](docs/stage6_task_construction_plan.md)记录快照、用例划分和参考材料收集细节，其中旧的 Stage 6／7 分工尚未同步；合并后的职责以本 README 为准。Candidate 起点为移除选定留出数据的 Repo Discovery 原始 snapshot；Stage 5 成功 repo 单独作为私有参考材料。

**Long-Horizon Task and Verifier Construction** 统一编排任务设计、任务专属参考执行、公开提交接口设计及验证器构建／审计，保留不同 agent 的内部职责。

#### 目标与构建单位

第 6 阶段的主要产物是**每个选定完整工作流对应一个任务**，而不是每个 milestone 对应一道题。工作流是第 4–5 阶段选定并实际执行的、有边界的可复现目标，不要求涵盖整篇论文的所有实验或结论。任务图覆盖该工作流的**全部必要 milestones 和 sequences**，包括依赖分支、中间产物和最终科学交付物。

Milestone 通常是完整工作流任务的**内部节点**。单 milestone 练习可用于调试或课程研究，但不是主要 benchmark 单元，也不能代替端到端任务。

使用第 4 阶段的 milestone／sequence DAG 和第 5 阶段的实测执行记录作为来源证据。保留精确 ID、依赖边、关联 repo／环境、论文版本、输入、输出、执行产物和 checkpoint 来源链。不能把只完成规划或执行失败的 milestone 当成已成功复现。

#### 构建原生完整工作流任务

从已验证的原始工作流联合构造任务与 verifier：

1. 根据第 4 阶段计划与第 5 阶段成功执行证据，选择完整、符合准入条件的工作流及科学终点。
2. 从 Discovery 原始 snapshot 的独立副本准备求解前 candidate 工作区，整理已有公开／隐藏 cases，并私下保留成功参考实现。
3. 起草公开科学目标、必要要求与可观察交付物。原 repo 内的文件用途、代码对应关系和执行规划由 candidate 自行理解；不公开参考修复步骤与私有中间答案。
4. 联合确定公开提交接口和私有评测适配器：case 输入如何传给 candidate 实现、怎样调用、怎样收集输出。保留实现自由；固定入口或由 candidate 自选入口时，均须公开明确的入口定位约定。
5. 基于适用参考证据和有科学依据的比较规则构建 verifier。Hidden cases 保持在声明的输入域内；内部参考、评分权重及私有匹配容差留在评测侧。
6. 按共同确定的任务与提交规格定稿公开 prompt。公开必要的输出／API 要求和额外执行约束，不强制参考 milestone 顺序，也不提供逐文件资源导览。
7. 通过实际提交接口与 verifier 检查参考提交，复用适用的第 5 阶段证据，仅为未覆盖 cases 或接口行为补充必要运行。审计有意义的故障对照与有效替代行为；发现不一致时同步修订任务、接口、prompt 或 verifier。

记录初始状态来源、reset 方法、环境限制、公开／私有边界，以及与第 4–5 阶段证据的私有映射。科学要求或必要能力改变后，需要适用的任务专属可行性证据。同一构造循环内保留任务设计、参考执行和验证器构建的独立职责。

#### 已有数据集、测试用例与参考证据

第 6 阶段为声明的工作流选择并整理原仓库已有的 cases。数值计算与优化仓库通常已有多组数据集、问题规模、配置和测试，可直接提供初期验收覆盖，无需新增 case 生成流程。**同一个完整工作流任务可以包含多组已有 cases。** 公开任务必须说明要求的输入与行为；评测不能暗中增加超出任务范围的泛化要求。

1. 识别相关的已有数据集、基准实例、配置和测试，保留其来源引用及所需输入／输出接口。
2. 将所选 cases 映射到第 5 阶段执行记录与科学结果，复用适用的成功结果；未执行或失败的 case 不能仅因存在于仓库中就成为已验证的 ground truth。
3. 所选 case 的证据不足时，保留缺口，并在用于评分前按需补充参考执行。保存真实输出、日志、实测指标及相关科学检查，包括可行性、残差和目标值。
4. 将所选已有数据集或实例划分为 candidate 可见的开发用例和留出的 hidden tests。从 candidate 工作区与镜像中移除留出输入及其答案，由评测端保管这些材料、参考实现和结果。仅在评测时向提交的实现提供 hidden 输入；任务的访问策略应保持这一隔离。
5. 在第 6 阶段内评估所选 cases 与参考局限，定义断言、有依据的数值容差和评分策略，并审计实际 verifier。先定稿匹配的公开接口与 prompt，再由第 7 阶段将已验收评测资源与任务包一并固定。

整理已有 cases 不要求合成数值扰动、新建 case 生成器、刻意删减组件或注入故障。移除已生成答案、分离私有参考材料属于初始工作区准备。仅当适用的第 5 阶段证据不能证明所选起点可解时，才需补充任务专属回放。

第 6 阶段负责构建检查、必要的任务专属参考执行，以及**verifier 构建与审计**，交付相互匹配的任务／工作区／verifier 版本及支持证据。

#### 任务边界与保密

每个任务版本必须明确：

- 完整工作流 ID 及全部纳入的 milestone／sequence 图；
- 论文、repo、固定 commit、逐 repo 环境及数据引用；
- 精确求解前初始工作区、reset 方法、允许资源及工具／网络策略；
- 不泄露 oracle 答案的公开目标、交付物和约束；
- 私有原始或任务专属参考记录，以及预期科学结果；
- 所选原始数据集／cases、公开与隐藏划分、支持的输入域、参考来源及尚未解决的有效性局限；
- 任务构建来源链，以及工作区准备和用例选择的来源引用；
- 已知构建局限与尚未完成的可行性验证义务。

**同一工作流的任务和 cases 必须归入同一数据划分**，其原始数据集和参考输出一并归组，防止参考 patch、checkpoint 输出和近重复答案跨训练集与评测集泄漏。

#### 提交接口、prompt 与 verifier 联合构造

第 6 阶段将任务规格、初始状态 manifest、可执行 verifier 及其 `VerifierSpec`、公开／隐藏用例划分、私有参考材料和审计证据作为一个匹配版本交付。内部角色共同负责：

- 公开提交约定：支持的输入域、调用或产物提交方式、输出 schema；
- 私有评测适配器、科学结果检查及有效的 hidden case 参考；
- 有依据的容差、可重复性及部分得分／完整通过策略；
- 已知正确提交、有意义的故障对照、防捷径检查及有效替代实现；
- 在任务要求、接口与评分行为不一致时，定向修订并重新定稿 prompt。

公开接口必须在最终 prompt 之前确定。Candidate 在预算内自行阅读 repo、理解文件用途、规划、调试与重复尝试；公开提交规则只提供评测所必需的约定，保留实现自由。

[Hidden test 验收与 verifier 审计](#hidden-test-验收与-verifier-审计)规定比较与审计要求。第 7 阶段接收相互匹配的任务／工作区／verifier 版本及公开／私有材料，执行打包。

原始 baseline 或参考回放证明存在一种有效解；verifier 审计证明声明的结果能够被可靠检查。经验难度由第 8–9 阶段测量。

### Sequential milestone 挖掘与逐步复现

**设计状态：** 以下描述 9 阶段目标架构中的职责，不代表第 6 阶段代码迁移或轨迹导出已经实现。原始执行证据来自第 4–5 阶段；任务构建和必要的任务专属回放归第 6 阶段。

#### 从科学结论反向挖掘依赖

仓库发现、质量初筛与可复现性分析共同选择一个边界明确的科学结论，反向追踪建立该结论所需的证据；第 6 阶段将已验证的完整原始工作流构建为原生完整工作流任务，保留全部必要 milestone 依赖。例如：

| Milestone | 必须产出的内容 | 依赖与验收证据 |
|---|---|---|
| M1：定义实验 | 处理后的输入、数学形式和固定评测协议 | 核验维度、假设、数据划分及输入来源 |
| M2：实现方法 | 可执行算法或修复后的组件 | 消费 M1 的输入，满足其规格与科学不变量 |
| M3：复现主要实验 | 实际计算的指标、结果表格和执行记录 | 按 M1 的协议运行 M2 的真实实现 |
| M4：建立选定结论 | baseline／消融对比及有证据支持的结论 | 从已记录实验得出比较结果，并执行必要对照 |

优先保留真实的前后产物依赖。无关任务的堆叠，或更长的下载与现成脚本执行序列，并不足以形成目标难度。存在真实分支时保留 DAG，按依赖顺序执行，不强行串行化独立实验。终点是选定结论，不要求覆盖整篇论文所有主张。若实际证据不支持该结论，应修订目标或拒绝，不能为了“复现成功”制造一致结果。

一个端到端父任务 `TaskSpec` 持有 milestone 图和最终交付目标；milestones 是任务内部工作单元，不自动拆成独立 benchmark 题目。可另外派生从明确提供的前序 checkpoint 开始的课程任务，每个练习拥有自己的任务身份、初始工作区和评测条件。公开说明写清目标、必要交付物与相关约束；工厂内部的详细求解计划和私有中间答案不随之公开。

#### 按顺序复现，再验证完整执行

第 5 阶段按计划中的 milestones 执行原始工作流，建立 `SourceBaselineResult`；第 6 阶段对起点或要求未被原始证据覆盖的原生任务执行任务专属重建／回放。原始 baseline 成功不能直接证明被移除或改变的组件可恢复。

1. 从固定任务工作区和环境开始，每个 milestone 执行前核对声明的输入与验收条件。
2. 使用前序步骤实际产生且已验证的产物执行当前步骤，保存命令、patch、观察、输出、输入／输出工件引用、种子、检查结果、耗时和资源使用。
3. checkpoint 必须绑定来源任务版本、环境、前序产物版本和验证状态。构造时可从兼容 checkpoint 局部重试，记录失败尝试、额外提示、人工修复和仅参考执行器可见的信息。
4. 上游产物或规则改变后，使受影响的下游 checkpoints 与结果失效，重新执行这些后继步骤再复用整条链。
5. 最后一个 milestone 完成后，从原始初始状态按任务允许的工具与执行资源回放完整解，重新生成中间产物，不向回放导入私有参考 checkpoint。第 6 阶段使用最终验证器审计这份证据，失败则退回相应的内部构造角色修复。

整题使用累计执行预算；到达 milestone 不重置已配置的时间、token 或工具调用上限。参考解搜索与构造成本、最终回放成本、候选 rollout 成本分别记录。第 6 阶段内的参考执行利用 milestone 观察与构建检查推进，验证器构建则依据共同确定的公开约定建立可执行评分检查、容差和整题验收策略。完整通过要求满足已声明的必需交付物、科学约束和最终结果标准，不能用较高的 milestone 平均分代替；满足这些要求的替代实现与执行顺序应被接受。

#### 区分 reference workflow 与 agent trajectory

逐步构造会得到有价值的 **reference workflow**，包括 checkpoints 和修复历史。可以把各段日志合并为带索引的构造记录，但这不自动构成一次成功的自主 rollout。

合并后的执行记录必须保证边界状态兼容、前序产物真实且所有干预可追溯。脚本回放可以证明解能执行，但不能证明 agent 自己找到了该解。导出 agent 训练轨迹还要求真实的 prompts、observations、actions 与上下文交接，且只使用声明的信息和工具策略。不能伪造衔接，也不能静默删除 oracle 提示。无法确认这些条件时，保留各段作为参考证据，或重新运行一次完整 agent rollout；有辅助的课程轨迹单独标记。

#### 低成本初筛与整题难度校准

参考解与验证器验收并完成第 7 阶段打包后，第 8–9 阶段采用两层评估：

- **Milestone probes：** 明确提供的起始 checkpoint、提示和小预算，定位理解、实现与集成难点。这是初筛或课程测量；局部失败或短预算超时不能代表端到端难度。
- **完整 rollouts：** 对有潜力的父任务，从干净初始状态按固定且充足的总预算重复评测。记录模型及版本、harness、推理强度、上下文／工具策略、有效试验数、完整通过率、部分得分、milestone 进展、失败原因与成本。过程中不补发参考 checkpoint。

不能将各 milestone 的局部通过率相乘，充当整题通过率：错误、恢复与上下文会沿链累积。输入或验证器故障与有效的 agent 失败分开诊断。依赖深度和运行时间可以作为描述信息，但都不能证明达到 ALE 难度；若与 ALE 评测比较，必须注明 benchmark 版本、任务范围和使用的预算。

#### 在现有 contracts 中传递 milestone 证据

以下是已有记录的计划扩展，不代表新增 schema 实现，也不新增生产阶段。

| 现有记录 | 需要承载的 milestone 信息 |
|---|---|
| `ReproductionPlan` | 选定结论、论文证据、milestone ID 与依赖、输入输出、验收条件、可行性缺口和预计累计预算 |
| `SourceBaselineResult` | 原始 milestone 执行证据、中间产物、验证状态和实测成本 |
| `TaskSpec` / `TaskGraph` + `TaskWorkspaceManifest` | 父任务及 milestone 归属、任务内的依赖、公开可见范围、固定起点／reset 策略和单独声明的课程 checkpoint |
| `ReferenceResult` | 各 milestone 的尝试与 checkpoint 来源链、干预记录、完整回放证据，以及 reference workflow／真实 agent rollout 的类型区别 |
| `VerifierSpec` | 逐步检查、跨步骤一致性、最终结果条件，以及分开的部分得分／完整通过规则 |
| `RolloutResult` / `DifficultyReport` | probe／完整运行模式、提供的辅助、配置及总预算、milestone 进展、端到端结果、失败诊断与成本 |
| `ALEInstance` | 待评测的候选父任务、milestone 图、匹配的验证器与证据版本，以及分离的公开输入、私有参考证据和标记清楚的可选课程／轨迹导出 |

第 7 阶段将整题作为一个评测单元打包。参考 checkpoints 默认私有，只有单独的课程练习可明确公开前序 checkpoint。同一工作流的任务、cases 和课程练习应分配到同一数据划分，避免训练中的 checkpoint 或中间答案泄漏到对应评测任务。

### 实际构建任务工作区

第 6 阶段负责为每个原生完整工作流任务确定性地构建求解前工作区。遗留 `src/stages/task_mining/build_task_workspace.py`、`src/sandbox/workspace.py` 和 `builder.py` 是现有骨架／未来迁移对象，不代表新的第 6 阶段已经实现。构建 agent 明确初始状态要求与公开／私有资源边界，阶段程序应用这些操作、检查构建完整性并输出 `TaskWorkspaceManifest`。这是内部构建操作，不新增生产阶段。

该 manifest 记录任务 ID 与版本、原始数据源和环境引用、工作区准备与用例选择、实际任务环境、固定的初始工作区、公开资源清单和恢复方法。被扣留的参考资源保存在评测端，不进入候选 agent 的工作区或镜像。

第一版生产策略暂缓求解器迁移和实验性扩展。任何已准入任务若改变必要依赖，均需单独验证环境并提供任务专属可行性证据。每次 rollout 从同一初始状态开始，参考复现成功后的工作区不能成为候选 agent 的起点。第 7 阶段打包直接引用参考复现已验证的初始工作区与环境；第 8 阶段每次 rollout 都从包内固定起点恢复，第 9 阶段的质检决定绑定实际评测的同一任务包版本。

### Schema 的唯一权威定义

| 位置 | 计划职责 |
|---|---|
| `src/contracts/models/` | 数据模型的权威定义，按阶段模块及 `repo_discovery/` 子包组织 |
| `schemas/<stage>/*.schema.json` | 按生产阶段分组、从上述模型生成的交换格式 |
| `src/contracts/models/common.py` | 跨阶段公共类型骨架；本阶段公共定义在 `repo_discovery/common.py` |
| `src/contracts/validation/` | 跨字段、跨产物的一致性校验 |
| `src/contracts/models/repo_discovery/run.py` | 在阶段包内部维护 discovery 模型到文件名的映射和 schema 导出逻辑 |
| `src/contracts/models/cli.py` | 维护阶段导出器注册表，一键导出所有已注册阶段的 schema |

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
| 第 6 阶段 | 每个选定完整工作流产生相互匹配的任务、公开提交接口、初始工作区、已审计 verifier、已有公开／留出 cases 与私有参考证据 |
| 第 7–9 阶段 | 每个已验收的任务／verifier 版本独立经过打包、rollout 和最终筛选 |
| 第 8 阶段内部 | 每个目标 agent 配置下的各次 rollout |

执行记录必须包含 `source_id`、`task_id`（数据源阶段可为空）、`task_revision`、`stage_name`、`attempt_id`，以及输入产物版本和相关配置。rollout 记录还需要绑定被评测模型和 harness。具体的强类型执行记录模型仍待实现。

持久化产物依赖关系，使一个任务失败时仅阻断其下游，同源的其他任务和已成功的数据源准备工作仍可复用。任务、环境或验证器改变后，使受影响的参考结果、评测或打包证据失效，并从最早受影响的阶段恢复。第 7 阶段依据当前版本的参考与验证器证据打包；第 9 阶段结合该任务包版本及匹配的 rollout 证据决定最终准入。任务内容变化后，需要重新打包并评测。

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

第 6 阶段的可信参考复现器可以在寻找解时使用更强模型、更长上下文、更多工具、网络访问和人工 fallback，但须记录全部干预，最终解必须在任务声明的限制内执行。它的目标是证明任务可解，并生成参考输出、指标、日志和一份成功 patch。

验证器不能要求：

```text
candidate_patch == reference_patch
```

第 6 阶段内构建并审计 verifier，通过公开提交接口执行 candidate，检查测试、科学不变量、数值指标、交付产物、隐藏输入、资源约束和多次运行统计。当多种实现满足同一个可观测 contract 时，验证器必须接受它们。

### 经验难度校准

难度应针对指定目标 agent 实测，而不是根据论文声誉或代码规模推测。对于每条候选任务，工厂需要记录模型、harness、工具策略、rollout 次数、成功次数、失败类别和执行成本。

第 9 阶段按[分阶段准入要求](#准入策略与分阶段核验证据)核验当前任务版本。成功率分母使用有效候选评测；基础设施中断和验证器错误需要诊断并补跑，不能算作任务困难的证据。报告保留总尝试数、有效数、无效数及各自成本；在健康且配置正确的环境中，由候选解导致的超时可以属于有效失败。准入前必须有足够的有效试验满足配置策略。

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

第 7 阶段在 rollout 和最终质检准入前生成可执行候选任务包，公开任务资源与私有真值保持分离：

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
  instruction: "<full-workflow-task>"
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

Rollout 统计和最终 `DifficultyReport` 在第 8–9 阶段生成，并关联到这个固定任务包版本，不作为第 7 阶段打包的前置输入。任务包在通过适用的质量与难度策略前保持候选状态。

provenance 是强制字段，因为数据发现规则、prompt、模型、环境构建器、任务挖掘器和验证器的变化，都可能改变数据质量。

### 开发策略

先选一组人工挑选的 repository–paper pair 和一个原生完整工作流任务，复用原仓库已有 cases 并留出一部分用于评测，端到端实现 contracts、原始 baseline、任务工作区、参考解回放、验证器、任务打包、候选 rollout 和质检。随后扩展到约 20–30 组高质量资源作为 development set，验证阶段校验、失败路径、重试和恢复。只有工厂稳定后，才扩展到数百或数千个项目。在下游 contracts 尚不可靠时就收集巨量仓库，只会形成原料库存，而不是可用的 ALE 数据。

保留 `agents/`、`stages/`、`contracts/models/`、`contracts/validation/`、`runtime/` 和 `integrations/` 的职责分工。当前沿用 `src/` 包布局，已有 `requirement.lock`、discovery 示例配置与 loader；`.gitignore` 已排除根目录虚拟环境和 Python 缓存。增加 `pyproject.toml`、按需迁移包布局和排除生成的运行产物仍属后续工作。

因此，该项目的三个核心研究问题是：

1. **Workflow：** 如何将科研资源编译为可执行的 agent 任务？
2. **Contracts：** 专用 agent 如何可靠协作、从失败中恢复并保持可审计？
3. **验证与校准：** 如何证明任务正确、可解、非平凡，并处于预期难度区间？

workflow 与 contracts 决定 ALE 数据能否批量生产；验证器质量与经验难度校准决定最终数据是否真正有价值。


以下七小节按生产活动展开说明，不是另一套 stage 编号；实际阶段以 9 阶段表为准。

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
- **可发布任务：** 初始工作区固定，公开信息充分，包含实质工作且没有暴露答案捷径，有适用的原始或任务专属可行性证据、稳定的私有验证，以及配置目标区间内的实测难度。

原始 baseline 可以通过一条命令运行，并仍为任务构建提供有用素材。初始损坏的 repo 可以进入有界修复调查；未解决的原始故障不能直接进入发布任务池。准入和排除均针对明确的 repo、实验或任务粒度。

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

在任务构建前，由第 5 阶段的可信执行器运行选定的原始工作流，产出 `SourceBaselineResult`，并记录：

- 成功执行的命令与中间状态；
- 输出文件及其 schema；
- 数值指标与容差；
- 可行性与约束检查结果；
- 运行时间与资源消耗；
- 表格、图像、日志和 checkpoints；
- 环境与依赖信息。

这些产物构成数据源级的**私有参考证据**，对被评测 agent 保持不可访问。第 6 阶段可为边界未变的原生任务复用这些证据；改变必要能力或要求时，须从构建后的初始状态取得任务专属可行性证据。

### 5. 完整工作流任务构建

第 6 阶段使用第 4 阶段的完整 milestone／sequence DAG 和第 5 阶段实测执行，为每个选定工作流构建一个原生任务。工作流以科学终点界定范围，不以单次代码修改或单个 milestone 为边界。保留全部必要产物依赖与分支，以及 repo、环境、输入、输出和 checkpoint 来源链。

最终公开任务说明科学目标、交付物、共同确定的提交接口和相关约束。Repo 理解与实现规划由 candidate 自主完成；参考实现步骤与私有中间答案保持私有。详见[第 6 阶段：长时程任务与验证器联合构建](#第-6-阶段长时程任务与验证器联合构建)和[Sequential milestone 挖掘与逐步复现](#sequential-milestone-挖掘与逐步复现)。

### 6. 初始工作区与参考隔离

每个任务从可重复的求解前工作区开始，提供必要的源代码、数据和环境。移除已完成的实验输出，将私有参考实现与答案保留在 candidate 工作区之外。记录起始快照、公开资源和 reset 方法。复用适用的第 5 阶段证据，仅在所选起点或要求未被覆盖时补充任务专属回放。

### 7. 复用已有验收用例

选择原仓库已有的数据集、基准实例、配置和测试，将其映射到选定工作流及已有成功参考结果，具体见[已有数据集、测试用例与参考证据](#已有数据集测试用例与参考证据)。开发子集对 candidate 可见，留出输入及答案在评测前由评测端保管。多个 cases 为同一任务提供覆盖，不另外生成任务。

第 6 阶段联合构造任务、公开接口、参考材料与经过审计的 verifier，第 7 阶段打包，第 8–9 阶段测量经验难度。同一工作流的任务、cases 和参考证据保留在同一数据划分。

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

以上 schema 为暂定设计。后续应支持确定性评分、必要时的 judge 评分、来源追踪、资源限制，以及同一种子项目中的多个工作流任务与已有验收用例。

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

第 6 阶段选择原仓库已有数据集／实例，留出一部分作为 hidden tests，整理[用例与参考证据](#已有数据集测试用例与参考证据)，并联合构造公开任务／接口与可运行 verifier；第 7 阶段将匹配版本及私有资源与公开任务一并固定。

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

### Hidden test 验收与 verifier 审计

第 6 阶段在接纳 hidden case 前，核验其支持输入域、参考来源、科学有效性、可重复性及评测成本。不支持或不可靠的 cases 退回修订或排除；进程成功退出不足以成为 ground truth 依据。Cases 补充已声明的完整工作流交付要求，不能替代端到端验收。

- **确定性数值结果：** 使用有依据的绝对／相对容差，并进行适当的形状、有效性及有限数值检查；默认不要求浮点结果精确相等。
- **非唯一有效结果：** 比较可行性、目标值、残差或有依据的等价类，接受其他正确解，不要求参考数组、patch 或执行轨迹一致。
- **随机结果：** 使用已记录的多 seed／重复运行证据及预先确定的统计验收标准。固定 seed 有助于回放，但不能证明正确性；比较标准须在评测候选提交前确定。
- **已知正确与故意出错的实现：** 确认参考实现可重复通过，相关的其他正确实现仍可被接受；使用固定返回 baseline 输出、忽略输入参数、遗漏必需约束或复用旧上游产物等故障挑战 verifier。测试集必须能够区分这些有意义的错误与有效行为；仅让参考实现通过不能证明这种辨别能力。

Verifier 使用私有预期结果，并通过已声明接口向候选实现提供 case 输入、执行评测。尽可能从候选产物重新计算科学指标，不依赖候选自报成功；参考解与预期输出始终对候选实现不可访问。

验证器设计是核心瓶颈。应优先选择具有明确可执行语义、支持确定性或基于容差检查的领域。

## 难度课程

主要 benchmark 单元是完整工作流任务。可选的调试或课程练习可以提供前序 checkpoint 或单独抽出一个 milestone，但必须拥有独立任务身份，不能替代完整工作流评测。

| 任务形式 | 所需工作 | 定位 |
|---|---|---|
| 原生完整工作流任务 | 从真实求解前状态进行规划、实现、集成、执行和恢复 | 默认构建路径 |
| 有辅助的 milestone／后续流程练习 | 从明确提供的 checkpoint 完成声明的子集 | 独立调试或课程研究 |
| 分布变化、新科学要求或求解器迁移 | 建立并解决变化后的科学问题 | 新 ground truth 获独立证据支持前暂缓 |

这些形式不预设难度等级。第 8–9 阶段通过有效重复 rollouts、整题成功率、失败模式和执行成本进行校准。更长运行时间、更多 milestones 或更少辅助，都不能直接证明 ALE 级难度。同一工作流的原生任务、cases 和课程练习保持在同一数据划分。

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
10. **真实：** 构建的任务仍具有专家工作的代表性。

这些 gate 按[各阶段负责的证据](#准入策略与分阶段核验证据)逐步关闭。第 7 阶段先打包已有参考与验证器证据的候选任务。第 9 阶段的 `DifficultyReport` 必须引用实际评测的同一任务包版本、当前准入决定和执行证据；仅已接受版本进入发布任务池。缺失强制证据时保持 `needs_validation`，不能视为通过。

## 答案泄漏与数据污染控制

公开仓库会带来走捷径和 benchmark 数据污染风险。评测任务可能需要：

- 禁用网络的沙箱；
- 固定版本的求解前仓库快照；
- 移除直接生成答案的脚本与已有产物；
- 留出项目、commit、实例或私有扩展；
- 相似性与来源检查；
- 按项目族划分训练集和评测集；
- 留出的原始数据集／实例与私有参考结果。

公开项目任务仍可用于训练、原型开发和验证器开发。对评测可信度要求较高的场景，应采用更严格的留出与保密控制。

## 主要失败模式

### 无法复现

缺失数据、未报告随机种子、依赖老化、硬件假设和说明不完整，都会导致复现失败。参考复现失败后，应拒绝该数据源或进入独立修复流程，而不是自动发布任务。

### 答案泄漏

仓库可能已包含完整答案或一键复现路径。工厂必须准备合适的求解前工作区，并确认 agent 无法绕过预期工作。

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

基于这些资源运行参考实现并保留 private truth，再构造原生完整工作流任务并复用已有基准用例，最终以可行性、目标值、最优性差距和运行时间进行验证。

初期任务覆盖完整优化工作流，使用原仓库已有数据集、基准实例与测试配置，并留出一部分用于评测。求解器迁移、新规模和改变后的科学要求，在新 ground truth 可独立复现前暂缓纳入。

后续可扩展到 ML systems、科学计算、控制、通信、EDA、计算生物学、地理空间分析等具有可执行专家工作流的领域。

## 与合成任务生成的关系

后续可以融合两类互补数据源；当前构建范围使用已有科研工作流和仓库用例：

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
- 为每个选定工作流构建原生完整工作流任务，并从已有数据集／实例中留出一部分作为 hidden tests；
- 构建确定性数值验证器；
- 验证沙箱隔离与泄漏防护。

### 阶段 2 — 半自动化工厂

- 从论文与仓库提取实验目标；
- 从参考执行轨迹挖掘工作流图；
- 保留完整工作流任务边界，选择已有公开／隐藏验收用例；
- 自动打包沙箱；
- 使用模型执行结果校准难度；
- 保存拒绝原因与任务生成谱系。

### 阶段 3 — 多领域规模化

- 增加领域专用的任务构建支持与验证器；
- 在部署条件允许时支持需许可证的专业软件；
- 扩展项目覆盖与原始数据集／实例的留出池；
- 比较不同模型规模和 agent harness 下的规模扩展表现；
- 生产混合训练数据与抗污染评测集。

## 历史状态快照

目标架构共有 **9 个生产阶段**，论文关联归入 `repo_discovery`，任务构建、任务专属参考执行及验证器构建／审计统一为**第 6 阶段：长时程任务与验证器联合构建（Long-Horizon Task and Verifier Construction）**。第 7–9 阶段分别负责打包、candidate rollout 和最终难度／质量筛选。本次 README 更新不迁移实现路径、contracts、schemas、prompts、validators、agents 或 runtime。历史实现清单记录了 Codex CLI runner、GitHub 元数据／commit／快照接口、独立 search／analysis contracts、公共类型、两个对应 prompt、DiscoverySpec 0.2 YAML loader，以及五份 schema 的统一导出和 JSON 结构校验。Analysis 已包含结构化论文、数据集、workflow 与证据，manifest 和 assessment 保持 stage 组装职责。

本文其他位置的实现清单可能滞后于分支开发，规划代码修改前应核对实际源码。遗留 `task_mining`、`reference_reproduction` 与 `verifier_building` 模块仍是未来第 6 阶段迁移对象，其存在不代表合并阶段已实现。其他 README 和源码 docstring 可能保留历史编号；ALE exporter 的兼容性以实际下游交付规范为准。

</details>
