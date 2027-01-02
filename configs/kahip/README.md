# KaHIP · 2018

[ILP-based Local Search for Graph Partitioning](https://doi.org/10.4230/LIPIcs.SEA.2018.4)  
International Symposium on Experimental Algorithms (SEA) · [作者仓库](https://github.com/KaHIP/KaHIP)

## 运行

在 ALE-factory 根目录解压。入口链接到已有的 `configs/_shared/run_main.sh`，预算引用 `configs/_shared/budgets.yaml`。

用以下命令离线检查配置。

```bash
./configs/kahip/run_kahip.sh --check-only
```

正式运行会调用模型、准备仓库与沙箱，并执行到 Harbor 导出。候选 rollout 另行启动。

```bash
./configs/kahip/run_kahip.sh
```

## 实验范围

- 构建时核对 `-DUSE_ILP=On`、Gurobi 头文件和链接库。用 `kaffpa` 生成初始划分，保存原文件，再通过 `ilp_improve --input_partition=...` 读取。
- 固定图、块数、权重、种子和不平衡上限，重算改进前后的割与块负载。记录当前快照与 SEA 2018 实现之间的差异。
- 仅在可解的小图上用 `ilp_exact` 交叉核验。局部模型最优不能推出全图最优。仓库示例图只用于调通，论文实验需另核对实例来源。

## 配置边界

- Stage 3 的 `runtime.collection.description` 提供筛选方向。实际 workflow 由发现与规划决定。核对 Stage 1 固定的 commit、论文版本和 Stage 4 的计划。
- Stage 1–5 的 YAML 并发上限设为 1，关闭 Stage 3 并行分析。Stage 5 每个 workflow 使用 24 个逻辑核、32 GiB 内存和 36,000 秒总预算。Gurobi WLS 域名沿用 `token.gurobi.com`。
- 共享入口及 Stage 6 内部调度保持原样。单独启动的其他项目、MPI 进程和求解器线程不受该并发上限约束。
- 运行索引在 `runs/integration-kahip/`。入口自动填写 Stage 6 的 `inputs` 和 Stage 7 的 `manifests`。离线检查不验证实际授权、数据可用性、编译或数值复现。
