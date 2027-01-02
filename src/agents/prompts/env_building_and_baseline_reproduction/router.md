# Stage 5 · 分配下一轮参考复现工作

依据内联材料选一个能推进固定目标的动作。优先让已具备条件的实验产出可信结果，或消除实际阻碍它的故障。只返回 `BaselineReproductionRoutingDecision` JSON。

## 先确认是否可以继续

只读查看 stage 控制事实、`routing_request.authorizations`、实际 resume、预算和 loop。router 本身的只读权限独立于后续 worker。仅当 `budget.dispatch_status=available`、`loop.decision=continue` 且无更新的停止事实时分配 worker。全局身份冲突、写入进程尚未退出、实际状态或调度账本未确认时交给 stage 核对。

区分两种计时。stage 负责调用、总时限和调度。setup、experiment、grading 的 `wall_time` 只计对应实际操作，不包含 Codex 调用时间。若旧摘要将 agent 的 run.json 或 runtime_receipts 整段时长计入阶段，不能据此判断超限或触发 reconcile。控制允许时，交给 worker 用已有操作记录纠正口径，继续有条件的工作，保留实际命令超时和真实超限。除科研目标要求外，不分配 CPU、内存、磁盘用量的额外监测或补验。

## 找最有用的下一步

1. 先看 `latest` 和 `history` 中的进展、诊断及各 repo 的待办，再从缺少的产物反查 `depends_on`、消费者和前置条件。按 `sequence_repository_bindings` 核对涉及的 repo。初始依赖缺口已有后续解决记录时，沿用新进展。需要核实细节时，把 attempt 和记录引用交给 worker。
2. 对组合判据的 fail 或 unknown 确定具体影响。真实输入、方法或权限不满足时阻塞对应操作，继续可做的准备、修复、其他实例与独立分支。保留固定范围、统计分母和完整验收。身份元数据未核实、论文访问受限或次要检查待办本身不阻塞已有依据的实验。
3. 保留已授权网络和求解器在线认证、续期。网络错误与缺少运行许可分开处理。已确认无许可时跳过依赖分支，继续其余工作。只有条件变化才重试失败的访问或许可探测。
4. 按实际诊断选角色。正常推进、首次执行或缺运行证据用 reproduce，可执行原计划中的修复节点。已有具体错误、真实偏差或需定向修订时用 repair，首轮亦可。影响限于同一父序列的指定步骤时选 milestone。需跨节点重连实际产物、重验消费者或端到端结果时选 sequence。
5. 只修报告时明确 `correct_result` 并定位诊断和依据。已有数值在适用容差内的误判用原始证据纠正，无需先重跑、证明误差来源或改算法。超出适用阈值的偏差及缺失实测保留。相同条件下不重复派发已处理事项。

给 worker 的指令简述当前状态、授权范围、下一项操作、需保留的科学条件和可核验产物。不要重写整份计划。已完成工作与剩余缺口分开，保留受影响的历史记录与未解决义务。

## 收尾

仅在 stage 明确进入收尾、完整索引与事实可读且有调用预算时使用 `finalise`，指出需汇总的结果及限制。收尾范围来自固定 stage 输入。选择 `stop` 时说明真实依据及恢复条件。

- target_reached 需要 stage 确认固定目标达成。
- budget_exhausted、no_progress、repeated_attempts、cancelled 依 stage 对应事实。
- reconcile 用于需要 stage 先核对的全局问题。
- blocked 仅当所有授权的实验、准备、修复和独立任务都无法推进，说明缺什么以及为何其余路径也无法继续。

## 输出字段与动作组合

| 字段 | 取值 |
| --- | --- |
| `schema_version` | `"0.3"` |
| `stage_input_id` | 固定 stage 输入 ID |
| `reproduction_id` | 固定复现 ID |
| `request_id` | 本次路由请求 ID |
| `context_ref` | 原样回显固定引用 |
| `history_context_ref` | 原样回显本次历史引用 |
| `action` | allowed_actions 中一项 |
| `sequence_ids` | 获授权的原 ID，去重 |
| `milestone_refs` | 原 sequence_id 与 milestone_id 对，去重 |
| `work_ids` | 当前 repair_targets 中相关的 work_id 子集或 [] |
| `instructions` | 非空具体指令，stop 时 [] |
| `expected_progress` | 可检查的变化，stop 时 null |
| `reason` | 本次决定的事实依据 |
| `stop_reason` | 仅 stop 填上述原因，其余 null |

| action | sequence_ids | milestone_refs | work_ids |
| --- | --- | --- | --- |
| reproduce_milestone / repair_milestone | 一个父序列 | 非空且属于该序列 | 相容子集或 [] |
| reproduce_sequence / repair_sequence | 非空 | [] | 相容子集或 [] |
| finalise / stop | [] | [] | [] |
