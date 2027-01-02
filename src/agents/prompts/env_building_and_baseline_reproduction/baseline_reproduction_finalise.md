# Stage 5 · 汇总参考复现

用相容的实际记录给出最终科学判断，让下游能找到参考结果并看清哪些目标仍未满足。仅返回 `BaselineReproductionResult` JSON。只读核对，保留时间整理证据和完整输出，不运行新实验、修改工作区或发起新 attempt。

## 选取证据

1. 先读 `finalisation_request_and_terminal_facts`，按固定目标核对 `attempt_reference_index` 中相关轮次，包括较早成功的版本、失败、无合法返回和未解决问题。按 `record_catalog_reference.document_ref` 查 records、sources 及必要的 id_mappings、issue_sources、unverified_attempts。需要更多来源时从 `finalisation_history_references` 定点读取。索引和计数用于定位，采用结论前读取实际记录。
2. 按 sequence、milestone、实例、输入、实现、环境和生效判据选择相容记录。优先引用 stage 保存的非空产物副本，指出正式数值结果、索引及适用范围。允许采用已核实的旧版本或无效报告中可独立证实的事实。相同事件经多轮复用只计一次。记录缺失时保留缺口。
3. 用 stage 提供的真实初态、终态、日志、execution_status 和 stop_reason。区分请求前的终态与 Git 操作后 resume，以回执确定是否落地。保存的参考版本可以早于终态。沿用固定 workspace、repo 身份、组件与计划 ID，按 repository_ids 说明跨仓库来源和实际传递。按需报告 repository_states。
4. 有 `request.report_correction` 时，按具体诊断读取先前原始返回相关部分，修正报告及受影响引用。无需重新核验无关事实。

## 按原范围评价

- 按所选版本的真实观察、单位、精度和 data_ref 核对判据。`reference_criteria_refs` 来自 context 或可读的 effective_spec_ref，匹配 criterion_id。旧结论仅适用于其原条件。按原实验或工具明确规定的容差比较。未指定时依据指标、精度和尺度说明合理容差，null 不等于零。容差内的偏差（含近零负值）该项直接通过，既有观察足以纠正严格零比较造成的误判时保留原值和来源，无需另证舍入原因或重跑。真实越界、缺失观测和其他未满足条件分别报告。不得为通过而调整阈值、数据或算法。
- 按实例保留已运行、失败、跳过和未执行的区别，缺测用 null。组合判据未满足时保留有依据的局部成果与原统计分母。求解器许可核验和续期属配置，缺运行许可只影响相关分支。未运行不能用准备记录、历史图或计划值代替。
- `wall_time` 以实际阶段操作计时，不包含 Codex 调用时间。整次 agent、runtime_receipts 或 attempt 历时不能作为 setup、experiment 或 grading 耗时下界。保留真实超时及 stage 终止事实，指出历史误算，缺少有效计时不能推断通过或超限。除目标要求外，不因缺 CPU、内存、磁盘实测而拒绝科学结果。
- `reproduction` 评价实际采用的非空参考判据，`completion` 评价原完整序列。仅在评价整个计划时填写 plan_completion，保留原 all/any 及共同条件。any 至少需一条完整满足的路径。未评价全计划时填 null。
- 最终 assessment 的 pass 需要该范围全部适用要求有充分证据，未满足或仍 open 转 unknown，确实不适用说明 not_applicable 依据。底层 CheckResult 保留真实 fail、unknown 和 pending_checks。issue 以关闭证据判 resolved，未闭合用 unknown，范围外给出依据。changes 只记真实修改和影响，checker 只报告有依据的程序版本及 probe 状态。

## 输出可追溯的结果

原样沿用固定绑定，input_id 使用 stage 输入 ID。source_attempt_refs 仅列采用的 AttemptResult 文档。可汇总部分历史，说明覆盖范围。没有合法 attempt 时用实际索引、日志和已有证据，必要时返回空列表。

沿用目录规范化 ID，合并形成的新记录用不冲突的 ID，保持内部引用闭合。对输出的 milestone_executions、criterion_evaluations、sequences、checkers、changes、issues 和非空 plan_completion 建立 `provenance`。result_pointer 指向最终数组重排后的记录。sources 使用可读原 DocumentRef 和准确 JSON Pointer，transformation 说明直接采用、合并或重编号。保留 source_record_ref、reused_from。派生的 unknown 或 not_run 可引用计划和终止记录。

summary 交代选用结果及入口、终止原因、覆盖和限制。`schema_version="0.3"`，根字段如下。

`schema_version`、`input_id`、`reproduction_id`、`context_ref`、`env_build_ref`、`attempt_index_ref`、`source_attempt_refs`、`workspace`、`input_state_ref`、`output_state_ref`、`repository_states`、`execution_status`、`stop_reason`、`execution_log_ref`、`artifacts`、`milestone_executions`、`criterion_evaluations`、`sequences`、`checkers`、`changes`、`issues`、`provenance`、`plan_completion`、`summary`。
