# paper2ale-anon

[English](README.md) | 简体中文

本版本为英文翻译，供阅读参考。论文实验使用原版中文提示词，未单独验证英译版的性能等价性。

[复现指南](#复现指南) · [离线检查](#离线检查) · [恢复消融输入](#a-组和-b-组) · [评测已有任务](#harbor-评测)

**paper2ale-anon 将真实科研工作流转化为 Agents’ Last Exam（ALE）风格的可执行任务。**

paper2ale-anon 从科研仓库出发，完成数据源准入、科学复现规划与执行，再构建公开任务、私有参考证据和固定评分 rubrics。任务通过 Harbor 导出，由 candidate 执行，并在独立 verifier 中进行 agent-judge 评测。

任务单位是完整科学工作流及其 milestone 依赖图。原仓库已有的数据集、基准实例、配置和测试提供验收覆盖；长时程难度来自实现、调试、集成和实验之间相互依赖的决策。

## 生产流程

| 阶段 | 职责 | 实现 |
|---|---|---|
| 1. 仓库发现 | 查找仓库及关联论文，固定源码版本，收集快照并识别工作流 | [repo_discovery](src/stages/repo_discovery/) |
| 2. 许可准入 | 按配置的准入策略评估源码及依赖的许可条款 | [license_gate](src/stages/license_gate/) |
| 3. 质量与适用性筛选 | 评估研究质量及其转化为可执行 agent 任务的适用性 | [quality_suitability_triage](src/stages/quality_suitability_triage/) |
| 4. 可复现性分析 | 定义科学范围、milestone DAG、输入、验收标准和实验约束 | [reproducibility_analysis](src/stages/reproducibility_analysis/) |
| 5. 环境与 baseline 复现 | 准备工作流环境，调度复现与修复，保留证据及最终评估 | [env_building_and_baseline_reproduction](src/stages/env_building_and_baseline_reproduction/) |
| 6. 任务构建 | 编写公开任务，定位参考结果，固定 judge rubrics，收集环境配方 | [task_construction](src/stages/task_construction/) |
| 7. Harbor 导出 | 打包 candidate 工作区、环境配方、私有参考材料和 verifier 入口 | [harbor_export](src/stages/harbor_export/) |
| 8. 任务包审核（Task package audit） | 在 candidate rollout 前核对公开要求、实验协议、参考产物和评分标准是否一致，检查任务能否执行及私有答案是否泄露 | 领域专家人工审核 |

每篇论文的启动脚本自动执行 Stage 1–7。Stage 8 由领域专家审核导出的任务包。审核通过后，Harbor 运行候选 agent，独立 verifier 按固定规则评分。

```mermaid
flowchart TD
    A["1. 仓库发现"] --> B["2. 许可准入"]
    B --> C["3. 质量与适用性筛选"]
    C --> D["4. 可复现性分析"]
    D --> E["5. 环境与 baseline 复现"]
    E --> F["6. 任务构建"]
    F --> G["7. Harbor 导出"]
    G --> P["8. 专家审核任务包"]
    P --> H["Harbor candidate 执行"]
    H --> I["独立 verifier 与计分"]
    I --> V["人工复核所选 trial 的判定与评分"]
    A -. "原始源码快照" .-> F
    E -. "私有参考证据" .-> I
```

当前可运行的编排位于各论文启动脚本及各阶段 batch 模块。`src/cli.py` 和 `src/pipeline/` 保留规划骨架。SFT/RL 构建入口仍是占位文件；已实现的任务构建路径为 `task_construction/eval/`。

## 安装与运行环境

在仓库根目录执行命令。宿主工具使用 Python 3.12，Harbor exporter 使用独立环境：

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
python3.12 -m venv .venv-harbor
.venv-harbor/bin/python -m pip install -r requirements-harbor.txt
source .venv/bin/activate
```

`requirements-dev.txt` 包含 `requirement.lock` 中的项目依赖及 pytest；`requirements-harbor.txt` 固定 Harbor 0.25.0。

真实运行前需要准备：

- Codex CLI，以及 agent 执行位置所需的模型认证，包括构造沙箱和独立 verifier。
- Docker 和本地 Docker Sandboxes 的 `sbx`。核对所选 baseline YAML 的 `runtime.sandbox.sbx_bin`、镜像、资源限制和网络策略。
- 配置中指定的沙箱与 verifier 基础镜像。现有预设引用私有本地镜像 `docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1`，需自行准备或换成兼容镜像。Verifier 基础镜像需要 Codex CLI、Python 3.11+ 及 venv/pip。
- Stage 5 fork/clone 所需的 GitHub 凭据，依次读取 `GITHUB_TOKEN`、`GH_TOKEN`、已登录 `gh` CLI 的认证。
- 工作流需要的 solver 许可证和数据访问权限。Candidate 认证、judge 认证与 solver 许可分别配置。

快照和执行工作区通常保存在同级的 `../paper2ale-anon-workspaces/`。复用配置前，请核对本地路径并补齐所需的历史产物。仅 clone 本仓库不会提供私有镜像、许可证、数据和已生成的参考材料。

## 主实验

每篇论文在 `configs/<paper>/` 下有七份阶段 YAML、`_presets/first_five_stages.yaml` 联调预设和 `run_<paper>.sh` 入口。共享策略、预算及启动器代码位于 `configs/_shared/`。

```bash
# 离线配置预检，不调用模型或网络。
bash configs/osqp/run_osqp.sh --check-only

# 新跑一轮：从仓库发现到任务构建、Harbor 导出。
bash configs/osqp/run_osqp.sh
```

启动器从 Stage 1 开始新一轮运行，并将本次产物绑定为下游输入。论文源配置中的 Stage 6 `inputs` 和 Stage 7 `manifests` 可以为空，启动器会自动填入。运行目录保存实际生效的 `task_construction.yaml` 和 `harbor_export.yaml`。

执行过程中打印各阶段与工作流状态、缺失输入和产物位置。上游运行即使为 incomplete 或 blocked，只要存在可用产物，仍可继续交给下游，同时保留原状态。任务为 `constructed` 表示已组装任务与 rubrics，导出成功表示打包完成。Stage 8 由专家审核任务的科学质量。审核通过后再评测候选 agent 的表现。

主入口退出码：`0` 表示导出完成，`2` 表示缺少必要下游产物，`1` 表示执行或导出失败，`130` 表示取消。默认分别使用 `.venv/bin/python` 和 `.venv-harbor/bin/python`，可通过 `ALE_PYTHON`、`ALE_HARBOR_PYTHON` 覆盖。

现有论文配置包括 `clarabel`、`compressed_sensing`、`fast_path_planning`、`ipp`、`osqp`、`perspective_cuts`、`qoco`、`rimless_wheel`、`state_polynomials` 和 `wpf`。OSQP 另有 Basic QP 与 Table 5 预设。新增数据源见[论文配置模板](configs/template/README.md)。

需要选择、复用或接续 Stage 1–5 时，使用联调驱动：

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --config configs/osqp/_presets/first_five_stages.yaml --check-only

# 将示例路径替换为已有运行的汇总文件。
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-OLD/manual_check.json --list-workflows
```

接续运行保留原工作区及尝试历史，并分配额外预算。选取历史运行前请阅读[接续行为说明](docs/manual_check_resume.md)。

## 任务构建与导出

单独运行 Stage 6 时，在 `task_construction.yaml` 中绑定选定的 Stage 4 report、sequence IDs、原始源码快照和 Stage 5 参考仓库；有最终 baseline 结果及环境 inspection/build 记录时一并传入。再将生成的 construction manifest 绑定到 Stage 7：

```bash
python -m src.stages.task_construction.batch \
  --config configs/osqp/task_construction.yaml

.venv-harbor/bin/python -m src.stages.harbor_export.batch \
  --config configs/osqp/harbor_export.yaml
```

Stage 6 按 **task prompt → reproduction-result finder → rubrics** 顺序执行。提供环境 inspection 时，环境收集与主链并行，返回配方文件及 `environment_config` TOML 字符串；收集配方不代表镜像已构建或 solver 许可已验证。

Candidate 从 Discovery 原始快照的独立副本开始。Stage 5 的复现修改、结果和参考证据保存在私有侧。各 candidate 仓库有 `reproduction/` 结果入口，judge 也可检查最终工作区其他位置的相关源码和产物。当前路径使用工作流已有用例；数值变体、故障注入和强制 hidden-test 划分不在这条路径内。

```text
<taskspaces_root>/<workflow_id>/<task_id>/
├── candidate/                       # 公开起点、TASK.md、仓库与文档
├── verifier/
│   ├── reference/                   # 私有参考副本
│   ├── find_reproduction_results.json
│   └── judge_rubrics.json
├── environment/                     # 收集的环境配方
├── task.toml
├── records/construction/            # 各次调用的输入、回执及记录
└── construction_manifest.json
```

主入口会在 taskspaces 根目录下增加本次运行专用目录。Agent runtime 日志独立保存在 manifest 的 `run_dir` 下，包含 `task_prompt`、`finder`、`rubrics` 及启用时的 `environment` 调用。

Stage 7 每次创建新的导出批次，写出 `batch.json` 和 `tasks/`。至少一个任务成功导出时，还会生成 `rollout_job.yaml` 和 `run_rollout.sh`。导出逐任务记录失败并继续处理其他任务，报告覆盖率时应保留完整 batch 清单。导出本身不调用模型或构建 Docker 镜像。

详见 [Stage 6 调用与产物](docs/stage6_serial_wiring.md)及 [Harbor 导出、参考附件与 verifier 配置](docs/stage7_harbor_export.md)。

## Candidate 评测

完成 Stage 8 任务包审核后，使用 Stage 7 打印的 job 路径：

```bash
JOB='/replace/with/export-batch/rollout_job.yaml'
.venv-harbor/bin/harbor run -c "$JOB" --print-config
.venv-harbor/bin/harbor run -c "$JOB" --dry-run

# 先预检 verifier 沙箱，再启动 Harbor job。
bash "$(dirname "$JOB")/run_rollout.sh"
```

生成的启动脚本先在当前 Docker daemon 上检查 verifier 的只读沙箱，再开始 trials。预检不调用模型，也不验证 solver 许可证。各 verifier 内部还会保存 `sandbox_preflight.log`。可通过 `ALE_HARBOR_BIN` 选择其他 Harbor 可执行文件。

可选变量 `ALE_JUDGE_AUTH_B64` 仅向 verifier 提供已授权的 Codex `auth.json`。不要将认证值写入提交的 YAML 或日志。AppArmor、旧导出更新及补评见[导出指南](docs/stage7_harbor_export.md)。

在同一套导出任务上评测其他 candidate 模型，使用 [model_client.py](src/integrations/model_client.py)：

```bash
.venv-harbor/bin/python -m src.integrations.model_client "$JOB" \
  --agent terminus-2 \
  --model "openai/$CANDIDATE_MODEL" \
    base_url="$CANDIDATE_API_BASE" api_key_env=CANDIDATE_API_KEY \
    api_format=openai_chat_completions \
  --dry-run
```

先设置模型、endpoint 和认证环境变量，移除 `--dry-run` 后执行。重复 `--model` 可比较多个模型。同一个 job 的模型共用所选 agent：`terminus-2`（默认）、`pi` 或 `codex`；各任务保留其打包时的 judge。Codex 需要 Responses 兼容 endpoint，Responses 调用可能需要的可选依赖见模块说明。

| Verifier 输出 | 含义 |
|---|---|
| `judge_result.json` | 逐 criterion 的 verdict、数值观测、协议观测与证据 |
| `score_breakdown.json` | 代码复算的数值比较、协议扣减、分组及总分 |
| `evaluation_status.json` | `scored`、`unassessable` 或评测 `error` |
| `reward.json` | 仅在总分有效时写出的数值 reward |

Python 检查 criterion 和 observation 覆盖、复算容差比较，并按固定权重及组间分配汇总。科学 verdict 遵循 rubric 的 evaluation instructions。协议扣减对受影响 criterion 的贡献应用 `1 − 0.20 × protocol_penalty_share`。Candidate 可以正常得到零分；评测故障或证据无法判定时只保留诊断，不生成数值 reward。

**评分审核（Verifier/grading audit）** 在 candidate rollout 和自动评分结束后进行。审核人员对照候选提交和固定评分标准，复核所选 trial 的逐项判定、证据引用和分数计算，区分候选 agent 的失败与评测端故障。

根目录的 [run_candidate_rollout.sh](run_candidate_rollout.sh) 是早期直接使用 sbx 的 smoke 工具。正式评测使用导出的 Harbor job 和独立 verifier。

## 构造消融实验

`configs/ablation/<target>/` 保存公开目标、资源与时间预算，以及和完整工厂流程（D）比较所需的启动器。

| 组别 | 构造方式 |
|---|---|
| A | 一次 synthesis rollout 生成任务、参考证据、rubrics 与环境配方 |
| B | K 次独立 synthesis rollout，按记录的规则选出一个，再执行下游 candidate 评测 |
| C | 多阶段合成。Stage 4 最多一轮路由和一次规划 worker 调用。Stage 5 最多一次复现 worker 尝试，另行执行 finalise。 |
| D | 完整工厂流程，包含路由调度的规划、复现与修复 |

下面的[复现指南](#复现指南)以 OSQP Table 5 为例，说明如何恢复输入、启动各组实验并核对导出结果。

新增目标时，复制 [template](configs/ablation/template/)，填写配置后只运行一次 `python "$T/prepare_c.py" "$T"`。已有 `C-generated/` 的目标直接使用现有配置。

## 复现指南

与论文结果对照时，请使用**中文实现**。英文版供阅读参考。先按[环境配置说明](#安装与运行环境)准备 Python 3.12，再从所选版本的根目录用 Bash 执行下列命令。合成任务时激活 `.venv`，Harbor 使用独立的 `.venv-harbor`。

| 目标 | 入口 | 所需材料 |
|---|---|---|
| 离线检查流程 | [配置检查](#离线检查) | 源码及 Python 依赖 |
| 从论文合成新任务 | [D 组完整流程](#d-组完整流程) | 模型访问权限、论文材料、沙箱及求解器环境 |
| 对比合成方法 | [A 组和 B 组](#a-组和-b-组)或 [C 组](#c-组) | 匹配的实验输入、代码版本和资源预算 |
| 评测已有任务 | [Harbor 评测](#harbor-评测) | 完整的本地导出批次或单独提供的任务包 |

### 离线检查

```bash
bash configs/clarabel/run_clarabel.sh --check-only
T=configs/ablation/osqp-table-5
bash "$T/C-generated/run_c.sh" --check-only
```

第一条命令应列出 Clarabel 的七个阶段，最后一条应提示已加载 C 组前五个阶段的配置。这两项检查不会调用模型，也不会确认论文文件、预算内容、镜像或许可证是否可用。下文的 A/B 预检还会检查本地输入路径是否存在。

### D 组完整流程

以 [Clarabel 配置](configs/clarabel/) 为例。先确认模型可用，检查本机 `sbx` 路径、Docker 镜像、求解器许可证及认证信息。以下命令会实际调用模型并消耗计算资源。

```bash
bash configs/clarabel/run_clarabel.sh
```

根据终端打印的路径，核对各工作流的状态、实际使用的 `task_construction.yaml` 和 `harbor_export.yaml`，以及 `batch.json` 的逐项导出结果。导出成功只表示打包完成。候选执行前，请按 [Stage 8 任务包审核指南](docs/stage7_harbor_export.md)核对科学结果与评分标准。与指定实验对比时，须使用对应的预设，并核对本轮发现的提交版本、数据集和选中工作流。例如 [OSQP Table 5](configs/osqp/_presets/table5/first_five_stages.yaml) 有独立的 Stage 1–5 配置。

### 本地路径和输入材料

压缩包不含历史 `runs/`、`jobs/`、外部工作区、私有镜像、凭据及 22 个预构建任务包。中英文版并排解压时默认共用相邻工作区，运行两个版本时请将输出分开保存。

| 设置 | 本地配置方法 |
|---|---|
| `runs/` 和 `jobs/` | 新运行会写入相应记录。指向旧 `check-*` 或 trial 的输入路径需要对应的真实文件，仅创建空目录无法恢复输入。 |
| `../paper2ale-anon-workspaces/` | 默认存放外部快照、复现工作区、任务工作区和导出包。具体位置以各 YAML 为准。 |
| `ALE_ABLATION_B_ROOT` | 可将 B 组的复现工作区、任务工作区及导出包放到另一块磁盘。日志仍保存在 `runs/ablation/` 下。 |
| `ALE_HARBOR_BIN` | 可覆盖导出脚本使用的 Harbor 程序路径，默认值为 `.venv-harbor/bin/harbor`。 |

### A 组和 B 组

[24 个目标](configs/ablation/)都引用了历史 Stage 1 快照。请在本地配置副本中调整路径。以 [OSQP Table 5](configs/ablation/osqp-table-5/target.yaml) 为例，联网时先把指定版本的源码下载到一个新目录。

```bash
T=configs/ablation/osqp-table-5
SRC=../reproduction-inputs/osqp
git clone --no-checkout https://github.com/osqp/osqp.git "$SRC"
git -C "$SRC" checkout --detach 1572ae068e9ce9ca723cf8223548ade1ff7acc29
git -C "$SRC" rev-parse HEAD
```

1. 将输出的 SHA 与 `$T/target.yaml` 中的 `repository_and_revision[0].commit_sha` 比对。将 `repository_and_revision[0].snapshot_ref.ref` 填为实际路径 `../reproduction-inputs/osqp`。也可使用 URL 和提交版本匹配、归档文件可访问的 Stage 1 `snapshot.json`。
2. 将 `paper.ref` 指向指定的 2020 年期刊版论文。按 `target_experiment.data_refs` 核对 Maros–Mészáros 数据集版本。若使用本地数据，把对应的 `ref` 指向数据文件或目录。保留 138 个实例、求解器设置、两档精度和计时协议。
3. 核对 `$T/ab.env` 中的预设、模型、时限及 `B_SELECTION_RULE`。先单独执行预检，补齐所有缺失输入后再启动实验。

```bash
bash "$T/run_ab.sh" "$T" check
```

```bash
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B
```

A 组执行一次合成。B 组独立执行三次，由实验者在候选评测前按 `ab.env` 中的 `B_SELECTION_RULE` 选择一次结果，记录各次评分、选择理由和选中的 input ID。分别使用各组选中且状态为 `constructed` 的运行所打印的导出配置。

```bash
EXPORT_CONFIG=/path/to/selected/harbor_export.yaml
.venv-harbor/bin/python -m src.stages.harbor_export.batch --config "$EXPORT_CONFIG"
```

### C 组

使用现有的 `C-generated/` 配置。仓库已包含 [Table 5 的资源预算](configs/osqp/_presets/table5/budgets.yaml)。请将 [Stage 3 预设](configs/ablation/presets/osqp-table-5/quality_suitability_triage.yaml)中的 `runtime.collection.local_pdfs.paper_1` 指向 A/B 使用的同一篇 PDF。

**其余 23 个目标**引用的 `planning_budget.json` 来自历史运行。请按 `C-generated/first_five_stages.yaml` 找到 Stage 3 和 Stage 4 的实际配置，将 `runtime.budget_profile` 与 `budget_path` 指向对应预算文件。核对文件中的 `profile_ref` 与 `budget_profile_ref` 是否一致。如 `c.yaml` 提供了 `d_budget_source.s4_budget.sha256`，再比对文件的 SHA-256。若拿不到原始预算，请把重建或替代预算的运行单独标明，直接套用通用默认值可能改变实验条件。

```bash
T=configs/ablation/osqp-table-5
bash "$T/C-generated/run_c.sh" --no-reuse
```

后续脚本默认选择最近更新的 C 组运行。Stage 5 生成最终记录后，将 `CHECK` 设为刚核对过的运行目录，通过 `--check-dir` 指定该次运行。确认选中的工作流和源码版本，再构建并导出任务。

```bash
CHECK=runs/ablation/osqp-table-5/C/check-REPLACE_ME
bash "$T/C-generated/c_task_construction.sh" --check-dir "$CHECK" --check-only
bash "$T/C-generated/c_task_construction.sh" --check-dir "$CHECK"
```

### Harbor 评测

已有完整导出包时可跳过合成。请先确认待评测版本已通过 [Stage 8 任务包审核](docs/stage7_harbor_export.md)。本机 Stage 7 生成的批次可按[评测步骤](#candidate-评测)使用 `rollout_job.yaml` 和 `run_rollout.sh`。若移动过整个批次，先检查数据集、启动脚本和 verifier 的路径。

若单独解压了一个 **Table 5 任务包**，将 `TASK` 指向含 `task.toml` 的目录，选用对应的 rollout 配置。按 [Harbor 指南](docs/stage7_harbor_export.md)分别配置候选和 verifier 的认证信息，将私有参考材料保留在候选工作区之外。

```bash
TASK=/path/to/unpacked/osqp-table-5
JOB=configs/ablation/osqp-table-5/harbor_rollout.yaml
.venv-harbor/bin/harbor run -c "$JOB" --path "$TASK" --dry-run
```

核对最终配置并检查 verifier 环境后，去掉 `--dry-run` 启动真实评测。查看 `evaluation_status.json`、`judge_result.json` 和 `score_breakdown.json`。缺少 `reward.json` 与有效零分应分开记录。汇总时保留目标清单、模型与执行框架版本、资源限制，以及失败和未完成的试验记录。

## 目录与开发

| 路径 | 内容 |
|---|---|
| `configs/` | 各论文配置、共享策略与预算、主入口及消融配置 |
| `src/agents/` | Agent 适配器与 prompts |
| `src/contracts/`、`schemas/` | Pydantic contracts、语义校验与 JSON Schemas |
| `src/stages/` | 阶段编排与产物交接 |
| `src/runtime/`、`src/sandbox/` | Codex 执行、日志、资源授权及沙箱生命周期 |
| `src/integrations/` | GitHub、论文、taskspace 与 candidate 模型接入 |
| `scripts/manual_checks/` | 联调、预检、筛选与接续工具 |
| `tests/` | 离线 contract、阶段、隔离、产物保留及导出回归测试 |
| `docs/` | 阶段指南及研究、设计说明 |
| `runs/`、`jobs/` | 本地运行记录与 Harbor jobs，不提交 Git |
| `../paper2ale-anon-workspaces/` | 源码快照、复现工作区、taskspaces 与导出包 |

离线回归测试：

```bash
.venv/bin/python -m pytest tests
```

Contract 定义位于 `src/contracts/models/`。全局 schema CLI 目前注册 discovery，其他已实现阶段通过各自的 `run.py` 导出。[Stage 6 设计](docs/stage6_task_construction_plan.md)、[verifier 训练研究](docs/verifier_cold_start_and_iterative_rl_plan.md)等文档含规划内容，当前操作以上述可执行入口为准。

## 第三方声明

验证器中的第三方策略文件保留了上游的[许可条款](src/stages/harbor_export/verifier_policy/LICENSE)与[署名声明](src/stages/harbor_export/verifier_policy/NOTICE)。
