"""将已加载的 RepoManifest 连接到现有 discovery workspace。


PROJECT_ROOT 指内层 ALE-factory（包含 src、configs 和 .git 的开发仓库）。
默认 snapshot_root 为它旁边的 ALE-factory-workspaces/repo-discovery。

沿用 discover.py 已有的布局，不用 owner/name 或当前工作目录猜测位置：
    <snapshot_root>/<run>/<candidate>/snapshot/<archive-root>  源码
    <snapshot_root>/<run>/<candidate>/papers/                 论文缓存

本模块只定位目录、检查本地路径并按需创建 papers/。输入 manifest 已由
上游加载和校验；这里不重复业务语义校验，不重新判断 license 或准入。
路径存在不证明源码内容仍对应 commit_sha；本模块不核验快照完整性。

collection.py 使用返回值准备论文材料：
    workspace = connect_ale_workspace(manifest)
    material = client.prepare_paper(
        paper,
        manifest_sha256=manifest_sha256,
        cache_root=workspace.papers_dir,
        local_pdf=pdf_paths.get(paper.paper_id),
        allow_download=not is_local_git_source(manifest.repo_identity.source_id),
    )
manifest_sha256 由读取原始 manifest 字节的调用方提供。本模块不重新序列化
manifest，也不把 papers/ 加入源码快照或修改 manifest.snapshot_ref。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from src.contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest


PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class ALEWorkspace:
    """Stage 内部的绝对路径容器，不是新的 JSON contract。

    snapshot_root：整批 discovery 工作区的父目录。
    repo_workspace：某次 discovery 中一个候选仓库的工作目录。
    source_dir：manifest.snapshot_ref 对应的源码根目录。
    papers_dir：传给 PaperClient.prepare_paper(cache_root=...) 的目录。

    同一仓库的 workflows 共用 papers_dir；不同 run/candidate 的目录隔离。
    papers_dir 内的 manifest/论文/文件哈希层级由 PaperClient 管理。
    """

    snapshot_root: Path
    repo_workspace: Path
    source_dir: Path
    papers_dir: Path


def _existing_directory(path: Path, *, label: str) -> Path:
    """解析现有目录；缺失时抛错，不能用 mkdir 掩盖上游材料缺失。"""
    try:
        resolved = path.resolve(strict=True)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"{label} 不存在：{path}") from exc
    if not resolved.is_dir():
        raise NotADirectoryError(f"{label} 必须是目录：{resolved}")
    return resolved


def _from_project(value: str | Path, project_root: Path) -> Path:
    """与已有 stage 配置规则一致：相对路径以开发仓库根目录为基准。"""
    path = Path(value).expanduser()
    return path if path.is_absolute() else project_root / path


def connect_ale_workspace(
    manifest: RepoManifest,
    *,
    project_root: str | Path = PROJECT_ROOT,
    snapshot_root: str | Path | None = None,
    create_papers_dir: bool = True,
) -> ALEWorkspace:
    """根据 snapshot_ref 定位所属 candidate，并返回它的论文缓存目录。

    project_root 必须是绝对路径；默认值由本模块安装位置确定。
    snapshot_root 未指定时使用开发仓库旁的默认 discovery 目录；若 discovery
    配置了自定义 snapshot_root，这里应传入同一个值。snapshot_root 和
    snapshot_ref 的相对路径都以 project_root 为基准，不依赖启动时的 cwd。

    支持当前 discover.py 的 <run>/<candidate>/snapshot/<archive-root> 布局。
    所有读取路径先解析符号链接，再检查目录边界。papers/ 必须是该 candidate
    下的普通目录；已有符号链接或重定向到其他位置的目录不接受。

    默认只创建缺失的 papers/；create_papers_dir=False 时完全不写文件系统。
    快照缺失、目录布局不符或缓存位置异常时直接抛错，不下载/重建快照，
    也不通过扫描其他 runs、改写 manifest 或搜索 .git 来猜测目标。
    """
    project = Path(project_root).expanduser()
    if not project.is_absolute():
        raise ValueError("project_root 必须是内层 ALE-factory 的绝对路径。")
    project = _existing_directory(project, label="project_root")

    root_path = (
        project.parent / "ALE-factory-workspaces" / "repo-discovery"
        if snapshot_root is None
        else _from_project(snapshot_root, project)
    )
    root = _existing_directory(root_path, label="snapshot_root")
    if root.is_relative_to(project):
        raise ValueError(f"snapshot_root 必须位于 ALE-factory 开发仓库外：{root}")

    source = _existing_directory(
        _from_project(manifest.snapshot_ref, project), label="manifest.snapshot_ref",
    )
    if source.is_relative_to(project):
        raise ValueError(f"源码快照必须位于 ALE-factory 开发仓库外：{source}")
    try:
        relative_source = source.relative_to(root)
    except ValueError as exc:
        raise ValueError(
            f"manifest.snapshot_ref 不在指定 snapshot_root 内：{source}；"
            f"snapshot_root={root}。若 discovery 使用自定义目录，请传入同一个值。"
        ) from exc

    parts = relative_source.parts
    if len(parts) != 4 or parts[2] != "snapshot":
        raise ValueError(
            "快照布局应为 <snapshot_root>/<run>/<candidate>/snapshot/<archive-root>；"
            f"实际相对路径为 {relative_source}。"
        )

    # source.parent 是 snapshot/；再上一层才是该候选仓库的工作目录。
    repo_workspace = source.parent.parent
    papers_dir = repo_workspace / "papers"
    if papers_dir.is_symlink() or papers_dir.resolve() != papers_dir:
        raise ValueError(f"papers_dir 不能通过链接指向其他目录：{papers_dir}")
    if papers_dir.exists() and not papers_dir.is_dir():
        raise NotADirectoryError(f"papers_dir 已存在，但不是目录：{papers_dir}")
    if create_papers_dir:
        # 父目录必须已经由 discovery 创建；重复连接不会清空已有论文。
        papers_dir.mkdir(exist_ok=True)

    return ALEWorkspace(
        snapshot_root=root,
        repo_workspace=repo_workspace,
        source_dir=source,
        papers_dir=papers_dir,
    )


__all__ = ["ALEWorkspace", "connect_ale_workspace"]