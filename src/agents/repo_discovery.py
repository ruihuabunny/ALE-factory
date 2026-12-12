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
    # 1. Read the Markdown file to obtain the task instructions
    instructions = prompt_path.read_text(encoding="utf-8")

    # 2. Serialize this search's conditions to JSON and append them to the instructions
    spec_json = spec.model_dump_json(indent=2)

    prompt = (
        f"{instructions}\n\n"
        "## Inputs for this run\n\n"
        "The following JSON is this task's DiscoverySpec:\n\n"
        f"```json\n{spec_json}\n```\n"
    )

    # 3. Call the runner to search and obtain the result file path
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

    # 4. Read the result file, parse it into a contract object, and return it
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
    """Analyze a repository source snapshot at a fixed version.

    The caller verifies repository identity, resolves the full commit SHA, and prepares the snapshot.
    workspace points to the caller-prepared source archive root (without .git); run_dir stores analysis logs.
    search_candidate is an optional search clue for this repository and must be verified in the specified snapshot.
    This function assembles inputs, invokes the runner, and parses results; it does not download snapshots or decide admission.
    """
    # 1. Identify the source snapshot location; the caller ensures identity and version agree with the snapshot.
    workspace = workspace.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    commit_sha = commit_sha.strip()
    if not commit_sha:
        raise ValueError("commit_sha must be the full commit SHA resolved by the caller")

    # 2. Read the instructions and serialize the existing input contract.
    instructions = prompt_path.read_text(encoding="utf-8")
    spec_json = spec.model_dump_json(indent=2)
    identity_json = repo_identity.model_dump_json(indent=2)

    # 3. Pass task conditions, repository identity, and fixed snapshot context to the model.
    prompt = (
        f"{instructions}\n\n"
        "## Inputs for this run\n\n"
        "### DiscoverySpec\n\n"
        f"```json\n{spec_json}\n```\n\n"
        "### Verified repository identity (RepoIdentity)\n\n"
        f"```json\n{identity_json}\n```\n\n"
        "### Fixed source snapshot\n\n"
        f"- commit_sha: `{commit_sha}`\n"
        f"- snapshot_root: `{workspace}`\n\n"
        "The current working directory is the source snapshot root above; repository-relative paths start here.\n"
        "This is a source archive for the specified commit and excludes `.git`; the caller-provided `commit_sha` determines the version.\n"
        "Do not infer the source version using `git rev-parse HEAD` or a parent directory's Git context.\n"
        "Source evidence paths in the analysis remain relative to the snapshot_root above, not an outer archive directory or absolute paths.\n"
        "Conclusions about repository implementation, entry points, and configuration must use this snapshot, not the online default branch.\n"
    )

    # Search supplies preliminary clues for this repository only and does not determine this analysis's conclusions.
    if search_candidate is not None:
        candidate_json = search_candidate.model_dump_json(indent=2)
        prompt += (
            "\n\n### Preliminary clues from Search (RepoSearchCandidate)\n\n"
            "The following is reference material for verification; recheck implementation conclusions in the current fixed snapshot.\n"
            "Do not directly inherit search pass or confirmed statuses.\n\n"
            f"```json\n{candidate_json}\n```\n"
        )

    # 4. Perform static analysis in the snapshot directory; the runner writes logs to run_dir.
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
        # Source archives usually have no .git; the caller has verified and supplied the pinned version.
        skip_git_repo_check=True,
        output_validator=RepoDiscoveryAnalysis.model_validate_json,
        reasoning_effort=reasoning_effort
    )

    # 5. Parse according to the output contract; input clues and output analysis use different types.
    result_json = result_path.read_text(encoding="utf-8")

    result = RepoDiscoveryAnalysis.model_validate_json(result_json)

    return result

