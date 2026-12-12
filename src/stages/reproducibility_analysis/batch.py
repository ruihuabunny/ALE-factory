"""Run independent reproducibility-analysis inputs concurrently.

Usage (from the development repository root):
    python -m src.stages.reproducibility_analysis.batch --config configs/perspective_cuts/reproducibility_analysis.yaml

Configuration example; all relative paths are relative to the development repository root:
    budget_path: configs/_shared/budgets.yaml
    # Use a real validation factory from src.contracts.validation.reproducibility_analysis.
    # The factory must return StageValidators; the default entry point assembles real semantic rules.
    validators_factory: src.contracts.validation.reproducibility_analysis.run:build_stage_validators
    inputs:
      - triage_report_path: runs/triage/workflow-a/triage_report.json
        input_id: reproduction-a
        selected_source_sequence_ids: [seq_1]
      - triage_report_path: runs/triage/workflow-b/triage_report.json
        input_id: reproduction-b
        selected_source_sequence_ids: []
    runtime:
      output_root: runs/reproducibility_analysis
      model: gpt-6-sol
      reasoning_effort: xhigh
      agent_reasoning_effort:
        route: high
        plan_milestone: xhigh
        repair_milestone: xhigh
        plan_sequence: max
        repair_sequence: max
        finalize: xhigh
      max_job_workers: 4
      max_codex_processes: 4

Explicit CLI arguments override corresponding YAML entries; otherwise configured values remain.
--route-reasoning-effort medium overrides only router; all six roles have independent effort arguments.
--reasoning-effort overrides only the global fallback; roles inherit it only with YAML null or CLI inherit.
--config defaults to configs/perspective_cuts/reproducibility_analysis.yaml. File reading, configuration structure checks,
override merging, and runtime resolution are handled by src/config/config_loader.py.

main calls collection serially and starts batch only after all inputs are prepared. Candidate selection must
be explicit; [] remains empty. Collection writes the supplied input_id into ReproducibilityInput;
batch reads that field and does not replace the business identity with workflow_id, index, or timestamp.

batch schedules only single-workflow stages; router/worker ordering, budgets, retries, and semantic validation
remain stage responsibilities. Duplicate input_id fails before startup. One failure does not cancel other tasks;
external cancellation affects only this batch and its children. batch.json indexes runs; stage reports are the formal results.
There is no cross-process resume. stopped means unfinished planning, not completed merely because a partial report exists.
Started failed/cancelled workflows attempt to save terminal reports; batch also preserves their index.
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
import json
from pathlib import Path
import re
import sys
from tempfile import mkdtemp, NamedTemporaryFile
from time import monotonic
import traceback
from typing import Any, Literal, cast

from src.config.config_loader import (
    REPRODUCIBILITY_REASONING_EFFORTS, REPRODUCIBILITY_RUNTIME_DEFAULTS,
    load_reproducibility_analysis_config, resolve_reproducibility_batch_runtime,
)
from src.contracts.validation.reproducibility_analysis.run import (
    StageValidators, validate_stage_validators,
)
from src.runtime.codex_runner import CodexRunCancelled, CodexRunControl
from .collection import PreparedReproducibilityInput, collect_reproducibility_input
from . import reproducibility_analysis as single

PROJECT_ROOT = single.PROJECT_ROOT


@dataclass(frozen=True)
class ReproducibilityBatchResult:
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


def _runtime(config: Mapping[str, Any] | None) -> tuple[dict[str, Any], int]:
    """Programmatic callers use the same resolver as the file-loading path."""
    return resolve_reproducibility_batch_runtime(config, project_root=PROJECT_ROOT)


def _write_json(path: Path, value: Any) -> None:
    raw = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temporary: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent,
                                prefix=".batch-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(raw)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _directory_name(input_id: str) -> str:
    # Directory names support any valid input_id; the complete original value remains the unique index/scheduling identity.
    label = re.sub(r"[^A-Za-z0-9_-]+", "-", input_id).strip("-")[:48] or "input"
    return f"{label}--{sha256(input_id.encode('utf-8')).hexdigest()}"


def _failure(exc: BaseException) -> dict[str, Any]:
    return {
        "type": type(exc).__name__, "message": str(exc),
        "notes": list(getattr(exc, "__notes__", ())),
        "traceback": "".join(traceback.format_exception(exc)),
    }


def _run_one(
    prepared: PreparedReproducibilityInput,
    *,
    item: dict[str, Any],
    runtime: dict[str, Any],
    validators: StageValidators,
    control: CodexRunControl,
    agents: Mapping[str, Callable[..., Any]] | None,
) -> dict[str, Any]:
    started = monotonic()
    result = deepcopy(item)
    result.update(status="running", started_at=datetime.now(timezone.utc).isoformat())
    job_dir = Path(result["job_dir"])
    try:
        control.raise_if_cancelled()
        job_dir.mkdir(exist_ok=False)
        stage_result = single.run_reproducibility_analysis(
            prepared, validators=validators,
            runtime_config={**deepcopy(runtime), "output_root": job_dir},
            run_control=control, agents=None if agents is None else dict(agents),
        )
        result.update(
            status=stage_result.status, stop_reason=stage_result.stop_reason,
            run_dir=str(stage_result.run_dir),
            report_path=str(stage_result.report_path),
            calls=stage_result.calls, rounds=stage_result.rounds,
        )
    except CodexRunCancelled as exc:
        result.update(status="cancelled", error=_failure(exc))
        _retain_failure_report(result, exc)
    except Exception as exc:
        result.update(status="failed", error=_failure(exc))
        _retain_failure_report(result, exc)
    result.update(elapsed_seconds=monotonic() - started,
                  finished_at=datetime.now(timezone.utc).isoformat())
    if job_dir.is_dir():
        try:
            if result.get("error") is not None:
                _write_json(job_dir / "error.json", result["error"])
            _write_json(job_dir / "job.json", result)
        except OSError as exc:
            # The index preserves the original result and write error; a failed write cannot be marked complete.
            result.update(status="failed", persistence_error=_failure(exc))
    return result


def _retain_failure_report(result: dict[str, Any], exc: BaseException) -> None:
    """Index a saved failure/cancellation report without swallowing the error."""
    saved = getattr(exc, "reproducibility_stage_result", None)
    if isinstance(saved, single.ReproducibilityStageResult):
        result.update(run_dir=str(saved.run_dir), report_path=str(saved.report_path),
            stop_reason=saved.stop_reason, calls=saved.calls, rounds=saved.rounds)


def run_reproducibility_batch(
    prepared_inputs: Sequence[PreparedReproducibilityInput],
    *,
    validators: StageValidators,
    runtime_config: Mapping[str, Any] | None = None,
    run_control: CodexRunControl | None = None,
    agents: Mapping[str, Callable[..., Any]] | None = None,
) -> ReproducibilityBatchResult:
    """Consume collection output, using input_id as task key, and run stages with bounded concurrency.

    runtime_config accepts single-workflow keys and max_job_workers, which only batch consumes.
    An external run_control retains its process quota; max_codex_processes does not reset it.
    validators/agents callbacks run on multiple threads; callers must provide thread-safe implementations
    or avoid shared mutable state. The stage copies materials and gives each item an independent output directory and cancellation scope.

    On completion return items in input order, retaining actual stopped/failed/cancelled statuses.
    KeyboardInterrupt/SystemExit propagate after cleanup and index saving, for programmatic callers to handle.
    """
    if isinstance(prepared_inputs, (str, bytes)) or not isinstance(prepared_inputs, Sequence):
        raise TypeError("prepared_inputs must be a sequence of collection outputs.")
    prepared_inputs = tuple(prepared_inputs)
    if not prepared_inputs:
        raise ValueError("Provide at least one prepared input.")
    validate_stage_validators(validators)
    runtime, workers = _runtime(runtime_config)
    if run_control is not None and not isinstance(run_control, CodexRunControl):
        raise TypeError("run_control must be a CodexRunControl.")
    if agents is not None:
        required = {"route", "plan_milestone", "repair_milestone", "plan_sequence", "repair_sequence", "finalize"}
        if not isinstance(agents, Mapping) or set(agents) != required or any(not callable(fn) for fn in agents.values()):
            raise TypeError("agents must provide exactly the six callable adapters.")
        agents = dict(agents)

    by_id: dict[str, PreparedReproducibilityInput] = {}
    for prepared in prepared_inputs:
        if not isinstance(prepared, PreparedReproducibilityInput):
            raise TypeError("Every input must come from collect_reproducibility_input().")
        input_id = prepared.reproducibility_input.input_id
        if not isinstance(input_id, str) or not input_id.strip() or input_id != input_id.strip():
            raise ValueError("Prepared input_id must be a non-empty, trimmed string.")
        if input_id in by_id:
            raise ValueError(f"Duplicate input_id: {input_id!r}.")
        if prepared.triage_context.input_id != input_id:
            raise ValueError(f"Triage context has a different input_id: {input_id!r}.")
        source = Path(prepared.materials.source_dir).resolve(strict=True)
        if not source.is_dir():
            raise NotADirectoryError(source)
        if runtime["output_root"].is_relative_to(source) or runtime["workspace"].is_relative_to(source):
            raise ValueError("Batch output_root and runtime workspace must be outside every source snapshot.")
        by_id[input_id] = prepared

    # Cancelling this batch does not cancel the externally shared control or other batches.
    control = (run_control or CodexRunControl(runtime["max_codex_processes"])).child()
    control.raise_if_cancelled()
    runtime["output_root"].mkdir(parents=True, exist_ok=True)
    run_dir = Path(mkdtemp(prefix="reproducibility-batch-", dir=runtime["output_root"])).resolve()
    started = monotonic()
    items: dict[str, dict[str, Any]] = {
        input_id: {
            "input_id": input_id, "status": "pending",
            "job_dir": str(run_dir / _directory_name(input_id)),
            "run_dir": None, "report_path": None, "stop_reason": None,
            "calls": None, "rounds": None, "error": None,
            "elapsed_seconds": None, "started_at": None, "finished_at": None,
        } for input_id in by_id
    }
    record: dict[str, Any] = {
        "stage": "reproducibility_analysis", "status": "running",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "run_dir": str(run_dir), "total": len(items),
        "runtime": {**runtime, "output_root": str(runtime["output_root"]),
                    "workspace": str(runtime["workspace"]), "max_job_workers": workers},
        "process_limit_source": "external_run_control" if run_control is not None else "runtime",
    }

    def save(status: str = "running") -> None:
        record.update(status=status, elapsed_seconds=monotonic() - started,
                      counts=dict(Counter(item["status"] for item in items.values())),
                      items=list(items.values()))
        _write_json(run_dir / "batch.json", record)

    save()
    executor = ThreadPoolExecutor(max_workers=min(workers, len(items)), thread_name_prefix="reproducibility")
    futures: dict[Future[dict[str, Any]], str] = {}
    remaining = iter(by_id.items())
    exhausted = cancelled = False
    interruption: BaseException | None = None

    def collect(future: Future[dict[str, Any]], input_id: str) -> None:
        if future.cancelled():
            items[input_id].update(status="cancelled", stop_reason="batch_cancelled")
            return
        # _run_one already records ordinary workflow exceptions.
        items[input_id] = future.result()

    try:
        while futures or not exhausted:
            control.raise_if_cancelled()
            submitted = False
            while not exhausted and len(futures) < workers:
                try:
                    input_id, prepared = next(remaining)
                except StopIteration:
                    exhausted = True
                    break
                items[input_id]["status"] = "running"
                future = executor.submit(
                    _run_one, prepared, item=deepcopy(items[input_id]), runtime=runtime,
                    validators=validators, control=control.child(), agents=agents,
                )
                futures[future] = input_id
                submitted = True
            if submitted:
                save()
            if not futures:
                break
            # Periodically check parent cancellation rather than only waiting for slow validator/agent returns.
            done, _ = wait(futures, timeout=0.2, return_when=FIRST_COMPLETED)
            for future in done:
                input_id = futures[future]
                collect(future, input_id)
                del futures[future]
            if done:
                save()
    except BaseException as exc:
        cancelled = isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit))
        interruption = None if isinstance(exc, CodexRunCancelled) else exc
        record["error"] = _failure(exc)
        control.cancel()
        for future in futures:
            future.cancel()
    finally:
        # Codex child processes are stopped through control; save terminal state after threads finish.
        executor.shutdown(wait=True, cancel_futures=True)
        if interruption is None:
            try:
                control.raise_if_cancelled()
            except CodexRunCancelled:
                cancelled = True
        for future, input_id in futures.items():
            try:
                collect(future, input_id)
            except BaseException as exc:
                items[input_id].update(
                    status="cancelled" if isinstance(exc, (CodexRunCancelled, KeyboardInterrupt, SystemExit)) else "failed",
                    error=_failure(exc),
                )
        for item in items.values():
            if item["status"] in {"pending", "running"}:
                item.update(status="cancelled", stop_reason="batch_cancelled")
        statuses = {item["status"] for item in items.values()}
        status = ("cancelled" if cancelled else "failed" if interruption is not None else
                  "completed" if statuses == {"completed"} else
                  "partial" if statuses & {"completed", "stopped"} else "failed")
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        try:
            save(status)
        except Exception as exc:
            if interruption is None:
                raise
            interruption.add_note(f"Could not save batch failure: {exc}")
    if interruption is not None:
        interruption.add_note(f"Reproducibility batch artifacts: {run_dir}")
        raise interruption
    return ReproducibilityBatchResult(status, run_dir, tuple(deepcopy(list(items.values()))), record["elapsed_seconds"])


def _load_validators(spec: str) -> StageValidators:
    if not isinstance(spec, str) or spec.count(":") != 1:
        raise ValueError("validators_factory must be 'module:factory'; the factory returns StageValidators.")
    module_name, attribute = spec.split(":")
    factory = getattr(import_module(module_name), attribute)
    if not callable(factory):
        raise TypeError("validators_factory must refer to a zero-argument callable.")
    validators = factory()
    validate_stage_validators(validators)
    return cast(StageValidators, validators)


def _prepare_config_inputs(config: Mapping[str, Any]) -> list[PreparedReproducibilityInput]:
    """Invoke collection on declarations already resolved by config_loader."""
    return [collect_reproducibility_input(**deepcopy(options), project_root=PROJECT_ROOT)
            for options in config["inputs"]]


def main(argv: Sequence[str] | None = None, *, validators: StageValidators | None = None) -> int:
    """CLI/config -> collection -> batch; manual check can inject real validators.

    Exit codes: 0=all planning complete, 1=partially/all incomplete, 2=preparation or configuration/infrastructure error,
    130=cancelled. Configured factories are executable Python; load only configurations maintained by the caller.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/perspective_cuts/reproducibility_analysis.yaml",
                        help="JSON/YAML batch configuration")
    parser.add_argument("--output-root")
    parser.add_argument("--model", help="Override runtime.model from the configuration")
    parser.add_argument("--reasoning-effort", choices=REPRODUCIBILITY_REASONING_EFFORTS,
                        help="Override the global fallback; a role uses it only with null/inherit")
    for action in REPRODUCIBILITY_RUNTIME_DEFAULTS["agent_reasoning_effort"]:
        parser.add_argument(f"--{action.replace('_', '-')}-reasoning-effort",
                            choices=(*REPRODUCIBILITY_REASONING_EFFORTS, "inherit"),
                            help=f"Override runtime.agent_reasoning_effort.{action}; inherit uses the global fallback")
    parser.add_argument("--max-job-workers", type=int)
    parser.add_argument("--max-codex-processes", type=int)
    parser.add_argument("--validators-factory", help="module:factory returning real StageValidators")
    args = parser.parse_args(argv)
    try:
        # argparse only collects explicit CLI options; config_loader owns merging.
        runtime_keys = (*REPRODUCIBILITY_RUNTIME_DEFAULTS, "max_job_workers")
        overrides = {key: getattr(args, key) for key in runtime_keys
                     if getattr(args, key, None) is not None}
        agent_efforts = {}
        for action in REPRODUCIBILITY_RUNTIME_DEFAULTS["agent_reasoning_effort"]:
            effort = getattr(args, f"{action}_reasoning_effort")
            if effort is not None:
                agent_efforts[action] = None if effort == "inherit" else effort
        if agent_efforts:
            overrides["agent_reasoning_effort"] = agent_efforts
        config = load_reproducibility_analysis_config(
            args.config, runtime_overrides=overrides,
            validators_factory=args.validators_factory, project_root=PROJECT_ROOT,
        )
        if validators is None:
            factory = config["validators_factory"]
            if factory is None:
                raise ValueError("Provide validators_factory (module:factory) or inject StageValidators into main().")
            validators = _load_validators(factory)
        else:
            validate_stage_validators(validators)
            if args.validators_factory is not None:
                raise ValueError("Choose injected validators or --validators-factory, not both.")
        prepared_inputs = _prepare_config_inputs(config)
        result = run_reproducibility_batch(prepared_inputs, validators=validators, runtime_config=config["runtime"])
    except (KeyboardInterrupt, CodexRunCancelled):
        print("Reproducibility batch cancelled.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        for note in getattr(exc, "__notes__", ()):
            print(note, file=sys.stderr)
        return 2
    print(json.dumps({"status": result.status, "batch_path": str(result.batch_path),
                      "counts": dict(Counter(item["status"] for item in result.items)),
                      "elapsed_seconds": result.elapsed_seconds}, ensure_ascii=False))
    return result.exit_code


__all__ = ["ReproducibilityBatchResult", "run_reproducibility_batch", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
