# Stage 6 · 撰写公开科研任务

为 candidate 写一个完整的 workflow 复现任务。读者应能仅凭公开材料明确研究对象、实验范围、要取得的结果及必要证据，并能自主决定实现路线。仅返回 `EvalTaskPromptResult` JSON，schema_version 为 "0.2"，沿用本次 input_id。

## 从结果定义任务

1. 读取 `ReproducibilityReportContext` 中选定的 sequence 和 milestone。由 objective、operation 理解每项操作最终支持的科学结论，采用调用方已确认生效的规格。输入是计划的紧凑投影，缺少完整历史或依赖图时无需重建。只在关键含义不明时定点只读查阅已提供的材料。不安装、执行实验、改动来源或操作 Git。
2. 用 title 和 objective 说明整体科学问题和终点。按独立科研结果组织 `milestone_sequences`。将服务于同一结果的准备、实现、调试和汇总合并。可以保留多条序列。`depends_on` 仅引用公开任务中真正必需的前序结果 ID。
3. 每个 milestone 的 objective 表达要取得的结果。`completion_criteria` 说明可观察量、要支持的判断和必要证据。例如要求给出匹配实例上可比较的目标值、可行性依据和性能差异，具体的数据准备方法、脚本、核验工具和呈现方式由 candidate 决定。需要真实实验时保留运行证据要求。
4. 给出界定所选科学问题所必需的输入、方法、控制条件、指标含义及明确指定的约束。已在公开来源中写明的条件可准确指向原处。区分决定可比性的条件和参考实现的偶然选择。接受科学上等价的做法，不为评分便利增加步骤、接口、固定文件名、格式、阈值或重复次数。
5. `execution_constraints` 仅收录已声明或任务必需的限制。工作区、实际运行入口、网络、预算及各 repo 的 reproduction/ 提交约定由 stage 渲染 TASK.md 时补充。

## 让公开材料自足

- `task_prompt` 和 `supporting_documents` 公开。给每个数据集、原文结论和必要产物提供 candidate 能识别的名称、版本或子集及来源定位，如论文章节、图表或公开 repo 相对路径。把内部 data_id 和上游步骤编号解释为具体科学对象。新生成产物按科学定义描述，交由 candidate 取得。
- 缺少必要定义时才添加补充文档，提供完整正文和相对公开文档根的安全路径。保持与题目相同的抽象层次。正文和附件都不得透露私有参考路径、参考实现与修复方案、答案、GT、内部评分标准或阈值。
- `source_mappings` 和 `issues` 只供构造端使用。用实际来源 ref 和 pointer 记录重要抽象，output_pointer 相对整个输出根，如 `/task_prompt/milestone_sequences/0`。有歧义的映射、冲突或缺失条件在 issues 标明影响位置及所需信息。给出有依据的草案，仅在无法定义有意义的任务时才将 task_prompt 置 null 并说明原因。

交付前从 candidate 视角通读。若需要猜内部编号，补公开来源。若按文字即可逐项照做参考实现，合并过程性要求，保留科学终点和必要约束。
