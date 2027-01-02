# LLAMP · 2024

[LLAMP: Assessing Network Latency Tolerance of HPC Applications with Linear Programming](https://doi.org/10.1109/SC41406.2024.00070)  
International Conference for High Performance Computing, Networking, Storage and Analysis (SC) · [作者仓库](https://github.com/spcl/llamp)

## 运行

在 ALE-factory 根目录解压。入口链接到已有的 `configs/_shared/run_main.sh`，预算引用 `configs/_shared/budgets.yaml`。

用以下命令离线检查配置。

```bash
./configs/llamp/run_llamp.sh --check-only
```

正式运行会调用模型、准备仓库与沙箱，并执行到 Harbor 导出。候选 rollout 另行启动。

```bash
./configs/llamp/run_llamp.sh
```

## 实验范围

- 先核对 MPI、LULESH、liballprof、Schedgen、LogGOPSim 的构建和路径。按上游示例用 `scripts/lp_gen.py` 追踪 8 个 MPI rank 的 LULESH，参数为 `-i 100 -s 8`。留存 trace 与 LP/MPS 的对应关系。
- 用同一个模型运行 `mpi-dep-graph/main.py` 的 `-a sensitivity` 和 `-a buffer`。记录扫描范围、时间单位、基准运行时间和容忍阈值，核对上游示例的 1% 设定。
- 这是单机缩小实验。若缺少原始集群 trace，明确标记范围，区分 LP 预测、模拟和实际注入延迟的测量。

## 配置边界

- Stage 3 的 `runtime.collection.description` 提供筛选方向。实际 workflow 由发现与规划决定。核对 Stage 1 固定的 commit、论文版本和 Stage 4 的计划。
- Stage 1–5 的 YAML 并发上限设为 1，关闭 Stage 3 并行分析。Stage 5 每个 workflow 使用 24 个逻辑核、32 GiB 内存和 36,000 秒总预算。Gurobi WLS 域名沿用 `token.gurobi.com`。
- 共享入口及 Stage 6 内部调度保持原样。单独启动的其他项目、MPI 进程和求解器线程不受该并发上限约束。
- 运行索引在 `runs/integration-llamp/`。入口自动填写 Stage 6 的 `inputs` 和 Stage 7 的 `manifests`。离线检查不验证实际授权、数据可用性、编译或数值复现。
