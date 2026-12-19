# ALE 合成消融配置

在仓库根目录激活项目的 Python 环境。每个目标使用独立目录。已有目标可直接设置 `T`，例如下方的 OSQP Basic QP。

```bash
T=configs/ablation/osqp-basic-qp
```

新增目标时，改用下列命令复制模板。选择尚不存在的目录名，填写各文件后再运行检查。

```bash
T=configs/ablation/my-target
test ! -e "$T" && cp -a configs/ablation/template "$T"
```

| 文件 | 需要核对的内容 |
|---|---|
| `target.yaml` | A/B 共用的论文、源码快照与固定 SHA、数据、实验范围和工具。 |
| `ab.env` | A/B 合成预设、模型、权限、时限、K 和选择规则，以及导出使用的 `HARBOR_CONFIG`。 |
| `c.yaml` | `d_first_five_config` 选定的基础配置、D 组预算依据、C 组时限和目标范围。 |
| `c_task_construction.yaml` | C 组 Stage 6 设置。后续入口从已有运行绑定报告、序列、快照、复现目录和环境记录。 |

**迁移到新机器时**，先将 `target.yaml` 中的输入指向本机的同版本文件，并检查 `ab.env` 中的预设与可执行文件路径。已有 `C-generated/first_five_stages.yaml` 使用原服务器的绝对路径。请将 Stage 1、4、5 的 `config` 分别指向本目标 `C-generated/` 中的 `repo_discovery.yaml`、`reproducibility_analysis.yaml` 和 `baseline_reproduction.yaml`。可使用相对仓库根目录的路径。保留历史记录中的来源信息。

## A 组单次合成与 B 组独立合成后择优

`run_ab.sh` 从 `ab.env` 读取 `BASELINE_CONFIG`。OSQP Table 5 的 A 组单独使用 `A_BASELINE_CONFIG`。下表列出仓库中 `configs/ablation/presets/` 下的合成沙箱配置，取自 `runtime.sandbox`。Harbor 候选评测另行配置。

| 目标 | 组别 | 合成预设 | CPU | 内存 |
|---|---|---|---:|---:|
| OSQP Basic QP | A, B | `osqp-basic-qp/ab_synthesis.yaml` | 24 | 32 GiB |
| OSQP Table 5 | A | `osqp-table-5/a_synthesis.yaml` | 24 | 32 GiB |
| OSQP Table 5 | B | `osqp-table-5/baseline_reproduction.yaml` | 2 | 4 GiB |
| Clarabel, WPF | A, B | `{clarabel,wpf}/baseline_reproduction.yaml` | 24 | 16 GiB |
| IPP, QOCO | A, B | `{ipp,qoco}/baseline_reproduction.yaml` | 24 | 32 GiB |
| Compressed sensing, fast path planning | A, B | `{compressed-sensing,fast-path-planning}/baseline_reproduction.yaml` | 24 | 32 GiB |
| Rimless wheel, state polynomial | A, B | `{rimless-wheel,state-polynomial}/baseline_reproduction.yaml` | 24 | 32 GiB |

花括号表示可选目录，按目标选择一个。先执行 `check`，确认本地材料、预设、预算和输出路径通过检查，再按需执行 A 或 B。源码可使用 Stage 1 的 `snapshot.json` 或固定提交的 Git 工作区。

```bash
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B
```

A 运行一次。B 顺序执行 `B_K` 次独立合成，每次分配独立的 input ID、沙箱和工作区。一次失败后继续后续调用。B 的预算包含 `B_K × B_TIMEOUT_S` 以及选择和编排预留。实验者在候选评测前按 `B_SELECTION_RULE` 选择结果，记录各次开销、评分依据及选中的 input ID。

查看 `runs/ablation/<target_id>/<input_id>/run.json`。若状态为 `constructed`，将其中的 `harbor_config` 路径传给 `.venv-harbor/bin/python -m src.stages.harbor_export.batch --config PATH`，分别导出 A 和 B 入选结果。

## C 组的调用限制与预算

已提交的 24 个目标使用以下限制。[启动器](../run_c.py)在本次进程中拼接提示词，向 router 指定预期动作。YAML 限制调用次数。若前置条件不满足，阶段可能提前结束。

- **Stage 4** 设置 `max_rounds: 1`、`max_calls: 2`、`max_attempts: 1`。具备规划条件时，提示词要求 router 首轮选择 `finalize`。同一个 worker 接收序列规划与全局归并提示词，一次提交完整计划。没有第二轮规划或修复。
- **Stage 5** 设置 `attempt_limit: 1`。有获准的工作时，提示词要求 router 首轮选择 `reproduce_sequence`。worker 同时接收复现和 finalise 提示词，在一次尝试中执行、核验并保存证据。独立的 finaliser 根据实际终态出具报告。环境检查、构建、路由和 finalise 有各自的调用预算。

`prepare_c.py` 从 `d_first_five_config` 读取基础配置。若 D 组使用命令行覆盖，需在预设副本或预算表中记录生效值。Stage 4 按 `d_s4_attempt_timeouts_s` 合并一次 dispatch 的时限，该字段为 `null` 时使用基础配置的 `max_attempts × timeout_s`。router 和 worker 共用合并后的单次时限。

Stage 5 将 `d_s5_worker_attempt_timeouts_s` 求和，例如 `[4800, 4800, 7200]` 对应一次 16,800 秒的尝试。等额分配可写为 `[{count: 3, timeout_s: 4800}]`。若设置 `c_s5_worker_timeout_s`，四类 worker 的超时均采用此值。请在 `c.yaml` 中记录分配或实耗依据。

实际调用受剩余时间限制。Stage 4 可用 `max_seconds − 已用时间`，Stage 5 worker 可用 `total_timeout_s − finalise_reserve_s − 已用时间`。在 `c.yaml` 中核对外层时限、预留及其依据。

## 生成与运行 C 组

仅在新目标没有 `C-generated/` 时执行 `python "$T/prepare_c.py" "$T"`。生成器会拒绝覆盖已有目录。它从基础配置继承 Stage 4 的 `max_rounds` 和 `max_calls`，请核对生成结果是否满足上面的单轮限制。已有目标先核对本机路径，再运行检查。

```bash
"$T/C-generated/run_c.sh" --check-only
"$T/C-generated/run_c.sh" --no-reuse
```

独立 discovery 时核对论文、SHA、数据版本和序列范围。多仓库目标需保留完整的 baseline bindings。默认在 `../ALE-factory-workspaces/` 下分别使用 `repo-discovery_ablation/<target>/C` 和 `workspaces_ablation/<target>/C` 保存快照及工作区，日志位于 `runs/ablation/<target>/C`。

Stage 5 最终记录生成后，用以下入口核对交接内容、构建任务并导出到 Harbor。

```bash
"$T/C-generated/c_task_construction.sh" --check-only
"$T/C-generated/c_task_construction.sh"
```

默认选择最近更新的运行。可用 `--check-dir check-xxxx`、完整目录或 `manual_check.json` 路径指定记录。Stage 6 日志和配置位于 `C/task_construction/<check>/<配置标识>/`。若导出中断，重跑同一命令可复用匹配的已构建任务。
