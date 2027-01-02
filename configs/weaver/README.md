# Weaver · 2020

[Weaver: Efficient Coflow Scheduling in Heterogeneous Parallel Networks](https://www.cs.rice.edu/~eugeneng/papers/IPDPS20.pdf)  
IEEE International Parallel and Distributed Processing Symposium (IPDPS) · [作者仓库](https://github.com/sunnyxhuang/weaver)

## 运行

在 ALE-factory 根目录解压。入口链接到已有的 `configs/_shared/run_main.sh`，预算引用 `configs/_shared/budgets.yaml`。

用以下命令离线检查配置。

```bash
./configs/weaver/run_weaver.sh --check-only
```

正式运行会调用模型、准备仓库与沙箱，并执行到 Harbor 导出。候选 rollout 另行启动。

```bash
./configs/weaver/run_weaver.sh
```

## 实验范围

- 用 `src/CMakeLists.txt` 构建 `Ximulator`，核对 Gurobi C++ 头文件、库和 ABI。Linux 配置会查找旧版 `libgurobi70.so`，记录实际链接的版本。若需适配脚本和日志，保留改动。
- 按论文表 IV 恢复配置，先跑相同 trace 下的 K=1 单网络 Varys 基准。再按图 5 对比 K=2、3、4 时的 Weaver、WS-LB 和 Rapier。
- 用各配置的平均 CCT 除以基准平均 CCT。核对完成数和单位，逐组保存日志，防止并发运行覆盖同名文件。

## 配置边界

- Stage 3 的 `runtime.collection.description` 提供筛选方向。实际 workflow 由发现与规划决定。核对 Stage 1 固定的 commit、论文版本和 Stage 4 的计划。
- Stage 1–5 的 YAML 并发上限设为 1，关闭 Stage 3 并行分析。Stage 5 每个 workflow 使用 24 个逻辑核、32 GiB 内存和 36,000 秒总预算。Gurobi WLS 域名沿用 `token.gurobi.com`。
- 共享入口及 Stage 6 内部调度保持原样。单独启动的其他项目、MPI 进程和求解器线程不受该并发上限约束。
- 运行索引在 `runs/integration-weaver/`。入口自动填写 Stage 6 的 `inputs` 和 Stage 7 的 `manifests`。离线检查不验证实际授权、数据可用性、编译或数值复现。
