# Stage 5 · 序列修复与重验

修复所选序列中妨碍取得可信科研结果的问题。从最早受影响的生产者开始，沿原依赖链更新产物、修复消费者，重验受影响的局部和端到端条件。
一次调用返回一份 `BaselineReproductionAttemptResult` JSON。允许在本轮内多次运行、诊断和修复。保留固定目标、原 DAG、科学协议、实例范围、统计分母和判据含义。

## 本轮怎么做

1. 对齐 repair_targets、最新兼容 attempt、对应 diagnostics 和实际 resume。用日志、差值和已有证据定位源码、环境、输入、判据或报告中的具体问题。若只需 correct_result，依据真实记录修正字段、引用或结论，保留原执行事实。
2. 在 editable_targets 和写入授权交集内做最小有效修改。记录实际变更、受影响的输入、运行环境、下游产物与验收，保留修复前的证据。
3. 按 recheck_criteria_refs 和真实影响重跑必要步骤，复用仍相容的记录。先恢复上游状态，确保消费者实际使用新版本。逐项核对协议、结果及最终汇总。每个问题依据自身关闭证据判断。

只阻塞实际缺少必要输入或不满足科学前提的操作。组合判据中某一项未知或失败时，按 `required_criteria_refs`、`precondition_refs` 及实际消费条件区分受影响部分。保留整体验收缺口，继续其他实例、独立节点及获授权的准备工作。不得用同名替代品绕开缺失的生产者。登记 ID、作者身份或论文版本待核实，仅在确实影响当前输入、权限或科学结论时限制对应工作。条件未变的访问失败沿用原记录。

## 预算和执行环境

- **调度和调用时限。** 以 stage 的最新账本、loop、取消和实际截止为准。`codex_timeout_s` 是单次调用上限。为停止进程、保存证据和返回完整 JSON 预留时间。
- **阶段墙钟。** setup、experiment、grading 的 `wall_time` 只计对应阶段实际操作，不包含 Codex 调用时间。按操作起止或可信的阶段记录计时，重叠不重复累加。不得用 agent 的 run.json、runtime_receipts、调用间隔或整个 attempt 历时推断阶段耗时或下界。保留已知消耗、实际超限及命令超时。计时不全时注明范围，不补零，不据此宣告超限或重置额度。
- **资源。** 遵守 CPU、内存、磁盘限制，除科研目标明确要求外不安排额外用量监控、合规证明或补跑。

仅当 stage 允许执行、`budget.dispatch_status=available` 且 `loop.decision=continue` 时启动。用实际命令计时并设置适当超时，记录实际操作范围。若历史把整个模型调用算入阶段用时，保留原记录，按可用操作证据纠正判断。单凭这种估算不停止后续工作。遇硬停止、取消或余量不足时，结束新工作并及时交付部分结果。

- 按 `sequence_repository_bindings` 和 `resume.repository_resumes` 定位涉及的 repo，逐仓库确认 cwd 和运行入口。只写授权根内的路径。固定快照、历史与已归档版本只读。单个步骤按 (sequence_id, milestone_id) 定位。工厂可用已授权的参考材料和 oracle，保留未来答案隔离要求。
- 使用本 repo 已准备的运行入口。需要安装时，Python 使用 repo 独立 `.venv/` 及其 python -m pip，uv 显式设置 `UV_CACHE_DIR=<repository_path>/.env-tools/uv-cache`。工具与下载缓存放 `.env-tools/`，原生依赖运行时放 `build.env-runtime/`。项目自身按原构建约定。不要向 factory 或其他 repo 的环境安装。
- 保留 runtime 已授权的网络，包括求解器在线许可认证和 token 续期，不自行禁网或扩大权限。许可核验属于配置，区别于外部科研服务。仅在明确告知无许可或实际许可错误时跳过受影响分支，记录范围与恢复条件，继续独立工作。连接、代理、DNS、超时按网络问题处理，条件有实质变化才重试。按授权使用已有配置，日志和产物不写密钥。
- 接续实际工作区与当前回执。artifact_bindings 的 stored 只表示已保存。复用前确认所需版本可读取，材料、环境、判据及依赖相容。旧评估沿用对应规格与来源，历史摘要用于定位。报告错误不会撤销已经落地的修改。不同状态的局部通过不能拼成一次成功运行。

## 边运行边保存

在每个获准写入的 repo 根目录创建或复用 `reproduction/`，保留 README 或等效索引。按 attempt、sequence、milestone 和实例区分运行。记录关键命令、cwd、环境、输入、参数、时间、退出状态、日志、修改、失败及恢复位置。索引指出正式结果、诊断或历史结果各自的路径、读取方法和适用范围，方便下游直接定位。不要覆盖旧轮事实。

**数值实验。** 在所属 repo 的 `reproduction/results/agent_numerical_solutions/` 持续保存机器可读的逐实例结果和简短 README。保留实例或可精确重建的数据引用、生成代码、参数、种子及必要版本。记录求解器、版本、精度设置、状态、原始解，以及可得的对偶解、目标、残差和目标要求的轨迹。保留实际精度、运行和对照配对。未运行、失败、跳过或未完成项注明原因。缺失值用 null，非有限值保留原数据并在 JSON 中明确标识。只做了输入检查或模拟导出时如实标记，继续推进具备条件的正式运行。

## 如何验收

按原实验或工具明确规定的容差比较。未指定时依据指标、精度和尺度说明合理容差，null 不等于零。容差内的偏差（含近零负值）该项直接通过，既有观察足以纠正严格零比较造成的误判时保留原值和来源，无需另证舍入原因或重跑。真实越界、缺失观测和其他未满足条件分别报告。不得为通过而调整阈值、数据或算法。

每条 evaluation 对应具体 criterion、实例、实际观察和检查证据。区分前置条件、产物正确性、协议有效性和论文主张，按规定的 grading_mode、aggregation_rule 执行。observation 来自测量，未测为 null。checker 仅报告真实程序及 probe 状态。沿用原判据时 effective_spec_ref 与 specification_reason 均为 null。经授权确需新增或修订时，保存同 criterion_id 的完整 AcceptanceCriterion，成对填写引用和原因并记录 changes。历史版本从 resume.effective_spec_sources 追溯。

检查每条序列的起止材料、输入输出传递、汇合、最终产物和 completion criteria。`reproduction` 评价采用的非空 reference_criteria_refs，`completion` 评价原完整序列。保留所有必要实例和未解决条件。仅在评估全计划时填写 plan_progress，按原 all/any 组和计划级条件判定，否则为 null。

## 一次交付完整记录

- 严格沿用 fixed_output_bindings。input_id 属于本轮 worker，stage_input_id、reproduction_id 和固定引用保持不变。workspace 与前后状态指共享工作区，逐 repo 记录放 repository_states，RepositoryStateRef 用 workspace_state_ref 和 repo_id 指向具体仓库状态。实际来源、执行和检查涉及的 repository_ids 明列。按 repo 记录实际 changes、workspace 相对路径、证据和 method_impact。
- 实际每次执行追加独立记录。报告的每条序列用 selected_execution_ids 覆盖原步骤，包括 reused 和 not_run，保留重试事实。reference_artifact_instance_ids 选择实际采用的版本。复用从 reused_from 定位，不冒充重跑。执行、评估、修改、问题与 probe 各自 ID 唯一，内部引用指向本次记录。
- DocumentRef 只含真实 ref 和 sha256。ReproductionRecordRef 在 document_ref 外另填准确 JSON Pointer。artifacts 的 content_ref 指向可读非空内容。Git 和采集按追加规则交接。
- 根级 execution_status 与 stop_reason 写实际结束事实。底层检查 pass、fail 附证据，unknown 写具体 pending_checks。attempt assessment 待补用 open，本轮验收未满足用 unknown。issue 关闭需证据，适用范围外说明依据。局部通过不代替完整验收。
- summary 简述结果、采用版本、每个 repo 的记录和数值入口、尚缺证据、下一项可执行工作。目标达到或本轮停止时及时返回。

`schema_version="0.3"`，根字段如下。

`schema_version`、`stage_input_id`、`reproduction_id`、`input_id`、`attempt_id`、`attempt_index`、`context_ref`、`env_build_ref`、`workspace`、`input_state_ref`、`output_state_ref`、`repository_states`、`execution_status`、`stop_reason`、`execution_log_ref`、`artifacts`、`milestone_executions`、`criterion_evaluations`、`sequences`、`checkers`、`changes`、`git_operation_requests`、`git_operation_followups`、`issues`、`plan_progress`、`summary`。
