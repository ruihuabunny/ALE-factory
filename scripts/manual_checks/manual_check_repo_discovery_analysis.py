"""在项目根目录运行 scripts/manual_checks/ 中的脚本，检查单个仓库的 search -> analysis 衔接。

重新搜索后分析：
    python scripts/manual_checks/manual_check_repo_discovery_analysis.py

复用已有 search 结果，只执行采集和 analysis：
    python scripts/manual_checks/manual_check_repo_discovery_analysis.py --search-result <result.json>

源码归档默认保存在 Git 仓库旁的 paper2ale-anon-workspaces/repo-discovery/。
可用 --snapshot-root 指定仓库外目录；相对路径以启动时的当前目录为基准。
每次运行创建独立目录，成功或失败后均保留；日志和结果仍保存在 runs/。

需要已配置好的 Codex CLI；使用修订后的 analyze_repository 接口。
GitHubClient 可从 GITHUB_TOKEN 或 GH_TOKEN 环境变量获得可选认证。
"""

import argparse
import json
import os
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.parse import urlparse


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 脚本放在 scripts/manual_checks/，直接运行时也能导入项目中的 src 包。
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agents.repo_discovery import analyze_repository, search_repository
from src.config.config_loader import load_discovery_spec
from src.contracts.models.repo_discovery import (
    RepoDiscoveryAnalysis,
    RepoDiscoverySearchResult,
    RepoIdentity,
)
from src.contracts.models.repo_discovery.run import export_schemas
from src.integrations.github import GitHubClient
from src.contracts.validation.repo_discovery import (
    validate_analysis_semantics,
)


def resolve_snapshot_root(path: Path) -> Path:
    """解析用户路径及符号链接，拒绝把源码归档放入 paper2ale-anon 仓库。"""
    snapshot_root = path.expanduser().resolve()
    if snapshot_root.is_relative_to(PROJECT_ROOT.resolve()):
        raise ValueError(
            f"--snapshot-root 必须位于 paper2ale-anon Git 仓库外，收到：{snapshot_root}"
        )
    return snapshot_root


def parse_github_repository(repo_url: str) -> tuple[str, str]:
    """把 GitHub 仓库主页 URL 拆成 owner 和 repo，供现有 client 使用。"""
    parsed = urlparse(repo_url)
    parts = parsed.path.strip("/").split("/")
    if parsed.hostname != "github.com" or len(parts) != 2 or not all(parts):
        raise ValueError(f"需要 GitHub 仓库主页 URL：https://github.com/owner/repo；收到 {repo_url}")
    return parts[0], parts[1].removesuffix(".git")


def extract_snapshot(archive_path: Path, destination: Path) -> Path:
    """解压 GitHub tarball，返回其内部真正包含源码的根目录。"""
    destination.mkdir(parents=True, exist_ok=False)
    with tarfile.open(archive_path, mode="r:gz") as archive:
        # Python 3.12 支持 data 过滤器，拒绝写出目标目录的归档成员。
        archive.extractall(path=destination, filter="data")

    # GitHub tarball 带有一层 owner-repo-sha/ 目录，不能把它的父目录当 workspace。
    entries = list(destination.iterdir())
    if len(entries) != 1 or not entries[0].is_dir():
        raise ValueError(f"预期 GitHub 快照包含一个源码根目录，请检查：{destination}")
    return entries[0].resolve()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--search-result",
        type=Path,
        help="已有 RepoDiscoverySearchResult JSON；省略时重新调用 search_repository。",
    )
    parser.add_argument(
        "--snapshot-root",
        type=Path,
        default=PROJECT_ROOT.parent / "paper2ale-anon-workspaces" / "repo-discovery",
        help="源码归档根目录（必须在 Git 仓库外）；默认 ../paper2ale-anon-workspaces/repo-discovery。",
    )
    parser.add_argument(
        "--timeout-s",
        type=float,
        default=900,
        help="每次 Codex 调用的超时秒数，默认 1200；不含 GitHub 采集时间。",
    )
    args = parser.parse_args(argv)
    try:
        snapshot_root = resolve_snapshot_root(args.snapshot_root)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))

    # 1. 日志和结果留在 runs/；源码压缩包及解压目录放到仓库外独立目录。
    root = PROJECT_ROOT
    run_root = root / "runs/analysis_smoke"
    run_root.mkdir(parents=True, exist_ok=True)
    check_dir = Path(tempfile.mkdtemp(prefix="check-", dir=run_root))
    print(f"本次检查目录：{check_dir}", flush=True)

    snapshot_root.mkdir(parents=True, exist_ok=True)
    snapshot_run_dir = Path(tempfile.mkdtemp(prefix=f"{check_dir.name}-", dir=snapshot_root))
    archive_destination = snapshot_run_dir / "snapshot.tar.gz"
    print(f"本次 snapshot 工作目录：{snapshot_run_dir}", flush=True)
    snapshot_metadata_path = check_dir / "snapshot.json"
    snapshot_metadata = {
        "snapshot_root": str(snapshot_root),
        "snapshot_run_dir": str(snapshot_run_dir),
        "archive_path": str(archive_destination),
        "workspace": None,
    }
    snapshot_metadata_path.write_text(
        json.dumps(snapshot_metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    schema_root = check_dir / "schemas"
    export_schemas(output_dir=schema_root)
    prompt_root = root / "src/agents/prompts/repo_discovery"
    spec = load_discovery_spec(root / "configs/osqp/repo_discovery.yaml")

    # 2. 获取 search 结果。新搜索只取一个候选；复用结果时读取文件里的候选。
    if args.search_result is None:
        spec.max_candidates = 1
        print("开始搜索一个候选仓库……", flush=True)
        search_result = search_repository(
            spec=spec,
            workspace=root,
            run_dir=check_dir / "search",
            timeout_s=args.timeout_s,
            prompt_path=prompt_root / "repo_discovery_search.md",
            schema_path=schema_root / "repo_discovery/repo_discovery_search.schema.json",
            model=None,
        )
    else:
        search_path = args.search_result.expanduser().resolve(strict=True)
        print(f"复用 search 结果：{search_path}", flush=True)
        search_result = RepoDiscoverySearchResult.model_validate_json(
            search_path.read_text(encoding="utf-8")
        )

    search_result_path = check_dir / "search_result.json"
    search_result_path.write_text(
        search_result.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    if not search_result.candidates:
        raise SystemExit(f"Search 未返回候选，无法开始 analysis。请检查：{search_result_path}")

    # 本脚本只 smoke test 第一个候选；正式批处理以后由 discover.py 遍历。
    candidate = search_result.candidates[0]
    print(f"分析第一个候选：{candidate.repo_url}", flush=True)

    # 3. 使用现有 GitHubClient 核实身份、解析 commit 并下载该版本源码。
    owner, repo = parse_github_repository(str(candidate.repo_url))
    client = GitHubClient(token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    try:
        metadata = client.get_repository(owner, repo)
        # 使用 GitHub 返回的规范身份，兼容仓库更名或转移后的重定向。
        repo_identity = RepoIdentity(
            source_id=f"github:{metadata['id']}",
            repo_url=metadata["html_url"],
            owner=metadata["owner"]["login"],
            name=metadata["name"],
        )
        commit_sha = client.resolve_commit(
            repo_identity.owner,
            repo_identity.name,
            ref=f"heads/{metadata['default_branch']}",
        )
        print(f"固定 commit：{commit_sha}", flush=True)
        archive_path = client.download_snapshot(
            repo_identity.owner,
            repo_identity.name,
            commit_sha=commit_sha,
            destination=archive_destination,
        )
    finally:
        client.close()

    # 4. download_snapshot 返回压缩包路径；解压后才能作为 analysis 的 workspace。
    snapshot_dir = extract_snapshot(archive_path, snapshot_run_dir / "snapshot")
    snapshot_metadata.update(
        archive_path=str(archive_path),
        workspace=str(snapshot_dir),
        commit_sha=commit_sha,
        repo_url=str(repo_identity.repo_url),
    )
    snapshot_metadata_path.write_text(
        json.dumps(snapshot_metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"源码快照目录：{snapshot_dir}", flush=True)
    print("开始 analysis……", flush=True)

    # 5. 自动把当前候选、核实后的身份和固定源码快照传给 analysis。
    result = analyze_repository(
        spec=spec,
        repo_identity=repo_identity,
        commit_sha=commit_sha,
        workspace=snapshot_dir,
        search_candidate=candidate,
        run_dir=check_dir / "analysis",
        timeout_s=args.timeout_s,
        prompt_path=prompt_root / "repo_discovery_analysis.md",
        schema_path=schema_root / "repo_discovery/repo_discovery_analysis.schema.json",
        model="gpt-6-astra",
        reasoning_effort="medium"
    )
    # 新增：检查跨对象的一致性。
    validate_analysis_semantics(result)

    # 6. 检查输出类型并保存结果；analysis 没有 search 的 candidates 字段。
    assert isinstance(result, RepoDiscoveryAnalysis)
    result_json = result.model_dump_json(indent=2)
    result_path = check_dir / "analysis_result.json"
    result_path.write_text(result_json + "\n", encoding="utf-8")
    print(f"分析结果：{result_path}")
    print(f"候选论文：{len(result.paper_hints)}；候选 workflow：{len(result.candidate_workflows)}")
    print(result_json)
    # schema 合法只验证结构；需结合 scan_scope、evidence 和 pending_checks 核对内容。


if __name__ == "__main__":
    main()
