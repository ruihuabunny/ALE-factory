# Stage 6 — Long-Horizon Task Construction

本文记录 Stage 6 的设计与实施计划。Stage 6 使用 **Stage 5 最终复现结果作为参考 GT**，构造公开复现任务、私有评分标准、参考上下文及候选 agent 的起始工作区。当前实现及 `constructed` 的含义见 [Stage 6 接线说明](stage6_serial_wiring.md)。

**当前范围：Eval 优先推进；RL 暂缓；SFT 保留为后续考虑方向。** 本版取代强制构建 hidden-test hard verifier 的旧方案，不要求每个 workflow 划分 hidden cases、生成参考输入替换接口或编写专用评分程序。

后续训练路线已记录于 [长程任务 Verifier Cold Start 与迭代 SFT / RL 方案](verifier_cold_start_and_iterative_rl_plan.md)：使用 Stage 5 成功复现进行能力初始化与核验 SFT，评估并冻结 verifier 后支持 solver RL，随难度提升补充监督并迭代。该路线补充长期训练设计，当前 Stage 6 仍以任务与评测材料构造为主，完成 SFT / RL 训练不作为本阶段完成条件。

## 1. 确定的任务形式与评测路线

第一版任务要求 candidate **从 Repo Discovery 返回的原始 repo snapshot 出发，复现 Stage 4 选定、Stage 5 已成功执行的原 workflow**。一个选定完整 workflow 对应一个任务，保留必要的 milestone／sequence 科学目标和依赖，不把每个 milestone 或每份数据集拆成独立任务。

Candidate repo 的起点为 Discovery 原始 snapshot 的独立副本，保留选定 workflow 所需的公开材料。Stage 5 新写的复现脚本、修复代码、运行结果和私有答案只进入 reference，不回填 candidate。当前不执行强制 public／hidden 数据划分，hidden-case agent 不进入本版主流程。

Eval 统一采用能够读取文件、搜索证据、运行命令和数值工具的 **agent judge**。Stage 6 生成固定 rubric 和参考材料入口；judge 在 candidate 结束后围绕公开完成条件检查实际提交。现成测试、数值计算或必要重跑可以作为取证工具，不要求预先为每个任务自动构造 hard verifier。

当前不做 variants construction：不合成数值实例、不人为删减实现组件、不注入故障。任务范围使用原 repo 已有的数据、实验和科学目标。

| 材料 | 来源 | 作用 |
|---|---|---|
| Candidate repo | Discovery 原始 snapshot 的独立副本 | Candidate 完成原 workflow 的起点 |
| `reproduction/` 入口 | Stage 在各 candidate repo 中准备 | Candidate 保存复现结果与必要说明；judge 优先取证的位置 |
| Reference repo／outputs | Stage 5 成功状态、代码和真实产物 | 私有成功参考与科学核验依据 |
| Reproducibility context | Stage 4 选定定义与 Stage 5 生效记录的最小投影 | 为 task prompt、rubric 和 judge 提供相关上下文 |
| Task prompt | 抽象后的 milestone sequences、完成条件与必要约束 | Candidate 可见的复现任务 |
| Judge rubrics | 公开任务要求、选定 Stage 5 最终结果及必要实验条件 | 在 rollout 前固定参考 GT、容差、逐项验收与汇总规则 |

## 2. 阶段职责

以下沿用 Paper2ALE 论文的阶段编号。Stage 8 是合成流程最后的专家审核。后续候选评测与评分审核单列。

| 阶段 | 本方案中的职责 |
|---|---|
| Repo Discovery | 提供原始 repo snapshot 及来源引用 |
| Stage 4 | 提供选定 workflow、milestone／sequence 定义、真实依赖及科学验收要求 |
| Stage 5 | 提供成功复现状态、代码、产物、执行记录、环境信息和生效规格修订 |
| Stage 6 | 创建 taskspace、收集 reference、装配 context、构造任务与 rubric、准备结果入口、发布 candidate repo |
| Stage 7 | 装配已确定的公开任务、candidate 起点、环境与私有 judge 材料 |
| Stage 8 · 任务包审核（Task package audit） | 在 candidate rollout 前，领域专家核对公开任务与原实验协议，追溯参考值到 Stage 5 产物，检查评分标准覆盖、任务可执行性和私有答案泄露风险 |
| 候选执行与自动评分 | Harbor 保存候选 agent 的最终提交，独立 verifier 按固定评分标准逐项判定并汇总得分 |
| 评分审核（Verifier/grading audit） | 在 candidate rollout 和自动评分后，审核人员对照所选 trial 的提交与证据，复核 verifier 的逐项判定、协议扣分和总分 |

Stage 6 不重复执行完整 Stage 5。构造完成不等于 candidate 已通过验收，也不等于 judge 可靠性或任务难度已获得实测确认。

SFT 后续可复用 Stage 5 复现记录与共享 context，数据选择和整理方式单独设计。本版不增加 RL reward、训练接口或 RL rollout 流程。

## 3. Taskspace 目录与材料边界

在现有 `ALE-factory-workspaces/workspaces` 旁使用同级目录 `ALE-factory-workspaces/taskspaces`：

- Stage 5 workspace 根目录：`project_root.parent / "ALE-factory-workspaces" / "workspaces"`。
- Stage 6 taskspace 根目录：`project_root.parent / "ALE-factory-workspaces" / "taskspaces"`。
- 单任务目录：`taskspaces/<workflow_id>/<task_id>/`。

任务身份使用 `task_id`；rubric 修订与任务版本在 manifest 中绑定。下表路径均相对于单任务目录，具体文件名为实施约定草案：

| 相对路径 | 内容 | Candidate 可见 |
|---|---|---|
| `candidate/repos/<repo_id>/` | Discovery snapshot 的独立副本 | 是 |
| `candidate/repos/<repo_id>/reproduction/` | Candidate 复现结果与说明的统一入口 | 是 |
| `candidate/TASK.md` | 公开任务正文及 stage 拼接的运行、提交约定 | 是 |
| `verifier/reference/repos/<repo_id>/` | Stage 5 成功状态的参考代码、数据和必要产物 | 否 |
| `verifier/reference/runs/` | 对应 workflow 的成功报告、执行记录及必要 runtime 产物 | 否 |
| `verifier/reproducibility_report_context.json` | 最小复现上下文与私有引用入口 | 否 |
| `verifier/judge_rubric.json` | 固定的逐项验收与汇总约定 | 否 |
| `task_spec.json` | 任务身份、公开要求、workflow 与环境引用 | 否；由 stage 提取公开部分 |
| `construction_manifest.json` | Candidate／reference 映射、结果入口、发布结果及构造缺口 | 否 |
| `records/` | 构造 agent 输出和文件、发布操作回执 | 否 |

保留 `verifier/` 作为私有评测材料目录，内部职责转为 rubric、reference 和 judge 上下文；本版不再要求生成 `hidden_tests/` 或专用可执行评分器。

多 repo workflow 保留 `<repo_id>` 层级，各 repo 分别设置和记录 `reproduction/` 入口，不将多个 repo 混成一个源码目录。Candidate sandbox 只获得 `candidate/` 或其独立 rollout 副本，不挂载整个 taskspace、`verifier/` 或 Stage 5 原工作区。

构造 agent 与 judge 属于可信评测端，按职责读取私有材料；candidate 不具备相同权限。执行 candidate 代码进行取证时，应在提交的独立运行副本中进行，私有参考答案不进入该代码可访问的运行范围。

## 4. 最小构造流程

### 4.1 准备上游引用、candidate 副本与结果入口

Stage 读取 Discovery snapshot、Stage 4 选定 workflow 和 Stage 5 明确采用的成功记录，创建 taskspace，并从原始 snapshot 复制 candidate repo。原始 snapshot 与 Stage 5 工作区均保持只读。

Stage 在每个 candidate repo 中准备 `reproduction/`，记录 `repo_id`、taskspace 中的位置及 candidate sandbox 内的对应位置。若原 repo 已有同名目录，保留其中原文件，不清空或覆盖原内容。仅创建目录本身不代表已有复现结果。

任务说明放在 `candidate/TASK.md`，不覆盖来源 repo 的 README、源码或配置。Rollout 使用该初始 candidate 的独立副本，candidate 新生成的结果属于本次提交，不写回后续 rollouts 的起点。

### 4.2 收集 Stage 5 成功参考材料

Stage 调用 taskspace 工具，从两类位置收集选定 workflow 的私有参考材料：

| 来源 | 收集内容 | Taskspace 目标 |
|---|---|---|
| Stage 5 workspace | 成功复现状态的 repo、脚本、必要数据及 repo 内产物 | `verifier/reference/repos/<repo_id>/` |
| 项目 runs 与相关 runtime 目录 | 对应报告、执行记录、结果文件及必要引用材料 | `verifier/reference/runs/` |

按成功记录选择参考状态，不能默认当前 HEAD、当前目录或最后一个 attempt 就是成功版本。需要恢复时，在独立目录使用已有恢复能力，不回滚原工作区。

收集范围不只取 Git 跟踪文件：被 gitignore 的实验数据、结果或 runtime 产物也可能是必要证据。保存实际材料并记录原路径、taskspace 路径和来源；保留原始引用，通过映射关联搬迁位置，不伪装成重新运行。

只收集本 workflow 及其明确引用的必要材料，不复制全部项目 runs。保存完整轨迹或大型产物作为磁盘材料，不等于将它们全部内联进 agent 上下文。缺失材料记录具体位置和来源，单独的 JSON pointer 不代表实际文件已经收集。

### 4.3 Stage 装配 ReproducibilityReportContext

共享 context 主要从已有结构化记录与文件操作回执装配，不增加一个必须先通读全部 trajectory／diff 的摘要 agent。最小内容包括：

- 选定 sequences、相关 milestones、真实依赖及适用的 group 语义。
- 所引用的科学目标、输入／输出定义、必要 protocols 和验收要求。
- Stage 5 已采用、会影响公开任务的生效规格修订。
- 成功参考状态、报告、产物及运行记录的引用。
- Candidate 可见材料的入口、环境约束和具体已知缺口。

既有记录不足以确定某项科学条件时，仅针对该缺口读取相应材料。大目录和历史日志通过索引文件或引用按需访问，不把全部文件清单、完整 Stage 4 report、Stage 5 attempts、trajectory 或 workspace diff 塞进 context。

共享 context 供 task prompt agent、rubric agent 和后续 judge 使用；它包含私有引用，不能整体暴露给 candidate。文件入口说明不扩展成公开的 repo 用途导览。

### 4.4 Task prompt agent 抽象 milestone sequences

Task prompt agent 接收 context 中与任务定义相关的最小投影及必要文件引用。公开正文采用以下结构：

- `title`、`objective`。
- `milestone_sequences`：各序列的 `sequence_id`、`objective`、`milestones`。
- 每个 milestone 的 `milestone_id`、`objective`、`completion_criteria`、`depends_on`。
- `execution_constraints`；按需提供补充科学定义的公开文档。

目标可以合并或拆分上游 milestones，保留达到科学终点所需的工作与真实依赖。安装命令、临时修复、参考脚本位置和完整执行路线不机械地转成必做步骤；candidate 可在预算内自行规划、探索、调试、重复运行和恢复。

完成条件明确应完成什么以及需要保留哪些实际结果或说明。取消为 hard-verifier 重跑额外规定的脚本入口、函数签名、文件名、目录布局和统一 JSON 格式；任务本身必需的数学条件、方法、数值容差或输入输出格式仍须公开。

Agent 输出的来源映射与具体问题仅供构造端使用。涉及私有答案的参考材料不能直接作为公开正文。

### 4.5 Stage 拼接运行与 reproduction/ 提交约定

Stage 在渲染最终 `candidate/TASK.md` 时，拼接实际工作区入口、预算和运行约束，以及统一的结果提交约定。Task prompt agent 不自行编造 host 路径或 runtime 目录。

候选任务中的这段约定至少表达：

> 请在各 repo 的 `reproduction/` 中保存与本次任务相关的最终复现结果、图表、必要运行记录和简要说明。文件名和组织方式可按任务需要选择。源码修改可以保留在 repo 的正常位置。若已有工具的产物必须保存在其他位置，请在 `reproduction/` 中说明其 repo 内相对位置及生成方式，使评测者能够定位和核查。完成结论应有实际产物或执行证据支持。

Stage 将模板中的 repo 入口和结果目录替换为 candidate sandbox 内的实际位置或相对路径，不写入 host 私有 taskspace 路径。多 repo 任务逐一说明各自入口。

统一目录用于定位与收集，不要求 candidate 创建固定文件名的报告、复制所有中间缓存或搬动大型数据。Judge 从该入口开始检查，必要时继续查看源码、其他产物和本次执行记录。

目录路径同时写入 manifest，并在后续 `EvalAgentJudgeInput` 中传入本次 candidate 副本的对应位置。Git 不保存空目录，发布或 clone 后由装配工具重新确保入口存在；不依赖初始 commit 自动携带空目录。

### 4.6 Rubric agent 构造并固定验收约定

#### 4.6.1 Find reproduction results：只读定位 Stage 5 结果

先调用 `find reproduction results` agent。Stage 提供内联的公开 `EvalTaskPrompt`，并将已选定 Stage 5 状态中的各 repo workspace 以只读方式挂载；输入列明 `repo_id` 及 finder sandbox 内的实际根路径。只读权限和参考状态选择由 stage／sandbox 管理，不由 contract 字段或 agent 自述保证。

Finder 优先读 `reproduction/` 中的报告和索引，再按实际引用定位最终结果及必要中间结果；`reproduction/agent_numerical_solutions/` 是线索之一，不要求展开全部解向量。需要时定位影响结果的配置／日志和已有 uncertainty 证据。不只查看 Git 跟踪文件，不运行实验、不写文件、不复制材料、不重新证明 Stage 5 结果正确，也不增加 validation。

`FindReproductionResultsResult.result_files` 返回实际文件的 `repo_id`、可读绝对 `path`、文件内部 `pointer`、`role`、科学范围 `scope`、用途和选择依据。Role 区分 final_result、intermediate_result、experiment_protocol、uncertainty_evidence。只列实际找到且用途可说明的文件；缺失、无法读取或多份结果有歧义时保留局部 issues，不按修改时间猜测最终结果，也不伪造路径。

Stage 将完整 finder 结果保存为私有 `verifier/find_reproduction_results.json`，把索引路径交给 `JudgeRubricsConstructionInput.stage5_result_ref.ref`。该 JSON 是文件定位索引，不是数值 GT；实际 GT 在 result_files 指向的 Stage 5 产物中。后续 rubrics agent 使用相同的只读挂载，或读取 stage 已收集到 reference 的副本；如挂载路径改变，由 stage 按 repo 根／文件对应关系转换索引中的 path，提供可读的 reference_roots。Finder 不猜测后续路径，不代替 stage 完成收集或挂载。

当前补齐 finder 的 contract、prompt 与 schema 导出，以及 rubrics 输入入口的说明；agent adapter、实际只读挂载、索引保存和调用接线仍待实现。

#### 4.6.2 Write judge rubrics：按索引读取参考文件

Rubric agent 读取公开任务草案、context、调用方选定且已确认的 Stage 5 最终结果及必要参考材料，输出逐项验收 rubrics。Stage 5 最终结果作为本任务的经验参考 GT，不再要求构造端重新证明所有 numerical solutions 正确，也不为全部 instance 构造专用验证程序。

评价以候选 agent 提交的最终科研结果和 Stage 5 最终复现结果的差别为主，尤其关注数值差别，不以中间过程是否相同为主。例如 OSQP 主实验的主结果比较 Table 5 对应三个 solver 的成功率／成功数量、求解时间的 shifted geometric means 及相关结论；不逐个检查全部 QP solution。每项记录 score_group、criterion 标识、公开目标引用、科研结果、组内权重、Stage 5 参考结论、证据位置及判断说明。

默认总分预算如下，中间两组合计不超过 10%，可以降低中间份额并把差额交给最终结果。中间要求也需在 rollout 前与公开完成条件协调，不新增 candidate 未被告知的必交产物。

| score_group | 默认总分占比 | OSQP 主实验例子 |
| --- | --- | --- |
| final_result | 90% | 候选提交与 Stage 5 参考结果在 Table 5 汇总数值和主要结论上的差异 |
| intermediate_qualitative | 3% | 支持性性能曲线趋势／形态和科学解释是否相符 |
| intermediate_quantitative | 7% | 曲线在固定阈值处的统计量或归一化面积、相关性能比值等与 Stage 5 的定量吻合程度 |

中间 artifacts 评价科学信息，不仅检查文件存在或图表排版；相同实际指标不在最终与中间组重复记分。数值指标记录科学口径、实际 GT 值及来源、实验 uncertainty assessment 和绝对／相对容差。

数值条件统一为 `abs(candidate - reference) <= absolute_tolerance + relative_tolerance * abs(reference)`，相对容差 `0.10` 表示 10%。容差需充分考虑指标对应实验的计时噪声、系统负载／线程调度、预热与缓存、随机性、有限样本或已有重复运行波动等实际适用 uncertainty；同机执行不等于无波动。已有记录优先，无重复运行证据时允许说明充分、保守且明确未校准的设计容差，不虚构置信区间或波动估计。派生比值和曲线指标也需考虑自身 uncertainty，不机械套用统一百分比。定性结论无需虚构数值。

`protocol_conditions` 明确 Stage 5 的实际科学约定、候选 agent 应遵循的公开科学语义和 judge 的对照方法。Judge 需报告候选 agent 的实际设置、差异、来源及对相关结果的影响。例如 Stage 5 用 `max_iter=10**9` 表达近似不设上限，候选 agent 用 `max_iter=4000` 截断，两者是科学约定差异，不能当作计时 uncertainty 并靠放宽 tolerance 吸收；具有相同科学语义的等价设置则无需字面完全相同。该核对归属相关结果项，不另设高权重过程审计或对无关结果统一罚分。

本版采用 `grouped_weighted_binary`：逐项 pass=1、fail=0，先在各组内算 `sum(weight * item_score) / sum(weight)`，再按 score_allocation 相加。增加中间项或指标不能改变其总分预算；中间项失败不清零已取得的最终结果得分。默认最终组全过、中间组全失败仍为 0.90。构造端将确实不适用的组份额提前设为 0，并把份额交给最终组，不把非零份额的空组算满分。份额之和为 1、中间合计最多 10% 是构造约定，contract 不新增跨字段 validation。

Candidate 缺少必要公开结果／证据或自行违反公开科学约定时，对应项按固定规则 fail；私有参考缺失、非 candidate 所致的不可比或 judge 工具故障时保留 unassessable，整体不出数值分，不删除该项后重新归一化。空 criteria 仅为草案。

Rubric 与 task prompt 在 Stage 6 内定向协调。发现缺失的公开科学条件时，交给 task prompt agent 修订后再固定两者；不在私有 rubric 中新增未向 candidate 声明的科学要求、提交接口或文件格式。

Rubric 围绕结果和真实执行证据验收。Stage 5 最终结果作为 GT，参考实现帮助解释该结果的实验口径；不要求 candidate 复刻其算法选择、代码布局、文件命名或操作顺序，除非该条件本来就是公开任务要求。Judge 只核对影响当前结果的必要实验约定，数值接近不能抵消违反公开协议的情况。

Rubric 在 candidate rollout 前固定并与任务版本绑定。对同一任务的多个 candidate 使用同一版规则，不针对某份 candidate 的结果临时生成通过标准。

### 4.7 落盘与发布 candidate repo

Stage 保存公开任务、固定 rubric、context、来源映射、reference 路径映射及构造回执，再发布 candidate 的初始文件快照。

构造端采用 task prompt agent、find reproduction results agent 和 rubric agent 三个语义入口；finder 只返回文件位置，文件准备、context 装配、路径转换、索引落盘和发布由 stage／确定性工具负责。操作失败时保存材料与回执，只对具体问题定向修订，不增加复杂 router 或重复全量分析。

发布重试复用已有 candidate、prompt、rubric 和参考记录，不重新构造无关材料。Stage 7 将固定版本导出为 Harbor 任务包，供 Stage 8 专家审核。

## 5. Agent judge 的实际评测流程

Stage 8 任务包审核通过后，Harbor 和独立 verifier 按以下流程评测该版本。

1. Candidate 从声明的初始副本开始，接收最终 `TASK.md`，并在对应 `reproduction/` 中留下复现结果入口。
2. Candidate 结束或运行预算耗尽后，保存本次最终工作区及可用产物、运行状态和日志引用；保留真实完成程度。
3. Stage 装配 `EvalAgentJudgeInput`：任务、固定 rubric、context、candidate 最终状态引用及各 repo 的实际结果入口。
4. Judge 逐 criterion 读取必要材料并取证，按需运行提交实现、现成测试或数值计算；不要求一次性读入整个 Stage 5 或 candidate 历史。
5. Judge 返回每项 `pass / fail / inconclusive`、理由、证据位置及无法确定的事项；运行故障单独记录。
6. Verifier 按固定 rubric 汇总得分，保存任务与 rubric 版本、judge 配置、执行记录和结果引用。

Candidate 的自述不能单独证明完成。证据不足允许返回 `inconclusive`，不把无法判定自动写成通过。Candidate 未完成要求与 judge 自身运行故障分别记录。

Judge 可以在独立运行副本中检查和重跑，但不修复 candidate 的实现后再评分。参考代码和参考产物按需用于比较或理解，实际结论仍需绑定到当前 candidate 提交的证据。

评测结果属于基于证据的 agent-judge 验收，不表述为确定性 hidden-test 正确率。

自动评分结束后，审核人员对所选 trial 进行 **verifier/grading audit**。对照实际提交、固定 rubric 和参考证据，检查是否误判通过或失败，并复核数值容差比较、协议扣分和总分。评测端故障单独记录。详细日志见 [Harbor 导出与评分说明](stage7_harbor_export.md)。

## 6. Reference 与运行环境

Stage 5 已成功执行的结果可作为对应科学目标的参考证据。参考材料不足以支撑某项判断时，记录具体缺口；不得填造参考数值，也不默认重跑整个 workflow。

收集成功 repo、runs 与必要 runtime 产物，保留代码、数据关系及执行信息。Manifest 不只留下无法在下游访问的外部 host 路径；context 保持紧凑，通过 taskspace 路径映射定位实际参考文件。

源码／数据收集与环境复用分开处理。当前 snapshot／materialize 能力不自动保证搬迁后的 `.venv` 或 build 缓存可执行；私有侧可以保留复用材料及原环境信息，实际装配由运行层处理。本方案不新增一轮全量环境复验，也不把 Stage 5 的环境目录、build 缓存、运行日志或凭据混入 candidate Git 导出。

Candidate 环境不能间接读取或导入 `verifier/reference/` 中的私有实现。Judge 需要执行不可信提交时，将可执行副本与私有参考读取上下文分开，原提交和参考材料保留用于审计。

## 7. 公开任务说明与 judge rubric 的衔接

最终 `candidate/TASK.md` 至少说明：

1. 完整 workflow 的科学目标和任务范围。
2. 抽象后的 milestone sequences、可观察完成条件和必要依赖。
3. 必要的科学定义、方法、输入范围或原任务确有的格式要求。
4. Stage 提供的可见工作区入口、运行环境和约束。
5. 各 repo 的 `reproduction/` 结果入口与提交约定。

公开正文不整理逐文件用途、参考实现路线或代码修复导览。科学定义和缺失的必要条件可以按需补充；参考答案、私有路径和内部评分实现不进入公开材料。

| Stage 4 的具体计划 | 公开任务中的 abstraction |
|---|---|
| 调用某脚本生成矩阵，再执行参考命令 | 准备符合规定数学条件的实验实例并实际完成求解，保留可核查的结果 |
| 使用某个参考脚本检查 residual | 独立核验计算结果，保留所需指标及其依据 |
| 将指定中间文件拼成固定结果表 | 汇总实验结果和必要结论，采用能够检查所需内容的组织方式 |

Judge 以公开完成条件为验收边界，私有 rubric 说明如何取得证据及汇总判断。若 rubric 暴露出任务条件不完整，先在 Stage 6 修订公开任务和对应规则，再开始该修订的 rollout。

## 8. Snapshot 发布到 GitHub private

上传属于 stage 拥有的 integrations 操作，构造 agent 不持有创建仓库或 push 的凭据。GitHub 接口负责独立 private repository 的创建／读取，Git 接口负责干净文件树的初始化、commit 与 push；stage 保存回执。

实施流程：

1. 从已准备好的 candidate repo 文件树建立独立导出目录。
2. 不携带原 `.git`，建立新的 Git 历史和初始 commit。
3. 创建独立 private repository，不使用 `ensure_fork()` 代替任务快照发布。
4. 上传初始 commit，保存 repository URL、commit 和发布回执。
5. 下游从固定快照装配 candidate，并确保各 repo 的 `reproduction/` 入口存在。

原始历史、Stage 5 私有实现、reference、context、rubric、judge 记录和后续 candidate 运行结果不进入该初始发布快照。每个 repo 分别记录 URL 和 commit；`candidate/TASK.md` 作为独立公开任务资源随 package 装配。

Stage 5 的 Git 采集排除规则不自动决定 Stage 6 的公开材料。发布失败或遇到存储限制时，保留已有材料和具体错误，不静默丢弃任务必需文件，也不在本版引入新的大文件存储平台。

重试仅继续未完成操作，不覆盖无关仓库，不强制改写其他历史。Source commit 与 candidate publish commit 用于定位，不要求两者相等。

## 9. 最小 contract 与记录

以下为 contract 职责。`eval/judge_rubrics.py` 已定义构造输入与结果草案，并注册 schema 导出；`eval/agent_judge.py` 与运行时接线仍待设计实现。构造 contract 不直接执行评分。

| 文件／记录 | 最小内容 |
|---|---|
| `task_construction/reproducibility_report_context.py` | 选定科学定义、Stage 5 生效规格、成功参考引用、证据索引入口和已知缺口；共享给 task prompt、rubric 和 judge |
| `task_construction/eval/task_prompt.py` | 公开 milestone sequences、完成条件、必要依赖与约束；按需补充文档，私有保存来源映射和 issues |
| `task_construction/eval/find_reproduction_results.py` | `FindReproductionResultsInput/Result`（0.1）：公开任务、选定 Stage 5 只读 repo 根、实际结果文件路径／用途及局部缺口，不含科学验收或 validation |
| `task_construction/eval/judge_rubrics.py` | `JudgeRubricsConstructionInput/Result`（0.2）：结果为主的分组 criteria、90%／3%／7% 默认预算、Stage 5 GT、最终／中间指标及 uncertainty-aware 容差、Stage 5／8 科学约定对照和固定汇总规则 |
| `task_construction/eval/agent_judge.py`：输入 | 任务／rubric／context 引用、本次 candidate 最终状态、各 repo 的 `reproduction/` 实际位置和运行记录引用 |
| 同上：结果 | 每项结论、理由、实际证据与无法确定的事项，以及 judge 执行故障 |
| Reference 收集回执 | 成功状态来源、实际材料与原路径／taskspace 路径映射、操作结果及缺口 |
| `TaskSpec`／`TaskWorkspaceManifest` | 任务身份和修订、candidate 起点、公开任务、结果入口、私有评测材料、环境与发布引用 |
| Stage 构造记录 | Context／prompt／rubric 引用及文件、发布操作的完成或失败回执 |

任务、workflow 和运行身份、目录位置、预算由 stage 负责。科学摘要与磁盘材料的角色分开：context 不复制完整历史，参考材料收集也不能仅用一份摘要代替实际文件。

校验限于必要结构、路径范围、实际所需文件存在且非空及操作回执。允许保留多份相关历史引用和具体缺口，不增加引用唯一性、历史对象逐字段相等、全量 hash 比较、环境复验或反复科学身份检查。目录用于定位，实际科学验收交给 judge 围绕固定 criteria 取证。

## 10. 实施模块与顺序

使用统一的 `task_construction` 实现。删除旧 `eval/hard_verifier.py` 及识别实例、确定容差、定义提交接口、实现并自检 verifier 的四份 prompt；同时删除未实现的 `agents/verifier_building.py`、`verification/` 构建检查／执行／自检骨架，以及空 `VerifierSpec` schema／output 占位。不保留对应构造流程或 validation。当前 remote 未发现专属 hard-verifier validation，现有 Eval 路径、挂载和输入校验继续按各自职责保留。新的 `judge_rubrics_writing.md` 根据公开目标与 Stage 5 GT 编写 rubrics，contract 只做字段和基础类型约束，不增加科学语义 validation。

| 模块 | 计划职责 |
|---|---|
| `src/contracts/models/task_construction/` | Context、Eval prompt、rubric、judge 输入／结果和构造记录 |
| `src/agents/task_construction.py` 及 prompts | Task prompt 与 rubric 构造入口；按需读取材料，协调具体规格缺口 |
| Judge agent 及对应 prompt（位置待实现时确定） | 读取固定 rubric 和本次提交，使用工具取证，返回逐项结果 |
| `src/stages/task_construction/` | 上游收集、context 装配、构造调用、TASK.md 拼接、落盘、续接与发布编排 |
| `src/integrations/taskspaces.py`（拟新增） | 复制初始 snapshot、准备结果入口、收集成功参考材料并返回路径映射 |
| `src/integrations/github.py`／`git.py` | 独立 private repo 的快照发布和回执 |
| 后续 packaging／rollout 层 | 恢复初始副本、确保结果入口、保存最终提交、装配 judge 输入并汇总验收结果 |

按以下顺序实施：

1. 确定共享 context 与 Eval prompt 的输入投影和字段。
2. 实现 taskspace 准备、`reproduction/` 入口及 Stage 5 成功参考材料收集。
3. 接入 task prompt agent，生成 milestone sequence abstraction；由 stage 拼接实际入口和运行、提交约定。
4. 设计并接入 rubric agent，定向协调公开条件，固定任务／rubric 修订。
5. 实现 judge 输入和结果 contract，接通工具取证与固定规则汇总。
6. 补齐 private repo 发布和失败续接；重试复用已有材料。
7. 选取一个已成功复现的工作流，导出任务包并完成专家审核。随后运行候选评测，用已核实的成功与失败提交复核判分。

本轮先落实 Eval；SFT 的轨迹选择和整理另行讨论，RL 暂不实施。

## 11. Stage 6 完成条件

构造完成时，应能找到并用于后续装配：

- 来自 Discovery snapshot 的 candidate 初始副本及各 repo 的 `reproduction/` 入口约定。
- 由选定 milestone sequences 抽象得到的公开任务，以及 stage 拼接后的最终 `TASK.md`。
- 与公开任务一致、在 rollout 前固定的 judge rubric 和汇总规则。
- 共享 ReproducibilityReportContext、私有来源映射与按需读取的证据入口。
- 实际收集的 Stage 5 成功 repo、必要产物与执行记录，以及原路径／taskspace 路径映射。
- Candidate private repo 的固定 commit、发布回执及串联上述材料的 manifest。
- 明确记录的构造缺口与可继续的失败操作。

本地构造完成但发布失败时，保留产物，记录未完成操作并支持续接；不宣称远端发布成功。科学依据不足以明确任务或 rubric 时，保存具体缺口并定向修订，不通过虚构期望结果补齐。

Stage 6 只负责构造任务及其评测材料。Stage 7 负责导出，Stage 8 负责在 candidate rollout 前审核任务包。候选执行、自动评分和后续评分审核均属于下游评测。Stage 6 不要求生成专用 hard verifier、完成 hidden-case 划分或产出 RL 数据。
