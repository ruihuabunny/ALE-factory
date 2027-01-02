# Asynchronous ADMM · 2026

[Geo-Distributed Workload Scheduling of Cloud Data Centers through Consensus-Based Asynchronous Decentralized Algorithm](https://doi.org/10.1109/TCC.2026.3721771)  
IEEE Transactions on Cloud Computing (TCC) · [作者仓库](https://github.com/xiaosky9911/TCC_Asychronous-ADMM)

## 运行

在 ALE-factory 根目录解压。入口链接到已有的 `configs/_shared/run_main.sh`，预算引用 `configs/_shared/budgets.yaml`。

用以下命令离线检查配置。

```bash
./configs/asynchronous_admm/run_asynchronous_admm.sh --check-only
```

正式运行会调用模型、准备仓库与沙箱，并执行到 Harbor 导出。候选 rollout 另行启动。

```bash
./configs/asynchronous_admm/run_asynchronous_admm.sh
```

## 实验范围

- 对 `need_data_N4.xlsx` 和 `need_data_N8.xlsx` 分别用 `Centralized_cost.py` 重算集中式目标值。核对需求缩放、取整和目标值口径。
- 同步和异步入口分别为 `RE_Synchronous.py` 和 `RE_Asynchronous.py`。每个区域对应一个 MPI rank。核对依赖集合大小与邻居数，避免把 N8 参数直接套到 N4。
- 比较固定和随机延迟时，记录拓扑、最大滞后、惩罚参数、停止准则、归一化残差、目标差距和用时。N16 视资源及许可情况再做，本轮暂不做 N32。
- 仓库 README 的代码引用年份为 2025，发现配置采用期刊发表年份 2026。保留模板的许可检查，核对学术用途说明、MPI 进程通信和多进程授权情况。

## 配置边界

- Stage 3 的 `runtime.collection.description` 提供筛选方向。实际 workflow 由发现与规划决定。核对 Stage 1 固定的 commit、论文版本和 Stage 4 的计划。
- Stage 1–5 的 YAML 并发上限设为 1，关闭 Stage 3 并行分析。Stage 5 每个 workflow 使用 24 个逻辑核、32 GiB 内存和 36,000 秒总预算。Gurobi WLS 域名沿用 `token.gurobi.com`。
- 共享入口及 Stage 6 内部调度保持原样。单独启动的其他项目、MPI 进程和求解器线程不受该并发上限约束。
- 运行索引在 `runs/integration-asynchronous-admm/`。入口自动填写 Stage 6 的 `inputs` 和 Stage 7 的 `manifests`。离线检查不验证实际授权、数据可用性、编译或数值复现。
