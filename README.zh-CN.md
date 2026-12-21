# ALE-factory

[English](README.md) | 简体中文

[arXiv:2612.31191](https://arxiv.org/abs/2612.31191) · [PDF](https://arxiv.org/pdf/2612.31191) · [引用](#引用)

**ALE-factory 是 Paper2ALE 的配套工具，用于将真实科研工作流转化为 Agents’ Last Exam（ALE）风格的任务。**

**22 个 Harbor 任务**提供[英文版](https://github.com/ruihuabunny/ALE-factory/releases/tag/v1.0.0-en)和[中文版](https://github.com/ruihuabunny/ALE-factory/releases/tag/v1.0.0-cn-main)。请从 Release 附件下载所需的 `.tar.zst` 及 `SHA256SUMS.txt`。完整包包含私有评分依据和参考结果，评测时只向候选 agent 提供公开工作区。

论文实验使用冻结版本的中文提示词。[`main-en`](https://github.com/ruihuabunny/ALE-factory/tree/main-en) 提供英文翻译，英文提示词的性能等价性尚未单独验证。

ALE-factory 将论文、科研仓库、数据集和科学软件环境转化为长时程、可执行的 agent 任务。系统完成科研工作流的发现与筛选，在隔离工作区中复现，再构建公开题目与私有评分标准，最终导出为可运行的 Harbor 任务，用于候选 agent 评测。

任务的构建单位是一个**完整科研工作流**：包括科学目标、里程碑依赖图、已有实验用例及交付物。任务保留真实专家工作中的规划、实现、调试、实验与集成过程。

[快速开始](#快速开始) · [生产流程](#生产流程) · [配置说明](#配置说明) · [评测机制](#评测机制) · [消融实验](#消融实验) · [详细文档](#详细文档) · [许可证](#许可证)

## 生产流程

```mermaid
flowchart TD
    A["1. 仓库与论文发现"] --> B["2. 许可准入"]
    B --> C["3. 科研质量与任务适用性筛选"]
    C --> D["4. 复现规划"]
    D --> E["5. 环境构建与 baseline 复现"]
    E --> F["6. 题目、私有参考、rubrics 与环境配方构建"]
    F --> G["7. Harbor 导出"]
    G --> P["8. 专家审核任务包"]
    P --> H["Harbor 候选 agent 执行"]
    H --> I["独立 verifier 核验与评分"]
    I --> V["人工复核所选 trial 的判定与评分"]
```

| 阶段 | 职责 | 主要产物 |
|---|---|---|
| 1 · `repo_discovery` | 匹配仓库与论文，固定源码版本，识别数据集和工作流 | 源码快照、仓库清单、发现记录 |
| 2 · `license_gate` | 按准入策略评估源码及软件许可 | 许可证据、准入决定 |
| 3 · `quality_suitability_triage` | 评估科研质量、任务适用性和资源需求 | 质量、适用性及 triage 报告 |
| 4 · `reproducibility_analysis` | 规划里程碑、序列、依赖关系和验收条件 | 复现计划与报告 |
| 5 · `env_building_and_baseline_reproduction` | 检查并构建环境，执行复现、诊断、修复及最终验收 | 参考工作区、复现结果、环境记录、attempt 历史 |
| 6 · `task_construction` | 编写公开目标、定位私有参考结果、固定 rubrics 并收集环境配方 | Taskspace 与 `construction_manifest.json` |
| 7 · `harbor_export` | 打包公开输入、候选环境、私有参考及 verifier 配置 | Harbor 数据集、批次报告、评测配置和启动脚本 |
| 8 · 任务包审核（Task package audit） | 在 candidate rollout 前核对公开要求、实验协议、参考产物和评分标准是否一致，检查任务能否执行及私有答案是否泄露 | 任务包审核结论 |

每篇论文的启动脚本自动执行 Stage 1–7。Stage 8 由领域专家审核导出的任务包。审核通过后，Harbor 运行候选 agent，独立 verifier 按固定规则评分。

阶段调度、产物检查、数值比较和分数聚合由 Python 程序处理；科研分析、规划、复现、题目编写和基于 rubrics 的判断由 Codex agent 完成。阶段间使用 Pydantic 模型和语义校验器定义 contract。

## 快速开始

以下命令均在仓库根目录执行，以现有 Clarabel 配置为例。

### 1. 准备运行环境

- **Python 3.12** 和 `uv`，用于创建两套宿主机 Python 环境。
- **Codex CLI**，在宿主机及调用它的执行环境中完成认证；在各阶段 YAML 中选择账号可用的模型。
- **Git 和 GitHub 凭据**。Stage 5 的 fork 操作依次读取 `GITHUB_TOKEN`、`GH_TOKEN` 或已认证的 `gh` CLI。
- **Docker 与本地 `sbx`**，用于复现沙箱；Harbor 的候选与 verifier 容器也需要 Docker。将 `runtime.sandbox.sbx_bin` 设置为实际可执行文件。
- **与配置匹配的基础镜像和求解器许可**。现有配置引用私有镜像 `docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1`，需要提前准备或替换为合适的本地镜像。Verifier 镜像需要 Codex、Python 3.11+ 和 venv/pip。各工作流的科学计算依赖和许可也需配置到位。

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt

uv venv --python 3.12 .venv-harbor
uv pip install --python .venv-harbor/bin/python -r requirements-harbor.txt

source .venv/bin/activate
```

`requirements-dev.txt` 包含核心依赖锁定文件和测试依赖。独立的 Harbor 环境固定使用 **Harbor 0.25.0**。

### 2. 检查论文配置

检查 `configs/clarabel/` 中的模型、预算、来源选择、沙箱设置及输出路径。多数工作区路径指向仓库旁的 `../ALE-factory-workspaces/`。

```bash
./configs/clarabel/run_clarabel.sh --check-only
```

该命令离线检查配置并打印七个阶段入口。镜像可用性、认证、求解器许可及科学实验执行会在对应运行步骤中验证。

### 3. 构建并导出任务

```bash
./configs/clarabel/run_clarabel.sh
```

入口从发现阶段新建一轮运行，处理选中的工作流，将本轮 Stage 4/5 产物传给 Stage 6，再由 Stage 7 导出生成的 manifest。终端会打印阶段与工作流状态，以及报告、Harbor 数据集和评测配置的位置。

本轮目录保存实际交接的 `task_construction.yaml` 和 `harbor_export.yaml`。即使上游状态为 incomplete 或 blocked，已有可用产物的工作流仍可继续向下游传递；缺少必需输入时按工作流报告。各项最终结果以批次报告为准。

入口退出码：`0` 表示导出完成，`2` 表示缺少下游必需产物，`1` 表示执行或导出出错，`130` 表示取消。

### 4. 执行导出的评测

完成 Stage 8 任务包审核后，将 `BATCH` 设为 Stage 7 打印的导出目录：

```bash
BATCH='../ALE-factory-workspaces/harbor_exports/batch-REPLACE_ME'
.venv-harbor/bin/harbor run -c "$BATCH/rollout_job.yaml" --print-config
.venv-harbor/bin/harbor run -c "$BATCH/rollout_job.yaml" --dry-run
"$BATCH/run_rollout.sh"
```

生成的启动脚本先运行不调用模型的 verifier 沙箱探测，再启动 Harbor。Stage 7 本身仅导出文件。候选认证、verifier 认证与求解器许可需要分别配置到使用它们的环境。可选变量 `ALE_JUDGE_AUTH_B64` 仅向 verifier 提供 Codex 认证；具体设置、自检诊断、AppArmor 和补评见 [Harbor 指南](docs/stage7_harbor_export.md)。

## 配置说明

每篇论文包含七份阶段 YAML 和一个入口：

```text
configs/<paper>/
├── run_<paper>.sh
├── repo_discovery.yaml
├── license_gate.yaml
├── quality_suitability_triage.yaml
├── reproducibility_analysis.yaml
├── baseline_reproduction.yaml
├── task_construction.yaml
├── harbor_export.yaml
└── _presets/first_five_stages.yaml
```

`_presets/first_five_stages.yaml` 绑定该论文的阶段配置和调度设置。共享准入策略、预算及导出预设位于 [`configs/_shared/`](configs/_shared/)。各论文的 `_presets/` 还可包含专用预算或实验范围配置。

仓库已提供 `clarabel`、`compressed_sensing`、`fast_path_planning`、`ipp`、`osqp`、`perspective_cuts`、`qoco`、`rimless_wheel`、`state_polynomials` 和 `wpf` 的配置。

### 新增论文

```bash
paper=my_paper
cp -a configs/template "configs/$paper"
mv "configs/$paper/run_template.sh" "configs/$paper/run_$paper.sh"
sed -i "s|configs/template/|configs/$paper/|g" \
  "configs/$paper/_presets/first_five_stages.yaml"
```

在 `repo_discovery.yaml` 填写源码仓库、论文标题、期刊或会议、发表年份，再按项目调整各阶段设置。运行前配置模型、资源上限、基础镜像、网络规则、许可及输出位置：

```bash
"configs/$paper/run_$paper.sh" --check-only
"configs/$paper/run_$paper.sh"
```

使用论文主入口时，`task_construction.yaml` 的 `inputs: []` 和 `harbor_export.yaml` 的 `manifests: []` 可留空，由入口根据本轮产物填充。单独调用阶段时，需要在这些列表中显式绑定产物。多仓库工作流设置 `manual_check.source_repo_only: false`，并提供完整的 `baseline_bindings`。

入口默认使用 `.venv` 执行 Stage 1–6，使用 `.venv-harbor` 导出。可通过 `ALE_PYTHON` 和 `ALE_HARBOR_PYTHON` 指定解释器；生成的评测脚本支持 `ALE_HARBOR_BIN`。

### 单独运行阶段

```bash
# 从发现运行到 baseline 复现
python scripts/manual_checks/manual_check_first_five_stages.py \
  --config configs/clarabel/_presets/first_five_stages.yaml

# 显式绑定输入后构建任务
python -m src.stages.task_construction.batch \
  --config configs/clarabel/task_construction.yaml

# 显式绑定 construction manifest 后导出
.venv-harbor/bin/python -m src.stages.harbor_export.batch \
  --config configs/clarabel/harbor_export.yaml
```

### 续跑 baseline 复现

使用已保存的 check 记录查看并续跑指定 Stage 5 工作流：

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-REPLACE_ME/manual_check.json \
  --list-workflows

python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-REPLACE_ME/manual_check.json \
  --workflow-id YOUR_WORKFLOW_ID --check-only
```

去掉 `--check-only` 后执行续跑。可重复 `--workflow-id` 选择多个工作流；跨来源重名时增加 `--source-id`。续跑保留仓库和 attempt 历史，跳过 Stage 1–4 及环境准备，按当前 baseline 配置追加额度。每次继续都使用最新一轮记录。必需文件和恢复边界见[续跑指南](docs/manual_check_resume.md)。

## 评测机制

### 公开工作区与私有参考

候选 agent 从原始 discovery 快照的独立副本和公开文档开始工作。Stage 5 完成的复现代码、参考结果和 rubrics 保留为私有材料。每个候选仓库使用 `reproduction/` 作为结果入口，其他位置的源码修改和产物也可被核查。

Stage 6 串行执行题目编写 → 复现结果定位 → rubric 构建；提供环境检查上下文时，并行收集环境需求。环境配置由 TOML 文本和配方文件组成。Stage 7 将环境配方纳入候选镜像构建上下文，将选定参考文件纳入 verifier 包。

Taskspace 包含公开 `candidate/TASK.md`、私有 `verifier/find_reproduction_results.json` 和 `verifier/judge_rubrics.json`、环境文件、构建记录及 `construction_manifest.json`。Agent 调用日志单独保存在 manifest 的 `run_dir` 下，路径为 `calls/<agent>/codex-…/`。

导出的任务包含公开题目与运行环境，以及用于核验的 `tests/test.sh` 和 `tests/private/`。完整 taskspace 与导出包含有私有评测材料，候选 agent 仅接收公开工作区。

### 核验与评分

Harbor 将候选最终的 `/workspace/candidate` 产物送入独立 verifier。Judge 根据固定 rubrics 和私有参考，以只读方式核查并返回逐项结论、观测及证据。Python 校验覆盖率，重算数值容差比较，并按 rubric 权重和协议惩罚聚合分数。

Trial 的 verifier 日志包括：

| 文件 | 含义 |
|---|---|
| `sandbox_preflight.log` | Verifier 沙箱读写隔离检查 |
| `judge_result.json` | 逐项判定与证据 |
| `score_breakdown.json` | 数值核验与各项分数贡献 |
| `evaluation_status.json` | 评测有效性及诊断 |
| `reward.json` | 有效评分对应的 reward |

候选失败可以得到有效的零分；评测端故障或无法判断时保留诊断，不生成数值 reward。批量导出失败会保留在 `batch.json` 中，汇总实验结果时需保留原始批次清单。

**评分审核（Verifier/grading audit）** 在 candidate rollout 和自动评分结束后进行。审核人员对照候选提交和固定评分标准，复核所选 trial 的逐项判定、证据引用和分数计算，区分候选 agent 的失败与评测端故障。

## 产物与仓库结构

默认位置随配置变化，实际路径以终端输出、manifest 和运行记录为准。

| 路径 | 内容 |
|---|---|
| `configs/` | 论文入口、阶段 YAML、共享策略及消融配置 |
| `src/agents/` | Agent 适配、提示词及上下文组装 |
| `src/stages/` | 发现、准入、筛选、规划、复现、构建、导出及消融实现 |
| `src/contracts/` | Pydantic 模型、语义校验及 contract 检查 |
| `src/runtime/`、`src/sandbox/` | Codex 调用、日志、沙箱执行及资源控制 |
| `src/config/`、`src/integrations/`、`src/storage/` | 配置解析、外部资源访问及产物记录 |
| `schemas/` | 导出的 JSON Schema |
| `scripts/manual_checks/`、`tests/` | 阶段驱动、离线检查与回归测试 |
| `docs/` | 构建、导出及续跑的详细说明 |
| `runs/integration/` | 主实验记录及实际交接配置 |
| `../ALE-factory-workspaces/repo-discovery/` | 源码快照 |
| `../ALE-factory-workspaces/workspaces/` | Baseline 复现工作区 |
| `../ALE-factory-workspaces/taskspaces/` | 构建后的公开与私有任务材料，论文主入口按运行轮次分组 |
| `../ALE-factory-workspaces/harbor_exports/` | 导出批次、数据集及评测脚本 |
| `jobs/` | 使用 Harbor 默认 jobs 目录时的 trial 记录 |

迁移实验时需一并保留被引用的工作区、taskspace、私有文件和运行历史，并核对目标机器上的宿主机路径。

## 消融实验

[`configs/ablation/`](configs/ablation/) 提供按目标组织的配置，与完整流程进行对照：

| 组别 | 构建方式 |
|---|---|
| A | 从公开科研输入进行一次合成 rollout |
| B | K 次独立合成 rollout，按声明的 best-of-K 规则选择 |
| C | 多阶段合成。Stage 4 最多一轮路由和一次规划 worker 调用，Stage 5 最多一次复现 worker 尝试，另行执行 finalise |
| D | 包含迭代复现和修复的完整流程 |

**换机器运行前**，请先按[目标配置指南](configs/ablation/clarabel-workflow-1/README.md)核对 `target.yaml` 中的论文与快照、`ab.env` 中的预设和 `C-generated/first_five_stages.yaml` 中的绝对路径。已提交的 C 组配置引用原服务器目录。将路径改为本机位置，保留原始输入版本，再分别运行下方的检查命令。

```bash
T=configs/ablation/clarabel-workflow-1
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B

"$T/C-generated/run_c.sh" --check-only
"$T/C-generated/run_c.sh" --no-reuse
"$T/C-generated/c_task_construction.sh" --check-only
"$T/C-generated/c_task_construction.sh"
```

A/B 的 `check` 检查本地输入、预算及输出路径。B 组由实验者按 `B_SELECTION_RULE` 从 K 次运行中选出一次，在评测前记录其 input ID。C 组后续入口默认使用最近更新的运行，可用 `--check-dir` 指定记录。

## 开发与检查

```bash
# 核心离线测试与 contract 检查
.venv/bin/python -m pytest tests src/contracts/validation

# 在独立依赖环境中运行 Harbor 导出及 verifier 测试
PYTHONPATH=tests .venv-harbor/bin/python -m unittest \
  test_harbor_export_batch test_harbor_verifier_runtime -q
```

离线检查使用 fixture 和模拟服务。完整科研复现与真实 Harbor 评测需要配置对应的凭据、镜像、数据和许可。

## 详细文档

- [新增论文配置模板](configs/template/README.md)
- [仓库发现](src/stages/repo_discovery/README.md)
- [Agent 提示词与输入边界](src/agents/prompts/README.md)
- [Stage 5 续跑](docs/manual_check_resume.md)
- [Stage 6 任务构建设计](docs/stage6_task_construction_plan.md)
- [Stage 6 Agent 交接](docs/stage6_serial_wiring.md)
- [Harbor 导出、Verifier 配置与补评](docs/stage7_harbor_export.md)
- [消融配置与预算](configs/ablation/clarabel-workflow-1/README.md)

## 引用

如果你的研究使用了 ALE-factory 或 Paper2ALE 任务，请引用以下论文。

```bibtex
@misc{luo2026paper2ale,
  title         = {{Paper2ALE: Synthesizing Verifiable Long-Horizon Agents' Last Exam-Style Tasks from Research Papers}},
  author        = {Ruihua Luo and Yuan Guo and Jiaxuan Li and Yilong Chen and Jiani Wu and Jie Xu},
  year          = {2026},
  eprint        = {2612.31191},
  archivePrefix = {arXiv},
  primaryClass  = {cs.AI},
  doi           = {10.48550/arXiv.2612.31191},
  url           = {https://arxiv.org/abs/2612.31191}
}
```

## 许可证

[Paper2ALE Research Use License v0.4](LICENSE) 适用于本仓库所有分支（含匿名评审分支）中的项目原创材料。具体范围和例外见 [main 分支的主许可](https://github.com/ruihuabunny/ALE-factory/blob/main/LICENSE)，署名信息见 [NOTICE](NOTICE)。商业使用以及企业资助或委托的项目需另行取得事先书面许可。第三方材料和单独授权的任务包遵循各自的条款。
