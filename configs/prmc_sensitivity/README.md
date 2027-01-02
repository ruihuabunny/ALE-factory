# prMC sensitivity · CAV 2023

[Efficient Sensitivity Analysis for Parametric Robust Markov Chains](https://arxiv.org/abs/2305.01473) · [作者仓库](https://github.com/LAVA-LAB/prmc-sensitivity) · [论文实验生成器](https://github.com/LAVA-LAB/prmc-sensitivity/blob/581216d89faeae74b7b6598eec249bacffabf042/generate_experiments.py)

## 在 ALE-factory 根目录运行

解压后应有 `configs/prmc_sensitivity/`。入口沿用仓库的共享脚本软链接。先执行离线检查，再单独启动主实验。

```bash
./configs/prmc_sensitivity/run_prmc_sensitivity.sh --check-only
```

```bash
./configs/prmc_sensitivity/run_prmc_sensitivity.sh
```

正式运行会调用模型、准备 GitHub fork 和 sandbox，并将合成结果交给 Harbor 导出。运行索引位于 `runs/integration-prmc-sensitivity/` 下的独立目录。Stage 6 和 7 分别由入口填充 `inputs` 和 `manifests`。后续候选 rollout 另行启动。

## 实验范围

Stage 3 的 `runtime.collection.description` 提供以下范围。表号采用 arXiv 长版。以实际固定快照及其生成脚本核准实例。

| 实验 | 作者生成的入口 | 重点核对 |
| --- | --- | --- |
| Grid World，Tables 1–2 的子集 | `experiments/grid_world_partial.sh` | 五组 (Z,V) 为 (10,10)、(20,100)、(50,50)、(50,100)、(50,1000)。核对 .drn、对应的 _mle.json、pMC/prMC、k=1/10 和显式基线。 |
| 标准模型，Table 3 的子集 | `experiments/benchmarks_partial.sh` | 按生成器选取各模型族的实例。区分 pMC、参数共享的 prMC 和关闭参数共享的 prMC。核对模型、公式、参数赋值和有效的 k。 |

两组均使用 `generate_experiments.py` 生成的 partial 入口。直接调用 `all_experiments_partial.sh` 还会启动学习实验，超出本次范围。单独检查作者脚本时，应在隔离的源码工作副本根目录运行生成器，然后从 `experiments/` 启动相应脚本。生成的脚本含路径，移动工作副本后需在新位置重新生成。

**范围说明不强制过滤 workflow。** 主入口处理本轮发现的工作流，数量由实际发现和规划结果决定。审核 Stage 4 的计划时检查是否混入 learning 或 full 任务。如需按已知 ID 精确重跑 Stage 5，使用下列命令。该路径只执行到 Stage 5，不能筛掉一个 workflow 内部的单条 sequence。

```bash
preset=configs/prmc_sensitivity/_presets/first_five_stages.yaml
driver=scripts/manual_checks/manual_check_first_five_stages.py
# CHECK 指向已有的 manual_check.json，WF 指向列出的目标 workflow ID。
.venv/bin/python "$driver" --config "$preset" --rerun-check "${CHECK:?set CHECK}" --list-workflows
.venv/bin/python "$driver" --config "$preset" --rerun-check "$CHECK" --workflow-id "${WF:?set WF}"
```

## 运行环境与审核

- 与 ALE-factory 主模板共用预算和基础镜像。Stage 5 每次一个 workflow，24 逻辑核、32 GiB、36,000 秒。保留 Gurobi WLS 域名 `token.gurobi.com`。通过既有环境提供许可证，避免把密钥放进 YAML、源码快照或任务包。
- 上游 Dockerfile 使用 Stormpy 1.7.0 和 Gurobi 10.0.0。核对参数化模型支持、Python 和依赖兼容性。科学依赖由环境构建阶段处理。离线检查不测试镜像、联网授权或求解器。
- 每个有效组合核对原始 JSON、模型与参数、结果和导数，再对照 `output/slipgrid_partial_table.csv` 或 `output/benchmarks_partial_table.csv`。汇总表生成成功仍需检查子命令退出状态、超时、漏行及重复行。用实测耗时记录性能，避免把论文硬件上的秒数当作精确答案。
- 标准模型生成器会尝试 k=10。若实际参数不足 10 个，如 BRP(16,2) 的普通 pMC，先按原表确认不适用项并留证，不能把有效实例的运行错误一并排除。参数共享设置不同可能改变参数数目。
- `run_prmc.py` 在没有样本量时会随机生成。记录实际样本量和参数名的对应关系，复跑时复用同一实例。`run_pmc.py` 内部将验证步长设为 1e-5。区分启用和跳过梯度验证的命令。

## 版本

按 [ALE-factory 主实验模板](https://github.com/ruihuabunny/ALE-factory/tree/83e6c25c7a104ccbbd91aa9bf28f574258a9e3d9/configs/template) 制作。核对过的作者仓库版本为 `581216d89faeae74b7b6598eec249bacffabf042`。正式运行以 Stage 1 实际记录的 commit 为准。
