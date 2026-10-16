# Workflow workspace contracts 0.3

一个 workflow 执行实例使用一个稳定 workspace。workspace 内有一个或多个 repo，
每个 repo 有独立 Git 和自己的 `.venv`。多篇论文可以共用 repo，一篇论文也可以
依赖多个 repo；论文数量不决定 workspace 或 repo 数量。

规范布局为 `workspaces/<workspace_id>/repos/<repo_id>/.venv`。
`repo_path` 相对于 workspace 根，规范值为 `repos/<repo_id>`；执行 cwd、产物路径、
环境位置都显式绑定，不依赖 factory 进程的 cwd。repo 内 Git patch/inventory 路径
仍相对于该 repo，不能与 workspace 相对路径混淆。

## 身份与固定输入

- `WorkflowRef` 保存 `workflow_id`、`definition_ref` 和全部 `paper_ids`。
  definition 的固定引用限定局部 ID 命名空间，同名 workflow 不自动合并。
- `WorkspaceRef` 保存共享根、唯一 workflow、完整 `repositories` 和创建时的
  `parent_state_ref`。跨 attempt 不换 workspace，不用上一轮状态改写创建血缘。
- `WorkspaceRepositoryRef` 保存 `repo_id`、`repo_path`、`paper_ids`，并继承
  `RepositorySourceRef` 的来源 `source_id/commit_sha/snapshot_ref`。
  修复后的 HEAD 不改写来源版本。相同来源版本共同使用一个 repo 条目；不同
  commit/snapshot 使用不同 repo_id 和目录。辅助 repo 可以有空 paper_ids。
- `EnvRepositoryRef` 复用共享 repo 类型。inspection/context/workspace/build 中
  同一 repo_id 的完整条目必须一致，失败 repo 也留在固定目录。
- `ReproductionContext` 显式冻结 workflow、完整 repo 目录和 sequence→repo
  需求绑定；各 sequence 可以共享 repo，也可以联合多个 repo。
  `source` 的单个三元组只追溯上游报告，不再是唯一执行 repo 或“主 repo”。
  原 component_refs、source_checks、paper_id 和全部计划验收规则保留。
  本次没有实现跨多份独立上游报告合并计划；多 paper 不等于必须有多个报告。

每个 workflow 执行实例只绑定一个 workspace。显式派生副本属于新的执行实例，
使用新 workspace_id，逐 repo 核验创建血缘及来源；恢复旧材料可以在当前
workspace 内完成，并保存实际操作日志及新状态。身份登记、路径隔离和
真实来源核验由 runtime/registry/独立 validation 执行，不在 Pydantic 模型中做 I/O。

## 整体状态与 repo 状态

许可准入对 `LicenseGateDecision` 的 allow/review 同等直接放行。全部 inspection、build、router、worker 和 finalise 调用统一追加 [许可准入规则](../../../agents/prompts/shared/license_admission.md)。旧计划仅由许可 review 及其待查项形成的门槛按当前策略视为准入满足，输出记录原决定、旧判据及策略依据，不重写历史报告或哈希。其他 review、实际依赖、预算、权限和科学验收规则保持独立；未运行的实验不能因此变成成功。

| 类型/位置 | 含义 |
| --- | --- |
| `WorkspaceStateRef` | 整个 workspace 的一个不可变 checkpoint |
| `RepositoryStateRef` | `workspace_state_ref + repo_id`，选取整体状态的一个 repo 条目 |
| `WorkspaceStateManifest.repositories[]` | 全部登记 repo 的 `RepositoryStateManifest`，失败/未准备项也保留 |
| `RepositoryStateManifest.git` | 当前 repo 的 HEAD、历史对象、patch 和文件分类；未取得可为 null 并记录缺口 |
| `RepositoryStateManifest.environment_manifest_ref` | 当前 repo 的实际环境清单；不同 repo 不共用一个全局环境 |
| `WorkspaceStateManifest.files_manifest_ref` | 共享材料及各 repo 必要额外文件，DirectoryManifest 的 root_path 为 `.` |
| `WorkspaceStateManifest.deleted_paths` | 额外材料的已证实删除，使用完整 workspace 相对路径 |

Git tracked 删除由各 repo 的 patch 表达。目录 manifest 的遗漏不自动意味着删除；
旧字节、旧 manifest、日志和历史索引版本不可覆盖。每个 repo 保留自己的 HEAD、
patch 基准、Git 对象、ignore 规则和环境材料；缺失项不能借其他 repo 补齐。

新 checkpoint 中未改变的 repo 可以复用已保存材料，但要确认当前仍匹配。采集
边界必须协调全部相关写入者，不能把不同时间的局部观察拼成“完整共同状态”。
部分采集必须在 repo 条目及整体 capture_gaps 记录缺口。null/[]、新 state_id、
相同 HEAD、schema 通过都不证明可恢复、环境就绪或科学验收通过。

锁由后续 runtime 实现：workspace 生命周期/registry 锁、repo 写入锁、整体采集
边界分别处理。不同 repo 可以在授权范围内协作或并行；同一 repo 的冲突写入
需要互斥；整体状态发布前需要一致采集。contracts 不把 workspace 锁解释为
整个 workflow 执行期间独占所有 repo，也不在数据模型中实现锁。

## 构建、attempt 与 history

`EnvBuildResult` 仍是一份单 repo 构建结果，但 workspace 指向共享根；其
input/output/check 状态用 RepositoryStateRef。`BuiltEnvironment` 显式带
workspace_id/repo_id，环境目录为 `<repo_path>/.venv`，运行入口使用该 repo
的实际解释器。workflow build 的根级 input/output 状态则是整体状态。
较早完成的单 repo 构建检查不自动等同于 workflow 构建结束时仍有效。

报告中的 WorkspaceRef 按非空 workspace_id 解析到已有登记，不比较副本的全文或列表顺序；
实际执行和写入继续使用 stage 登记的 workspace。环境 inspection/build 的 scope 描述无需
逐字一致；sequence 引用须存在且非空。build 只报告本轮涉及的 inspection issues，
未涉及事项继续由 inspection_ref 保留，不要求复制全部处置。

attempt、最终 result、history record 和 resume 的根级 workspace/state 都表示
整个 workflow。根级 `environment` 和 anchor 兼容投影已移除，环境只放在
repository_states/repository_resumes 的 repo 行中。这些数组必须显式提供，
但可为固定目录的子集或空列表；未上报不表示删除、环境缺失或状态改变。
已上报行的实际缺口保留 null、capture_gaps 或 pending_checks；固定目录仍由
context/workspace 保留，stage 独立采集的观察不因 agent 部分上报而丢失。
报告、runtime、history 索引及 finalise 之间不以状态引用、环境或缺口记录的
结构相等判断 repo 状态身份。repo 状态记录及变更验证沿用 Git commit、patch
和正反向应用检查；attempt 身份比较只包含调用 ID、序号及执行/校验状态。
repo 行的状态引用须解析到所属 workspace/repo 的已有非空记录，无需等于
外层 input/output/resume 的整体 checkpoint。整体产生新采集记录时，repo
可以沿用旧 selector；仅修改 ignored items 时也不要求前后 Git 内容不同。
stage 直接复制已保存的 Git checkpoint 引用到 assembled 根级终态，并补齐缺少的 repo 输出引用；
已有 repo 引用可继续保留。commit、patch、reverse 信息沿用原记录，组装时不重新展开或
核验整套 Git inventory。raw/assembled 不做字段副本相等比较，引用只检查存在且非空。
attempt 的根级及逐 repo 输入引用也可选取已有的较早 checkpoint，无需等于
当前 resume 的引用。多个恢复/组合来源沿用根级和逐 repo 的 source_state_refs
列表，读取时逐项检查存在且非空；不要求落在裁剪后的内联 history 中。
来源引用与实际合并结果分开记录，stage 自己的调用起点观察继续保留。

repo 行的 `environment` 是历史来源：可直接给 `DocumentRef`，也兼容
`BuiltEnvironment` 的 `manifest_ref`。只检查引用存在且非空，不要求属于
当前 checkpoint/resume，不用历史的路径、环境 ID 或运行入口校验当前环境。
首次 attempt 可为 null；直接文档引用仅允许 env_build/env_inspection 的单 repo
或 workflow 结果，存在且非空即可，不重新校验完整结果及其依赖。上游 context
和 workspace 初始状态不作为首轮的直接环境引用。后续已上报行可引用前面
attempt 的非空记录。未取得实际环境时，stage 保存带缺口的观察记录供下一轮引用。
stage 的实际环境探测与 capture 使用自身保存的 `BuiltEnvironment`，不把
报告或 resume 的历史来源当作当前运行时描述。EnvBuildResult 的实际环境
仍由构建/运行时校验及其捕获清单约束。

执行/评估/checker/产物增加显式 `repository_ids`，支持一次跨多个 repo；空数组
只表示不涉及 repo 的共享/外部操作，既不是全部 repo，也不是未知归属。
产物保留原来源 repo 与 captured_state；history binding 独立记录目标 repo 和
完整 workspace 路径，允许跨 repo 交接。`ReproductionChange` 用 workspace_id
和 repo_id 分别定位，跨 repo 修改分开记录；共享文件显式 repo_id=null。
历史复用仍需核对字节、环境、规格、依赖和重新检查要求，不自动转移旧 pass。

## 版本与迁移

这是破坏性 contract 变更。阶段顶层文档升到 **0.3**，未改变结构的
DirectoryManifest 保留 **0.2**。共享引用随包含它们的协议版本使用；它们不
自行生成版本号。新增 workflow_ref/workspace_ref/repository_state_ref 的独立
schema 导出，供 registry/state 消费。旧格式不做默认空数组或 anchor 兼容转换。

| 旧字段/假设 | 0.3 对应 |
| --- | --- |
| `workspace.source_*` | `workspace.repositories[i]` 的固定来源 |
| workflow 级裸 `workflow_id` | `workflow: WorkflowRef` |
| 每个 repo 一个 workspace / `workspace_id → repo` | 一个 workspace + 显式 repo_id / repo_path |
| `workspace/repo/.venv` | `workspace/repos/<repo_id>/.venv` |
| `WorkspaceStateManifest.git` | `repositories[i].git` |
| 根级 environment manifest | `repositories[i].environment_manifest_ref` |
| 单 repo build 的 WorkspaceStateRef | RepositoryStateRef |
| attempt/result/resume 根级 environment | 各 repo 行 environment |
| 可省略/default=[] 的 repo 状态行 | 数组字段必填，可为子集或空列表；只校验已上报行，固定目录独立保留 |

已有旧记录应保存原始字节和版本，按实际来源/状态另行迁移，不改写旧材料。
本次仅修改 contracts、导出 schemas 和结构检查；**原 validation、stage connectors、
runtime 和 prompts 尚未适配，不能据此宣称 pipeline 已可运行**。

## 下一步 validation 的具体迁移点

目录均相对于 `src/contracts/validation/env_building_and_baseline_reproduction/`。

| 模块 | 待替换的旧假设 |
| --- | --- |
| `repo_environment_semantics.py` | 不同 repo 必须有不同 workspace/root；改为同一 workspace，逐 repo_id 核对目录和独立环境 |
| `repository_reproduction.py` | `_anchor`、repo 行 workspace、workspace_id→唯一 repo 映射；固定目录独立于可部分上报的观察行，repo 选择器指向整体 checkpoint |
| `environment_preparation.py` | 每个 scope source 必须等于 context.source；改为匹配 context.repositories 中对应 repo |
| `result_semantics.py` | workspace.source_*、根级共享环境和旧 state 引用形状 |
| `semantics.py` | workspace 来源绑定与单个 manifest.git；改为逐 repo 核验、整体目录覆盖和共享材料路径 |
| `common.py` | runtime 行唯一 workspace、固定 root/repo、anchor CLI；改为共享根及明确 repo 路径/cwd/解释器 |
| `run.py` | 单个 Git/material closure；改为遍历全部 repo、解析 RepositoryStateRef、覆盖缺口及引用闭包 |

这些校验仍须拒绝未知/重复 repo_id、目录遗漏、来源变更、paper 超范围、
sequence 依赖遗漏、路径逃逸/祖先重叠、环境串 repo、状态条目串轮和错误哈希。
允许两个 repo 共享 workspace_id 不等于放松这些约束。旧单 repo 的数据结构
分支可以删除，但预算、状态真实性、证据/验收和引用闭包规则应保留。

stage 的 create_workspace/build_repo_env、context/history/environment connectors
及 agent prompts 随后需要同时改字段与路径。artifacts 保存不可变材料，
workspace_state 逐 repo 采集后组装整体 manifest，registry 登记身份关系，
attempt_history 追加整轮材料引用及前后状态；职责划分不变。

结构检查（不包含上述语义核验或实际 Git/venv 构建）：

```bash
python -m unittest scripts.manual_checks.check_workflow_workspace_contracts -v
python -m src.contracts.models.env_building_and_baseline_reproduction.run export
```

## Git request 跨轮上下文

worker 的 `git_operation_requests` 与 stage 的执行回执分别保留。runtime 的
`git_checkpoints.operation_feedback` 内联最近批次完整 requests/results；
`operation_history` 保留较早批次的 attempt、操作、repo/目标、执行/处理状态和原始引用；
`pending_operations` 保留全部未处理项的完整正文与后续动作。较早已处理项只内联摘要，原始文件不裁剪。

可选 `git_operation_followups` 以原 attempt_id/request_index 定位，status 为
pending/resolved/withdrawn，附 note 和 evidence_refs。resolved 需要已有非空证据；
引用检查不证明科学成功，也不把原 failed/not_executed/unconfirmed 改成 completed。
只有已接受且 completed 的 worker 反馈生效；无效反馈单独留诊断，不关闭原待办。
没有反馈、无 Git 请求的新 attempt、新批次、空 resume.pending_checks 都不隐式关闭待办。
重试仍需显式新 request，确认处理须等待实际结果；待办不新增 dispatch 硬门槛。
