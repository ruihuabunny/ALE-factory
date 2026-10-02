"""Run independent reproducibility-analysis inputs concurrently.

用法（从开发仓库根目录）：
    python -m src.stages.reproducibility_analysis.batch --config configs/reproducibility_analysis.yaml

配置示例；所有相对路径均相对于开发仓库根目录：
    budget_path: configs/budgets.yaml
    # 接入 src.contracts.validation.reproducibility_analysis 内的真实校验工厂。
    # 工厂须返回 StageValidators，默认入口装配真实语义规则。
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
      max_job_workers: 4
      max_codex_processes: 4

命令行 --model / --reasoning-effort 等显式参数覆盖 YAML runtime；未提供时
保留配置值。--config 默认读取 configs/reproducibility_analysis.yaml。

main 顺序调用 collection，全部输入准备成功后才启动 batch。候选选择必须显式
提供；[] 保留为空。当前 collection 接收 input_id 后写入 ReproducibilityInput，
batch 只读取这个输出字段，不用 workflow_id、序号或时间戳替换业务身份。

batch 只调度单 workflow stage；router/worker 顺序、预算、重试和语义校验仍由
stage 负责。重复 input_id 在启动前报错。单项运行失败不取消其他任务；外部取消
只取消本批次及其子任务。batch.json 是运行索引，正式结果仍是 stage 的报告。
没有跨进程 resume。stopped 是未完成规划，不能因存在部分报告而记为 completed。
已启动的 failed/cancelled workflow 尽力保存终止报告，batch 同步保留其索引。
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
from typing import Any, Literal

from src.config.config_loader import read_config_mapping
from src.contracts.models.quality_suitability_triage.suitability_policy import ExecutionConstraints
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


def _path(value: str | Path, project_root: Path = PROJECT_ROOT) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else project_root / path).resolve()


def _runtime(config: Mapping[str, Any] | None) -> tuple[dict[str, Any], int]:
    if config is not None and not isinstance(config, Mapping):
        raise TypeError("runtime_config must be a mapping.")
    settings = deepcopy(dict(config or {}))
    workers = settings.pop("max_job_workers", 4)
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError("max_job_workers must be a positive integer.")
    # Batch 默认允许四个进程；其余默认值和严格校验复用单 workflow stage。
    settings.setdefault("max_codex_processes", 4)
    return single._runtime(settings), workers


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
    # 目录名兼容任意合法 input_id；完整原值仍是索引/调度的唯一身份。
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
            # 索引仍保留原始结果和写盘错误；不能将落盘失败记为完成。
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
    """消费 collection 输出，以其 input_id 为任务键，有界并发运行 stage。

    runtime_config 接受单 workflow 的键及 max_job_workers；后者仅由 batch 消费。
    外部 run_control 传入时沿用其进程配额，max_codex_processes 不会重设该配额。
    validators/agents 回调会被多线程调用，调用方应提供无共享可变状态或线程安全
    的实现。stage 会复制材料，且每项获得独立输出目录和取消作用域。

    正常完成返回输入顺序的 items；含 stopped/failed/cancelled 时保留实际状态。
    KeyboardInterrupt/SystemExit 清理并保存索引后继续抛出；程序调用者可处理它们。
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

    # 取消本批次不会把外部共享 control 或其他批次一起取消。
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
            # 定时检查父取消，避免仅等待很慢的 validator/agent 返回。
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
        # Codex 子进程通过 control 终止；收齐线程后再保存终态。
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
    return validators


def _prepare_config_inputs(config: Mapping[str, Any]) -> list[PreparedReproducibilityInput]:
    raw_inputs = config.get("inputs")
    if not isinstance(raw_inputs, list) or not raw_inputs:
        raise ValueError("Configuration requires a non-empty inputs list.")
    allowed = {"triage_report_path", "input_id", "selected_source_sequence_ids", "budget_path",
               "paper_materials_path", "execution_constraints", "analysis_instructions"}
    prepared_inputs = []
    for index, raw in enumerate(raw_inputs):
        if not isinstance(raw, dict) or set(raw) - allowed:
            raise ValueError(f"inputs[{index}] must be a collection mapping with known keys: {sorted(allowed)}")
        required = {"triage_report_path", "input_id", "selected_source_sequence_ids"}
        if missing := required - set(raw):
            raise ValueError(f"inputs[{index}] is missing {sorted(missing)}")
        options = deepcopy(raw)
        options.setdefault("budget_path", config.get("budget_path"))
        if options["budget_path"] is None:
            raise ValueError(f"inputs[{index}] requires budget_path, locally or at configuration top level.")
        if options.get("execution_constraints") is not None:
            options["execution_constraints"] = ExecutionConstraints.model_validate(options["execution_constraints"])
        prepared_inputs.append(collect_reproducibility_input(**options, project_root=PROJECT_ROOT))
    return prepared_inputs


def main(argv: Sequence[str] | None = None, *, validators: StageValidators | None = None) -> int:
    """CLI/config -> collection -> batch。也可由 manual check 注入真实 validators。

    退出码：0=全部规划完成，1=部分/全部未完成，2=准备或配置/基础设施错误，
    130=取消。配置中的工厂是可执行 Python，只加载调用方自己维护的配置。
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/reproducibility_analysis.yaml",
                        help="JSON/YAML batch configuration")
    parser.add_argument("--output-root")
    parser.add_argument("--model", help="Override runtime.model from the configuration")
    parser.add_argument("--reasoning-effort", choices=("minimal", "low", "medium", "high", "xhigh", "max", "ultra"),
                        help="Override runtime.reasoning_effort from the configuration")
    parser.add_argument("--max-job-workers", type=int)
    parser.add_argument("--max-codex-processes", type=int)
    parser.add_argument("--validators-factory", help="module:factory returning real StageValidators")
    args = parser.parse_args(argv)
    try:
        config = read_config_mapping(_path(args.config))
        if unknown := set(config) - {"inputs", "budget_path", "runtime", "validators_factory"}:
            raise ValueError(f"Unknown batch configuration keys: {sorted(unknown)}")
        raw_runtime = config.get("runtime", {})
        if not isinstance(raw_runtime, dict):
            raise TypeError("runtime must be a mapping.")
        # 与前序 stages 一致：只覆盖显式 CLI 参数，避免 argparse 默认值盖掉 YAML。
        runtime_keys = (*single.RUNTIME_DEFAULTS, "max_job_workers")
        runtime = {**raw_runtime, **{key: getattr(args, key) for key in runtime_keys
                                    if getattr(args, key, None) is not None}}
        _runtime(runtime)  # 在读取全部材料前检查全局配置。
        if validators is None:
            factory = args.validators_factory or config.get("validators_factory")
            if factory is None:
                raise ValueError("Provide validators_factory (module:factory) or inject StageValidators into main().")
            validators = _load_validators(factory)
        else:
            validate_stage_validators(validators)
            if args.validators_factory is not None:
                raise ValueError("Choose injected validators or --validators-factory, not both.")
        prepared_inputs = _prepare_config_inputs(config)
        result = run_reproducibility_batch(prepared_inputs, validators=validators, runtime_config=runtime)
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
