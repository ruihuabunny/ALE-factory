"""Repo discovery 的正式编排入口；配合现有 package 使用。

基于 repo-discovery-design@e1f85ad，放到 src/stages/repo_discovery/discover.py。
这是替换文件；同目录 collection.py 以及现有 agent/runtime/contracts 均继续使用。
运行环境沿用现有项目：Linux/WSL、Python 3.12、Pydantic 2、httpx、PyYAML、Codex CLI。

如何集成
--------
1. __init__.py 保持 ``from .discover import discover``。
2. __main__.py 保持导入本文件的 main，并执行 ``raise SystemExit(main())``。
3. 在项目根目录运行：
       python -m src.stages.repo_discovery --max-candidates 1
   可指定 --output-root runs/repo_discovery；旧 --run-dir 参数仍作为别名接受。
4. Python 调用：
       spec = load_discovery_spec(Path("configs/repo_discovery.yaml"))
       manifests = discover(spec, run_dir=Path("runs/my_discovery"))
   run_dir 是一次运行的目录，必须不存在或为空；CLI 的 output-root 是父目录。

接口分工
--------
main：解析命令行、加载配置、创建本次目录、调用 discover。
discover：搜索一次、遍历候选、记录整批运行状态，返回成功的 list[RepoManifest]。
_process_candidate：处理一个候选；私有函数，仅供本模块使用。
agents：组装 prompt，调用 runtime，将 JSON 解析成已有 contract。
integrations：获取 GitHub 的客观数据；collection：URL 解析、解压、文件清单。
contracts：定义数据结构；contracts/.../run.py 只导出 schema / 校验 JSON。

参数规则
--------
spec 是“找什么”；model / reasoning_effort / timeout_s 是“怎么调用 agent”。
本 stage 的默认值集中在下方常量，并显式传给 agent；CLI 也复用这些默认值。
直接调用其他模块仍使用那些模块自己的默认值；本文件不修改它们。
timeout_s 是每次 agent 调用的超时，不是整批总预算，也不包含 GitHub 请求时间。
max_candidates 沿用原实现：限制已核实身份的不同仓库尝试数，包含后续失败的仓库。

后续去重
--------
manual_check_repo_discovery_analysis.py 中的 URL 解析、解压和快照目录校验，
应改为导入 collection.py；resolve_snapshot_root 还需传入 PROJECT_ROOT。
若检查整个流程，manual check 直接调用 discover；若只检查某个 agent，直接调用它。
本次不增加配置 class 或新的业务 contract；跨模块的 reasoning 类型仍可另行统一。

输出与异常
----------
保留原来的 run.json、search_result.json、candidate 和 snapshot 布局。
单仓库失败会记录 error.json 并继续；搜索/整体准备失败会记录错误并抛出。
返回成功 manifest 不表示通过准入：RepoAssessment 仍需已有设计中的准入策略。
"""

import argparse
from datetime import datetime, timezone
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from typing import Any, Literal, get_args

from ...agents.repo_discovery import analyze_repository, search_repository
from ...config.config_loader import load_repo_discovery_config
from ...contracts.models.repo_discovery import (
    DiscoverySpec, RepoDiscoverySearchResult, RepoIdentity, RepoManifest,
    RepoSearchCandidate,
)
from ...contracts.models.repo_discovery.run import export_schemas
from ...integrations.github import GitHubClient
from .collection import (
    collect_snapshot_files, extract_snapshot, parse_github_repository,
    resolve_snapshot_root,
)
from ...contracts.validation.repo_discovery import (
    validate_analysis_semantics,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
LOGGER = logging.getLogger(__name__)
PROMPT_ROOT = PROJECT_ROOT / "src/agents/prompts/repo_discovery"

# 只决定本 stage 的默认调用策略；参数传入后会覆盖 agent / runner 自身的默认值。
ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"]
DEFAULT_MODEL = "gpt-6-sol"
DEFAULT_TIMEOUT_S = 900
DEFAULT_SEARCH_EFFORT: ReasoningEffort = "medium"
DEFAULT_ANALYSIS_EFFORT: ReasoningEffort = "xhigh"


def _write_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _error(exc: Exception) -> dict[str, str]:
    error = {"kind": getattr(exc, "kind", type(exc).__name__), "message": str(exc)}
    if getattr(exc, "attempt_dir", None) is not None:
        error["attempt_dir"] = str(exc.attempt_dir)
    return error


def _process_candidate(
    candidate: RepoSearchCandidate,
    *,
    spec: DiscoverySpec,
    client: GitHubClient,
    stage_dir: Path,
    snapshot_dir: Path,
    candidate_dir: Path,
    record: dict[str, Any],
    seen_urls: set[tuple[str, str]],
    seen_ids: set[str],
    timeout_s: float,
    model: str | None,
    reasoning_effort: ReasoningEffort | None,
) -> RepoManifest | None:
    """处理一个候选，更新该候选的记录；重复项返回 None，失败交由 discover 记录。

    这里不新建 agent 或客户端，只调用已有接口。参数全部来自本次批量运行。
    seen_urls / seen_ids 在当前批次内共享，用于按 URL 和稳定 repository ID 去重。
    """
    record["step"] = "identity"
    owner, repo = parse_github_repository(str(candidate.repo_url))
    normalized_url = (owner.lower(), repo.lower())
    if normalized_url in seen_urls:
        record.update(status="skipped", reason="duplicate_url")
        return None
    seen_urls.add(normalized_url)

    # 1. GitHubClient 提供事实，RepoIdentity 提供这些事实的结构。
    metadata = client.get_repository(owner, repo)
    _write_json(candidate_dir / "repository.json", metadata)
    identity = RepoIdentity(
        source_id=f"github:{metadata['id']}", repo_url=metadata["html_url"],
        owner=metadata["owner"]["login"], name=metadata["name"],
    )
    record["source_id"] = identity.source_id
    if identity.source_id in seen_ids:
        record.update(status="skipped", reason="duplicate_source_id")
        return None
    seen_ids.add(identity.source_id)

    # 2. 固定版本，再下载这一版本。解压直接复用 collection.py。
    record["step"] = "resolve_commit"
    commit_sha = client.resolve_commit(
        identity.owner, identity.name, ref=f"heads/{metadata['default_branch']}",
    )
    record["commit_sha"] = commit_sha
    snapshot_dir.mkdir()
    snapshot = {
        "repo_identity": identity.model_dump(mode="json"), "commit_sha": commit_sha,
        "snapshot_run_dir": str(snapshot_dir),
        "archive_path": str(snapshot_dir / "snapshot.tar.gz"), "workspace": None,
    }
    _write_json(candidate_dir / "snapshot.json", snapshot)
    record["step"] = "download_snapshot"
    archive = client.download_snapshot(
        identity.owner, identity.name, commit_sha=commit_sha,
        destination=snapshot_dir / "snapshot.tar.gz",
    )
    record["step"] = "extract_snapshot"
    source_dir = extract_snapshot(archive, snapshot_dir / "snapshot")
    snapshot.update(archive_path=str(archive), workspace=str(source_dir))
    _write_json(candidate_dir / "snapshot.json", snapshot)

    # 3. 确定性采集只列文件名；理解源码和论文的工作交给已有 analysis agent。
    record["step"] = "collect_snapshot"
    collection = collect_snapshot_files(source_dir)
    record["step"] = "analysis"
    LOGGER.info("Analyzing %s at %s", identity.repo_url, commit_sha)
    analysis = analyze_repository(
        spec=spec, workspace=source_dir, run_dir=candidate_dir / "analysis",
        timeout_s=timeout_s, repo_identity=identity, commit_sha=commit_sha,
        search_candidate=candidate,
        prompt_path=PROMPT_ROOT / "repo_discovery_analysis.md",
        schema_path=stage_dir / "schemas/repo_discovery/repo_discovery_analysis.schema.json",
        model=model, reasoning_effort=reasoning_effort,
    )
    # 新增：检查跨对象的一致性。
    validate_analysis_semantics(analysis)
    _write_json(candidate_dir / "analysis_result.json", analysis.model_dump(mode="json"))

    # 4. 拼装已有 contract；不重新定义一套 manifest 字段或业务判断。
    record["step"] = "manifest"
    manifest = RepoManifest(
        repo_identity=identity, commit_sha=commit_sha, snapshot_ref=str(source_dir),
        **collection, analysis=analysis, discovery_config=spec,
        stage_run_ref=str(stage_dir / "run.json"),
    )
    manifest_path = candidate_dir / "repo_manifest.json"
    _write_json(manifest_path, manifest.model_dump(mode="json"))
    record.update(status="completed", manifest_ref=str(manifest_path))
    return manifest


def discover(
    spec: DiscoverySpec,
    *,
    run_dir: Path,
    workspace: Path | None = None,
    snapshot_root: Path | None = None,
    search_result: RepoDiscoverySearchResult | Path | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    search_model: str | None = DEFAULT_MODEL,
    analysis_model: str | None = DEFAULT_MODEL,
    search_reasoning_effort: ReasoningEffort | None = DEFAULT_SEARCH_EFFORT,
    analysis_reasoning_effort: ReasoningEffort | None = DEFAULT_ANALYSIS_EFFORT,
) -> list[RepoManifest]:
    """公开 Python 接口：串联现有包，返回成功的仓库档案。

    spec 是位置参数；* 后面的参数必须写名字，以免多个 Path / str 传错位置。
    workspace 只用于 search；analysis 的 workspace 始终是下载后的固定源码快照。
    search_result 为 None 时搜索，为对象/JSON Path 时复用已有候选。
    run_dir/run.json 保存失败和跳过记录，空列表不一定表示本轮没有失败。
    """
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a finite positive number")
    allowed_efforts = get_args(ReasoningEffort)
    for effort in (search_reasoning_effort, analysis_reasoning_effort):
        if effort is not None and effort not in allowed_efforts:
            raise ValueError(f"Unsupported reasoning_effort: {effort}")
    workspace = (workspace if workspace is not None else PROJECT_ROOT).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    snapshot_root = resolve_snapshot_root(
        snapshot_root if snapshot_root is not None else PROJECT_ROOT.parent / "ALE-factory-workspaces/repo-discovery",
        PROJECT_ROOT,
    )
    stage_dir = run_dir.expanduser().resolve()
    if stage_dir.exists() and any(stage_dir.iterdir()):
        raise FileExistsError(f"run_dir must be new or empty: {stage_dir}")
    stage_dir.mkdir(parents=True, exist_ok=True)
    run_path = stage_dir / "run.json"
    record: dict[str, Any] = {
        "stage": "repo_discovery", "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace), "snapshot_root": str(snapshot_root),
        "timeout_s": timeout_s, "search_model": search_model, "analysis_model": analysis_model,
        "search_reasoning_effort": search_reasoning_effort,
        "analysis_reasoning_effort": analysis_reasoning_effort, "candidates": [],
    }
    _write_json(run_path, record)
    LOGGER.info("Repo discovery run: %s", stage_dir)
    client = None
    manifests: list[RepoManifest] = []
    try:
        # A. 初始化输入和 schema。直接调用已有 exporter，不手写 schema。
        _write_json(stage_dir / "discovery_spec.json", spec.model_dump(mode="json"))
        export_schemas(stage_dir / "schemas")

        # B. Search 只调用一次；返回的是已有 RepoDiscoverySearchResult 对象。
        if search_result is None:
            search_result = search_repository(
                spec=spec, workspace=workspace, run_dir=stage_dir / "search", timeout_s=timeout_s,
                prompt_path=PROMPT_ROOT / "repo_discovery_search.md",
                schema_path=stage_dir / "schemas/repo_discovery/repo_discovery_search.schema.json",
                model=search_model, reasoning_effort=search_reasoning_effort,
            )
        elif isinstance(search_result, Path):
            search_path = search_result.expanduser().resolve(strict=True)
            record["search_source"] = str(search_path)
            search_result = RepoDiscoverySearchResult.model_validate_json(search_path.read_bytes())
        _write_json(stage_dir / "search_result.json", search_result.model_dump(mode="json"))

        # C. 整批共用一个 GitHubClient；每个候选有独立的记录、归档和 analysis 日志。
        if search_result.candidates:
            snapshot_root.mkdir(parents=True, exist_ok=True)
            snapshot_run_dir = Path(tempfile.mkdtemp(prefix=f"{stage_dir.name}-", dir=snapshot_root))
            record["snapshot_run_dir"] = str(snapshot_run_dir)
            client = GitHubClient(token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
            seen_urls: set[tuple[str, str]] = set()
            seen_ids: set[str] = set()
            for index, candidate in enumerate(search_result.candidates, start=1):
                candidate_record: dict[str, Any] = {"repo_url": str(candidate.repo_url), "status": "running"}
                record["candidates"].append(candidate_record)
                if len(seen_ids) >= spec.max_candidates:
                    candidate_record.update(status="skipped", reason="max_candidates")
                    continue
                candidate_dir = stage_dir / "candidates" / f"{index:04d}"
                candidate_record.update(artifact_dir=str(candidate_dir), step="prepare_candidate")
                try:
                    _write_json(run_path, record)
                    candidate_dir.mkdir(parents=True)
                    _write_json(candidate_dir / "search_candidate.json", candidate.model_dump(mode="json"))
                    manifest = _process_candidate(
                        candidate, spec=spec, client=client, stage_dir=stage_dir,
                        snapshot_dir=snapshot_run_dir / f"{index:04d}", candidate_dir=candidate_dir,
                        record=candidate_record, seen_urls=seen_urls, seen_ids=seen_ids,
                        timeout_s=timeout_s, model=analysis_model, reasoning_effort=analysis_reasoning_effort,
                    )
                    if manifest is not None:
                        manifests.append(manifest)
                except Exception as exc:
                    failure = {"step": candidate_record["step"], **_error(exc)}
                    candidate_record.update(status="failed", error=failure)
                    if candidate_dir.is_dir():
                        _write_json(candidate_dir / "error.json", failure)
                    LOGGER.warning("[%s] %s failed: %s", index, failure["step"], exc)
                finally:
                    candidate_record.pop("step", None)
                    _write_json(run_path, record)

        # D. 批次状态与单次 Codex 状态分开记录：一次搜索 + 多次 analysis 可以部分成功。
        failed = sum(item["status"] == "failed" for item in record["candidates"])
        record.update(
            status=("partial" if manifests else "failed") if failed else "completed",
            completed_count=len(manifests), failed_count=failed,
        )
        return manifests
    except (KeyboardInterrupt, SystemExit):
        record["status"] = "cancelled"
        raise
    except Exception as exc:
        record.update(status="failed", error=_error(exc))
        raise
    finally:
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        try:
            _write_json(run_path, record)
        finally:
            if client is not None:
                client.close()


def main(argv: list[str] | None = None) -> int:
    """命令行适配器：把字符串参数转成 discover 所需的 Python 对象。"""
    parser = argparse.ArgumentParser(description="Search repositories, pin snapshots and run analysis.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/repo_discovery.yaml")
    parser.add_argument(
        "--output-root", "--run-dir", dest="output_root", type=Path,
        default=PROJECT_ROOT / "runs/repo_discovery", help="Parent directory for unique stage runs.",
    )
    parser.add_argument("--snapshot-root", type=Path, help="Snapshot parent directory outside this project.", default=None)
    parser.add_argument("--search-result", type=Path, help="Reuse existing search-result JSON.", default=None)
    parser.add_argument("--max-candidates", type=int, help="Override this run's candidate limit.", default=None)
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--search-model", default=None)
    parser.add_argument("--analysis-model", default=None)
    parser.add_argument("--search-reasoning-effort", choices=get_args(ReasoningEffort), default=None)
    parser.add_argument("--analysis-reasoning-effort", choices=get_args(ReasoningEffort), default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        spec, runtime_config = load_repo_discovery_config(
            args.config.expanduser()
        )
        # 最低优先级：代码默认值。
        runtime_defaults = {
            "output_root": PROJECT_ROOT / "runs/repo_discovery",
            "snapshot_root": None,
            "search_result": None,
            "max_candidates": 3,
            "timeout_s": DEFAULT_TIMEOUT_S,
            "search_model": DEFAULT_MODEL,
            "analysis_model": DEFAULT_MODEL,
            "search_reasoning_effort": DEFAULT_SEARCH_EFFORT,
            "analysis_reasoning_effort": DEFAULT_ANALYSIS_EFFORT,
        }

        # 防止 YAML 字段拼错后被静默忽略。
        unknown_keys = runtime_config.keys() - runtime_defaults.keys()
        if unknown_keys:
            raise ValueError(f"未知的 runtime 配置字段：{unknown_keys}")

        for name, default in runtime_defaults.items():
            cli_value = getattr(args, name)

            if cli_value is None:
                # 命令行未指定：读取 YAML；YAML 未配置：使用默认值。
                value = runtime_config.get(name, default)
                setattr(args, name, value)

        # 这里统一约定：YAML 和 CLI 的相对路径都以项目根目录为基准。
        for name in ("output_root", "snapshot_root", "search_result"):
            value = getattr(args, name)

            if value is None:
                continue

            path = Path(value).expanduser()
            if not path.is_absolute():
                path = PROJECT_ROOT / path

            setattr(args, name, path.resolve())

        # YAML 数值也显式转换；正数、有限值检查沿用 discover()。
        args.timeout_s = float(args.timeout_s)

        if args.max_candidates is not None:
            spec = DiscoverySpec.model_validate({**spec.model_dump(), "max_candidates": args.max_candidates})
        output_root = args.output_root.expanduser().resolve()
        output_root.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix="discovery-", dir=output_root))
        discover(
            spec, run_dir=stage_dir, snapshot_root=args.snapshot_root, search_result=args.search_result,
            timeout_s=args.timeout_s, search_model=args.search_model, analysis_model=args.analysis_model,
            search_reasoning_effort=args.search_reasoning_effort, analysis_reasoning_effort=args.analysis_reasoning_effort,
        )
    except Exception as exc:
        parser.exit(1, f"Repo discovery failed: {exc}\n")
    record = json.loads((stage_dir / "run.json").read_text(encoding="utf-8"))
    print(f"Repo discovery {record['status']}: {record['completed_count']} completed, {record['failed_count']} failed.")
    print(f"Run index: {stage_dir / 'run.json'}")
    return 1 if record["failed_count"] else 0
