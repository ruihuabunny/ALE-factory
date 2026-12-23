"""File boundaries for the batch index; per-task rules stay with the stage."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


def validate_batch_output_directory(
    directory: Path, inputs: Sequence[Mapping[str, Any]], project_root: Path,
) -> None:
    """Check before creating batch records, without requiring sources to exist.

    A missing source is reported by its individual job and must not prevent
    other tasks from running. Batch indexes must stay outside source trees and
    taskspaces just as per-task agent logs do.
    """
    for options in inputs:
        project = Path(options.get("project_root") or project_root).expanduser().resolve()
        taskspaces = options.get("taskspaces_root")
        taskspaces = (Path(taskspaces).expanduser().resolve() if taskspaces is not None
                      else project.parent / "paper2ale-anon-workspaces/taskspaces")
        if directory.is_relative_to(taskspaces) or taskspaces.is_relative_to(directory):
            raise ValueError("Batch records must be separate from taskspaces.")
        for repository in options["repositories"]:
            for location in (repository.snapshot_path, repository.reference_repository_path):
                source = Path(location).expanduser().resolve()
                if directory.is_relative_to(source) or source.is_relative_to(directory):
                    raise ValueError("Batch records must not overlap an input source.")
