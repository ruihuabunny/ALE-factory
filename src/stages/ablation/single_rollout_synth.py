"""Run one A or B synthesis attempt and prepare its Stage 7 export handoff."""
import os
from pathlib import Path

import yaml

from ...agents.ablation import run_single_rollout_synth
from ...agents.task_construction import ReasoningEffort, WebSearch
from ...config.baseline_options import positive_timeout
from ...config.config_loader import read_config_mapping
from ...config.sandbox_options import BaselineSandboxOptions
from ...contracts.models.ablation.single_rollout_synth import SingleRolloutSynthResult
from ...runtime.codex_runner import CodexRunControl
from ...sandbox.resources import (
    SandboxLimits, SandboxMount, SandboxNetwork, SandboxSpec, canonical_path, paths_overlap,
)
from ...sandbox.runner import sandbox_session
from ..task_construction.eval.eval_construction import _write_json, _write_text
from .materials import guest_inputs, identifier, prepare
from .taskspace import construct


PROJECT = Path(__file__).resolve().parents[3]


def _output_root(parent: Path, name: str) -> Path:
    root = parent / name
    legacy = parent / name.replace("-", "_")
    if legacy.is_symlink():
        if legacy.resolve(strict=True) != root:
            raise ValueError(f"Expected ablation alias {legacy} to point to {root}")
    elif legacy.exists():
        if (root.exists() or root.is_symlink()) and root.resolve(strict=True) != legacy:
            raise ValueError(f"Two different ablation roots exist: {root} and {legacy}")
        root = legacy
    if root.exists() and not root.is_dir():
        raise NotADirectoryError(root)
    return root


def ablation_paths(target: str, input_id: str, *, project_root: Path = PROJECT,
                   workspace_parent: Path | None = None) -> tuple[Path, Path, Path, Path]:
    """Plan the physical log, attempt, taskspace and export paths without reserving them."""
    identifier(target)
    identifier(input_id)
    if workspace_parent is None and input_id.startswith(f"{target}-B-"):
        if root := os.environ.get("ALE_ABLATION_B_ROOT"):
            workspace_parent = Path(root).expanduser()
    project = project_root.resolve()
    parent = (project / workspace_parent if workspace_parent is not None else
              project.parent / "paper2ale-anon-workspaces").resolve()
    call = project / "runs" / "ablation" / target / input_id
    attempt = _output_root(parent, "workspaces-ablation") / target / input_id
    task = _output_root(parent, "taskspaces-ablation") / target / input_id
    exports = _output_root(parent, "harbor-exports-ablation")
    # Detect linked components even before a new attempt's mount directories exist.
    for path in (call, attempt / "work", attempt / "public", task, exports):
        canonical_path(path, "ablation path", must_exist=False)
    roots = (call, attempt, task, exports)
    if any(paths_overlap(path, other) for i, path in enumerate(roots) for other in roots[:i]):
        raise ValueError("Runtime logs, workspace, taskspace and Harbor exports must be disjoint")
    return roots


def publish_completed_task(call: Path, task: Path, *, result: SingleRolloutSynthResult, target: str,
                           work: Path, frozen: Path, guest_root: Path, limits: SandboxLimits,
                           exports: Path, export_config: dict) -> dict:
    """Construct a fresh taskspace from a completed result and commit its export handoff."""
    if result.status != "completed" or result.input_id != task.name:
        raise ValueError("Task publication requires a completed result matching the task ID")
    construction = construct(task, result=result, work=work, frozen=frozen, guest_root=guest_root,
                             target=target, limits=limits)
    name = f"{target}--{result.input_id}"
    extras = export_config.get("reference_extras", {}).get(name, [])
    selected = [item.path for item in result.private_reference_files]
    manifest = task / "construction_manifest.json"
    config = dict(export_config)
    config.pop("taskspaces_root", None)
    config.update(manifests=[str(manifest)], output_root=str(exports),
                  reference_extras={name: list(dict.fromkeys([*selected, *extras]))})
    export_path = call / "harbor_export.yaml"
    _write_text(export_path, yaml.safe_dump(config, allow_unicode=True, sort_keys=False))
    _write_json(manifest, construction)
    return dict(status="constructed", manifest=str(manifest), harbor_config=str(export_path))


def run_single_rollout_stage(
    config: dict, *, arm: str, input_id: str, sandbox: BaselineSandboxOptions,
    timeout_s: float, model: str, reasoning_effort: ReasoningEffort, network_access: bool,
    web_search: WebSearch = "disabled", run_control: CodexRunControl | None = None,
    project_root: Path = PROJECT, workspace_parent: Path | None = None,
    harbor_config: Path = Path("configs/_shared/harbor_export.yaml"),
) -> Path:
    """Use one fresh sandbox and one model call. Return the host run.json path.

    config supplies the four scientific fields accepted by render_synthesis_prompt.
    arm is A or B. The caller owns best-of-K selection and each invocation ID.
    The output Harbor YAML selects this construction manifest only.
    """
    if arm not in ("A", "B"):
        raise ValueError("arm must be A or B")
    target = config["target_experiment"]["target_id"]
    positive_timeout(timeout_s, "timeout_s")
    project = project_root.resolve()
    roots = ablation_paths(target, input_id, project_root=project, workspace_parent=workspace_parent)
    call, attempt, task, exports = roots
    work, frozen = attempt / "work", attempt / "public"

    # Exclusive creation reserves the attempt across competing A/B invocations.
    call.mkdir(parents=True, exist_ok=False)
    record = call / "run.json"
    state = dict(arm=arm, input_id=input_id, target_id=target, workspace=str(work),
                 taskspace=str(task), harbor_output_root=str(exports), status="preparing",
                 timeout_s=timeout_s, model=model, reasoning_effort=reasoning_effort,
                 web_search=web_search, network_access=network_access)
    _write_json(record, state)
    try:
        attempt.mkdir(parents=True, exist_ok=False)
        if task.exists() or task.is_symlink():
            raise FileExistsError(task)
        # Reserve the destination; export discovery only sees a committed manifest.
        task.mkdir(parents=True, exist_ok=False)
        export_cfg = read_config_mapping(project / harbor_config)
        _write_json(call / "input.json", config)
        payload, pins = prepare(config, project=project, frozen=frozen, work=work,
                                private_roots=roots, git_timeout_s=sandbox.git_timeout_s)
        spec = SandboxSpec(
            workspace_id=input_id, environment_id=f"ablation-{arm}", template=sandbox.template,
            primary_workspace=work, mounts=(SandboxMount(host_path=frozen, mode="ro"),),
            limits=SandboxLimits(cpus=sandbox.cpus, memory_mib=sandbox.memory_mib),
            network=SandboxNetwork(allow_hosts=sandbox.allow_hosts, deny_hosts=sandbox.deny_hosts))
        options = sandbox.controller()
        state.update(status="synthesizing", source_binding=pins, sandbox=spec.manifest(options.paths))
        _write_json(record, state)
        with sandbox_session(spec, state_dir=call / "sandbox", options=options) as session:
            guest_root = Path(session.guest_path(frozen))
            inputs = guest_inputs(payload, session, frozen)
            inputs["execution_context"]["budget"] += (
                f"\nResources allocated for this run: {sandbox.cpus} logical CPUs, {sandbox.memory_mib} MiB RAM, "
                f"Codex timeout {timeout_s:g} s."
            )
            result = run_single_rollout_synth(
                inputs, work, call / "agent", timeout_s, input_id=input_id, execution=session,
                model=model, reasoning_effort=reasoning_effort, network_access=network_access,
                web_search=web_search, run_control=run_control)
            _write_json(call / "agent_result.json", result.model_dump(mode="json"))
        # Host reads the writable mount only after successful sandbox shutdown.
        if result.input_id != input_id:
            raise ValueError("Agent result input_id differs from the stage invocation")
        state.update(agent_status=result.status, status=result.status)
        if result.status == "completed":
            state.update(publish_completed_task(
                call, task, result=result, target=target, work=work, frozen=frozen,
                guest_root=guest_root, limits=spec.limits, exports=exports, export_config=export_cfg))
        _write_json(record, state)
        return record
    except BaseException as exc:
        state.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        _write_json(record, state)
        raise
