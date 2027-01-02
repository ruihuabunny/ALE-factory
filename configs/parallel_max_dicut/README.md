# Parallel Max-Dicut · 2022

[A Parallel Framework for Approximate Max-Dicut in Partitionable Graphs](https://doi.org/10.4230/LIPIcs.SEA.2022.10)  
International Symposium on Experimental Algorithms (SEA) · [作者仓库](https://github.com/NicoBertram/par-max-dicut)

## 运行

在 ALE-factory 根目录解压。入口链接到已有的 `configs/_shared/run_main.sh`，预算引用 `configs/_shared/budgets.yaml`。

用以下命令离线检查配置。

```bash
./configs/parallel_max_dicut/run_parallel_max_dicut.sh --check-only
```

正式运行会调用模型、准备仓库与沙箱，并执行到 Harbor 导出。候选 rollout 另行启动。

```bash
./configs/parallel_max_dicut/run_parallel_max_dicut.sh
```

## 实验范围

- 使用 C++20、OpenMP 和 TBB，核对构建检测到的 Gurobi、MOSEK 及可用算法。按论文核实输入图格式、方向和权重。
- 通过 `benchmark` 记录 `--partitioner`、`--seqmc`、`--merger` 以及局部搜索开关 `-o`。区分有向割 `dir`、反向割 `rev` 和无向割 `undir`。
- 扩展性实验分别记录线程数 `-t`、分区数 `-K` 和重复数 `-r`。保留各阶段计时，标注 24 核预算内实际覆盖的配置。

## 配置边界

- Stage 3 的 `runtime.collection.description` 提供筛选方向。实际 workflow 由发现与规划决定。核对 Stage 1 固定的 commit、论文版本和 Stage 4 的计划。
- Stage 1–5 的 YAML 并发上限设为 1，关闭 Stage 3 并行分析。Stage 5 每个 workflow 使用 24 个逻辑核、32 GiB 内存和 36,000 秒总预算。Gurobi WLS 域名沿用 `token.gurobi.com`。
- 共享入口及 Stage 6 内部调度保持原样。单独启动的其他项目、MPI 进程和求解器线程不受该并发上限约束。
- 运行索引在 `runs/integration-parallel-max-dicut/`。入口自动填写 Stage 6 的 `inputs` 和 Stage 7 的 `manifests`。离线检查不验证实际授权、数据可用性、编译或数值复现。
