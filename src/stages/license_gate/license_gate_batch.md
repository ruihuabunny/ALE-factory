# 多份 manifest 的 license gate 批处理

新增 `src/stages/license_gate/batch.py`。本脚本复用之前交付的单份 stage 入口及其路径、runtime 和 JSON 写入函数，现有 agent、evaluator、connector 和 contracts 的单份接口继续使用。

## 先区分三个范围

| 范围 | 当前处理方式 |
| --- | --- |
| 一份 manifest 中，选定 workflows 引用的多篇论文、多个数据集 | connector 已收集并去重；交给同一次分析 |
| 一份 manifest 中的一组 workflows | 现有 `run_license_gate()` 接收 `workflow_ids`，对这一组作出一个决定 |
| repo discovery 产出的多份 manifest | 新增 batch 层，逐份调用单份 stage，保留每份结果 |

`required_uses` 是按材料类型定义的规则，适用于各任务中的对应材料，不限制材料数量。无需在 policy YAML 中逐个填写仓库名、论文 ID 或数据集 ID；这些具体身份来自 manifest。

## 接入文件

将 `batch.py` 放到 `src/stages/license_gate/batch.py`。

当前 repo discovery 的 `discover()` 返回 `list[RepoManifest]`，同时将每个成功结果写入文件，并在该次运行的 `run.json` 中记录 `candidates[].manifest_ref`。批处理从这个索引读取固定的 manifest 文件，沿用 connector 对原始字节计算哈希的方式。

批处理只读取指定 discovery run 中 `status: completed` 的候选，不扫描整个历史 runs 目录。这里的 completed 表示产物生成成功；若项目需要先通过 repo assessment，应由调用方先筛选任务和 workflows。

## 命令行运行

在项目根目录、项目的 Python 环境中运行，替换实际 discovery run 路径：

```bash
python -m src.stages.license_gate.batch \
  --config configs/_shared/license_gate.yaml \
  --discovery-run /path/to/discovery-run/run.json
```

也可传入 `--output-root`、`--timeout-s`、`--model`、`--reasoning-effort`。优先级沿用单份入口：CLI > YAML > 默认值。`timeout_s` 按任务计算。

默认每份 manifest 建立一个任务，选择其中全部候选 workflows。批次按顺序执行，每份任务分别调用现有 agent 与 evaluator。一份失败、review 或 reject 都不终止剩余任务。

## 在 Python 中指定每份任务的 workflows

```python
from src.stages.license_gate.batch import LicenseGateJob, run_license_gate_batch

jobs = [
    LicenseGateJob(
        manifest_path="/path/to/repo_a/repo_manifest.json",
        workflow_ids=("workflow_a1", "workflow_a2"),
    ),
    LicenseGateJob(
        manifest_path="/path/to/repo_b/repo_manifest.json",
        workflow_ids=("workflow_b1",),
    ),
]

report = run_license_gate_batch("configs/_shared/license_gate.yaml", jobs)
```

`workflow_ids=None` 表示选择这一份 manifest 内的全部候选 workflows；显式空列表/元组是错误，不会扩展为全部。每个 ID 必须来自它对应的 manifest，不能把一组全局 workflow IDs 传给所有仓库。

如果希望逐个筛选 workflows，可为同一 manifest 建立多个任务，每个任务只传一个 workflow ID。默认把多个 workflows 放在同一个任务时，得到的是这组 workflows 的共同准入决定；其中一个阻塞条件可能使整组不能通过。批处理不会自动拆分或只保留通过的子集。

## 输出和后续 stage

每次批处理创建独立的 `license-gate-batch-*` 目录，包含：

- `config.yaml`：该批次共用的配置快照。
- `batch.json`：任务范围、运行状态、各项决定、错误和结果路径。
- `job-0001/` 等任务目录：单份 stage 的运行文件；成功时还保存固定入口 `decision.json`，失败时保存 `error.json`。

批次统计分别记录 `allow`、`review`、`reject`、`failed`。某个任务失败时其 decision 为 null，避免把运行错误混成许可证拒绝。只有运行失败才使批次状态变为 partial/failed；review/reject 仍属于成功完成的评估。

后续 stage 应从 `report["items"]` 中取 `status == "completed"` 且 `decision in {"allow", "review"}` 的项，使用其 `decision_ref`、`manifest_ref` 和 `workflow_ids`。两种许可决定同等直接放行，原始 review 和待查记录保留。批次没有一个覆盖全部仓库的准入决定。空批次明确记录 `total: 0`，没有可推进项。

CLI 退出码：有任务运行失败为 1；否则有 reject 为 3；allow/review 均为 0。原始决定及各类计数保留，退出码不能代替逐项读取记录。

实际核验接口仍沿用单份 stage 的 `verification_provider`；新增批处理不会补全尚未实现的事实核验。未提供核验时，仍按原 evaluator 产生 review/reject。

## 离线检查

将新增测试放到 `tests/test_license_gate_batch.py`，并保留先前的 `tests/test_license_gate_integration.py`，后者提供合成测试输入。

```bash
python -m unittest discover -s tests -p test_license_gate_batch.py -v
```

7 项离线集成测试已通过，覆盖不同 manifest 的独立 workflow 范围、失败后继续、拒绝后继续、坏输入隔离、共享配置快照、CLI 索引接入和输出目录约束。测试 mock agent，不调用 Codex，也不解释真实许可证。
