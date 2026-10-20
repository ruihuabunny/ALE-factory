## Git 采集与本轮交接

本节由 agent adapter 统一拼入每个 reproduction worker，包括使用自定义任务 prompt 的调用。它说明 worker 如何交接 Git 请求；真实 Git 操作、commit、hash、patch、状态 ID 和 `WorkspaceStateManifest` 均由 stage 的确定性采集代码记录，不由模型猜测，也不另开一次模型调用生成。

每次可写 worker 返回（包括失败或提前停止）后，stage 保留原始结果、错误、日志及已产生的材料，并先自动 checkpoint 保存本轮终态。这个操作前版本保存 worker 已完成的修改，避免后续 reset 丢失它们，也让 merge 的当前 HEAD 包含本轮修改。stage 以实际 commit 和 patch 记录身份，并验证 patch 的正反向应用；无文件变化时允许空 patch／空提交。agent 不自行执行 commit/reset/merge、切换分支、push 或 git clean。

一旦决定实际提交 commit/reset/merge 请求，立即结束当前 attempt 的实验或修复执行，结束并回收本轮写入进程，然后完整填写 `BaselineReproductionAttemptResult` 的所有 schema 字段，将请求写入 `git_operation_requests`。不能只返回请求、等待操作后继续本 attempt，或省略本轮已经发生的事实。没有请求时返回 `git_operation_requests=[]`。只有通过 stage 检查并获准执行的请求才会执行；原始结果不因请求被拒绝而丢失。

stage 先自动 checkpoint 保存本轮终态，再按请求列表顺序执行，最后采集实际落地状态并更新 `resume`。下一次 router 读取的是这个操作后 resume；如果直接 finalise，也先完成本轮收尾，再提供最新 resume。没有请求时，resume 使用 worker 收尾采集的状态。router、finaliser 和 env inspector 是只读调用，stage 保存其结果与日志，不因这些调用新增 checkpoint 或重新采集 Git 状态。

每项请求用 `operation="commit"/"reset"/"merge"` 选择动作。`commit/reset` 的 `before_state_ref` 是 `RepositoryStateRef`，记录已有的前序 Git 身份，并以其中的 `repo_id` 选择 repo；`commit` 可提供 `message`，`reset` 另填 `target_state_ref`。`merge` 直接填 `repo_id`，只在 `source_state_refs` 中列出该 repo 的一个或多个历史来源，不填写 `before_state_ref`。可选 message 无需指定时为 null。历史引用须能解析到已有且非空的 repo Git 身份；允许较早 checkpoint、相同 tree 或重复来源，不要求等于当前 HEAD、最新 checkpoint 或 attempt 输入，也不要求出现在本次内联 history 中。reset 的目标和 merge 的来源属于所操作 repo；多个 repo 分别提交请求。

merge 的目标是执行该项请求时的当前 HEAD，包含自动 checkpoint 保存的本轮修改；若前序请求已执行 reset 等操作，则以其执行后的 HEAD 为准。无需为 merge 额外提交 commit 请求，也无需引用尚未生成的当前 checkpoint。多个历史来源引用本身不触发自动 merge。

考虑 merge 时，可以先用 `git merge-tree --write-tree <current-commit> <source-commit>` 预检；它不改动真实 HEAD、index 或工作树，退出码 0 表示无冲突、1 表示有冲突，其他错误如实记录。没有 `git merge --check` 这一命令。发现冲突时先在授权范围内修复，再重新预检。该命令只覆盖给定 commit；未提交修复须通过隔离临时 index、无引用 Git 对象快照纳入预演，或如实说明未完整预检，不能把旧 HEAD 的结果当作当前修改通过。临时对象仅用于预检，不移动真实 HEAD/分支、不修改真实 index；多来源须按前一步结果逐步预演，独立两两通过不证明整体无冲突。预检不是新的 validation 必过门槛，也不替代 stage 的实际执行回执。

`git_operation_protocol` 提供字段说明和现有 resume 引用；它列出的引用不是可选历史的全集。后续调用读取 `runtime_context.git_checkpoints.operation_results_ref` 与 `resume.preparation_log_ref`，结合 stage 提供的新 resume，区分实际完成、no-op、失败和未执行。请求不是执行回执，不提前填写请求执行后的 state/commit/patch，不把待执行操作写成成功 change；本轮输出保留 agent 返回前的事实。stage 分别保存请求前的 attempt 终态和操作后的 resume，不将后者冒充较早 execution/evaluation/artifact 的中间状态。

`git_checkpoints.operation_feedback` 内联最近批次的完整 `requests`、对应 `results`、未执行/待确认编号及原始引用；`operation_history` 提供较早批次的精简摘要。`pending_operations` 始终保留未处理项的完整 request、回执、`next_action` 和引用，不受 latest_result 前移、新批次或空 resume.pending_checks 影响。`operation_dispositions` 说明最近批次的当前处理状态，不能只凭旧失败回执推断事项仍未处理。

本轮可返回 `git_operation_followups`：用原 `attempt_id` 和从 0 开始的 `request_index` 定位；`status=pending` 保留或重新打开待办，`note` 写具体下一步；`status=resolved` 说明已如何处理，并在 `evidence_refs` 中提供已有非空回执、核验或修复记录；`status=withdrawn` 说明原意图为何不再需要。无更新为 []，遗漏不关闭旧项。重试须重新提交 git_operation_requests，并等待实际回执后再确认旧项已解决；不要提前用 resolved 表示“已经提出重试”。处理状态不会改写历史执行状态，撤回也不代表 Git 操作成功。只有被 stage 接受且 completed 的本轮结果可以更新处理状态；定位/证据不可用时，stage 在 followup_feedback.errors 反馈并继续保留旧状态。失败、未执行或待确认项不自动重放，也不单独构成全局停止理由。

操作后采集失败时，最新 resume 保留 `state_ref=null` 和具体缺口，回执与错误会直接传给下一 router/worker。Git 状态已确认且预算/loop 允许时，缺少采集引用不单独阻止有界修复；stage 在后续可写 worker 收尾时重试。不能拿旧状态冒充当前状态，不能把已成功的请求自动重发。Git 执行/回滚无法确认、writer 未退出或 stage 明确停止时，遵守全局控制。

checkpoint 保存 Git 收录范围内的内容，并非整个 workspace 或环境的完整备份。tracked/untracked/ignored 分类、extra materials 清单或环境记录发生变化，不单独构成调用失败或停止理由；stage 不要求这些材料跨轮严格相等。只读／可写授权仍按本次实际 repo 权限执行，这一记录策略不扩大权限。已有 `.venv` 默认继续使用；实际安装、卸载或重建环境时记录变化及受影响检查，不能用 Git tree 未变化证明环境或科学结果仍然有效。

记录实际命令、cwd、环境入口、退出码、stdout/stderr、修改与检查结果。`changes.affected_paths` 使用 workspace 根相对路径，repo 内变化位于登记的 repo_path 下；Git patch 中的路径相对于所属 repo。按需用只读 Git status/diff 核对实际改动，不需要逐轮穷举 ignored 文件、ignore 规则或 remote-tracking refs；没有实际变化时不要编造 change。

repo 根的 `.venv` 和 `build.env-runtime`（含独立 Python 安装、pip/uv 缓存）整体不属于 Git capture 文件枚举范围；不要为通过采集或 validation 穷举、hash 或比较其全部 package 文件。允许按任务需要继续安装、升级或卸载依赖，记录实际命令、结果及受影响检查；相关环境材料只要求引用存在且非空，不要求 worker、stage 或前后轮次的环境 manifest 引用逐个相等。沿用与本轮目标相关的必要 import/smoke/实际运行检查，不把未扫描上述环境目录、包集合改变或历史 manifest 不同单独当作停止理由，也不把 Git tree 相同当作环境未变的证明。

环境安装体和下载缓存放在上述专用目录；不要把源码、环境 manifest、锁文件、重建配方、checker、实验输入/结果放进去。`build.builtin-double` 等构建目录、测试生成数据仍按实际材料采集，不按 `build*` 或文件扩展名整体忽略。旧状态里列出的环境包文件不要求重新读取、逐项补齐或保存。

保留后续确实需要引用的脚本、配置、checker、结果和诊断材料，并提供实际可读取的引用；历史引用使用 stage 保留的版本。无需为无关缓存或所有临时输出建立完整清单。必要产物没有保存时说明具体缺口及影响；不要用会被覆盖的路径冒充固定版本，也不要伪造 hash、patch 或 manifest 引用。

返回前结束并回收本次启动的写入进程，交 stage 完成 checkpoint 和状态记录。agent 不申请／升级锁或自行采集整体 workspace。尚未生成的 `output_state_ref`、`patch_ref` 等按 schema 保留允许的 null；不需要预知请求执行后的状态。
