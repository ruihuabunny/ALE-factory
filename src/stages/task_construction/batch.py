"""Construct multiple Eval tasks sequentially from YAML inputs + runtime.

Run from the project root:
    python -m src.stages.task_construction.batch --config configs/osqp/task_construction.yaml

Configuration parsing/merging belongs to src.config.task_construction. This
module schedules resolved inputs and writes a batch index. Each job calls the
single-task stage once; a failed or draft task does not stop later jobs.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from time import monotonic
import traceback
from typing import Any, Literal
from uuid import uuid4

from ...config.task_construction import load_task_construction_batch_config
from ...contracts.validation.task_construction.batch import validate_batch_output_directory
from ...runtime.codex_runner import CodexRunCancelled
from .eval import eval_construction as single


PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class TaskConstructionBatchResult:
    status: Literal["completed", "partial", "failed", "cancelled"]
    run_dir: Path
    items: tuple[dict[str, Any], ...]
    elapsed_seconds: float

    @property
    def batch_path(self) -> Path:
        return self.run_dir / "batch.json"

    @property
    def exit_code(self) -> int:
        return 130 if self.status == "cancelled" else (0 if self.status == "completed" else 1)


def _write_index(path: Path, record: Mapping[str, Any]) -> None:
    temporary: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(record, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run_task_construction_batch(
    inputs: Sequence[Mapping[str, Any]],
    *,
    output_root: str | Path | None = None,
    project_root: str | Path = PROJECT_ROOT,
) -> TaskConstructionBatchResult:
    """Run resolved task arguments in input order and retain individual failures.

    Each job gets independent default logs. Explicit per-job run_dir is kept.
    KeyboardInterrupt or CodexRunCancelled stops dispatch and records remaining
    jobs as cancelled. No retries, success-state selection or parallel execution
    are added; the single-task stage owns assembly and its existing validation.
    """
    project = Path(project_root).expanduser().resolve()
    output = Path(output_root).expanduser().resolve() if output_root is not None else project / "runs/task_construction"
    run_dir = output / f"batch-{uuid4().hex}"
    jobs = [dict(options) for options in inputs]
    validate_batch_output_directory(run_dir, jobs, project)
    run_dir.mkdir(parents=True)
    started = monotonic()
    items = [
        {"job_id": f"job-{index:04d}", "workflow_id": options.get("workflow_id"),
         "task_id": options.get("task_id"), "status": "pending"}
        for index, options in enumerate(jobs, 1)
    ]
    record: dict[str, Any] = {
        "schema_version": "0.1", "started_at": datetime.now(timezone.utc).isoformat(),
        "run_dir": str(run_dir), "items": items,
    }

    def save(status: str) -> None:
        record.update(status=status, counts=dict(Counter(item["status"] for item in items)),
                      elapsed_seconds=monotonic() - started)
        _write_index(run_dir / "batch.json", record)

    save("running")
    cancelled = False
    for index, (options, item) in enumerate(zip(jobs, items)):
        options.setdefault("project_root", project)
        if options.get("run_dir") is None:
            options["run_dir"] = run_dir / item["job_id"] / "run"
        item.update(status="running", run_dir=str(options["run_dir"]),
                    started_at=datetime.now(timezone.utc).isoformat())
        save("running")
        try:
            result = single.run_eval_task_construction(**options)
            item.update(
                status=result.status, taskspace_path=str(result.taskspace_path),
                task_prompt_path=None if result.task_prompt_path is None else str(result.task_prompt_path),
                context_path=str(result.context_path), agent_result_path=str(result.agent_result_path),
                manifest_path=str(result.manifest_path), run_dir=str(result.run_dir),
                finder_result_path=None if result.finder_result_path is None else str(result.finder_result_path),
                judge_rubrics_path=None if result.judge_rubrics_path is None else str(result.judge_rubrics_path),
                environment_result_path=None if result.environment_result_path is None else str(result.environment_result_path),
                environment_path=None if result.environment_path is None else str(result.environment_path),
                task_config_path=None if result.task_config_path is None else str(result.task_config_path),
            )
        except (KeyboardInterrupt, CodexRunCancelled) as exc:
            item.update(status="cancelled", error={"type": type(exc).__name__, "message": str(exc)})
            for remaining in items[index + 1:]:
                remaining["status"] = "cancelled"
            cancelled = True
        except Exception as exc:
            item.update(status="failed", error={
                "type": type(exc).__name__, "message": str(exc),
                "notes": list(getattr(exc, "__notes__", ())),
                "traceback": "".join(traceback.format_exception(exc)),
            })
        item["finished_at"] = datetime.now(timezone.utc).isoformat()
        save("running")
        if cancelled:
            break
    statuses = {item["status"] for item in items}
    status = ("cancelled" if cancelled else "completed" if statuses <= {"constructed"}
              else "partial" if statuses & {"constructed", "draft"} else "failed")
    record["finished_at"] = datetime.now(timezone.utc).isoformat()
    save(status)
    return TaskConstructionBatchResult(status, run_dir, tuple(items), record["elapsed_seconds"])


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/osqp/task_construction.yaml")
    parser.add_argument("--project-root", type=Path, default=None)
    parser.add_argument("--output-root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        config = load_task_construction_batch_config(
            args.config, project_root=args.project_root, output_root=args.output_root,
        )
        result = run_task_construction_batch(**config)
    except (KeyboardInterrupt, CodexRunCancelled):
        return 130
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({
        "status": result.status, "batch_path": str(result.batch_path),
        "counts": dict(Counter(item["status"] for item in result.items)),
        "elapsed_seconds": result.elapsed_seconds,
    }, ensure_ascii=False, indent=2))
    return result.exit_code


__all__ = ["TaskConstructionBatchResult", "run_task_construction_batch", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
