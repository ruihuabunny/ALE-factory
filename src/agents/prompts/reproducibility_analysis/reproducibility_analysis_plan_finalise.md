# Stage 4 · 归并完整复现计划

交付可供 Stage 5 使用的 `ReproducibilityAnalysis` JSON。沿用固定 input_id 和 `plan.plan_id`。输出完整 plan、plan_changes、candidate_dispositions、coverage 和 summary，报告及调度状态交由 stage 生成。

以固定 workflow 的科学目标为准。将论文结果、方法性质和工作流行为分开，保留必要的条件、样本和比较范围。只规划环境准备、必要修复、实际实验与结果验证。任务包装、变体生成、候选评分器校准、隐藏测试和答案隔离留给下游。旧步骤混合多种职责时保留科研部分并记录实质变更。

从 `ReproducibilityAgentContext` 中相关目标、内嵌 verification、check_refs、concern_refs 及反馈定位原检查和证据。保留影响当前目标的 fail、unknown、延期事项及带待查项的 pass。按实际证据判断影响，triage 的 reject 也可以规划修复。只做静态规划。复用已定位的证据，按需补读影响决策的材料。方案足以执行时停止检索，给完整 JSON 留出时间。

## 归并决策

- 对照固定输入、上游报告、选定 source、base 草稿、本轮结果与反馈。每个固定科学目标和必要组件在最终计划中有承担者。追溯选中序列与步骤的真实 lineage，保留未受影响的草稿内容。对确需移除的上游步骤给出有依据的 remove。
- 按目标、参数、状态、证据及约束判断是否能合并。定义相同可复用，修复前后、不同协议或不同备选的结果分别编号。同 ID 语义冲突时择定有依据的定义或重新编号，更新所有嵌套引用。所有当前引用在最终 plan 内闭合。
- 逐项消化 followups。可解决的直接改定义、依赖、组关系或验收。仍影响当前复现的事项关联具体 issue，保留来源、责任、下一步和所需证据。缺少规划决定而无法整合时列入 coverage.pending_checks。

## 仅在有旧候选时

有 `revision_context` 时以 latest_result 为修订底稿，按本版 validation_issues 修正问题及受影响的引用，保留未受影响的有效内容。历史 rejected 可供修订，不能当作已接受草稿。仅继承获准且有实际定义的 ID，重映射时同步嵌套引用。

逐一处理本轮选中的候选。原样吸收无需处置。修订或舍弃时在 `candidate_dispositions` 按原 request_id 各记一次，附原因和非空证据。revise 指向完整替代对象，discard 的 replacement_refs 为空。保留未解决的 followup 义务。需要处理过期候选时，仅处置本轮 feedback 明确提供全文的 stale_result。局部结果被整合后不再单列其局部请求字段。

## 全局执行路径

1. 每条序列从 `initial_input_refs` 出发，给出完整步骤、`final_output_refs` 和端到端 `completion_criteria_refs`。满足 min_milestones，每个步骤有产物和适用验收，修复可交由依赖它的 verify 步骤验证。每个目标有实际推进它的步骤和适用协议。需要共享中间产物的步骤在同一序列内组织。
2. 每个序列恰属一个 `SequenceGroup`，每个组都必须满足。all 内成员共同覆盖组目标，any 内每个备选单独覆盖全部组目标。单一路径也定义组。明确每组的 target_refs，覆盖所有目标。
3. 计划和目标验收只使用每种合法选择都能取得的产物，备选专有条件放在对应序列或步骤。检查目标、协议、最终产物、来源谱系和跨步骤聚合的一致性。逐组合说明资源与调度假设。

## 让执行者能直接开始工作

1. **目标与协议。** 说明观测什么、如何计算以及与谁比较。把关键输入、参数来源、假设、重复和随机性、指标、基线及聚合写入适用协议，允许保留科学含义的等价实现。已登记数据沿用真实 ID，说明目标所需的其他已知依赖。引用其他已登记数据不扩大授权，无需仅因未列入当前 dataset_ids 要求重新登记。未知身份用 null，遇到真实访问或用途限制说明影响。
2. **状态传递。** provided 产物有真实来源，作为外部输入时 producer_milestone_id 为 null。未来产物用 milestone_output，source 为 null，整个计划中只有一个生产者。说明关键字段、维度、单位和实例身份。内部输入指向同一序列中真实产出它的依赖祖先，`depends_on` 显式表达无环依赖。修复或再加工生成新状态，消费者接续相应版本。
3. **步骤。** 用 objective、operation、editable_targets 和输入输出描述执行边界。每步推进目标并产出可验收的结果，准备工作的 purpose 与未来候选任务区分。可在同一操作中完成的读取、适配、计时和自检合并描述。只有独立产物、必要决策或可复用状态值得单列步骤。
4. **验收时机。** 启动前的协议输入、precondition_refs 和 required_criteria_refs 只能用外部输入及依赖祖先的产物。本步验收还可用本步输出。逐项检查 criterion 的目标、expected.reference_artifact_ref 和所用 oracle 的全部 artifact_refs。例如准备阶段可验输入和接口，需真实解的精度比较放在求解后。分开定义局部检查和最终 oracle，避免自锁。
5. **科学依据。** 区分产物正确、协议有效和论文主张成立。定义可观测量、预期关系、比较方法、所需证据和验证办法，说明 oracle 的可用性、独立性及限制。允许的 grading_mode 见 planning_requirements，hybrid 写明 aggregation_rule。数值比较说明对齐、尺度、单位、容差依据与无效值处理。统计判据说明采样及重复。禁止为迎合结果调阈值或删样本。

## 预算与实际缺口

按预算和 execution_constraints 设计可行操作。`wall_time` 只计各阶段实际操作的经过时间，不包含 Codex 调用时间。保留真实计时与截止控制，调用、思考和写回复的整段时间不得作为 setup、experiment 或 grading 的耗时下界。串行必需工作累加，重叠按依赖和资源估计，备选方案分别算。CPU、内存、磁盘是执行约束，除科研目标明确要求外，不安排额外监控、合规证明或验收。

- 按阶段、目标硬件、规模和调度说明估计依据。用 cpu_cores/cores、memory/GiB、disk/GiB、wall_time/seconds，未知边界填 null。有效下界超限时修订方案或指出缺口。上界未知或超限、必要性未定、材料可用性未确认或流程未定时，协议引用对应 open issue，说明可行的确认或缓解方法。
- 预期、评分模式、numeric 容差或依据、range 边界尚未确定时，在相应 criterion 的 `pending_issue_refs` 关联 open issue。若误差界按实例推导，写明公式与冻结时机，未给定数值容差时保留关联，不猜常数。未确认的 oracle 关联计划生成的产物或待查问题。
- 求解器运行许可、在线校验和续期按许可配置处理。相同根因且处置相容的事项可共用一个 issue。给出发现、来源、影响、责任和解决依据。确认缺陷用 repair，待核验用 verify，冲突用 clarify，越界用 handoff 或有依据的 out_of_scope。仅静态证据已确证的事项可用 resolved_by_analysis 并填写 analysis_check。修复或运行尚待执行时保持 open。
- 只给实际依赖修复结果的消费者设置阻塞。处理步骤不得阻塞自身，每个被阻塞步骤必须依赖同序列的全部相关 resolving 步骤。对可以在执行中自然完成的检查，在原步骤内写明方法即可。只有未决事项才需要关联问题。

## 交付与覆盖

区分固定报告的 source、固定草稿的 base 和当前对象。新建计划对象的 ID 采用本次 `id_namespace` 加冒号和局部名。组件沿用实际 paper、种类、组件及步骤 ID。追溯检查时保留原报告 ID、完整根 pointer、对象、路径与原状态。用 evidence_refs 中的键在 evidence 字典中查取完整 EvidenceRef，保留版本、basis 与定位，新推断说明依据。

`plan_changes` 重新表达最终方案相对固定上游的净变化，说明依据和影响，change_id 在本轮命名空间唯一。before_refs 指向固定上游完整报告中的真实对象，保留原 ID 和 JSON Pointer，after_refs 指向本次实际返回的对象。只有 milestone 带父 sequence_id。add 从空到非空，remove 从非空到空，revise 和 relink 为同类一对一，relink 只改连接。split 一对多、merge 多对一，仅用于同类步骤或序列。问题通过 issue_refs 关联。纯 ID 映射或结构投影无需登记，纯草稿撤销在 summary 说明。关联 plan 时 object_id 使用最终 plan_id。

`coverage` 评估整个 workflow 的规划完整性。目标、依赖、科学协议、约束及验收已定义且冲突已处理时可判 pass，执行待办仍可 open。证据表明未覆盖目标时判 fail，无法确定时判 unknown 并列具体 pending_checks。pass、fail 都附证据。材料不全仍交付有依据的部分计划，summary 简述方案、关键取舍及缺口。
