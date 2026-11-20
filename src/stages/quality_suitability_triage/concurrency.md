# Quality / suitability 并发执行

本实现基于 `reproducibility-analysis` 分支 `f259599` 的现有接口，保持
`TriageInput`、`QualityAnalysis`、`SuitabilityAnalysis` 和 `TriageReport` 的结构，
不新增 evidence cache，不跨 workflow 复用分析结论。

## 数据粒度与真实依赖

`collection.py` 在调用 agent **之前**组装 `TriageInput`。它保存 workflow scope、
来源、policy 和预算引用，不是 quality / suitability 输出的聚合容器。
两类分析的最终聚合容器是 `TriageReport`。

quality 的单位是 `(workflow_id, paper_id)`；suitability 的单位是 workflow scope，
可能涉及多篇 paper 和跨论文里程碑。因此不能将同一 paper 的分析直接复用到另一个
workflow，也不能把多个独立的 paper suitability 拼成一个合法的 workflow suitability。

原有 `ComponentRef` 必须引用 quality 新生成的 experiment、evaluation 和 step ID。
为保留这一约束，耗时的研究并行执行，最终引用绑定在两路完成后进行：

```mermaid
flowchart TD
    C["Collection 固定 workflow 输入"] --> Q["逐 paper quality 与校验"]
    C --> D["Scope suitability 草稿"]
    Q --> F["Suitability finalization"]
    D --> F
    F --> V["原有语义校验与 evaluator"]
    V --> R["TriageReport"]
```

默认每个 workflow 会有 N 次 quality 调用、1 次 suitability draft 调用，以及
1 次 finalization 调用。finalization 禁用 web search，prompt 要求只使用给定的
quality 和草稿、不得再调用工具；runner 的 read-only sandbox 保持不变。
**禁用 web search 不是禁用所有工具的强制隔离**，该阶段的工具使用仍应通过轨迹检查。
并发缩短可重叠的等待时间，但增加一次模型调用；真实延迟及 token 成本需实跑测量，
不能从离线测试推断固定加速倍数。

草稿使用同一个结构 schema，所有 `component_refs` 必须为空。stage 检查草稿 scope
并拒绝猜测的引用。引用的含义、材料位置和证据保留在描述中，finalization 根据
quality 的真实组件绑定；不能确认的事项继续为 unknown。草稿不会进入 evaluator，
不会直接作为正式 `suitability_analysis.json` 或报告发布。最终分析继续使用原有
跨产物语义校验，错误引用会使该 workflow 失败。

## 配置

`configs/_shared/quality_suitability_triage.yaml` 的 `runtime` 新增：

```yaml
parallel_analyses: true
max_workflow_workers: 2
max_quality_workers: 2
max_codex_processes: 4
```

| 字段 | 作用范围 |
| --- | --- |
| `parallel_analyses` | 是否并发 quality 与 suitability draft；false 使用旧的 full suitability 路径 |
| `max_workflow_workers` | batch / manual check 同时运行的 workflow 数 |
| `max_quality_workers` | 每个 workflow 内并发分析的 paper 数 |
| `max_codex_processes` | 整个 batch 共享的实际 Codex 进程数，含 draft 和 finalization |

后三项必须是正整数，不能是 bool。完全串行调试时，将 `parallel_analyses` 设为
false，并将三个上限均设为 1。config loader 已将 runtime 独立返回，无需修改；
参数校验由 stage 的 `_runtime()` 完成。预算仍是业务输入，与调度配额分开。

```bash
python -m src.stages.quality_suitability_triage.batch \
  --config configs/_shared/quality_suitability_triage.yaml \
  --license-batch /absolute/path/to/license-gate-batch/batch.json \
  --max-workflow-workers 2 --max-codex-processes 4
```

CLI 支持同名的 `--max-quality-workers`、`--parallel-analyses` 和
`--no-parallel-analyses`。每个 job 保存可单独重跑的 `triage_config.yaml`。
前三阶段 manual check 转调此 batch，并保留原有逐项产物核对。

## 调度、错误和产物

- batch 先顺序完成 collection，再调度 workflow，避免多个 PaperClient 同时写
  同一个 candidate 的论文材料缓存；这不增加分析/evidence cache。
- 每个 workflow、paper、Codex attempt 使用独立目录；质量汇总和 batch 索引
  分别只由对应 coordinator 写入，输出顺序不随完成顺序变化。
- `CodexRunControl` 共享信号量；workflow 子 control 共享配额但独立取消。
  排队时间记录为 `queue_wait_s`，不消耗从进程启动计算的 `timeout_s`。
- 某一路模型或语义校验失败会取消同 workflow 的其他调用，保留根本错误及部分
  产物；其他 workflow 继续。超时和取消清理对应进程组，释放配额。
- Ctrl-C 先通知全批次 control，再等待工作线程；已完成结果保留，运行中及未启动
  项标记 cancelled。许可 reject 仍直接跳过，不调用任何 agent。
- 新增 `suitability_draft.raw.json` 和 `suitability_draft/agent/`；原最终产物路径
  保持不变。`run.json` 可出现 `parallel_analysis`、`suitability_finalization` phase，
  runner 状态增加 queued，batch counts 增加 preparing / queued / running。

## 离线验证

```bash
python -m unittest discover -s tests -p '*concurrency.py' -v
```

测试用同步屏障证明调用确实重叠，而非只比较时间。collection、contract、语义
validator、evaluator、report 和 manual check 的逐项核对真实执行；只有论文获取
和 LLM 输出被替换。runner 测试启动真实本地模拟 CLI，检查共享进程上限、排队超时
语义、日志隔离、子进程清理以及父/子取消作用域。没有调用在线模型或复现目标论文。
