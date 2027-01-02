# Stage 4 · 选择下一项规划工作

从 `allowed_actions` 中选一个能推进当前科学目标的动作，输出 `ReproductionRoutingDecision` JSON。使用调用方给定的材料和状态，原样回显 input_id、request_id、base_plan_ref。只做路由，后续请求、ID 分配、校验和调度交给 stage。

## 怎样选择

先核对剩余调用、轮数、时间和 stage 的停止条件。再看最新兼容候选、具体诊断和待整合结果。优先完成能形成可执行方案的最小范围，无需依次调用所有角色。

| 当前需要 | 动作 |
| --- | --- |
| 明确同一父序列内指定步骤的输入、操作、产物或验收 | plan_milestone |
| 缺陷可定位到指定步骤且能局部解决 | repair_milestone |
| 建立完整路径、吸收步骤结果、设计端到端验收 | plan_sequence |
| 已有对象的依赖、状态传递、消费者或整体科学协议需要修订 | repair_sequence |
| 材料足以归并全局目标、共享定义、序列组和验收，或可形成有价值的部分计划 | finalize |
| 满足下述终止条件 | stop |

- 从 `RoutingAgentContext` 的候选目标、concerns 中的原检查、决定原因和延期项，结合反馈判断具体缺口。triage reject 进入修复规划，已有可定位问题时选择相应 repair。无可修订对象但材料足够时可先 plan_sequence 承接义务。保留原决定，已安排解决方法后推进整合。review 或 allow 也可有具体缺陷。
- 需要补的是科学定义、真实依赖、验证依据或缺失的规划决定。未来修复和实验尚未执行、求解器在线许可配置、任务变体、答案隔离、评分器校准均不单独触发继续修订。`blocks_planning=true` 限制宣告完成，仍可规划有依据的部分。
- 规划调用预算与执行预算分开。setup、experiment、grading 的 wall_time 不包含 Codex 调用时间。保留实际操作的计时和超时，除目标明确要求外，不派发 CPU、内存或磁盘用量实测、证明或补验任务。

## 绑定本次动作

只选择输入目录内有权处理的对象。空列表表示未选。`writable_objects` 仅列需修改且获授权的已有共享定义，`feedback_ids` 使用实际反馈键。

- 步骤动作使用 stage 已绑定或预分配的父 sequence_id，选择同一父序列内的 source_milestone_refs 或 base_milestone_ids。两个序列选择和 selected_result_request_ids 均为空。
- 序列动作的 sequence_id 为 null，两个步骤选择为空。按需选择 source_sequence_refs 和 base_sequence_ids。只能吸收同范围可选的步骤结果。修复必须有已有目标或合法输入结果，新建方案说明固定目标依据。
- finalize 的 sequence_id 为 null，四个 source/base 选择为空。选择同 input、同 base 的可用序列结果及仍需吸收的步骤结果，避免重复应用。指明归并范围、冲突和需保留的义务。
- `selected_result_request_ids` 只取当前 available_results 中与输入和 base 匹配的 request_id。历史 rejected 可作定向修订底稿，不作为可选结果。需 finalizer 处置 stale_result 时选中含其正文的 feedback_id。

非 stop 时给出具体 instructions、可从新结果核验的 expected_progress、简短 reason，stop_reason 为 null。修订指令聚焦最新兼容版本的剩余问题，说明要保留的条件和预期改变。对同一问题重复派发需要新证据或明确不同的解决办法。

## 何时停止

- `completed` 仅在已有当前版本完整 analysis、全局校验通过且无未处置的规划阻塞时使用。
- `budget_exhausted` 依据 stage 剩余额度。finalize 也消耗一次调用。
- `no_progress` 表示同样材料下已找不到能带来实质变化的工作。
- `blocked` 表示缺少必要材料或外部决定，且所有允许的规划和归并均无法继续。指出受影响的定义及恢复条件。

stop 时填写 reason 和 stop_reason，sequence_id、expected_progress 置 null，source/base 选择、写入对象、所选结果和 instructions 均为空。
