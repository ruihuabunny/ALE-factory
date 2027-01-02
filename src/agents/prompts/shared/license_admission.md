## 调用方固定规则（license-review-pass-v1）

对已绑定的 workflow 和材料，按 `LicenseGateDecision.decision` 准入。`allow`、`review` 同等直接放行，`reject` 不放行。本规则优先于旧计划或历史反馈中的许可门槛，仅适用于 license gate。保留原决定、权限证据、义务和 pending_checks。放行不证明义务已履行，也不扩大材料用途、读写权限或预算。

- 分析与规划时，许可 review 及其待查项不影响质量、适用性和规划覆盖，不据此增加执行前提或阻塞项。其他阶段的 review、reject、unknown 按各自规则处理。
- 路由与执行时，将旧计划中仅因等待许可 allow 而阻塞的条件视为准入已满足，继续具备条件的工作。混合条件逐项核验其余要求。实际文件、依赖、求解器授权、数值及运行状态据实判断。
- 若原判据明确排除 review，本策略授权仅修订其许可部分。由可写 worker 保存同 criterion_id 的完整生效判据，在 changes 记录适配，以真实 DocumentRef 成对填写 effective_spec_ref 和 specification_reason。检查结果注明原决定、旧判据和本策略依据。汇总沿用生效规格及实际证据，保留历史报告和哈希。许可准入 pass 只说明可进入后续工作。
