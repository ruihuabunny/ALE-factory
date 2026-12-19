# Repo discovery 调用入口

本 stage 按 `scripts/manual_checks/manual_check_repo_discovery_search.py` 和
`scripts/manual_checks/manual_check_repo_discovery_analysis.py` 的调用方式，串联已有接口：

`DiscoverySpec → search_repository → GitHub 固定快照 → analyze_repository → RepoManifest`

直接复用 `src/contracts/models/repo_discovery/` 的模型及 schema 导出入口，
以及 `src/agents/prompts/repo_discovery/` 的两份 prompt。Stage 负责批量编排、
仓库去重、快照准备、文件清单采集与保存；分析内容由现有 agent 和 prompt 决定。
本次接入不增加准入策略，也不生成需要策略支持的 `RepoAssessment`。

## 命令行

在项目根目录运行完整 stage：

```bash
.venv/bin/python -m src.stages.repo_discovery
```

读取默认 `configs/osqp/repo_discovery.yaml`；可限制本轮数量和每次 agent 调用的超时：

```bash
.venv/bin/python -m src.stages.repo_discovery --max-candidates 1 --timeout-s 900
```

复用已有 search 结果，直接采集快照并分析：

```bash
.venv/bin/python -m src.stages.repo_discovery \
  --search-result /path/to/search_result.json \
  --snapshot-root /tmp/ale-repo-discovery
```

用 `--config` 选择配置文件，用 `--output-root`（别名 `--run-dir`）指定日志父目录。命令行参数优先于 YAML 的 `runtime` 字段，未配置的选项使用代码默认值。

| 参数 | 默认加载的 [OSQP 配置](../../../configs/osqp/repo_discovery.yaml) | [代码默认值](discover.py) |
|---|---|---|
| `--search-model`、`--analysis-model` | `gpt-6-sol` | `gpt-6-sol` |
| `--search-reasoning-effort` | `medium` | `medium` |
| `--analysis-reasoning-effort` | `high` | `xhigh` |

每次调用的 timeout 不包含 GitHub 请求时间。GitHub 可选认证沿用
`GITHUB_TOKEN` 或 `GH_TOKEN`，Codex CLI 的配置和认证沿用两个 manual check。

## Python

```python
from pathlib import Path
from src.config.config_loader import load_discovery_spec
from src.stages.repo_discovery import discover

manifests = discover(
    load_discovery_spec(Path("configs/osqp/repo_discovery.yaml")),
    run_dir=Path("runs/my_discovery"),
    snapshot_root=Path("/tmp/ale-repo-discovery"),
)
```

返回 `list[RepoManifest]`，每份 manifest 的 `analysis` 为已有 `RepoDiscoveryAnalysis`。
Python 接口的 `run_dir` 是本次运行目录，必须不存在或为空；命令行的 `--run-dir`
则是父目录，每次自动创建独立子目录。Python 接口还可传入 `search_result` 对象或 JSON `Path`。

## 产物与失败记录

默认日志位于 `runs/repo_discovery/discovery-*/`：

- `discovery_spec.json`、`search_result.json`、`schemas/` 保存输入和 search 结果。
- `search/` 保存新 search 的 runner 日志；复用结果时不启动 search。
- `candidates/0001/` 等目录保存仓库元数据、search 线索、`snapshot.json`、
  analysis 日志、`analysis_result.json` 和 `repo_manifest.json`。
- `run.json` 汇总处理状态、manifest 路径、去重／数量上限跳过原因及失败详情。
  单仓库失败另存 `error.json`，后续候选继续执行。

源码归档和解压目录默认位于项目仓库旁的
`ALE-factory-workspaces/repo-discovery/`，每次运行独立保存；成功和失败都保留。
自定义 `snapshot_root` 必须在 ALE-factory 仓库外。命令行入口以仓库根目录为基准解析 `snapshot_root`、`output_root` 和 `search_result` 的相对路径。

去重使用 GitHub 返回的稳定 repository ID，并使用规范 owner/name 解析默认分支的
commit 后下载。最多处理 `max_candidates` 个核实身份后的不同仓库（含失败尝试）；
不同 fork 保留为不同仓库。Stage 不强制将未被 search 保留的 seed 加回候选。

没有候选属于合法空结果。单仓库失败时 `run.json` 为 `partial` 或 `failed`，
命令行返回非零；Python 返回成功的 manifests，失败信息查看同目录的 `run.json`。
搜索或整体准备失败会保存错误后抛出异常。
