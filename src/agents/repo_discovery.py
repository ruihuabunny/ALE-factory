"""Codex-backed agents for repository search and fixed-snapshot analysis.

DiscoverySpec and a tool-collected snapshot are inputs; search results may supply
preliminary leads that must be checked against that snapshot. The analysis agent
outputs RepoDiscoveryAnalysis. The stage assembles RepoManifest using collected
identity, snapshot metadata and analysis. RepoAssessment policy remains separate.

Contracts: src/contracts/models/repo_discovery/ (implemented).
Prompts: src/agents/prompts/repo_discovery/ (separate search and analysis prompts).
Stage: src/stages/repo_discovery/discover.py (search, collection and analysis).
The caller prepares the verified identity and pinned snapshot before analysis.
"""

from pathlib import Path
from typing import Literal

from ..contracts.models.repo_discovery import (
    DiscoverySpec,
    RepoDiscoveryAnalysis,
    RepoDiscoverySearchResult,
    RepoIdentity,
    RepoSearchCandidate,
)
from ..runtime.codex_runner import CodexRunControl, run_codex


def search_repository(
    spec: DiscoverySpec,
    workspace: Path,
    run_dir: Path,
    timeout_s: float,
    prompt_path: Path,
    schema_path: Path,
    model: str | None = "gpt-6-sol",
    reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"] | None = "medium",
    *,
    run_control: CodexRunControl | None = None,
) -> RepoDiscoverySearchResult:
    # 1. 读取 Markdown 文件，得到任务指令文本
    instructions = prompt_path.read_text(encoding="utf-8")

    # 2. 把本次搜索条件转换成 JSON 文本，追加到指令后面
    spec_json = spec.model_dump_json(indent=2)

    prompt = (
        f"{instructions}\n\n"
        "## 本次运行输入\n\n"
        "以下 JSON 是本次任务的 DiscoverySpec：\n\n"
        f"```json\n{spec_json}\n```\n"
    )

    # 3. 调用 runner 执行搜索，得到结果文件的路径
    result_path = run_codex(
        prompt=prompt,
        run_control=run_control,
        schema_path=schema_path,
        workspace=workspace,
        run_dir=run_dir,
        timeout_s=timeout_s,
        model=model,
        sandbox="read-only",
        web_search="live",
        output_validator=RepoDiscoverySearchResult.model_validate_json,
        reasoning_effort=reasoning_effort,
    )

    # 4. 读取结果文件，解析成 contract 对象并返回
    result_json = result_path.read_text(encoding="utf-8")

    result = RepoDiscoverySearchResult.model_validate_json(result_json)

    return result


def analyze_repository(
    spec: DiscoverySpec,
    workspace: Path,
    run_dir: Path,
    timeout_s: float,
    *,
    repo_identity: RepoIdentity,
    commit_sha: str,
    prompt_path: Path,
    schema_path: Path,
    search_candidate: RepoSearchCandidate | None = None,
    model: str | None = "gpt-6-sol",
    reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"] | None = "xhigh",
    run_control: CodexRunControl | None = None,
) -> RepoDiscoveryAnalysis:
    """分析一个固定版本的仓库源码快照。

    调用方负责核实仓库身份、解析完整 commit SHA，并准备对应源码快照。
    workspace 指向调用方准备的源码归档根目录（不含 .git），run_dir 用于保存分析日志。
    search_candidate 是当前仓库的可选搜索线索，仍须在指定快照中核验。
    本函数组织输入、调用 runner 并解析结果，不负责下载快照或准入决策。
    """
    # 1. 明确源码快照的位置；身份和版本与快照的一致性由调用方保证。
    workspace = workspace.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    commit_sha = commit_sha.strip()
    if not commit_sha:
        raise ValueError("commit_sha must be the full commit SHA resolved by the caller")

    # 2. 读取任务指令，并序列化已有的输入 contract。
    instructions = prompt_path.read_text(encoding="utf-8")
    spec_json = spec.model_dump_json(indent=2)
    identity_json = repo_identity.model_dump_json(indent=2)

    # 3. 将任务条件、仓库身份和固定快照上下文实际传入模型。
    prompt = (
        f"{instructions}\n\n"
        "## 本次运行输入\n\n"
        "### DiscoverySpec\n\n"
        f"```json\n{spec_json}\n```\n\n"
        "### 已核实的仓库身份（RepoIdentity）\n\n"
        f"```json\n{identity_json}\n```\n\n"
        "### 固定源码快照\n\n"
        f"- commit_sha: `{commit_sha}`\n"
        f"- snapshot_root: `{workspace}`\n\n"
        "当前工作目录就是上述源码快照根目录，仓库相对路径均以此为起点。\n"
        "这是指定 commit 的源码归档，不包含 `.git`；版本以调用方提供的 `commit_sha` 为准。\n"
        "不要通过 `git rev-parse HEAD` 或父目录的 Git 上下文推断源码版本。\n"
        "分析结果中的源码证据路径继续相对于上述 snapshot_root，不使用归档外层目录或绝对路径。\n"
        "仓库实现、入口和配置的结论须以该快照为准，不用线上默认分支替代。\n"
    )

    # Search 只提供当前仓库的初步线索，不直接决定本轮 analysis 的结论。
    if search_candidate is not None:
        candidate_json = search_candidate.model_dump_json(indent=2)
        prompt += (
            "\n\n### Search 阶段的初步线索（RepoSearchCandidate）\n\n"
            "以下内容供核验参考；涉及仓库实现的结论须在当前固定快照中重新检查。\n"
            "不要直接继承 search 的 pass 或 confirmed 状态。\n\n"
            f"```json\n{candidate_json}\n```\n"
        )

    # 4. 在源码快照目录执行静态分析，日志由 runner 写入 run_dir。
    result_path = run_codex(
        prompt=prompt,
        run_control=run_control,
        schema_path=schema_path,
        workspace=workspace,
        run_dir=run_dir,
        timeout_s=timeout_s,
        model=model,
        sandbox="read-only",
        web_search="live",
        # 源码压缩包通常没有 .git；固定版本已由调用方核实并传入。
        skip_git_repo_check=True,
        output_validator=RepoDiscoveryAnalysis.model_validate_json,
        reasoning_effort=reasoning_effort
    )

    # 5. 按输出 contract 解析结果；输入线索与输出分析使用不同的类型。
    result_json = result_path.read_text(encoding="utf-8")

    result = RepoDiscoveryAnalysis.model_validate_json(result_json)

    return result

