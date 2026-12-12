# ALE 合成消融配置

适配 ALE-factory 的 `ablation` 分支（`bb95026`）。在服务器的仓库根目录、已安装项目依赖的 Python 环境中操作。每个目标保存一份填写好的配置。

```bash
T=configs/ablation/osqp-basic-qp
cp -r configs/ablation/templates "$T"
```

| 文件 | 在服务器填写的内容 |
|---|---|
| `target.yaml` | 公共论文、原始仓库及固定 SHA、目标实验范围、数据、可用环境与工具。A/B 共用。 |
| `ab.env` | 同目标的 baseline 与 Harbor preset、模型、权限、A/B 时限、B 的 K 和选择规则。 |
| `c.yaml` | D 实际使用的 S1–S5 配置入口、D 的 attempt 时限分配、外层时间预算。 |
| `c_task_construction.yaml` | 保存本目标的 Stage 6 设置。后续入口从选中的 C 组运行自动填入报告、序列、快照、复现目录及环境记录。 |

## A: single rollout 和 B: independent rollout best-of-K

在 `BASELINE_CONFIG` 填该 target 生效的 `baseline_reproduction.yaml`。stage 从其 `runtime.sandbox` 读取镜像、CPU、内存和网络规则。单次合成时限来自命令行。A/B 运行同一份 target，各次使用独立的 input ID、sandbox 和工作目录。检查 `ab.env` 中的模型、搜索与网络设置和该目标实验的约定一致。

| target | 仓库内的 baseline preset | CPU / RAM |
|---|---|---|
| OSQP Basic QP | `configs/osqp/_presets/basic_qp/baseline_reproduction.yaml` | 24 / 16 GiB |
| OSQP Table 5 | `configs/osqp/_presets/table5/baseline_reproduction.yaml` | 24 / 8 GiB |
| WPF | `configs/wpf/baseline_reproduction.yaml` | 24 / 16 GiB |
| Clarabel、IPP、QOCO | `configs/{clarabel,ipp,qoco}/baseline_reproduction.yaml`，选对应目录 | 24 / 32 GiB |

```bash
bash "$T/run_ab.sh" "$T" check
bash "$T/run_ab.sh" "$T" A
bash "$T/run_ab.sh" "$T" B
```

`check` 渲染 prompt 并检查本地材料路径、preset 和预算。源码可指向 Stage 1 的 `snapshot.json` 或含固定 commit 的 Git checkout。正式 stage 会绑定源码，建立 sandbox。B 顺序调用 K 次；一条失败后继续后续独立调用。脚本检查声明的预算分配，B 的合计为 K × 单次时限 + 选择及编排预留。选择过程由实验者按预登记规则执行，记录实际开销和选中的唯一 input ID。

每次调用后查看 `runs/ablation/<target_id>/<input_id>/run.json`。状态为 `constructed` 时，其 `harbor_config` 给出这一条的导出配置。A 和 B 选中的结果可分别执行 `python -m src.stages.harbor_export.batch --config <该条的harbor_export.yaml>`。

## C:multi-stage single rollout 的预算和独立运行

生成器从服务器上对应目标的 D 配置复制各 stage 设置。D 如有命令行覆盖，请把生效值填进源 preset 副本或 C 的分配表。复制后的 S1 快照进入 `repo-discovery_ablation/<target>/C`，S5 工作目录进入 `workspaces_ablation/<target>/C`，运行日志进入 `runs/ablation/<target>/C`。

| 阶段 | C 的配置 | D 的合并口径 |
|---|---|---|
| S4 复现规划 | `runtime.max_attempts: 1`，`runtime.timeout_s: 总和` | 每个 worker dispatch 允许的尝试。D 每次等额时可直接从 D 的 `max_attempts × timeout_s` 计算。 |
| S5 baseline | `runtime.attempt_limit: 1`，四个 `runtime.workers.*.timeout_s` 均取同一总和 | 同一目标所有 D baseline worker attempts 的分配。四种 worker 共用 attempt 总数，C 由 router 选择其中一种。 |
| S5 其他调用 | 沿用 D 的 inspection、build、router、finalise 设置 | 它们有独立的调用预算，均不占 worker attempt 数。 |

例如 D 的三个 S5 worker attempts 分别分到 4800、4800、7200 秒，在 `c.yaml` 填 `d_s5_worker_attempt_timeouts_s: [4800, 4800, 7200]`。生成的 C 只有一个 16800 秒的 worker attempt。等额时可填 `[{count: 3, timeout_s: 4800}]`。默认按 D 分配求和。目标若填写了 `c_s5_worker_timeout_s`，四类 worker 共用该值。按实耗设置的目标在 `c.yaml` 记录逐次 `elapsed_s`，手工配置则记录预算算式。

S4 的原生 YAML 只有一个 `runtime.timeout_s`，router 等调用也会读取这个合并后的值。`max_attempts` 管一次 dispatch 内的重试，router 仍可发起后续规划或 repair round。S5 的 `attempt_limit` 则约束整个 workflow 的 worker 总次数。

两个 stage 都按剩余 wall clock 截断单次调用。S4 的可用时间为 `max_seconds − 已用时间`；S5 worker 的可用时间为 `total_timeout_s − finalise_reserve_s − 已用时间`。生成器核对配置的秒数与预留，发现窗口过小时给出下界。外层 cap 默认继承 D，可在 `c.yaml` 显式覆盖。若调整了 cap，请连同 D 的原值记录；启动后仍以当时剩余时限为准。

新目标先用 `python "$T/prepare_c.py" "$T"` 生成入口。已有 `C-generated/` 的目标可以直接运行。

```bash
"$T/C-generated/run_c.sh" --check-only
"$T/C-generated/run_c.sh" --no-reuse
```

运行前核对 D 的入口指向本目标；C 使用独立的 discovery 时，核对其产出的论文、SHA、数据版本和选中序列与 A/B 一致。多仓库目标沿用该目标的完整 baseline bindings。需要更改尚未启动的生成配置时可以直接编辑 `C-generated/` 中的 YAML；新一版实验请保存在单独目录。

已有 C 组运行记录时，直接执行本目标的后续入口。脚本会从最近更新的运行取出 Stage 4 计划、Stage 5 最终结果、环境记录及对应仓库，沿用本目标的构建与 Harbor 配置。

```bash
"$T/C-generated/c_task_construction.sh" --check-only
"$T/C-generated/c_task_construction.sh"
```

用 `--check-dir check-xxxx` 指定某次运行，也可传入该运行的完整目录或 `manual_check.json` 路径。若该轮尚未产出 Stage 5 最终记录，脚本会指出缺失项并退出。Stage 6 的日志与配置保存在该任务的 `C/task_construction/<check>/<配置标识>/` 下。构建完成后导出本次任务，终端会显示 Harbor 数据集路径。若导出中断，重新运行同一命令会复用已构建的任务。
