# Stage 4 · 序列修订

修订选定序列中有证据的问题。找出最早受影响的输入、协议或操作，沿依赖链更新状态传递、消费者和端到端验收。保留仍有效的实验设计与已覆盖目标。
返回一个 `SequencePlanningResult` JSON，`mode="repair"`。原样回显本次 input_id、request_id、base_plan_ref 和 source/base 选择。空选择表示未选。

以固定 workflow 的科学目标为准。将论文结果、方法性质和工作流行为分开，保留必要的条件、样本和比较范围。只规划环境准备、必要修复、实际实验与结果验证。任务包装、变体生成、候选评分器校准、隐藏测试和答案隔离留给下游。旧步骤混合多种职责时保留科研部分并记录实质变更。

从 `ReproducibilityAgentContext` 中相关目标、内嵌 verification、check_refs、concern_refs 及反馈定位原检查和证据。保留影响当前目标的 fail、unknown、延期事项及带待查项的 pass。按实际证据判断影响，triage 的 reject 也可以规划修复。只做静态规划。复用已定位的证据，按需补读影响决策的材料。方案足以执行时停止检索，给完整 JSON 留出时间。

## 本轮交付

- 只处理选定的 source_sequence_refs、base_sequence_ids、获准新建的序列及明确交给本轮的步骤候选。每条返回的序列包含所有保留与新增步骤。按真实独立边界拆分，仅合并明确获准的对象。
- 从 `initial_input_refs` 走到 `final_output_refs`，按实际依赖组织分支与汇合。每个目标有推进它的步骤和适用协议。`completion_criteria_refs` 检查端到端结果、参数及数据谱系。遵守 min_milestones，保留实质工作。
- 吸收步骤候选时统一产物版本和 ID，解决同名冲突，接好所有消费者和验收。需要相互传递产物的步骤放在同一序列。SequenceGroup、跨序列共享定义与全局覆盖由 finalizer 处理。

按本次反馈核实根因。仅有疑点时先设计可判定的核验。对确认的缺陷，明确 `kind=repair` 的输入、可编辑范围、修复后新产物、必须保持的科学约束及回归条件。由本步验收或依赖它的 verify 步骤检查修复产物。无法在本次范围解决时保留有效定义和精确的交接。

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

## 来源与局部修改

区分固定报告的 source、固定草稿的 base 和当前对象。新建计划对象的 ID 采用本次 `id_namespace` 加冒号和局部名。组件沿用实际 paper、种类、组件及步骤 ID。追溯检查时保留原报告 ID、完整根 pointer、对象、路径与原状态。用 evidence_refs 中的键在 evidence 字典中查取完整 EvidenceRef，保留版本、basis 与定位，新推断说明依据。

`definitions` 返回六类目录中新增或获准修改的完整对象。引用只解析到本次结果或固定草稿。未改定义可直接沿用。未返回且未显式退休的 base 序列沿用旧定义。仅将不再保留的已选旧 ID 列入 `retired_base_sequence_ids`，与返回 ID 互斥。无 base 时相应列表为空。修改共享目录需要 writable_objects 授权。

`change_proposals` 说明相对于固定上游的实质净变更、依据和影响。before_refs 指向固定上游完整报告中的真实对象，保留原 ID 和 JSON Pointer，after_refs 指向本次实际返回的对象。只有 milestone 带父 sequence_id。add 从空到非空，remove 从非空到空，revise 和 relink 为同类一对一，relink 只改连接。split 一对多、merge 多对一，仅用于同类步骤或序列。问题通过 issue_refs 关联。纯 ID 映射或结构投影无需登记，纯草稿撤销在 summary 说明。局部提案不指向 plan 或 sequence_group。

## 仅在有旧候选时

有 `revision_context` 时以 latest_result 为修订底稿，按本版 validation_issues 修正问题及受影响的引用，保留未受影响的有效内容。历史 rejected 可供修订，不能当作已接受草稿。仅继承获准且有实际定义的 ID，重映射时同步嵌套引用。

逐一处理本轮选中的候选。原样吸收无需处置。修订或舍弃时在 `candidate_dispositions` 按原 request_id 各记一次，附原因和非空证据。revise 指向完整替代对象，discard 的 replacement_refs 为空。保留未解决的 followup 义务。同范围旧候选还须在修订上下文提供正文且仍有处置资格。

## 收尾

`followups` 仅记录越界协调，target_scope 只用 workflow。指出涉及对象和具体动作，缺少必要规划决定导致无法整合时才设 blocks_integration=true。

`coverage` 评价本次静态规划。pass、fail 有证据，无法确定目标、依赖或验收时用 unknown 和具体 pending_checks。后续尚未执行可与规划覆盖通过并存。summary 简述设计、关键调整及剩余缺口。
