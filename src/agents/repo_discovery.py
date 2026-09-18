"""Agent scaffold for analysis of a pinned research repository.

DiscoverySpec and a tool-collected snapshot are inputs; search results may supply
preliminary leads that must be checked against that snapshot. The analysis agent
outputs RepoDiscoveryAnalysis. The stage assembles RepoManifest and RepoAssessment
using collected identity, snapshot metadata, analysis, and its admission policy.

Contracts: src/contracts/models/repo_discovery/ (implemented).
Prompts: src/agents/prompts/repo_discovery/ (separate search and analysis prompts).
Stage: src/stages/repo_discovery/discover.py (execution remains unimplemented).
analyze_repository below is a signature scaffold, not a running agent flow.
"""

from pathlib import Path
from typing import Any

from ..contracts.models.repo_discovery import DiscoverySpec, RepoDiscoveryAnalysis
from ..runtime.codex_runner import run_codex, CodexRunError


def analyze_repository(
    spec: DiscoverySpec,
    repository_metadata: dict[str, Any],
    workspace: Path,
    run_dir: Path,
    timeout_s: float,
    *,
    prompt_path: Path,
    schema_path: Path,
    model: str | None = None,
) -> RepoDiscoveryAnalysis:
    ...
