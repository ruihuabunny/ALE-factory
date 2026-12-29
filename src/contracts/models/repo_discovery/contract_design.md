# Repo discovery contracts 与五份 schema

本目录定义第 1 阶段 `repo_discovery` 使用的 Pydantic contracts。当前导出五份 JSON Schema，分别描述一个输入配置、两类 agent 输出和两类 stage 产物。Search 与 analysis 是同一阶段内的两个子步骤。

Python 模型是字段与约束的权威定义；本包的 [run.py](run.py) 自行维护 `SCHEMA_MODELS` 注册表和 `export_schemas(...)` 导出逻辑，默认写入仓库根目录的 `schemas/repo_discovery/`。它仅使用本包模型，可独立导出本阶段的五份 schema。

上层 [cli.py](../cli.py) 通过 `STAGE_EXPORTERS` 注册表调用各阶段的导出函数，提供一键导出所有已注册阶段 schema 的入口。模型映射和具体导出逻辑归各阶段所有；本包不依赖上层 CLI。

## 五份 schema 的用途

下表中的文件名均相对于 `schemas/repo_discovery/`；版本指各自的 `schema_version`。

| Schema 文件 | 模型与版本 | 生产方 → 消费方 | 用途 |
|---|---|---|---|
| `discovery_spec.schema.json` | `DiscoverySpec`，0.2 | 配置提供方，经 loader 校验 → search、analysis 与 stage | 定义本轮寻找什么仓库、论文范围和候选数量上限 |
| `repo_discovery_search.schema.json` | `RepoDiscoverySearchResult`，0.1 | Search agent → 调用方与后续 analysis | 记录一轮搜索得到的多个候选仓库及初步线索 |
| `repo_discovery_analysis.schema.json` | `RepoDiscoveryAnalysis`，0.2 | Analysis agent → discovery stage | 记录对一个固定仓库快照的论文、数据集和 workflow 分析 |
| `repo_manifest.schema.json` | `RepoManifest`，0.2 | Discovery stage → 评估逻辑及后续生产阶段 | 汇总一个固定版本仓库的身份、快照、采集记录、分析和输入配置 |
| `repo_assessment.schema.json` | `RepoAssessment`，0.2 | Discovery stage → 后续调度与复核流程 | 根据固定 manifest 和版本化策略，记录仓库及 workflow 是否继续进入后续处理 |

上表是 contract 的职责设计。模型、schema 导出、配置读取和 search／analysis JSON 结构校验已实现；stage 已接通两个 agent、固定快照采集与 `RepoManifest` 组装。`RepoAssessment` 的策略判断尚未接入，调用说明见 [stage README](../../../stages/repo_discovery/README.md)。

### 1. DiscoverySpec：本轮发现的输入范围

定义位于 [common.py](common.py)，示例配置是仓库根目录的 [configs/osqp/repo_discovery.yaml](../../../../configs/osqp/repo_discovery.yaml)。

- `venues` 指定目标期刊或会议，可省略或置空。`publication_years` 和 `subjects` 分别限制发表年份与研究主题，空列表表示该维度不设限制。
- `keywords` 用于扩展检索；`seed_repositories` 提供起始仓库；`max_candidates` 限制最终交给 analysis 的去重仓库数量，包括保留的 seeds。
- Search 与 analysis 都以这份配置作为范围依据。检索流程在 `RepoManifest.discovery_config` 中保存原始配置，直接导入可省略该字段。

### 2. RepoDiscoverySearchResult：搜索阶段的候选线索

定义位于 [repo_discovery_search.py](repo_discovery_search.py)，对应 [search prompt](../../../agents/prompts/repo_discovery/repo_discovery_search.md)。一份结果对应一次搜索调用，`candidates` 可以包含零个或多个仓库。

- 每个候选记录 `repo_url`、README 概述与读取状态、许可声明、论文线索、主题匹配、证据和待核验事项；结果顶层的 `search_scope` 描述本轮实际检索范围。
- 仓库侧只读取 README 和许可文件；论文元数据页面可用于核对论文身份、venue 与年份。源码、论文正文、数据集和 workflow 的深入分析留给 analysis。
- 搜索结果保留的是初步线索，不包含固定仓库身份、最终准入 `decision` 或商业使用许可结论。调用方负责核验仓库身份、去重并准备固定快照。

Search 输出独立使用版本 0.1；它与输入 `DiscoverySpec` 及 analysis 的 0.2 属于不同模型的版本，不要求统一。

### 3. RepoDiscoveryAnalysis：固定快照的语义分析

定义位于 [repo_discovery_analysis.py](repo_discovery_analysis.py)，对应 [analysis prompt](../../../agents/prompts/repo_discovery/repo_discovery_analysis.md)。一份结果对应一个由调用方提供的固定仓库快照。

- `repo_summary` 和 `repo_probe` 描述仓库用途及各维度检查；`paper_hints`、`dataset_hints`、`candidate_workflows` 保存论文、数据集、候选实验及它们之间的关联。
- `evidence`、各对象内的证据、`scan_scope` 和 `pending_checks` 记录判断依据、实际读取范围与未知项。Search 线索必须在当前快照重新核验，不能直接沿用另一 commit 上的结论。
- Agent 输出分析结果，不生成 `RepoManifest` 或 `RepoAssessment`，也不填写仓库级或 workflow 级准入 `decision`。静态分析不证明实验已成功执行。

### 4. RepoManifest：固定版本仓库的完整档案

定义同样位于 [repo_discovery_analysis.py](repo_discovery_analysis.py)，由 stage 把确定性采集信息与 agent 分析组合起来。

- `repo_identity`、`commit_sha`、`snapshot_ref` 确定分析对象；README、依赖与许可文件列表，以及 `collection_scope`、`collection_status`、`collection_pending_checks` 记录采集范围和缺口。
- `analysis` 嵌入完整的 `RepoDiscoveryAnalysis`；`discovery_config` 保存本轮输入配置，还可记录发现策略与阶段运行引用。
- 后续许可准入、质量初筛和可复现性分析从该档案读取来源与分析证据。Manifest 本身不作准入决定；`collection_status=complete` 只表示声明的采集范围完成。

### 5. RepoAssessment：绑定策略的 discovery 前期评估

定义位于 [repo_discovery_analysis.py](repo_discovery_analysis.py)。它引用已有 manifest，记录在某一版本策略下如何处理该候选。

- `manifest_ref`、`source_id`、`commit_sha` 绑定被评估的版本；`assessment_policy_ref` 标识实际使用的检查项、必选条件与聚合规则。
- `repo_probe` 转存 manifest 中的仓库检查；`workflow_assessments` 引用已有 workflow，并保留相应检查及逐 workflow 决定。详细论文、数据集和 workflow 信息仍在 manifest 中。
- `decision` 使用 `proceed`、`reject` 或 `needs_review`，并记录 `decision_reason` 和 `blocking_check_ids`。这些决定由 stage 按策略计算；阻塞项是策略检查名，不是证据 ID。

`proceed` 表示仓库级必选检查满足且至少一个 workflow 可继续；`reject` 表示已有确定阻塞或充分核验后没有可继续的 workflow；证据不足或冲突时使用 `needs_review`。这里的评估仅用于 discovery 阶段，`repo_code_license_precheck` 也只是可选初筛，不能代替第 2 阶段的正式许可准入或后续任务发布验收。

## 数据流与职责边界

下图表示 contract 关系；search、采集、analysis 和 manifest 已接通，assessment 策略尚待接入。

```mermaid
flowchart TD
    S["DiscoverySpec"] -->|Search agent| R["RepoDiscoverySearchResult"]
    R -->|调用方核验身份、去重、固定版本| C["仓库身份、快照与采集记录"]
    C -->|Analysis agent| A["RepoDiscoveryAnalysis"]
    S -->|分析范围| A
    A -->|Stage 组装| M["RepoManifest"]
    C --> M
    S -->|配置快照| M
    M -.->|待接入版本化评估策略| E["RepoAssessment"]
```

`RepoManifest` 保存固定版本的来源、分析和证据；`RepoAssessment` 保存基于该档案作出的策略决定。评估报告通过 `manifest_ref` 引用档案，不再复制整份分析。

## 与后续阶段的交接

当前 `license_gate` 从 `RepoManifest` 及显式指定的 `workflow_ids` 组装 `LicenseInfo`，沿用原始 `source_id`、`commit_sha`、论文/数据集 ID 与 manifest 文件摘要。`RepoAssessment` 的策略生成尚未接入，因此不能把它当作当前流水线已经产生的许可前置结果。

`proceed/reject/needs_review` 是 discovery 自身的评估词汇，不与后续 `LicenseGateDecision` 或 `TriageReport` 的 `allow/review/reject` 自动互换。后续阶段分别执行自己的准入规则；discovery 的初步 `pass`、README 许可声明或采集完成状态不代替这些决定。

质量与适用性分析产生 `TriageReport` 后，整体 `allow/review` 可交给复现分析，整体 `reject` 停止。复现分析沿用固定来源和 scope，保留原始未决项并设计核验/修复计划；该交接不会追溯改写 discovery 的检查结果。

## 生成与校验

在仓库根目录执行以下命令，重新生成注册的五份 schema，并覆盖同名文件：

```bash
.venv/bin/python -m src.contracts.models.repo_discovery.run
```

也可指定导出根目录；生成文件仍放在其 `repo_discovery/` 子目录中：

```bash
.venv/bin/python -m src.contracts.models.repo_discovery.run export --output-dir /tmp/ale-schemas
```

也可从 Python 调用本包的 `export_schemas(output_dir=None)`，返回生成文件的绝对 `Path` 列表。在当前仓库布局之外复用本包时，应显式指定导出根目录：

```python
from src.contracts.models.repo_discovery.run import export_schemas

paths = export_schemas("/tmp/ale-schemas")
```

上层 CLI 只导出 `STAGE_EXPORTERS` 中实际注册的阶段；当前仅注册 `repo_discovery`，所以生成上述五份文件。`license_gate`、`quality_suitability_triage` 和 `reproducibility_analysis` 已各有自己的 `run.py` 导出器，尚未加入该全局注册表：

```bash
.venv/bin/python -m src.contracts.models.cli
.venv/bin/python -m src.contracts.models.cli --output-dir /tmp/ale-schemas
```

[run.py](run.py) 目前提供两个 agent 输出的结构校验命令，将路径替换为实际 JSON 文件：

```bash
.venv/bin/python -m src.contracts.models.repo_discovery.run validate-search /path/to/search.json
.venv/bin/python -m src.contracts.models.repo_discovery.run validate-analysis /path/to/analysis.json
```

这两个命令调用对应模型的 `model_validate_json()`，检查字段、类型和基本约束，失败时返回非零状态；不会启动 agent 或核验外部事实。`DiscoverySpec` 可通过配置 loader 校验；manifest 与 assessment 可使用各自模型的 `model_validate()`／`model_validate_json()`，目前没有专用 CLI 子命令。

跨对象引用、仓库去重、候选数量与输入配置的一致性、证据真实性、commit 是否存在，以及准入策略的正确执行，仍需由调用方或 [contracts/validation/](../../validation/) 实现语义校验。结构校验通过不能代替这些检查。
