# 从本地 Git 仓库启动单个 workflow

已有固定提交、源码快照和论文的调用方可以直接准备 Stage 3 输入。WiScientist 适配器使用 `wiscientist:<run_id>`，其他本地来源使用 `local_git:<id>`。这两种 `RepoIdentity.source_id` 允许省略 `repo_url`，仍需填写 `owner` 和 `name`。远端来源仍需 HTTP(S) 地址。

Stage 3 和 Stage 4 读取 `snapshot_ref` 指向的源码快照。Stage 5 还需要调用方提供对应 Git 仓库的绝对路径。WiScientist 的导入记录 `input/provenance.json` 中，`repository` 指向只含已登记源码的独立仓库，`commit_sha` 是这个仓库的提交号。不要把原始实验目录或源码快照目录传给 `local_git_path`。

## Stage 5 调用

下面假设 `prepared` 是 Stage 5 的单仓库 `PreparedBaselineReproductionInput`，且 `import_dir` 指向该次导入目录。

```python
import json
from pathlib import Path

from src.stages.env_building_and_baseline_reproduction.create_workspace import (
    WorkspaceCreationRequest,
)

provenance = json.loads((Path(import_dir) / "input/provenance.json").read_bytes())
request = WorkspaceCreationRequest(
    prepared=prepared,
    workspace_id="baseline-001",
    branch="reproduce",
    local_git_path=Path(provenance["repository"]),
)
```

调用 `run_baseline_reproduction` 时传入 `workspace_requests=[request]`，本地工作流可省略 `github`。单独验证工作区时也可以调用 `create_workspace`，直接传入上述参数和全新的 `run_dir`、`workspaces_dir`。批量入口只在任务含 GitHub 仓库时创建 GitHub 客户端。

Stage 5 只从本地仓库取得指定提交。它会逐文件核对快照和检出目录的内容及可执行位，拒绝符号链接和子模块。工作区没有远端，创建记录中的 `source_repository` 保存来源，`fork_repository` 为空。环境检查允许工作分支随检查点前移，并确认其历史仍包含原提交。工作区和运行记录都必须与源码库、快照分开。
