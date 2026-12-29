# 从本地 Git 仓库启动单个 workflow

已有固定提交、源码快照和论文的调用方可以直接准备 Stage 3 输入。WiScientist 适配器使用 `wiscientist:<run_id>`，其他本地来源使用 `local_git:<id>`。这两种 `RepoIdentity.source_id` 允许省略 `repo_url`，仍需填写 `owner` 和 `name`。远端来源仍需 HTTP(S) 地址。

Stage 3 和 Stage 4 读取 `snapshot_ref` 指向的源码快照。Stage 5 还需要调用方提供对应 Git 仓库的绝对路径。WiScientist 的导入记录 `input/provenance.json` 中，`repository` 指向只含已登记源码的独立仓库，`commit_sha` 是这个仓库的提交号。不要把原始实验目录或源码快照目录传给 `local_git_path`。

## 本地论文和数据集

直接导入时可以省略 `RepoManifest.discovery_config`。用 `paper_id` 和 `dataset_id` 关联 workflow，论文和数据集的身份元数据均可省略，无需填写占位网址、DOI、发表场所或持久标识。没有单独登记的数据集时可省略 `dataset_hints`。数据文件或生成流程可通过 `evidence.location` 指向快照内的相对路径。

在 Stage 3 通过 `local_pdfs={paper_id: pdf_path}` 提供 PDF，或复用校验通过的缓存。Stage 5 根据固定哈希复用论文。这两种本地来源即使附带 URL 也不会自动联网补取论文。缺失文件、版本冲突或数据不可用仍需如实记录。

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
