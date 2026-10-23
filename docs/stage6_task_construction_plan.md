# Stage 6 — Long-Horizon Task Construction

状态：设计与实施计划，尚未实现。本文记录 2026-10-21 确定的第一版范围；不表示相关 agent、contract 或集成接口已经存在。

## 1. 确定的任务形式

第一版任务要求 candidate **从 Repo Discovery 返回的原始 repo snapshot 出发，复现 Stage 4 选定、Stage 5 已成功执行的原 workflow**。一个选定完整 workflow 对应一个任务，保留其必要的 milestone／sequence 依赖，不把每个 milestone 或每份数据集拆成独立任务。

Candidate repo 的起点固定为：**Discovery 原始 snapshot 的独立副本，移除选定的 hidden 数据集／实例。** 不从 Stage 5 成功 repo 回退选择起点，不把 Stage 5 新写的复现脚本、修复代码或最终答案回填到 candidate。

Stage 6 的主体工作只有四类：准备 candidate 材料、划分公开／隐藏数据、保存成功参考材料、生成任务说明。构造完成后，将 candidate repo 的文件快照上传到独立的 GitHub private repository。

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
| `hidden_test/<repo_id>/` | 留出数据，保留其在原 repo 内的相对路径结构 | 否 |
| `artifact_judge/repos/<repo_id>/` | Stage 5 成功状态的参考代码与必要文件 | 否 |
| `artifact_judge/outputs/<repo_id>/` | 已有参考结果及结果对应关系 | 否 |
| `task_spec.json` | 任务身份、公开要求、workflow 与环境引用 | 否；由 stage 提取公开部分 |
| `construction_manifest.json` | 起点、路径映射、reference 引用、发布结果与未完成项 | 否 |
| `records/` | Agent 输出和构造／发布操作回执 | 否 |

`artifact_judge` 在 Stage 6 中是参考材料目录，其名称不表示已经生成了可执行 judge。

多 repo workflow 保留 `<repo_id>` 层级，不将多个 repo 混成一个源码目录。需要导出的每个 candidate repo 分别记录 private repository URL 和 commit。

Candidate sandbox 只获得 `candidate/` 或其独立 rollout 副本，不挂载 `<task_id>/`、`hidden_test/`、`artifact_judge/` 或 Stage 5 原工作区。Construction agent 属于可信构造端，可以在单独 sandbox 中读取必要的上游与参考材料；它与被评测 candidate 的材料权限不同。

## 4. 最小执行流程

### 4.1 准备上游引用与独立副本

Stage 读取 Discovery snapshot、Stage 4 workflow 和 Stage 5 成功记录的引用，创建新的 taskspace，并从 Discovery snapshot 复制 candidate repo。

原始 snapshot 与 Stage 5 工作区均不做就地修改。隐藏数据只从新建的 candidate 副本移出。原始源码保持原状；任务说明写在 `candidate/TASK.md`，不覆盖原 repo 的 README 或配置。

### 4.2 Construction agent 选择数据并编写任务说明

第一版使用一个 construction agent。它结合原 repo 的数据组织、workflow 目标和 Stage 5 实际运行情况，返回：

- 需要保留的公开开发／调试数据；
- 留出的数据集／实例及文件路径清单；
- 一个实例依赖多份文件时的分组关系；
- Candidate 的输入接口、执行入口要求与交付物；
- 公开任务说明；
- 需要保留的参考代码／结果引用及具体未解决项。

输入以摘要和文件引用为主，按需读取 repo 与上游材料，不把完整 Stage 5 历史、所有产物和整套执行日志内联进 prompt。

数据选择与 prompt 编写可以在同一次 agent 调用内完成。若实际材料准备暴露明确问题，将该操作回执和相关文件引用交回同一个 agent 定向修订；不预先引入复杂的 router／多角色流程。

### 4.3 Stage 执行数据划分

Stage 根据 agent 的路径清单，将对应文件从 candidate 副本移到 `hidden_test/<repo_id>/`，同时记录源路径、目标路径和所属 case。

先保全 hidden 文件再移除 candidate 中的副本；失败时保留可恢复材料与回执。重试基于已完成的操作记录继续，不重新随机抽取一套数据，也不删除 Discovery 原 snapshot。

### 4.4 保存 Stage 5 成功参考材料

按 Stage 5 明确记录的成功状态，保存相关 repo 到 `artifact_judge/repos/<repo_id>/`，保存或引用已有参考结果，并记录其输入实例与执行入口。

不能默认 Stage 5 当前工作目录就是成功状态：后续 attempt 可能已经修改它。优先使用成功记录所指向的可用状态；若需恢复，使用已有的状态恢复能力在独立目录准备，不回滚正在使用的原工作区。

### 4.5 落盘任务说明与 manifest

Stage 将公开说明写入 `candidate/TASK.md`，保存任务规格、数据映射、reference 引用和构造结果。这里仅固定任务及材料，不生成评分器。

### 4.6 发布 candidate repo

本地 candidate 材料准备完成后，才创建／使用该任务专属的 GitHub private repository，并上传移除 hidden 数据后的最终文件快照。

原始 snapshot 来源历史、hidden 数据、reference 代码、参考答案和构造记录不进入发布历史。发布成功后保存 repository URL 与 commit；下游使用这个固定起点获取 candidate 代码。

## 5. Hidden 数据划分

Hidden tests 直接来自原 repo 的已有数据，不新增数值生成器。划分单位优先是独立数据集、实例或完整实验输入组，而不是任意随机文件。

一个实例若同时依赖矩阵、标签、索引和实例专属配置，应整体选择并记录这些成员。全任务共用的加载器、格式定义和必要公共元数据仍留给 candidate。不可拆分的数据文件可以整体留出，不为凑比例随意改写其内容。

不预设所有 repo 统一的留出比例。公开部分应足以理解输入格式、开发和调试，hidden 部分覆盖同一已声明任务范围。固定实验任务不能通过留出数据暗中增加未说明的新算法、输入域或科学要求。

每个 hidden case 至少记录：

| 字段 | 含义 |
|---|---|
| `case_id` | 本任务内的实例标识 |
| `repo_id` | 来源 repo |
| `source_ref` | 原数据集／实例或相应配置的引用 |
| `members` | 每个文件的 `original_path` 与 `hidden_path` 对应关系 |
| `reference_ref` | 已有参考结果或参考运行入口；不足时明确记录 |

若原 repo 的数据不足以形成有效划分，记录具体缺口并修订选择；不因此自动生成变体，也不把整个来源 repo 判为无效。

这些数据在上游可能公开，hidden 指的是当前任务中 candidate 的可见范围。Stage 8–9 的挂载、访问凭据与网络策略需要保持该划分，不能让 candidate 从上游重新取回留出数据或直接访问 reference。Stage 6 提供对应来源和隔离要求，不把公开数据改称为从未公开的数据。

## 6. Reference 与运行环境

Stage 5 已成功执行的结果可直接作为相应实例的参考证据。若某个 hidden case 尚未运行，不凭空填入期望答案；记录 reference repo、输入映射和生成结果的入口，由 Stage 7 构建 verifier 时按需执行参考实现。

第一版 Stage 6 不因留出数据再强制跑一遍完整 Stage 5，也不重新核验全部环境。保留足够代码、输入关系和执行信息，使下游可以使用已有成功实现。

源码／数据复制与运行环境复用分开处理。当前 `src/sandbox/workspace.py` 的 snapshot／materialize 接口不保证搬家后的 `.venv` 或 build 缓存可以运行。Stage 6 记录已有环境引用和必要说明，环境装配由后续实现接线；不把 Stage 5 的 `.venv`、build 缓存、运行日志或凭据混入 candidate Git 导出。

环境资源不能让 candidate 间接读取或导入 `artifact_judge` 中的私有实现。Candidate 源码仍严格来自 Discovery snapshot；Stage 5 环境准备信息与成功代码保持不同的用途。

## 7. 公开任务说明

`candidate/TASK.md` 应让 candidate 明确知道需要复现哪个 workflow，并至少包含：

1. 科学目标与任务范围。
2. 可见 repo、论文和公开数据的位置。
3. 输入格式与要求支持的同类实例范围，包括存在留出评测数据这一事实。
4. 要求实现或提供的运行入口，以及输出文件、指标和格式。
5. 环境、工具、网络与资源约束。

可以表达高层 milestone 目标，但不照抄 Stage 5 详细解题轨迹、修复步骤、完整命令序列或参考答案。任务说明不包含 hidden 文件清单、私有路径或其期望结果。

Stage 7 沿用该输入／输出约定构建 verifier。若评测需要不同接口，应先形成明确的任务修订，再同步公开说明，不能只在隐藏评分代码里增加要求。

## 8. Snapshot 发布到 GitHub private

上传是 Stage 拥有的 integrations 操作，construction agent 不持有创建仓库和 push 的凭据。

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
| Construction agent 输出 | 数据划分清单、实例分组、公开任务说明、reference 选择与具体问题 |
| `TaskSpec` | `task_id`、`workflow_id`、任务版本、公开目标、输入／输出要求、约束和上游引用 |
| `TaskWorkspaceManifest` | Candidate 路径、Discovery snapshot 引用、hidden 路径映射、reference 位置、环境引用、GitHub 发布回执和未完成项 |
| Stage 构造结果 | TaskSpec／manifest／prompt 引用，以及各构造操作的完成或失败记录 |

Milestone／sequence 图可通过 Stage 4 的现有引用关联，不在每份输出中重复嵌套完整图。Stage 5 历史结果与日志也保持引用形式。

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
| `src/contracts/models/task_construction/` | Agent 输出、任务规格、workspace manifest 与 stage 结果 |
| `src/agents/task_construction.py` 及对应 prompts | 单个 construction agent，完成数据选择与任务说明 |
| `src/stages/task_construction/` | 上游接入、taskspace 准备、文件划分、reference 保存、落盘与重试 |
| `src/integrations/github.py` | 新增独立 private repository 的创建／读取能力 |
| `src/integrations/git.py` | 新增干净文件快照的 Git 初始化、commit 与 push 封装 |

按以下顺序实施：

1. 确定最小输入／输出 contracts，以及 Discovery snapshot 和 Stage 5 成功记录的接入。
2. 实现本地 taskspace 构造与文件划分，保持上游只读。
3. 接入单个 construction agent，生成数据清单与 `TASK.md`。
4. 接入成功 reference 材料保存与 manifest。
5. 补齐 private repo 发布和发布失败续接。
6. 用一个已成功复现的 workflow 完成端到端构造，检查 candidate 材料、数据映射、私有隔离和远端快照；随后交接 Stage 7。

## 11. Stage 6 完成条件

完成时应能直接找到并使用以下材料：

- 来自 Discovery snapshot、已移出 hidden 数据的 candidate repo。
- 足够明确的 `TASK.md` 与任务规格。
- 留出数据及其与原 repo 的路径／实例映射。
- Stage 5 成功参考代码、已有结果与可用执行入口的引用。
- Candidate private repo URL、固定 commit 与成功发布记录。
- 串联以上资源的 manifest，以及尚需 Stage 7 处理的具体参考结果缺口。

本地构造完成但上传失败时，保留本地产物，标记发布未完成并支持继续上传。尚未生成全部 hidden 参考结果不等于任务材料构造失败，但这些实例在具备足够参考依据前不能作为可靠评分依据。

Stage 7 接收这些材料后，负责生成可执行 verifier、确定容差与评分规则、运行所需参考计算并验证评分行为。Stage 6 到此结束。
