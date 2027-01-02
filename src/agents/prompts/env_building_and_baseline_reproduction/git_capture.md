## Git 采集与本轮交接

工作区由 stage 采集。worker 不自行执行 commit/reset/merge、切换分支、push、git clean 或申请锁。保留实际执行、修改与失败证据。返回前结束并回收本轮写入进程。尚未生成的 output_state_ref、patch_ref 等按 schema 留 null。

只忽略环境安装体、数据集、过大运行结果、缓存及超过 2 MiB 的非核心大文件。下载、解压或生成数据前，在所属 repo 的 `.gitignore` 精确覆盖数据包、原始及转换后的数据正文。数据留在工作区。源码、脚本、配置、映射 JSON、测试、checker、验收文件、重建材料、命令记录和结果索引放在非 ignored 路径。确保规则不连带忽略它们。stage 不采集 ignored 内容，无需跨轮核对这些目录。

### 仅在需要 Git 操作时

通常 `git_operation_requests=[]`。决定请求操作时立即结束当前 attempt 的执行，填写所有 schema 字段及请求列表。stage 先自动 checkpoint 保存本轮终态，再按顺序执行获准请求，采集实际落地状态并更新 `resume`。如果直接 finalise，也先完成本轮收尾。按真实回执区分成功、失败和未执行，保留操作前后各自的状态。

- commit 和 reset 用 `before_state_ref` 指向已有的 RepositoryStateRef 选择 repo。reset 另填该 repo 的 target_state_ref。可选 message 无值填 null。
- merge 直接填 repo_id 和该 repo 的历史 source_state_refs，不填 before_state_ref。目标为执行该项请求时的当前 HEAD，含先前请求的影响。无需为 merge 额外提交 commit 请求，也无需引用尚未生成的当前 checkpoint。多个 repo 分开请求。
- 可用 `git merge-tree --write-tree <current-commit> <source-commit>` 预演。仅覆盖指定提交，未提交修复须另用隔离快照或说明未覆盖，多来源逐步预演。保留实际 HEAD、分支与 index。
- `git_operation_followups` 按原 attempt_id 和从零开始的 request_index 更新。pending 说明下一步，resolved 附实际证据，withdrawn 说明撤回理由。无更新填空列表。重试须另交请求，等到回执后再判断是否解决。
