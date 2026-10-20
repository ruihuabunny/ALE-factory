# Manual check: 续接上一 attempt

基于 `baseline-reproduction-new @ ea644a7bfd01ffa28c903902b0ccec55bc55dd53`。

## 使用

先查看已有 Stage 5 workflow：

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-OLD/manual_check.json \
  --list-workflows
```

续跑选定 workflow：

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-check runs/integration/check-OLD/manual_check.json \
  --workflow-id YOUR_WORKFLOW_ID
```

可重复 `--workflow-id`；跨来源仓库重名时加 `--source-id`。不指定筛选时续跑该旧 batch 的全部 workflow；若某项尚未形成可续接记录，会在执行前报出，可用 workflow 筛选排除。

也可直接指定单个 Stage 5 run 目录或其 `run.json`：

```bash
python scripts/manual_checks/manual_check_first_five_stages.py \
  --resume-run runs/integration/check-OLD/baseline/workflows/WORKFLOW_DIR/run
```

以上命令加 `--check-only` 只检查续跑输入，不调用模型、网络或创建输出目录。`--resume-check`、`--resume-run`、`--rerun-check`、`--first-three-check` 互斥；续跑会忽略总配置中的 reuse。

## 行为

- 原 workspace 和各 repo 的 `.venv`、实验产物继续使用。续跑前会记录当前 Git 文件状态并探测已有环境；包括你在停止后做的本地修复，不 reset 回旧文件。
- 跳过 Stage 1–4、fork/clone、env inspection/build 调度，直接恢复历史，再进入 router。无需 GitHub token。
- 从 `attempt N+1` 继续；原始候选正文、诊断、artifacts、Git 请求/回执、未处理项和历史引用继续可读。旧请求不会自动重新执行。
- 新日志写入新 check/run 目录。旧 registry、attempt 文件、final result 保留。旧 run 增加 `continuation_target.json` 指向后继，防止同一个历史尾部被重复用于同一可变 workspace。
- 可以续接已 finalise 的 run；这只保留历史判定，不自动把历史科学验收 pass 当成本次 pass。
- 本次使用当前 baseline YAML 分配额外额度：`attempt_limit` 表示本次最多追加的轮数；墙钟时间、token、router 调用和连续停滞计数重新开始。原科学目标/验收条件/固定输入继续使用旧 run 的版本。
- 下一次继续时使用这次新生成的 `manual_check.json` 或 run 路径，编号继续递增。
- 多 workflow 仍使用现有 batch 并发限制和 workspace 锁；每个 workflow 内串行执行。

## 续跑边界

这是已结束 attempt 之间的续跑，不是恢复仍在运行的 Codex 会话。旧 run 需要保留 `run.json`、registry、preparation/materials 和它引用的原始记录，以及原执行 workspace；不要删除旧 run 链。

已登记 start 但未登记 end 的 attempt，以及 sandbox 清理未确认的 run，会报出具体缺口。不会跳过 pending attempt、捏造结果或重放不确定的 Git 操作。尚未形成 Stage 5 固定环境交接的 run 仍使用 `--rerun-check`。

复用的是 repo 中保留的环境和文件；不保证旧 sandbox VM 的系统级临时安装仍在。实际模型/实验运行仍可能遇到依赖或科学计算问题，worker 可按原授权处理。

## 验证

新增测试覆盖已 finalise 的 run、旧格式 run、连续多次续跑、真实 Git/文件/venv 保留、编号及新增预算、归档 Git 文档、旧 Git 请求保留但不重放、pending dispatch、sandbox 清理缺口、batch 不建立 GitHub/Paper client、workflow 筛选和只读 preflight。

```bash
PYTHONPATH=tests python -m unittest \
  test_baseline_continuation test_manual_check_resume \
  test_manual_check_workflow_selection test_baseline_reproduction_stage -q
```

相关 54 项离线测试通过；manual check `--check-only` 通过。未调用真实 Codex，也未启动真实 Docker Sandbox 科学实验。

补充检查中有两项已有测试失败，已在未修改的 ea644a7 源码中独立复现：

- `test_baseline_registry.RegistryTests.test_foreign_record_and_incomplete_repo_catalog_rejected`：旧测试仍预期不完整 repo catalog 被拒绝，当前 validator 已允许。
- `test_stage5_sandbox_wiring.WiringTests.test_config_resolves_sandbox_without_credentials_or_host_side_effects`：旧测试期望 template `ale-codex-base:v1`，当前 YAML 为 `ale-codex-base:mosek-v1`。

未为这些既有断言改动生产代码。
