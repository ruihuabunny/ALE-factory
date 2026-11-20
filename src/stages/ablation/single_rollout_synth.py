"""Run one A or B synthesis attempt and prepare its Stage 7 export handoff."""
from pathlib import Path

import yaml

from ...agents.ablation import run_single_rollout_synth
from ...agents.task_construction import ReasoningEffort, WebSearch
from ...config.baseline_options import positive_timeout
from ...config.config_loader import read_config_mapping
from ...config.sandbox_options import BaselineSandboxOptions
from ...runtime.codex_runner import CodexRunControl
from ...sandbox.resources import SandboxLimits, SandboxMount, SandboxNetwork, SandboxSpec, paths_overlap
from ...sandbox.runner import sandbox_session
from ..task_construction.eval.eval_construction import _write_json, _write_text
from .materials import guest_inputs, identifier, prepare
from .taskspace import construct


PROJECT = Path(__file__).resolve().parents[3]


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
    identifier(input_id)
    target = identifier(config["target_experiment"]["target_id"])
    positive_timeout(timeout_s, "timeout_s")
    project = project_root.resolve()
    parent = (project / workspace_parent if workspace_parent is not None else
              project.parent / "ALE-factory-workspaces").resolve()
    call = project / "runs" / "ablation" / target / input_id
    attempt = parent / "workspaces_ablation" / target / input_id
    work, frozen = attempt / "work", attempt / "public"
    task = parent / "taskspaces_ablation" / target / input_id
    exports = parent / "harbor_exports_ablation"
    roots = [call, attempt, task, exports]
    if any(paths_overlap(path, other) for i, path in enumerate(roots) for other in roots[:i]):
        raise ValueError("Runtime logs, workspace, taskspace and Harbor exports must be disjoint")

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
        export_cfg.pop("taskspaces_root", None)
        manifest = task / "construction_manifest.json"
        export_cfg.update(manifests=[str(manifest)], output_root=str(exports))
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
                f"\n本次实际分配：{sandbox.cpus} logical CPUs, {sandbox.memory_mib} MiB RAM, "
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
            construction = construct(task, result=result, work=work, frozen=frozen,
                                     guest_root=guest_root, target=target, limits=spec.limits)
            name = f"{target}--{input_id}"
            extras = export_cfg.get("reference_extras", {}).get(name, [])
            selected = [item.path for item in result.private_reference_files]
            export_cfg["reference_extras"] = {name: list(dict.fromkeys([*selected, *extras]))}
            export_path = call / "harbor_export.yaml"
            _write_text(export_path, yaml.safe_dump(export_cfg, allow_unicode=True, sort_keys=False))
            _write_json(manifest, construction)
            state.update(status="constructed", manifest=str(manifest), harbor_config=str(export_path))
        _write_json(record, state)
        return record
    except BaseException as exc:
        state.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        _write_json(record, state)
        raise
