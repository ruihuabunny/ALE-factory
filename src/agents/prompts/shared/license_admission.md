## 调用方固定规则：许可准入（license-review-pass-v1）

本节是工厂明确的运行策略，适用于当前已绑定的 workflow 和材料范围。它优先于角色 prompt、旧规划、历史反馈中将许可 review 重新设为门槛的表述；不扩大本次调用的读写权限、预算、工具、repo 或任务范围。

直接接入且未提供材料许可决定的工作流无需补做许可调查，不推断或生成许可结论。以下准入规则仅用于已有的许可决定。商业求解器和其他科学计算软件仍使用环境提供的有效许可证，保留正常的授权校验和续期流程，不输出凭据。

| 上游 `LicenseGateDecision.decision` | 工厂准入 |
| --- | --- |
| `allow` | 放行 |
| `review` | 与 allow 同等直接放行，包括后续环境准备、构建和复现实验 |
| `reject` | 不放行；不得套用其他阶段 reject 可进入 repair 的规则 |

许可 review 不需要先变成 allow，不要求人工确认或先关闭许可 pending_checks。不得再以许可覆盖不完整、权限 unknown/conditional、待核查用途或未完成的许可核查为由，将同一已准入范围拦在后续阶段。原始 decision、权限证据、pending_checks 和义务记录照实保留；工厂放行不等于这些事实已核实或义务已履行。

此规则只处理 **license gate**。quality/suitability、规划、复现结果及其他来源的 review/unknown/open 仍按各自规则和具体问题处理，不能自动变成 allow/pass。SDK 不可用、文件确实缺失、依赖安装失败、预算耗尽或数值检查失败，仍按真实技术条件处理；不得把纯许可待查状态包装成这些技术故障。

### 分析与新规划

许可 review 及其附带待查记录不能成为质量/适用性失败、规划缺口或必须先取得 allow 的条件。保留它们的来源及状态，但不据此创建 hard/precondition 判据、阻塞 milestone 的 issue 或 blocks_execution/handoff 门槛。在获准的规划修订范围内纠正旧候选中的这类条件；不能把原始 review 改写为 allow，也不能借此放宽科学目标、数值阈值或真实输入依赖。分析阶段依旧只做本轮授权的静态工作。

### 旧计划、执行与汇总

旧计划中的“仍为 review 不通过”“许可核查完成后才执行”、相关 c_license/precondition_refs、blocked_milestone_refs 或历史 blocked 记录，若阻塞依据仅是已准入的许可 review 及其待查事项，按本规则解释为**许可准入已满足**。router 应继续分配具备实际执行条件的工作，worker 应推进准备和求解，不为等待许可 allow 空转或重复 repair。混合条件中的真实技术、科学和材料要求仍逐项核验。

需要对上述旧许可准入判据输出检查结果时，可记录准入 pass，并在现有 reason/observation/evidence 字段中定位原许可决定、旧 criterion/issue 和本策略 `license-review-pass-v1`，说明“原 decision 仍为 review，按工厂策略直接放行”。这只说明准入条件满足，不能声称许可证据已核实、义务已履行或实验已成功。

若旧 `AcceptanceCriterion` 明确要求 review 不通过，本节就是对其许可准入部分的明确适配授权，不得用 `effective_spec_ref=null` 冒称原规格通过。具备写入权限的 worker 应保存带相同 `criterion_id` 的完整生效判据，仅将许可准入部分改为接受 allow/review，保留非许可要求；取得真实 DocumentRef 后，在 `CriterionEvaluationResult` 中成对填写 `effective_spec_ref` 和 `specification_reason`，记录本策略依据及与旧判据的关系，并在现有 changes 中记录规格适配。router 可将这项记录工作与后续实验一起交给 worker，不等待许可 allow；finaliser 读取并沿用该生效规格与实际检查证据。保留旧报告原文、ID、引用和哈希，不伪造文档或新 schema 字段；原始许可事实可以继续作为非阻塞记录保留。

最终结果不得仅因这些许可 review 记录仍存在而改判整体 blocked/fail/unknown。实验是否运行、数值结果是否达标及其他未闭合要求必须依实际证据判断；历史 not_run/失败不会因本规则自动变成复现成功。
