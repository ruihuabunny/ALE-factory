# Stage 7 批量导出 Harbor tasks

在 paper2ale-anon 仓库根目录运行。Stage 6 固定题目和评分标准，Stage 7 从宿主机 taskspaces 导出本地数据集。导出后先由专家审核任务包，再启动 Harbor 执行候选评测。第一版支持 Linux、单步、Dockerfile 任务。

## 初次导出

使用已经生成 Stage 6 taskspaces 的分支和本地文件。配置示例在 `configs/_shared/harbor_export.yaml`。默认扫描 `../paper2ale-anon-workspaces/taskspaces/*/*/construction_manifest.json`。若只想先测 OSQP，可以把 `taskspaces_root` 换成：

```yaml
manifests:
  - ../paper2ale-anon-workspaces/taskspaces/workflow-osqp-table5/eval-task-001/construction_manifest.json
```

准备好独立 verifier 的 `verifier_base_image`。示例沿用本机私有模板名；它须在运行 Harbor 的 Docker daemon 中可用，包含可从 PATH 运行的 `codex`、Python 3.11+ 及 venv/pip。tests/Dockerfile 使用该镜像作为 FROM，在构建时安装仓库固定版本的 Pydantic。源环境和 verifier 使用各自的 Dockerfile。先查看本机镜像：

```bash
docker image inspect docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1 --format '{{.Id}}'
uv run --no-project --with 'harbor==0.25.0' --with PyYAML python -m src.stages.harbor_export.batch --config configs/_shared/harbor_export.yaml
```

也可在同时装有 Harbor 0.25.0 和 PyYAML 的 Python 环境直接运行同一模块。导出时不构建 Docker 镜像、初始化求解器许可或调用模型。

CLI 打印本次的 `Dataset:` 与 `Batch report:`。每次新建一个 batch 目录。每个任务在暂存目录组装并由 Harbor 的 Task 类加载，通过后才移入 `tasks/<workflow-id>--<task-id>/`。失败任务记入 `batch.json`，其他任务继续。进程以非零退出码表示至少一项失败。部分成功时，`tasks/` 只包含已导出的任务；完整 benchmark 的分母要以原批次清单为准。

## Stage 8 · 候选执行前的任务包审核（Task package audit）

领域专家在 candidate rollout 前审核导出的任务包。`batch.json` 记录导出状态，沙箱预检验证运行环境，两者都不能代替这一步。

1. 对照原实验协议检查 `instruction.md` 的输入、约束和交付要求，确认候选工作区具备执行任务所需的公开材料，且未泄露私有答案。
2. 将 `tests/private/` 中的参考值追溯到对应的 Stage 5 复现记录，独立复算关键数值。
3. 对照公开要求检查 `tests/private/judge_rubrics.json` 的评分项、容差和权重。若需修订，重新核对受影响的内容，使用审核通过的版本进行评测。

## Verifier 运行环境与批量预检

Stage 7 为每个 task 的 `tests/` 统一生成 Docker Compose 配置和 seccomp 文件。规则来自 OpenClaw 固定版本中基于 Moby 默认策略扩展的 bubblewrap 配置，来源与许可放在 `src/stages/harbor_export/verifier_policy/`。规则作用于整个 verifier 容器，容器启用 no-new-privileges 并显式移除 SYS_ADMIN capability。内部 Codex 按只读模式执行。Compose 使用 Harbor 提供的 `${CONTEXT_DIR}` 定位本 task 的 seccomp 文件。

每批导出同时生成 `run_rollout.sh`。正式运行用该脚本启动，它会先在当前 Docker daemon 上对共享 verifier 基础镜像检查一次沙箱。检查使用临时 rubric 和 candidate 文件，调用本地 `codex sandbox`，验证可读与写入拒绝后才启动 Harbor。它无需模型，也不初始化 solver 许可。检查失败时先读错误输出；同一批的候选实验尚未启动。

```bash
../paper2ale-anon-workspaces/harbor_exports/batch-xxxx/run_rollout.sh
```

脚本默认使用仓库根目录的 `.venv-harbor/bin/harbor`，可通过 `ALE_HARBOR_BIN` 指定其他可执行文件。实际 verifier 启动 judge 前，还会对当前 rubric 和 candidate 做一次相同的读写检查，诊断保存在 trial 的 `verifier/sandbox_preflight.log`。

已导出的任务可批量应用同一策略。下面的目录参数可指向单个 task、一个 `tasks/` dataset，或含多个 `batch-*/tasks/` 的导出根目录。若同时指定 `--image`，先检查宿主机环境，通过后再写入。

```bash
python3 -m src.stages.harbor_export.verifier_runtime \
  --image docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1 \
  --update-exports ../paper2ale-anon-workspaces/harbor_exports
```

更新器只安装共享策略文件；新导出的 task 会带上 judge 前的内部自检。更新器允许重复运行，逐项报告结果；已有自定义 verifier Compose 文件的 task 会报告冲突，需要合并它的配置。对已经保存 artifacts 的 job，更新完成后用 `harbor jobs regrade <原 job 目录> -p <对应的 tasks 目录> -n 1` 生成补评 job。

若 Docker daemon 启用了 AppArmor，且审计日志显示默认策略阻止 bubblewrap，需要在该 daemon 所在宿主机安装专用 AppArmor profile。配置文件 `verifier_policy/apparmor.profile` 提供模板，安装时将占位符替换为所选 profile 名。随后在 YAML 中设置 `verifier_apparmor_profile`，手动运行检查或更新器时传入相同的 `--apparmor-profile`。Docker Desktop 的 daemon 可能与 WSL 发行版位于不同的内核或策略命名空间，应以 daemon 实际加载的 profile 为准。策略生效与否由当前机器上的自检验证。

## 在 WSL 交接给 Harbor

示例将 Codex rollout 设为 `max`、judge 设为 `high`，两者可独立调整。只要有任务导出成功，CLI 就打印 `Rollout job:`，指向批次目录的 `rollout_job.yaml`。Harbor 从其中的 `agents[0].kwargs.reasoning_effort` 读取候选 effort；每个 task 的 verifier 从自己的 `tests/private/judge_config.json` 读取 judge effort。旧 YAML 的 `reasoning_effort` 只控制 judge；未设 rollout effort 时沿用 Harbor/Codex 的默认行为。已导出的任务需要重新导出才能采用新的 judge effort。只改 rollout effort 时可以复用同一 dataset。

将下面的 JOB 替换为本次打印的文件路径。先用 `--print-config` 核对生效配置，再 dry-run。已有 candidate 的认证及许可设置照常使用。

```bash
JOB='/replace/with/printed/batch-xxxx/rollout_job.yaml'
.venv-harbor/bin/harbor run -c "$JOB" --print-config
.venv-harbor/bin/harbor run -c "$JOB" --dry-run
```

单独 verifier 的 Codex 也需要登录。默认配置仅在 verifier 阶段引用可选宿主变量 `ALE_JUDGE_AUTH_B64`；已有可用 verifier 认证时可删去这个变量。使用授权的 Codex 登录文件时，可以在 WSL 中设置：

```bash
export ALE_JUDGE_AUTH_B64="$(base64 -w0 < "$HOME/.codex/auth.json")"
```

这份登录文件只在 verifier 内临时解码给 judge CLI，退出后删除。Base64 不是加密；运行记录和完整 task 包均应按私有材料管理。该变量不配置 candidate 的登录，也不提供 Gurobi WLS / MOSEK 许可。任务包通过审核且候选运行环境就绪后，去掉 `--dry-run` 启动实际的 candidate rollout。首轮建议保留 `-n 1`。

## 产物和评分

- `instruction.md` 和容器 `/workspace/candidate/TASK.md` 使用 Stage 6 的题目。候选 repo 和公开 documents 保留相对布局。Harbor 将最终 candidate 目录送入 verifier 的相同绝对路径。源码及 reproduction/ 外的结果可以查阅。Git 元数据、.venv 和 Python 缓存排除。
- `environment/` 只采用 Stage 6 manifest 列出的环境配方文件，并增加公开工作区层。导出的 TOML 使用该 Dockerfile 构建最终镜像，取消会绕过 COPY 的 `environment.docker_image`。若依赖预制镜像，应让 Stage 6 Dockerfile 以它为 FROM。保留 Stage 6 的 candidate 资源和网络配置。
- `tests/private/` 收集 finder 索引及 rubric 明确引用的选定 Stage 5 文件，重写包内引用并保留文件内 pointer。打包不搜索其他 attempt。若被引用的报告还依赖 finder 未列出的附件，可在 YAML 配置 `reference_extras: {"workflow-osqp-table5--eval-task-001": ["repos/source/reproduction/附件路径"]}`，路径相对该任务的 `verifier/reference/`。不能解析的必要文件会在 batch report 中列出。
- `tests/test.sh` 是 Harbor verifier 入口。Judge 只读核查，输出逐项 verdict、观测和证据。verifier 检查 criterion/指标/协议条件的覆盖，按固定容差重新计算数值比较，按 rubric 的组内权重和组预算生成总分。具体指标之间的逻辑组合遵循 judge 按 evaluation_instructions 作出的基础判定。
- 每项的 `protocol_penalty_share` 表示该项基础贡献中须乘 0.80 的份额。例如受影响部分占一半，系数就是 0.90。不同 criterion 独立扣；同一 criterion 中使用固定的 instance 份额。定性影响和权重依据仍在 `impact` 中。旧的 rubrics 若明确要求跨项去重，需要先将该规则统一后再评测。
- 结果在 trial 的 verifier 日志中：`judge_result.json`、`score_breakdown.json`、`evaluation_status.json`。只有有效总分才写 `reward.json`。Candidate 失败可以正常得到 0；无法判定或评测端故障则保留诊断，无数值 reward。

## 候选执行与自动评分后的评分审核（Verifier/grading audit）

审核人员对所选 trial 复核 verifier 的判定和计分。先查看 `evaluation_status.json`，区分候选失败、证据不足和评测端故障。再根据可用日志，对照候选最终工作区和固定评分标准，逐项核实 `judge_result.json` 引用的证据，检查误判。若已生成 `score_breakdown.json`，复算容差比较、协议扣分和加权总分，并与有效的 `reward.json` 核对。
