# src 代码骨架与职责对应

按照项目 README 的 12 个生产阶段组织代码，沿用现有 Python 文件的职责划分。
每个代码文件通过模块 docstring 写明目标；阶段入口、agent 和 contract 文件进一步说明输入输出、职责或数据内容，以及对应模块。
**当前只创建文件骨架和目标说明，尚未实现运行逻辑、类型定义、schema 校验或模型调用。** 文中的类型名均为待实现的 contract。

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
| 06 环境构建 | [repo_env_building/build_repo_env.py](stages/repo_env_building/build_repo_env.py) | [repo_env_building.py](agents/repo_env_building.py) | [repo_env_building.py](contracts/repo_env_building.py) | `EnvironmentManifest` |
| 07 任务挖掘 | [task_mining/propose_tasks.py](stages/task_mining/propose_tasks.py) | [task_mining.py](agents/task_mining.py) | [task_mining.py](contracts/task_mining.py) | `TaskSpec[]` / `TaskGraph` |
| 08 可信参考复现 | [reference_reproduction/ref_reproduction_trajectory.py](stages/reference_reproduction/ref_reproduction_trajectory.py) | [reference_reproduction.py](agents/reference_reproduction.py) | [reference_reproduction.py](contracts/reference_reproduction.py) | `ReferenceResult` |
| 09 验证器构建 | [verifier_building/build_verifier.py](stages/verifier_building/build_verifier.py) | [verifier_building.py](agents/verifier_building.py) | [verifier_building.py](contracts/verifier_building.py) | `VerifierSpec` |
| 10 候选 agent rollout | [candidate_rollouts/run_rollouts.py](stages/candidate_rollouts/run_rollouts.py) | [candidate_rollouts.py](agents/candidate_rollouts.py) | [candidate_rollouts.py](contracts/candidate_rollouts.py) | `RolloutResult[]` |
| 11 难度与质量筛选 | [difficulty_quality_filtering/filter_difficulty_quality.py](stages/difficulty_quality_filtering/filter_difficulty_quality.py) | [difficulty_quality_filtering.py](agents/difficulty_quality_filtering.py) | [difficulty_quality_filtering.py](contracts/difficulty_quality_filtering.py) | `DifficultyReport` |
| 12 任务打包 | [task_packaging/package_instance.py](stages/task_packaging/package_instance.py) | 无，确定性装配 | [task_packaging.py](contracts/task_packaging.py) | `ALEInstance` |

流程按表中顺序推进，每个阶段读取自身需要的全部上游产物，而不只是前一阶段的输出。
`TaskGraph` 在参考执行前按依赖关系展开为逐项 `TaskSpec`；每个任务变体分别产生参考结果、验证器、rollout 记录和难度报告。
任务修改后，需要重新执行受影响的下游阶段，通过验收后才能打包。
新增论文、数据或模型资源也需要重新检查许可；初次通过仓库许可准入不代表后续所有资源自动获准。

## 公共文件与运行约定

| 文件 | 目标 |
|---|---|
| [cli.py](cli.py) | 接收命令行参数，计划支持完整流水线、单阶段执行、状态查看、重试和恢复。 |
| [contracts/run.py](contracts/run.py) | 定义 `RunContext`、`StageRun`、`StageFailure`、`PipelineRun`，保存运行上下文、尝试记录、失败和溯源信息。 |
| [contracts/reports.py](contracts/reports.py) | 定义 `FactoryReport`，聚合产量、准入结果、失败原因、难度与执行成本。 |
| [stages/__init__.py](stages/__init__.py) | 说明所有阶段共有的输入校验、失败处理、重试、版本追踪与私有资源隔离要求。 |
| 各级 `__init__.py` | 标明 Python 包的职责与入口；当前不导出尚未实现的类型或函数。 |

每个阶段后续都需要实现：验证输入、输出符合 contract 的产物或 `StageFailure`、记录全部上游产物版本、记录 agent/prompt/toolchain/pipeline 版本、保存判断证据和置信度、支持独立重试，以及在强制准入失败时阻止下游继续执行。
参考实现、预期结果和隐藏测试属于私有资源，不得进入被评测 agent 的公开输入。

现有 `pipeline/`、`integrations/`、`sandbox/`、`storage/`、`verification/`、`exporters/` 目录继续作为后续编排、外部服务接入、沙箱、存储、验证执行和导出功能的预留位置。

## 命名约定

阶段目录、agent 文件与 contract 文件使用同一阶段名；许可准入沿用已有的 `contracts/license_decision.py`，对应 `stages/license_gate/`。
阶段入口保留现有动词命名形式，例如 `discover.py`、`link_paper.py`、`propose_tasks.py`。

已统一的旧名称：

- `quality_stability_triage` → `quality_suitability_triage`
- `reproducibiliy_analysis` → `reproducibility_analysis`
- `difficulity_quality_filtering` → `difficulty_quality_filtering`

环境和实例 contract 分别命名为 `EnvironmentManifest`、`ALEInstance`；现有 schema 占位文件仍为 `schemas/repo_env_manifest.schema.json` 和 `schemas/ALE_Instance.schema.json`。
这些 schema 文件尚未实现，不代表当前骨架具备数据校验能力。
