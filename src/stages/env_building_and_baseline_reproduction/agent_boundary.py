"""Stage-owned notification after each public agent call, including failures."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .stage_records import WorkspaceAccess


class AgentBoundaryCaptureError(RuntimeError):
    """Do not dispatch another agent after an unrecorded workspace transition."""


@dataclass(frozen=True)
class AgentCallOutcome:
    role: str
    run_dir: Path
    access: WorkspaceAccess | None
    write_repo_ids: tuple[str, ...]
    result: Any
    error: BaseException | None


AgentBoundaryHook = Callable[[AgentCallOutcome], None]

AgentBoundaryStartHook = Callable[[WorkspaceAccess | None], None]
