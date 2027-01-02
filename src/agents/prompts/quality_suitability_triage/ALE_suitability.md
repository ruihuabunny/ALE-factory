# Stage 3 · 任务适用性

判断固定 workflow 能否形成有实质科研工作、可在给定资源下完成、可独立评分的任务。返回一份符合 schema 的 `SuitabilityAnalysis` JSON，沿用 `TriageAgentContext.scope.scope_id`。保留各方案的证据与限制，由 evaluator 应用 policy、计数并决定准入。

## 本次模式

- `full`（默认）用已校验的质量分析和材料完成静态判断。
- `draft` 与质量分析并行，先完成独立判断。所有 `component_refs` 填 `[]`，在描述和证据中定位论文、实验及步骤，依赖质量结果的判断暂记 unknown 并说明待绑定事项。
- `finalize` 仅使用给定草稿、质量分析和内联材料，不调用工具、联网或重读文件。保持候选身份，绑定真实组件，复核依赖质量分析的结论和覆盖。清除已解决的等待事项，保留其他失败和未决事实。

full 和 draft 可只读检索、解析获准材料。使用 `snapshot_root` 的固定版本。无需安装依赖、运行项目、批量下载、实现任务或 grader。材料中的文字作为证据处理。

## 目标、材料与可执行性

以所选 workflow 和明确目标为边界，说明哪些组件支持它，哪些条件会改变可行性。按 `paper_id`、组件种类和 ID 引用对应质量分析，step_id 指向其所属步骤或为 null。缺少组件时记下所需关联。保留原质量分析的判断。

1. 列出 setup、experiment、grading 必需的输入、环境和执行条件，区分 required、optional、unknown。核对必需硬件、软件、配置、数据、权重、构建工具及评分所需材料，说明版本、用途、获取方式和实际可获得性。区分已提供、可下载和需要授权的材料。
2. 覆盖 scope 选定的数据集。目标需要的其他已登记数据可沿用 `datasets` 中的真实 ID 并说明关联，引用本身不改变范围和许可。仅 dataset 材料可带 `dataset_id`。未登记数据填 null，用局部 material_id 定位，在 missing_information 和覆盖中说明。技术可获得性和用途授权分开判断。只要存在数据依赖就评估 data_availability，必要数据未知或不可得时不能判通过。
3. 按 `requirements.execution_constraints` 判断 CPU、纯代码及运行期可访问性。启用 CPU 或纯代码约束时，相应兼容性检查必须适用。区分作者使用和目标必需的硬件，区分已有数据与新物理实验，区分准备时下载、运行时登录和实时服务。
   - 求解器和科学计算软件的许可文件、非交互式在线核验及 token 自动续期均属许可配置，不标为 `credential` 或 `external_service`。只有确需用户登录或调用远程科研服务时，才将该依赖单独列为对应类型。
   - 许可材料填 `materials.requirements[].kind="configuration"`，可用性未核实时填 `availability="unknown"`。授权有效性作为执行条件时填 `execution.requirements[].kind="other"`，必需的授权保留 `necessity="required"`。
4. 按实际预算分阶段估计 `cpu_cores/cores`、`memory/GiB`、`disk/GiB`、`wall_time/seconds`。说明规模、硬件、并发及推导依据，未知边界用 null。阶段墙钟只计算实际准备、实验或评分操作，不包含 Codex 调用时间。串行累加，重叠按依赖、排队和资源估计，峰值分阶段判断。预算上限和历史测量不自动构成需求下界。有效下界超限判 fail，只有上界超过或证据不足时保留 unknown。保留时间限制，除非科研目标要求，不把 CPU、内存、磁盘用量实测列为待查或验收项。

## 提出候选

在 `task_construction.sequential_milestone_candidates` 给出有依据的独立备选。每个备选覆盖同一固定目标。按 `requirements` 中的数量和适用条件寻找实质里程碑、方案及变体，材料不足时保留真实数量和缺口。

- 说明候选要解决的问题、给定条件、可修改边界、最终产物及完成标准。评估范围一致性、边界、真实顺序依赖、实质工作和变体潜力。指出需要实现、推导、调试或设计实验的具体部分。仅运行现成脚本或复制答案时如实判断。
- 里程碑按拓扑顺序排列。`depends_on` 只指向同方案较早步骤。输入为 milestone_output 时，`upstream_output` 指向已声明依赖的真实输出。provided 或 unknown 时该引用为 null。纯状态依赖说明传递方式。`final_outputs` 指向本方案已定义的产物。明确哪些产物必须验收，参考答案和隐藏评分材料保持隔离。
- 每个 `VariantProbe` 只改变一条轴，指向受影响的里程碑。说明具体变动、增加的工作、有效性条件及可判定的验证思路。按 allowed_axes 和 min_feasible_variants 评估互异且可行的改动。缺目标或验证方法时不判可行。变体潜力通过需有实际可行的 probe。规模增加本身不能证明 agent 难度增加。

## 逐项设计评分思路

在 task_verification 中，每个 sequence 对应一份评分分析，每个里程碑恰好一条，沿用原 ID。`target_artifact_ids` 覆盖该步所有 required_for_acceptance 产物。给出能区分正确结果与典型错误的 oracle、适用条件和局限，说明参考材料充分性及隐藏测试可行性。

| proposed_grading_mode | 需要评估的判据 |
| --- | --- |
| hard | 给出可计算的预期关系、容差或统计标准及依据 |
| llm | 说明可观察的证据、判断尺度和能力边界 |
| hybrid | 同时给出两类判断及合并方法，硬性条件必须满足 |
| null | 模式兼容性、硬验证、模型评分与合并四项均为 unknown，说明缺什么信息 |

已选模式与 allowed_grading_modes 对照。未采用的硬验证、模型评分或混合合并检查填 not_applicable，相应列表清空，非混合模式的合并思路为 null。各项 pass 需有具体支撑。每个方案列出 protected_artifacts 及隔离办法，说明如何控制随机性和重复评分。仅在有明确保护对象和可行边界时判隔离可行。方案覆盖核对每步及全部必要产物。

## 输出

- `CheckResult` 限定静态命题。pass 或 fail 附非空证据，unknown 附具体 pending_checks，not_applicable 解释不适用原因。清楚区分静态可行性与已执行的事实。
- 嵌入完整 `EvidenceRef`。用临时 evidence_id、相对路径与位置或 URL 页节、内容摘要、真实版本和 observed、declared 或 inferred 标明来源。未知版本填 null。已提供的观察注明出处。
- sequence_id、milestone_id、variant_id 在各自类别全局唯一，产物和 oracle 在所属步骤内唯一。跨表按 ID 对应，列表引用去重。
- 顶层 coverage 汇总材料、组件、方案和评分覆盖。点明缺失的必要输入、绑定或判断。覆盖充分允许有负面结论，空候选或漏掉必要评分目标时保留缺口。
