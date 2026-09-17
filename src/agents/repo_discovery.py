"""Agent scaffold for discovering candidate research repositories.

Goal:
    Identify repositories in requested fields, subjects, journals, or conferences
    that contain meaningful scientific workflows and plausible task sources.
Planned inputs:
    Discovery criteria and search results with tool-collected repository metadata.
Planned output:
    RepoManifest with repository identity, pinned revision, workflow evidence,
    provenance, and unresolved discovery assumptions.
Responsibilities:
    Judge relevance and research contribution using cited evidence. Delegate
    metadata extraction and revision resolution to deterministic tools; do not
    treat discovery as license approval or proof of reproducibility.
Corresponding stage/contract:
    src/stages/repo_discovery/discover.py
    src/contracts/repo_discovery.py (RepoManifest)

This module documents planned behavior; no agent or contract is implemented yet.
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

