# Stage 6 — Long-Horizon Task Construction

状态：设计与实施计划，尚未实现。本文保留 2026-10-21 确定的第一版范围，并补充 2026-10-23 确定的两个 agent、taskspace 构造与 GitHub private 发布设计；不表示相关 agent、contract 或集成接口已经存在。

## 1. 确定的任务形式

第一版任务要求 candidate **从 Repo Discovery 返回的原始 repo snapshot 出发，复现 Stage 4 选定、Stage 5 已成功执行的原 workflow**。一个选定完整 workflow 对应一个任务，保留其必要的 milestone／sequence 依赖，不把每个 milestone 或每份数据集拆成独立任务。

Candidate repo 的起点固定为：**Discovery 原始 snapshot 的独立副本，移除选定的 hidden 数据集／实例。** 不从 Stage 5 成功 repo 回退选择起点，不把 Stage 5 新写的复现脚本、修复代码或最终答案回填到 candidate。

Stage 6 的主体工作只有四类：准备 candidate 材料、划分公开／隐藏数据、保存成功参考材料、生成任务说明。使用两个 agent：task prompt agent 负责 milestone sequence 的 abstraction，hidden-case agent 负责识别可划分的完整数值 case。固定 seed 的抽样、文件复制／移动和 GitHub private 发布由确定性工具执行，stage 负责编排与记录。构造完成后，将 candidate repo 的文件快照上传到独立的 GitHub private repository。

当前不做 variants construction：不合成新的数值实例，不人为删减实现组件，也不注入故障。原 repo 已有的数据集、基准实例和测试配置提供初期覆盖。

| 材料 | 来源 | 作用 |
|---|---|---|
| Candidate repo | Discovery 原始 snapshot，移除留出数据 | Candidate 完成原 workflow 的起点 |
| Hidden tests | 从同一 snapshot 留出的已有数据集／实例 | 在声明的任务范围内评测提交的实现 |
| Reference repo | Stage 5 成功复现状态的代码 | 私有参考实现与参考结果生成入口 |
| Reference outputs | Stage 5 已有且适用于相应实例的真实结果 | Stage 7 建立结果比较的依据 |
| Task prompt | 原 workflow 目标、输入／输出要求与执行约束 | Candidate 可见的任务说明 |

## 2. 阶段职责

| 阶段 | 本方案中的职责 |
|---|---|
| Repo Discovery | 提供原始 repo snapshot 及来源引用 |
| Stage 4 | 提供选定 workflow、milestone／sequence 关系、科学目标与验收要求 |
| Stage 5 | 提供成功复现的状态、代码、产物、执行记录与环境信息 |
| Stage 6 | 创建 taskspace、划分数据、保存 reference、写 prompt、发布 candidate repo |
| Stage 7 | 利用 hidden 数据与 reference 构建、运行和审计 verifier，制定比较规则与评分策略 |
| Stage 8 | 装配公开任务、环境和私有评测资源 |
| Stage 9–10 | 执行 candidate rollouts，测量难度并质检 |

Stage 6 不重复完成 Stage 5 的全部科学复现，不负责最终判分，也不把“材料已经构造完成”等同于“verifier 已验证”或“任务已达到 ALE 难度”。

## 3. Taskspace 目录

在现有 `ALE-factory-workspaces/workspaces` 旁增加同级目录 `ALE-factory-workspaces/taskspaces`。按当前代码的默认根路径约定：

- Stage 5 workspace 根目录：`project_root.parent / "ALE-factory-workspaces" / "workspaces"`。
- Stage 6 taskspace 根目录：`project_root.parent / "ALE-factory-workspaces" / "taskspaces"`。
- 单任务目录：`taskspaces/<workflow_id>/<task_id>/`。

采用 `task_id`，不采用 `verifier_id`；任务材料先于 verifier 产生，修改 verifier 不应改变任务目录身份。任务版本记录在 manifest 中。

下表路径均相对于 `taskspaces/<workflow_id>/<task_id>/`：

| 相对路径 | 内容 | Candidate 可见 |
|---|---|---|
| `candidate/repos/<repo_id>/` | 原始 snapshot 副本，已移出 hidden 数据 | 是 |
| `candidate/TASK.md` | 完整任务说明 | 是 |
| `verifier/hidden_tests/<repo_id>/` | 留出的完整数值 case，保留原 repo 内的相对路径结构 | 否 |
| `verifier/reference/repos/<repo_id>/` | Stage 5 成功状态的参考 repo，包括必要脚本、数据和 repo 内运行产物 | 否 |
| `verifier/reference/runs/` | 对应 Stage 5 workflow 的执行记录、报告及保存在 runs 中的 runtime 产物 | 否 |
| `task_spec.json` | 任务身份、公开要求、workflow 与环境引用 | 否；由 stage 提取公开部分 |
| `construction_manifest.json` | 起点、路径映射、reference 引用、发布结果与未完成项 | 否 |
| `records/` | Agent 输出和构造／发布操作回执 | 否 |

私有材料统一归入 `verifier/`，替代早期草案中的 `artifact_judge/` 和任务根目录下的 `hidden_test/`。Stage 6 只准备 hidden cases 与 reference 材料；可执行 verifier、数值比较规则和评分逻辑由 Stage 7 生成。

多 repo workflow 保留 `<repo_id>` 层级，不将多个 repo 混成一个源码目录。需要导出的每个 candidate repo 分别记录 private repository URL 和 commit。

Candidate sandbox 只获得 `candidate/` 或其独立 rollout 副本，不挂载 `<task_id>/`、`verifier/` 或 Stage 5 原工作区。两个构造 agent 属于可信构造端，在单独 sandbox 中按职责读取必要材料；task prompt agent 使用最小计划投影和公开资源摘要，hidden-case agent 按需读取 snapshot 与参考覆盖摘要。它们与被评测 candidate 的材料权限不同。

## 4. 最小执行流程

### 4.1 准备上游引用与独立副本

Stage 读取 Discovery snapshot、Stage 4 workflow 和 Stage 5 成功记录的引用，创建新的 taskspace，并从 Discovery snapshot 复制 candidate repo。

原始 snapshot 与 Stage 5 工作区均不做就地修改。隐藏数据只从新建的 candidate 副本移出。原始源码保持原状；任务说明写在 `candidate/TASK.md`，不覆盖原 repo 的 README 或配置。

### 4.2 Hidden-case agent 识别可划分的完整 case

Hidden-case agent 读取原始 snapshot 的数据／数值测试组织、相关 workflow 定义，以及 Stage 5 已有参考结果的覆盖摘要，返回：

- 可用于划分的已有 dataset、benchmark instance、数值测试 case 及其来源；
- 每个 case 的完整文件成员和依赖分组；
- 必须保留的公共 loader、格式定义、共享配置与开发样例；
- 已有参考结果覆盖的 case、参考入口和具体缺口。

Agent 负责理解哪些材料构成一个独立 case，以及哪些划分仍属于已声明的 workflow 范围；不直接随机删除文件，不执行 Git，也不创建远端仓库。输入以摘要和文件引用为主，按需读取，不内联完整 Stage 5 历史、全部产物和执行日志。

### 4.3 工具固定 seed 抽样并执行划分

Stage 调用 taskspace 工具，在 agent 标明的可留出 case 池内按记录的 seed 和划分参数抽样。公开部分保留必要的开发／调试 case；随机单位为完整 case 或不可拆分的依赖组，不是任意文件。

工具将选中成员从 candidate 副本移到 `verifier/hidden_tests/<repo_id>/`，记录 case、源路径、目标路径、seed、抽样参数和实际选择结果。先保全 hidden 文件，再移除 candidate 中的副本。

失败时保留可恢复材料与操作回执。重试使用已保存的划分，不重新抽样，不删除 Discovery 原 snapshot。划分参数可配置，不预设所有 repo 共用一个留出比例。

### 4.4 Task prompt agent 生成 milestone sequence 的 abstraction

Task prompt agent 的主要输入来自 Stage 4 选定 workflow 的 milestone sequences。现有 sequence 包含多个 plan 级 ID 引用，因此不能只传 `analysis.plan.sequences` 的裸 JSON；stage 提取并解析相关定义，形成最小输入：

- 选定 sequences 的 objective、milestones、真实依赖关系及适用的 sequence group 语义；
- 所引用的 targets、输入／输出 artifact 定义、必要 protocols 和验收要求；
- 实际划分后 candidate 可见 repo、论文、公开数据与运行约束的摘要。

不传整个 Stage 4 report，不内联 Stage 5 逐轮历史或详细解题轨迹。若 Stage 5 已形成影响任务接口或验收的生效修订，由 stage 提供相关规格摘要及引用，不让 agent 凭空推断，也不把私有结果当作公开要求。

Agent 输出公开任务说明和抽象后的高层 milestone 目标，保留科学目标、必要依赖、交付物与成功条件，隐去参考实施步骤、完整命令、修复答案和私有中间结果。必要的数学条件、方法限制、输出格式和公开验收规则仍须写明。可附供 stage／Stage 7 使用的原 sequence／milestone 到抽象目标的私有映射；该映射不进入公开 prompt。

### 4.5 工具保存 Stage 5 成功参考材料

Stage 调用 taskspace 工具，从两类位置收集对应 workflow 的私有参考材料：

| 来源 | 复制内容 | Taskspace 目标 |
|---|---|---|
| `ALE-factory/ALE-factory-workspaces/workspaces/...` | 成功复现对应的 repo 状态、复现脚本、必要数据及 repo 内运行产物 | `verifier/reference/repos/<repo_id>/` |
| `ALE-factory/ALE-factory/runs/...` | 对应 workflow 的执行记录、报告、结果文件、artifact 及必要的 runtime 引用材料 | `verifier/reference/runs/` |

按 Stage 5 明确采用的成功记录选择参考状态，不能默认当前工作目录、当前 HEAD 或最后一次 attempt 就是成功版本。若需恢复，使用已有状态恢复能力在独立目录准备，不回滚原工作区。

复制范围不能仅由 Git 跟踪文件或 Git 采集排除规则决定：被 gitignore 的数据、实验结果和 runtime 产物也可能是必要参考材料。保存实际文件并记录原路径、taskspace 路径、所属 repo／case、成功状态及运行来源；保留原始记录中的引用，通过路径映射关联搬迁后的文件，不伪装成重新执行。

仅收集本 workflow 所需材料，不复制全部项目 runs。若相关记录还引用其他 attempt 或运行目录中的必要产物，则一并收集这些明确引用的材料。缺失项保留具体位置与来源，不将仅有 JSON pointer 的记录视为已复制的实际产物。

### 4.6 落盘任务说明与 manifest

Stage 将 task prompt agent 的公开说明写入 `candidate/TASK.md`，保存任务规格、数据划分、私有目标映射、reference 路径映射和构造结果。这里仅固定任务及材料，不生成评分器。

两个 agent 各自负责自己的语义输出，文件工具负责具体操作。若操作回执暴露明确问题，将相关回执和文件引用交给对应 agent 定向修订；不额外引入复杂 router 或重复全量分析。发布重试不触发无关的数据重选或 prompt 重写。

### 4.7 发布 candidate repo

本地 candidate 材料准备完成后，才创建／使用该任务专属的 GitHub private repository，并上传移除 hidden 数据后的最终文件快照。

原始 snapshot 来源历史、hidden 数据、reference 代码、参考答案和构造记录不进入发布历史。发布成功后保存 repository URL 与 commit；下游使用这个固定起点获取 candidate 代码。

## 5. Hidden 数据划分

Hidden tests 直接来自原 repo 的已有数据，不新增数值生成器。划分单位优先是独立数据集、实例或完整实验输入组，而不是任意随机文件。

一个实例若同时依赖矩阵、标签、索引和实例专属配置，应整体选择并记录这些成员。数值测试中的 case 专属 fixture、输入与参考断言可作为同一组保存在私有侧；全任务共用的加载器、测试工具、格式定义和必要公共元数据仍留给 candidate。不为隐藏某个 case 删除公共实现组件，也不把共享测试文件中不可分离的部分按任意行切开。不可拆分的数据文件可以整体留出，不为凑比例随意改写其内容。

Agent 输出可留出 case 池及分组，工具完成固定 seed 的选择。构造记录同时保存 case 池、抽样参数、seed 和最终 public／hidden case ID；续接使用已保存结果，不依赖重新调用 agent 或再次抽样来重建本任务。

不预设所有 repo 统一的留出比例。公开部分应足以理解输入格式、开发和调试，hidden 部分覆盖同一已声明任务范围。固定实验任务不能通过留出数据暗中增加未说明的新算法、输入域或科学要求。

每个 hidden case 至少记录：

| 字段 | 含义 |
|---|---|
| `case_id` | 本任务内的实例标识 |
| `repo_id` | 来源 repo |
| `source_ref` | 原数据集／实例或相应配置的引用 |
| `members` | 每个文件的 `original_path` 与 `verifier/hidden_tests/` 下的 `hidden_path` 对应关系 |
| `reference_ref` | 已有参考结果或参考运行入口；不足时明确记录 |

若原 repo 的数据不足以形成有效划分，记录具体缺口并修订选择；不因此自动生成变体，也不把整个来源 repo 判为无效。

这些数据在上游可能公开，hidden 指的是当前任务中 candidate 的可见范围。Stage 8–9 的挂载、访问凭据与网络策略需要保持该划分，不能让 candidate 从上游重新取回留出数据或直接访问 reference。Stage 6 提供对应来源和隔离要求，不把公开数据改称为从未公开的数据。

## 6. Reference 与运行环境

Stage 5 已成功执行的结果可直接作为相应实例的参考证据。若某个 hidden case 尚未运行，不凭空填入期望答案；记录 reference repo、输入映射和生成结果的入口，由 Stage 7 构建 verifier 时按需执行参考实现。

第一版 Stage 6 不因留出数据再强制跑一遍完整 Stage 5，也不重新核验全部环境。将第 4.5 节对应的 repo、runs 与实际 runtime 产物复制到 taskspace，保留足够代码、输入关系和执行信息，使下游可以使用已有成功实现；manifest 不只保留指向原工作区的外部路径。

源码／数据复制与运行环境复用分开处理。当前 `src/sandbox/workspace.py` 的 snapshot／materialize 接口不保证搬家后的 `.venv` 或 build 缓存可以运行。这些环境／缓存可以在私有侧作为复用材料保留，同时记录原环境位置和启动方式；Stage 6 不因此承诺搬迁后直接可执行，也不新增一轮环境复验。环境装配由后续实现接线；不把 Stage 5 的 `.venv`、build 缓存、运行日志或凭据混入 candidate Git 导出。

环境资源不能让 candidate 间接读取或导入 `verifier/reference/` 中的私有实现。Candidate 源码仍严格来自 Discovery snapshot；Stage 5 环境准备信息与成功代码保持不同的用途。

## 7. 公开任务说明

`candidate/TASK.md` 应让 candidate 明确知道需要复现哪个 workflow，并至少包含：

1. 科学目标与任务范围。
2. 可见 repo、论文和公开数据的位置。
3. 输入格式与要求支持的同类实例范围，包括存在留出评测数据这一事实。
4. 要求实现或提供的运行入口，以及输出文件、指标和格式。
5. 环境、工具、网络与资源约束。

Task prompt agent 将 milestone sequence 转为高层目标与交付要求，保持完整 workflow 的必要分支和 producer–consumer 依赖；不把相互独立的分支强行串行，也不要求 candidate 复刻参考实现的具体执行顺序。参考准备专用步骤不机械地全部转成 candidate 必做项，任务仍保留达到科学终点所需的工作。

| Stage 4 的具体计划 | 公开任务中的 abstraction |
|---|---|
| 调用指定脚本生成矩阵，再执行参考命令 | 准备符合规定数学条件的实验实例，提供可重复运行的入口 |
| 使用某个参考脚本检查 residual | 独立核验计算结果，并输出规定的数值指标 |
| 将指定中间文件拼成结果表 | 汇总各实验结果，提交包含规定指标和格式的结果表 |

抽象不删除必要的数学条件、科学方法约束或交付格式，也不向 candidate 暴露参考修复答案。公开说明不照抄 Stage 5 详细解题轨迹、完整命令序列或参考答案，不包含 hidden 文件清单、私有路径或其期望结果。

Stage 7 沿用该输入／输出约定构建 verifier。若评测需要不同接口，应先形成明确的任务修订，再同步公开说明，不能只在隐藏评分代码里增加要求。

## 8. Snapshot 发布到 GitHub private

上传是 Stage 拥有的 integrations 操作，两个构造 agent 均不持有创建仓库和 push 的凭据。GitHub 接口负责创建／读取 private repository，Git 接口负责干净文件树的初始化、commit 与 push；stage 负责编排和保存回执。

实施时采用以下流程：

1. 从已经完成划分的 candidate repo 文件树准备独立导出目录。
2. 不携带原 `.git`，在导出目录建立新的 Git 历史和初始 commit。
3. 创建独立的 private repository；不使用现有 `ensure_fork()` 代替任务快照发布。
4. 将初始 commit 推送到目标仓库，保存 URL、commit 和发布回执。

不能先 push 完整 repo 再提交删除 hidden 数据的 commit；这种方式仍会把留出数据保存在 candidate 可取得的历史中。

每个导出的 repo 只包含 candidate 可见的源码与公开数据。`candidate/TASK.md` 作为独立任务资源保留，由下游与 repo 一起装配；本地 host 私有路径不写入公开 repo。

Stage 5 的 Git 采集排除规则不自动决定 Stage 6 的公开资源清单。发布失败或遇到存储限制时，保留已经完成的本地 taskspace 和具体错误；不能静默丢掉任务必需数据并宣称发布完成，也不在本方案中引入新的大文件存储平台。

重试只继续未完成的发布步骤，不重新选数据或重写 prompt。目标仓库与任务的对应关系由发布记录维护，不覆盖无关仓库，不强制推送改写他人的历史。Source commit 与 candidate publish commit 用于定位，不要求两者相等。

## 9. 最小 contract 与记录

下列名称为实施草案，最终字段在编码时对齐现有 contract 风格；本文不直接创建 schema 或变更既有版本。

| 记录 | 最小内容 |
|---|---|
| Hidden-case agent 输出 | 可留出 case 池、完整成员与依赖分组、公开保留材料、已有参考结果覆盖和具体缺口 |
| 划分操作记录 | Seed、抽样参数、实际 public／hidden case ID、逐文件源／目标映射及操作状态 |
| Task prompt agent 输入投影 | 选定 sequences、相关引用的定义、实际公开资源和执行约束摘要 |
| Task prompt agent 输出 | 公开任务说明、抽象 milestone 目标、可选的私有来源映射及具体问题 |
| Reference 收集回执 | 所采用的成功状态／运行记录、repo 与 runs 产物的原路径／taskspace 路径、复制状态和缺口 |
| `TaskSpec` | `task_id`、`workflow_id`、任务版本、公开目标、输入／输出要求、约束和上游引用 |
| `TaskWorkspaceManifest` | Candidate 路径、Discovery snapshot 引用、数据划分记录、verifier/reference 位置与路径映射、环境引用、GitHub 发布回执和未完成项 |
| Stage 构造结果 | TaskSpec／manifest／prompt 引用，以及各构造操作的完成或失败记录 |

Milestone／sequence 图通过 Stage 4 的现有引用关联；task prompt agent 的实际输入提供所需定义的最小投影，不在每份输出中重复嵌套完整图。Stage 5 历史结果与日志在上下文中保持引用形式；被选中的实际参考文件仍按第 4.5 节复制，不能用上下文引用代替材料收集。

校验集中在必要结构、路径范围、所需文件存在且非空，以及复制／移动／发布操作是否完成。明确 hidden 文件未进入 candidate 导出材料。不要增加重复历史对象的逐字段相等要求，也不要在 Stage 6 重新引入全量 hash 对比、环境复验或科学身份的反复核验。

引用到多个历史记录时，可以保留相关记录并明确本次采用的来源；不要求历史对象唯一或内容完全相同。Git commit 用于固定发布版本，不是要求来源 repo、工作区和新 private repo 身份一致。

## 10. 实施模块与顺序

当前已有能力包括：

- `src/sandbox/workspace.py`：选择文件制作 snapshot、在新目录 materialize／restore；不负责 GitHub 上传或环境迁移。
- `src/integrations/github.py`：仓库元数据、commit 解析、snapshot 下载与 fork 操作；尚无独立 private repo 快照发布接口。
- `src/integrations/git.py`：`run_git()` 与 pinned clone；尚无本方案的快照发布封装。
- `src/stages/env_building_and_baseline_reproduction/create_workspace.py`：现有 Stage 5 workspace 根目录约定。

建议新增统一的 `task_construction` 实现，旧 `task_mining`／`reference_reproduction` 骨架按职责迁移，而不保留两个独立生产阶段：

| 模块 | 计划职责 |
|---|---|
| `src/contracts/models/task_construction/` | 两个 agent 的输入／输出、任务规格、workspace manifest 与操作回执 |
| `src/agents/task_construction.py` 及对应 prompts | 两个独立入口：hidden-case agent 识别 case；task prompt agent 生成 sequence abstraction 与公开任务说明 |
| `src/stages/task_construction/` | 上游收集、最小计划投影、两个 agent 与确定性工具的编排、落盘和续接 |
| `src/integrations/taskspaces.py`（拟新增） | Taskspace 文件工具：复制 Discovery snapshot、固定 seed 抽样与移动、收集 Stage 5 成功 repo／runs／runtime 产物并返回路径映射 |
| `src/integrations/github.py` | 新增独立 private repository 的创建／读取能力 |
| `src/integrations/git.py` | 新增干净文件快照的 Git 初始化、commit 与 push 封装 |

按以下顺序实施：

1. 确定两个 agent 的最小输入／输出与操作回执，接入 Discovery snapshot、Stage 4 选定计划及 Stage 5 成功记录。
2. 实现 taskspace 文件工具，准备 candidate 独立副本，保持上游只读。
3. 接入 hidden-case agent，工具固定 seed 划分并保存实际结果。
4. 构造包含必要引用定义与实际公开资源的最小输入，接入 task prompt agent，生成 abstraction 和 `TASK.md`。
5. 接入 Stage 5 成功 repo、对应 runs 与 runtime 产物的收集，保存私有 reference 和 manifest。
6. 补齐 private repo 发布和失败续接；上传重试复用既有划分与 prompt。
7. 用一个已成功复现的 workflow 完成端到端构造，检查 candidate 材料、数据映射、私有隔离、参考材料收集和远端快照；随后交接 Stage 7。

## 11. Stage 6 完成条件

完成时应能直接找到并使用以下材料：

- 来自 Discovery snapshot、已移出 hidden 数据的 candidate repo。
- 由选定 milestone sequences 抽象而来的 `TASK.md` 与任务规格，保留必要依赖、科学条件和交付要求。
- 留出数据、完整 case 分组、seed／实际划分记录及其与原 repo 的路径映射。
- `verifier/reference/` 中实际保存的 Stage 5 成功 repo、已有结果、对应 runs／runtime 产物和执行入口信息，附来源及路径映射。
- Candidate private repo URL、固定 commit 与成功发布记录。
- 串联以上资源的 manifest，以及尚需 Stage 7 处理的具体参考结果缺口。

本地构造完成但上传失败时，保留本地产物，标记发布未完成并支持继续上传。尚未生成全部 hidden 参考结果不等于任务材料构造失败，但这些实例在具备足够参考依据前不能作为可靠评分依据。

Stage 7 接收这些材料后，负责生成可执行 verifier、确定容差与评分规则、运行所需参考计算并验证评分行为。Stage 6 到此结束。
