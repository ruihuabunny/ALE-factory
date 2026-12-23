"""Run one small real Codex call through the configured Linux sbx runner.

Place in scripts/manual_checks/ and run from the paper2ale-anon repository root:
    python scripts/manual_checks/manual_check_stage5_codex.py

Uses the configured build model/profile/env, low reasoning effort, no web search,
and a fresh synthetic workspace exclusively owned by this check. The existing
workflow smoke already covers stage locks, multi-repo venvs and Git capture;
this check covers the additional runtime -> sbx -> Codex -> result path.
One model invocation incurs normal model usage. Evidence and the stopped
sandbox are retained. No existing scientific workspace is used or modified.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/_shared/baseline_reproduction.yaml")
    parser.add_argument("--workspaces-dir", type=Path)
    parser.add_argument("--timeout-s", type=float, default=300.0)
    args = parser.parse_args()
    project = Path.cwd().resolve()
    if not (project / "src/runtime/codex_runner.py").is_file():
        parser.error("Run this command from the paper2ale-anon repository root.")
    sys.path.insert(0, str(project))

    from src.config.config_loader import load_baseline_reproduction_config
    from src.runtime.codex_runner import run_codex
    from src.sandbox.resources import (
        SandboxLimits, SandboxNetwork, SandboxSpec, positive_seconds,
    )
    from src.sandbox.runner import sandbox_session
    from src.sandbox.workspace import read_workspace_file

    positive_seconds(args.timeout_s, "--timeout-s")
    runtime = load_baseline_reproduction_config(args.config)
    options = runtime.sandbox
    if options is None:
        raise ValueError("The selected config must enable sandbox.")
    controller = options.controller()
    if controller.paths.wsl_distribution is not None:
        raise ValueError("For Linux sbx, set sandbox.wsl_distribution to null.")
    if controller.sbx_bin.lower().endswith(".exe"):
        raise ValueError("For Linux sbx, set sandbox.sbx_bin to /usr/bin/sbx.")
    if not controller.workflow_lifetime:
        raise ValueError("This check requires workflow_lifetime=True.")

    identifier = "sandbox-codex-" + uuid4().hex[:12]
    records = project / "runs" / "sandbox-checks" / identifier
    base = (args.workspaces_dir or project.parent / "paper2ale-anon-workspaces" / "workspaces").resolve()
    workspace = base / identifier
    if workspace.is_relative_to(project) or project.is_relative_to(workspace):
        raise ValueError("The synthetic workspace must be outside the factory repository.")
    records.mkdir(parents=True, exist_ok=False)
    workspace.mkdir(parents=True, exist_ok=False)
    print(f"Codex smoke evidence: {records}", flush=True)
    print(f"Synthetic workspace: {workspace}", flush=True)
    print(f"Model: {runtime.build.model}; reasoning_effort: low; one call", flush=True)

    inputs = {"a": secrets.randbelow(1000), "b": secrets.randbelow(1000), "nonce": uuid4().hex}
    expected = {"sum": inputs["a"] + inputs["b"], "nonce": inputs["nonce"]}
    (workspace / "smoke_input.json").write_text(json.dumps(inputs), encoding="utf-8")
    schema_path = records / "output_schema.json"
    schema_path.write_text(json.dumps({
        "type": "object",
        "properties": {"sum": {"type": "integer"}, "nonce": {"type": "string"}},
        "required": ["sum", "nonce"],
        "additionalProperties": False,
    }), encoding="utf-8")

    def validate_result(raw: str) -> None:
        value = json.loads(raw)
        if (not isinstance(value, dict) or type(value.get("sum")) is not int
                or value != expected):
            raise ValueError("The result must contain the computed sum and the input nonce.")

    spec = SandboxSpec(
        workspace_id=identifier, environment_id=identifier + ":sandbox",
        template=options.template, primary_workspace=workspace,
        limits=SandboxLimits(cpus=options.cpus, memory_mib=options.memory_mib),
        network=SandboxNetwork(allow_hosts=options.allow_hosts, deny_hosts=options.deny_hosts),
    )
    summary = {"status": "running", "workspace": str(workspace), "model": runtime.build.model}
    phase = "sandbox_start"
    try:
        # This newly allocated random workspace has no other owner or stage job.
        # Keep the session exclusively held through the model call and verification.
        with sandbox_session(spec, state_dir=records / "control", options=controller) as execution:
            summary["sandbox_name"] = execution.name
            print(f"Sandbox: {execution.name}", flush=True)
            phase = "guest_user"
            user = execution.run(["id", "-un"], timeout_s=30, check=True)
            username = user.stdout_path.read_text(encoding="utf-8").strip()
            if username != "agent":
                raise RuntimeError(f"Guest user is {username!r}; configure runner exec with --user agent.")
            phase = "codex_version"
            version = execution.run([runtime.build.codex_bin, "--version"],
                env=runtime.build.env, timeout_s=30, check=True)
            summary["codex_version"] = version.stdout_path.read_text(encoding="utf-8").strip()
            print(f"Guest user: {username}; {summary['codex_version']}", flush=True)
            phase = "codex_call"
            result_path = run_codex(
                prompt=("Read smoke_input.json in your current working directory. "
                        "Use Python to compute a + b. Write smoke_output.json with exactly "
                        "two keys: sum (the integer result) and nonce (copied from the input). "
                        "Read the output file back to verify it, then return that same object "
                        "as your final JSON response. This local file task is the entire task."),
                schema_path=schema_path, workspace=workspace, run_dir=records / "agent",
                timeout_s=min(args.timeout_s, runtime.build.timeout_s),
                model=runtime.build.model, reasoning_effort="low",
                sandbox="workspace-write", web_search="disabled",
                network_access=runtime.build.network_access,
                profile=runtime.build.profile, codex_bin=runtime.build.codex_bin,
                env=runtime.build.env, skip_git_repo_check=True,
                output_validator=validate_result, execution=execution,
            )
            if not execution.quiescent:
                raise RuntimeError("Guest job cleanup is not confirmed; refusing file collection.")
            phase = "workspace_output"
            entry = read_workspace_file(workspace, "smoke_output.json")
            if entry.data is None:
                raise RuntimeError("The agent did not produce a regular output file.")
            validate_result(entry.data.decode("utf-8"))
            summary["result_path"] = str(result_path)
            phase = "sandbox_close"
        # sandbox_session.close confirms stopped state before returning.
        state = json.loads((records / "control/state.json").read_text(encoding="utf-8"))
        if state.get("status") != "stopped":
            raise RuntimeError("Sandbox did not reach confirmed stopped state.")
        summary["status"] = "passed"
    except BaseException as exc:
        summary.update(status="failed", phase=phase, error_type=type(exc).__name__)
        print(f"Failed during {phase}; evidence retained at {records}", file=sys.stderr, flush=True)
        print("Raw stdout/stderr and receipts: control/operations/", file=sys.stderr, flush=True)
        raise
    finally:
        (records / "result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("Passed: real Codex call, workspace file verified, JSON collected, sandbox stopped.")


if __name__ == "__main__":
    main()
