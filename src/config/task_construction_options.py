"""Task-construction input values, independent of config loading and stages."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TaskRepositoryInput:
    repo_id: str
    snapshot_path: str | Path
    reference_repository_path: str | Path
    reference_source_ref: str | None = None
    candidate_relative_path: str | Path | None = None
    reference_relative_path: str | Path | None = None
    reference_exclude_paths: Sequence[str | Path] = ()