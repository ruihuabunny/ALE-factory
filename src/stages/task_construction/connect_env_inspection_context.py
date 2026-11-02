"""Read complete caller-selected Stage 5 JSONs for Harbor environment collection.

No projection, historical lookup, recursive reference loading, environment checks,
agent dispatch or file writes. Source paths inside the JSONs remain unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path

from ...contracts.models.task_construction.env_inspection_context import EnvInspectionContext


def connect_env_inspection_context(
    inspection_path: str | Path,
    *,
    env_build_path: str | Path | None = None,
) -> EnvInspectionContext:
    """Load an entire inspection JSON and, optionally, an entire build JSON.

    Relative filenames use caller cwd; ~ is expanded. File, JSON and context
    structure errors propagate. No full upstream model is parsed or revalidated.
    The outer stage supplies readable mounts and reference-resolution information
    to the agent separately; this connector never rewrites the original reports.
    """
    inspection = json.loads(Path(inspection_path).expanduser().read_bytes())
    build = (
        None if env_build_path is None
        else json.loads(Path(env_build_path).expanduser().read_bytes())
    )
    return EnvInspectionContext(
        env_inspection_result=inspection,
        env_build_result=build,
    )


__all__ = ["connect_env_inspection_context"]