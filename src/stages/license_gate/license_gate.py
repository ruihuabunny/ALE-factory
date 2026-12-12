"""Stage integration entry point. Target location:src/stages/license_gate/license_gate.py。

Run:python -m src.stages.license_gate.license_gate --manifest ... --workflow-id ...
Relative paths are rooted at the project; CLI arguments override YAML, which overrides defaults.
By default, do not claim unimplemented fact verification is complete; affected decisions enter review/reject.
"""

from __future__ import annotations

import argparse
import json
import math
import tempfile
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ...agents.license_gate import analyze_license
from ...runtime.codex_runner import CodexRunCancelled, CodexRunControl
from ...contracts.models.license_gate.common import (
    LicenseGateDecision, LicenseGatePolicy, LicenseInfo, ObligationHandling,
)
from ...contracts.validation.license_gate.license_gate import validate_license_info_semantics
from .collection import collect
from .evaluator import EvaluationChecks, evaluate_license_gate


PROJECT_ROOT = Path(__file__).resolve().parents[3]
PROMPT_PATH = PROJECT_ROOT / "src/agents/prompts/license_gate/license_gate.md"
SCHEMA_PATH = PROJECT_ROOT / "schemas/license_gate/license_info.schema.json"
RUNTIME_DEFAULTS = {
    "output_root": "runs/license_gate",
    "timeout_s": 900,
    "model": "gpt-6-sol",
    "reasoning_effort": "max",
    "max_job_workers": 2,
    "max_codex_processes": 4,
}
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
VerificationProvider = Callable[
    [LicenseInfo, LicenseGatePolicy],
    tuple[Sequence[ObligationHandling], EvaluationChecks],
]


def _path(value: str | Path, *, exists: bool = False) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve(strict=exists)


def _write_json(path: Path, value: Any) -> None:
    """Replace a same-directory temporary file to avoid treating partially written JSON as complete."""
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(data, encoding="utf-8")
    temporary.replace(path)


def _runtime(raw: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    unknown = set(raw) - set(RUNTIME_DEFAULTS)
    if unknown:
        raise ValueError(f"Unknown license_gate runtime keys: {sorted(unknown)}")
    result = {**RUNTIME_DEFAULTS, **raw}
    result.update({key: value for key, value in overrides.items() if value is not None})
    timeout = result["timeout_s"]
    if isinstance(timeout, bool):
        raise ValueError("timeout_s must be a finite positive number")
    try:
        timeout = float(timeout)
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_s must be a finite positive number") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("timeout_s must be a finite positive number")
    result["timeout_s"] = timeout
    for key in ("max_job_workers", "max_codex_processes"):
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{key} must be a positive integer")
    if result["reasoning_effort"] not in EFFORTS:
        raise ValueError(f"reasoning_effort must be one of {EFFORTS}")
    if not isinstance(result["model"], str) or not result["model"].strip():
        raise ValueError("model must be a nonempty string")
    if not isinstance(result["output_root"], (str, Path)) or not str(result["output_root"]).strip():
        raise ValueError("output_root must be a nonempty path")
    result["output_root"] = str(_path(result["output_root"]))
    return result


def run_license_gate(
    config_path: str | Path,
    manifest_path: str | Path,
    *,
    workflow_ids: list[str],
    output_root: str | Path | None = None,
    timeout_s: float | None = None,
    model: str | None = None,
    reasoning_effort: str | None = None,
    verification_provider: VerificationProvider | None = None,
    run_control: CodexRunControl | None = None,
) -> LicenseGateDecision:
    """Configuration/connector -> agent -> evaluator -> save decision.

    collect returns policy, runtime_config, expected_input, and repo_manifest.
    The stage first calls existing semantic validation, invokes the verification callback only after
    confirming unchanged targets; the evaluator calls the same validator when used independently.
    verification_provider is an optional integration point for specialized checkers/verified records, not another LLM.
    It must return handling and EvaluationChecks based on actual verification; without it, a review result is generated normally.
    """
    policy, runtime_config, expected_input, manifest = collect(
        _path(config_path, exists=True),
        _path(manifest_path, exists=True),
        workflow_ids=workflow_ids,
    )
    runtime_config.pop("discovery_run", None)  # Batch input paths are not single-run parameters.
    runtime = _runtime(runtime_config, {
        "output_root": output_root, "timeout_s": timeout_s,
        "model": model, "reasoning_effort": reasoning_effort,
    })
    control = (run_control if run_control is not None else
               CodexRunControl(runtime["max_codex_processes"])).child()
    control.raise_if_cancelled()
    # Reuse the local snapshot pinned by repo discovery; do not resolve the branch again or download the latest version.
    if "://" in manifest.snapshot_ref:
        raise ValueError("This stage expects a materialized local snapshot_ref")
    workspace = _path(manifest.snapshot_ref, exists=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    root = Path(runtime["output_root"])
    if root.is_relative_to(workspace):
        raise ValueError("output_root must be outside the target snapshot")
    for path in (PROMPT_PATH, SCHEMA_PATH):
        if not path.is_file():
            raise FileNotFoundError(path)

    root.mkdir(parents=True, exist_ok=True)
    stage_dir = Path(tempfile.mkdtemp(prefix="license-gate-", dir=root))
    record = {
        "status": "running", "started_at": datetime.now(timezone.utc).isoformat(),
        "stage_dir": str(stage_dir), "runtime": runtime, "workspace": str(workspace),
        "manifest_ref": expected_input.manifest_ref,
        "manifest_sha256": expected_input.manifest_sha256,
        "commit_sha": expected_input.commit_sha,
        "workflow_ids": expected_input.workflow_ids,
    }
    _write_json(stage_dir / "run.json", record)
    try:
        _write_json(stage_dir / "policy.json", policy.model_dump(mode="json"))
        _write_json(stage_dir / "expected_input.json", expected_input.model_dump(mode="json"))

        # Keep the input baseline in the stage; give the agent independent copies.
        info = analyze_license(
            license_info=expected_input.model_copy(deep=True),
            manifest=manifest.model_copy(deep=True), policy=policy.model_copy(deep=True),
            workspace=workspace, run_dir=stage_dir / "analysis",
            timeout_s=runtime["timeout_s"], prompt_path=PROMPT_PATH,
            schema_path=SCHEMA_PATH, model=runtime["model"],
            reasoning_effort=runtime["reasoning_effort"], run_control=control,
        )
        control.raise_if_cancelled()
        # Mark analysis that has not passed business validation separately for troubleshooting.
        _write_json(stage_dir / "license_info.raw.json", info.model_dump(mode="json"))
        validate_license_info_semantics(info, expected_input=expected_input)
        handling: Sequence[ObligationHandling] = ()
        checks = None
        if verification_provider is not None:
            handling, checks = verification_provider(
                info.model_copy(deep=True), policy.model_copy(deep=True),
            )
            if not isinstance(checks, EvaluationChecks):
                raise TypeError("verification_provider must return EvaluationChecks")
        # Record verification inputs; checker errors and stale records are not silently bypassed.
        _write_json(stage_dir / "obligation_handling.json", [h.model_dump(mode="json") for h in handling])
        _write_json(stage_dir / "evaluation_checks.json", checks.to_dict() if checks else None)

        decision = evaluate_license_gate(
            info, policy, expected_input=expected_input,
            obligation_handling=handling, checks=checks,
        )
        _write_json(stage_dir / "license_info.json", decision.license_info.model_dump(mode="json"))
        _write_json(stage_dir / "license_gate_decision.json", decision.model_dump(mode="json"))
        record.update(status="completed", decision=decision.decision,
                      result_path=str(stage_dir / "license_gate_decision.json"))
        return decision
    except (CodexRunCancelled, KeyboardInterrupt, SystemExit):
        control.cancel()
        record["status"] = "cancelled"
        raise
    except Exception as exc:
        record.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
        raise
    finally:
        record["finished_at"] = datetime.now(timezone.utc).isoformat()
        _write_json(stage_dir / "run.json", record)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze source licenses and evaluate admission policy.")
    parser.add_argument("--config", type=Path, default=PROJECT_ROOT / "configs/_shared/license_gate.yaml")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--workflow-id", action="append", required=True, dest="workflow_ids")
    parser.add_argument("--output-root", type=Path, default=None)
    parser.add_argument("--timeout-s", type=float, default=None)
    parser.add_argument("--model", default=None)
    parser.add_argument("--reasoning-effort", choices=EFFORTS, default=None)
    args = parser.parse_args(argv)
    try:
        decision = run_license_gate(
            args.config, args.manifest, workflow_ids=args.workflow_ids,
            output_root=args.output_root, timeout_s=args.timeout_s,
            model=args.model, reasoning_effort=args.reasoning_effort,
        )
    except Exception as exc:
        parser.exit(1, f"License gate failed: {exc}\n")
    print(decision.model_dump_json(indent=2))
    # Factory admission treats allow/review equally; keep the printed decision.
    return {"allow": 0, "review": 0, "reject": 3}[decision.decision]



