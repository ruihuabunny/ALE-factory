# CaWoSched · 2025

[Carbon-Aware Workflow Scheduling with Fixed Mapping and Deadline Constraint](https://doi.org/10.1145/3754598.3754673)  
International Conference on Parallel Processing (ICPP) · [作者仓库](https://github.com/KIT-EAE/CaWoSched)

## 运行

在 ALE-factory 根目录解压。入口链接到已有的 `configs/_shared/run_main.sh`，预算引用 `configs/_shared/budgets.yaml`。

用以下命令离线检查配置。

```bash
./configs/cawosched/run_cawosched.sh --check-only
```

正式运行会调用模型、准备仓库与沙箱，并执行到 Harbor 导出。候选 rollout 另行启动。

```bash
./configs/cawosched/run_cawosched.sh
```

## 实验范围

- 用同一组 DAG、固定映射和 setup 运行 `deploy/multi_machine_scheduler`。先检查可行性，再比较 slack、press 及其变体的碳成本。
- 用同一变体开启和关闭局部搜索做配对，保留工作流、处理器数、截止时间及运行时间。
- 小实例用 `ILP/multiple_machines_no_freezing_hetero.py` 的 `--graph`、`--mapping`、`--setup` 求解。记录终止状态、界和 gap。只有证实最优后才计算与最优解的差距。

## 配置边界

- Stage 3 的 `runtime.collection.description` 提供筛选方向。实际 workflow 由发现与规划决定。核对 Stage 1 固定的 commit、论文版本和 Stage 4 的计划。
- Stage 1–5 的 YAML 并发上限设为 1，关闭 Stage 3 并行分析。Stage 5 每个 workflow 使用 24 个逻辑核、32 GiB 内存和 36,000 秒总预算。Gurobi WLS 域名沿用 `token.gurobi.com`。
- 共享入口及 Stage 6 内部调度保持原样。单独启动的其他项目、MPI 进程和求解器线程不受该并发上限约束。
- 运行索引在 `runs/integration-cawosched/`。入口自动填写 Stage 6 的 `inputs` 和 Stage 7 的 `manifests`。离线检查不验证实际授权、数据可用性、编译或数值复现。
