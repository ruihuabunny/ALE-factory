"""Read stage configuration files and resolve reproducibility runtime settings.

File loading and explicit caller/CLI overrides live here. Runtime resolvers also
serve programmatic stage/batch callers without reading a configuration file.
This module does not prepare materials, dispatch agents or construct validators.
"""

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, fields
import json
import math
from pathlib import Path
from typing import Any, get_args

import yaml

from ..agents.reproducibility_analysis import DEFAULT_AGENT_REASONING_EFFORT, ReasoningEffort
from ..contracts.models.repo_discovery import DiscoverySpec
from ..contracts.models.license_gate.common import LicenseGatePolicy
from ..contracts.models.quality_suitability_triage.triage import TriagePolicy
from ..contracts.models.quality_suitability_triage.suitability_policy import ExecutionConstraints
from ..contracts.validation.reproducibility_analysis.common import validate_identifier
from .sandbox_options import BaselineSandboxOptions
from .baseline_options import (
    BaselineAgentOptions, BaselineRunOptions, EnvironmentAgentOptions, WORKER_ACTIONS,
)
from ..agents.env_building_and_baseline_reproduction import ReasoningEffort as BaselineReasoningEffort


_PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPRODUCIBILITY_REASONING_EFFORTS: tuple[str, ...] = get_args(ReasoningEffort)
REPRODUCIBILITY_RUNTIME_DEFAULTS = {
    "output_root": "runs/reproducibility_analysis", "workspace": None,
    "model": "gpt-6-astra", "reasoning_effort": "max", "web_search": "disabled",
    "agent_reasoning_effort": dict(DEFAULT_AGENT_REASONING_EFFORT),
    "timeout_s": 1800, "max_seconds": 14400,
    "max_calls": 24, "max_rounds": 12, "max_attempts": 2,
    "max_no_progress": 3, "max_repeated_task": 2, "max_codex_processes": 1,
}

def read_yaml(config_path: str | Path) -> dict[str, Any]:
    '''
    read yaml configs and return the dictionary
    '''
    config_text = Path(config_path).read_text(encoding="utf-8")

    raw_config = yaml.safe_load(config_text)

    if not isinstance(raw_config, dict):
        raise ValueError(
            f"The configuration file's top level must be a mapping: {config_path}"
        )
    return raw_config

def load_repo_discovery_config(
    config_path: str | Path,
) -> tuple[DiscoverySpec, dict[str, Any]]:
    """Read YAML and return discovery and runtime configurations separately."""

    raw_config = read_yaml(config_path)

    # Extract runtime configuration and remove it from discovery configuration.
    # Use an empty dictionary when YAML has no runtime.
    runtime_config = raw_config.pop("runtime", {})

    if not isinstance(runtime_config, dict):
        raise ValueError(
            f"runtime must be a mapping: {config_path}"
        )

    # Pass all remaining fields to DiscoverySpec for validation.
    spec = DiscoverySpec.model_validate(raw_config)

    return spec, runtime_config


def load_discovery_spec(
    config_path: str | Path,
) -> DiscoverySpec:
    """Return only the discovery configuration, preserving the existing calling convention."""

    spec, _ = load_repo_discovery_config(config_path)
    return spec


def load_license_gate_config(
    config_path: str | Path,
) -> tuple[LicenseGatePolicy, dict[str, Any]]:
    raw_config = read_yaml(config_path)
    runtime_config = raw_config.pop("runtime", {})

    if not isinstance(runtime_config, dict):
        raise ValueError("runtime must be a mapping")

    policy = LicenseGatePolicy.model_validate(raw_config)
    return policy, runtime_config


def read_config_mapping(config_path: str | Path) -> dict[str, Any]:
    """Read a nonempty JSON/YAML mapping for triage configuration, budgets, and local PDF indices.

    Preserve existing read_yaml and other stages' reading behavior; do not read arbitrary file extensions.
    """
    path = Path(config_path)
    if path.suffix.lower() == ".json":
        raw_config = json.loads(path.read_text(encoding="utf-8"))
    elif path.suffix.lower() in {".yaml", ".yml"}:
        raw_config = read_yaml(path)
    else:
        raise ValueError(f"Expected a .json, .yaml or .yml file: {path}")
    if not isinstance(raw_config, dict) or not raw_config:
        raise ValueError(f"Expected a non-empty configuration mapping: {path}")
    return raw_config


def load_integration_config(
    config_path: str | Path, *, required_stages: Sequence[str],
    project_root: str | Path = _PROJECT_ROOT,
) -> dict[str, Any]:
    """Load the integration entry points and manual-check options, without IO jobs.

    Stage policies/runtime remain in their own YAML files. All relative paths
    use project_root, including paths inside a config stored outside the repo.
    Extra stage entries are allowed for later integration runners; this loader
    neither imports nor executes them. Each caller names its required stages.
    Stage file existence/content is checked only when the caller selects it,
    so an explicit CLI config path can replace an unavailable default file.
    """
    root = Path(project_root).expanduser().resolve()
    source = _reproducibility_path(config_path, root)
    raw = read_config_mapping(source)
    if unknown := set(raw) - {"schema_version", "stages", "manual_check", "reuse"}:
        raise ValueError(f"Unknown integration configuration keys: {sorted(unknown, key=str)}")
    if raw.get("schema_version") != "0.1":
        raise ValueError("Integration configuration requires schema_version: '0.1'.")
    if isinstance(required_stages, (str, bytes)) or not isinstance(required_stages, Sequence):
        raise TypeError("required_stages must be a sequence of stage names.")
    if any(not isinstance(name, str) or not name.strip() for name in required_stages):
        raise ValueError("required_stages must contain nonempty strings.")

    def local(value: Any, label: str) -> Path:
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            raise ValueError(f"{label} must be a nonempty, trimmed path string.")
        return _reproducibility_path(value, root)

    declarations = raw.get("stages")
    if not isinstance(declarations, dict) or not declarations:
        raise ValueError("Integration configuration requires a nonempty stages mapping.")
    if missing := set(required_stages) - set(declarations):
        raise ValueError(f"Missing integration stages: {sorted(missing)}")
    stages = {}
    for name, declaration in declarations.items():
        if not isinstance(name, str) or not name or name != name.strip():
            raise ValueError("Stage names must be nonempty, trimmed strings.")
        if not isinstance(declaration, dict) or set(declaration) != {"config"}:
            raise ValueError(f"stages.{name} must contain exactly one config path.")
        stages[name] = {"config": local(declaration["config"], f"stages.{name}.config")}

    defaults: dict[str, Any] = dict(
        output_root="runs/integration", max_candidates=None,
        max_job_workers=None, max_codex_processes=None,
        workspaces_dir="../paper2ale-anon-workspaces/workspaces", fork_organization=None,
        source_repo_only=False, baseline_bindings=None,
    )
    options = raw.get("manual_check", {})
    if not isinstance(options, dict) or set(options) - set(defaults):
        raise ValueError(f"manual_check accepts only: {sorted(defaults)}")
    options = {**defaults, **deepcopy(options)}
    for name in ("max_candidates", "max_job_workers", "max_codex_processes"):
        value = options[name]
        if value is not None and (type(value) is not int or value < 1):
            raise ValueError(f"manual_check.{name} must be a positive integer or null.")
    for name in ("output_root", "workspaces_dir"):
        options[name] = local(options[name], "manual_check." + name)
    if options["baseline_bindings"] is not None:
        options["baseline_bindings"] = local(options["baseline_bindings"], "manual_check.baseline_bindings")
    if type(options["source_repo_only"]) is not bool:
        raise ValueError("manual_check.source_repo_only must be a boolean.")
    if options["source_repo_only"] and options["baseline_bindings"] is not None:
        raise ValueError("Choose source_repo_only or baseline_bindings, not both.")
    organization = options["fork_organization"]
    if organization is not None and (not isinstance(organization, str)
            or not organization.strip() or organization != organization.strip()):
        raise ValueError("manual_check.fork_organization must be nonempty text or null.")

    reuse_names = ("first_three_check", "discovery_run", "license_batch", "triage_batch", "analysis_batch")
    reuse = raw.get("reuse", {})
    if not isinstance(reuse, dict) or set(reuse) - set(reuse_names):
        raise ValueError(f"reuse accepts only: {list(reuse_names)}")
    reuse = {name: None if reuse.get(name) is None else local(reuse[name], "reuse." + name)
             for name in reuse_names}
    return dict(schema_version="0.1", config_path=source, stages=stages,
                manual_check=options, reuse=reuse)


def load_quality_suitability_triage_config(
    config_path: str | Path,
) -> tuple[TriagePolicy, dict[str, Any]]:
    """Return triage policy and runtime separately; the top-level format follows existing stages."""
    raw_config = read_config_mapping(config_path)
    runtime_config = raw_config.pop("runtime", {})
    if not isinstance(runtime_config, dict):
        raise ValueError(f"runtime must be a mapping: {config_path}")
    policy = TriagePolicy.model_validate(raw_config)
    return policy, runtime_config


def load_budget_profile(
    config_path: str | Path,
    *,
    expected_ref: str,
) -> dict[str, Any]:
    """Read one fixed budget and verify profile_ref exactly matches the reference in the policy.

    config_path identifies one profile; do not guess a selection from multi-profile files or supply default limits.
    The stage's budget_resolver handles limits, units, and scope; evaluator is not imported here.
    The stage defers this function via callback; the license-reject skip path does not read the budget.
    """
    if not isinstance(expected_ref, str) or not expected_ref.strip():
        raise ValueError("expected_ref must be a non-empty budget reference.")
    profile = read_config_mapping(config_path)
    if profile.get("profile_ref") != expected_ref:
        raise ValueError(
            f"Budget profile_ref must match policy.budget_profile_ref={expected_ref!r}: {config_path}"
        )
    return profile


def _reproducibility_path(value: str | Path, project_root: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else project_root / path).resolve()


def resolve_reproducibility_runtime(
    config: Mapping[str, Any] | None = None,
    *,
    project_root: str | Path = _PROJECT_ROOT,
) -> dict[str, Any]:
    """Resolve/validate one workflow's runtime without loading a config file.

    Missing agent efforts use adapter defaults. An explicit per-agent None
    selects the global reasoning_effort fallback; a global None is forwarded to
    Codex unchanged. Results own their role map and can be normalized repeatedly.
    """
    if config is not None and not isinstance(config, Mapping):
        raise TypeError("runtime_config must be a mapping.")
    settings = {**REPRODUCIBILITY_RUNTIME_DEFAULTS, **(config or {})}
    if unknown := set(settings) - set(REPRODUCIBILITY_RUNTIME_DEFAULTS):
        raise ValueError(f"Unknown runtime keys: {sorted(unknown, key=str)}")
    for name in ("max_calls", "max_rounds", "max_attempts", "max_no_progress", "max_repeated_task", "max_codex_processes"):
        value = settings[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise ValueError(f"{name} must be a positive integer.")
    for name in ("timeout_s", "max_seconds"):
        value = settings[name]
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} must be finite and positive.")
    if settings["model"] is not None:
        validate_identifier(settings["model"], "model")
    valid_efforts = (None, *REPRODUCIBILITY_REASONING_EFFORTS)
    if settings["reasoning_effort"] not in valid_efforts:
        raise ValueError("Invalid reasoning_effort.")
    agent_efforts = settings["agent_reasoning_effort"]
    if not isinstance(agent_efforts, Mapping):
        raise TypeError("agent_reasoning_effort must be a mapping.")
    if unknown := set(agent_efforts) - set(DEFAULT_AGENT_REASONING_EFFORT):
        raise ValueError(f"Unknown agent_reasoning_effort keys: {sorted(unknown, key=str)}")
    for action, effort in agent_efforts.items():
        if effort not in valid_efforts:
            raise ValueError(f"Invalid agent_reasoning_effort for {action!r}.")
    settings["agent_reasoning_effort"] = {**DEFAULT_AGENT_REASONING_EFFORT, **agent_efforts}
    if settings["web_search"] not in ("disabled", "cached", "live"):
        raise ValueError("Invalid web_search.")
    root = Path(project_root).expanduser().resolve()
    for name in ("workspace", "output_root"):
        value = settings[name] if settings[name] is not None else root
        settings[name] = _reproducibility_path(value, root)
    if not settings["workspace"].is_dir():
        raise NotADirectoryError(settings["workspace"])
    return settings


def resolve_reproducibility_batch_runtime(
    config: Mapping[str, Any] | None = None,
    *,
    project_root: str | Path = _PROJECT_ROOT,
) -> tuple[dict[str, Any], int]:
    """Return single-workflow runtime plus the batch-only worker count."""
    if config is not None and not isinstance(config, Mapping):
        raise TypeError("runtime_config must be a mapping.")
    settings = dict(config or {})
    workers = settings.pop("max_job_workers", 4)
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError("max_job_workers must be a positive integer.")
    settings.setdefault("max_codex_processes", 4)
    return resolve_reproducibility_runtime(settings, project_root=project_root), workers


def load_reproducibility_analysis_config(
    config_path: str | Path,
    *,
    runtime_overrides: Mapping[str, Any] | None = None,
    validators_factory: str | None = None,
    require_inputs: bool = True,
    project_root: str | Path = _PROJECT_ROOT,
) -> dict[str, Any]:
    """Read JSON/YAML, merge explicit overrides and resolve input declarations.

    All relative paths, including config_path, are rooted at project_root, not
    the config file's directory. Only the configuration file is read here;
    collection later reads triage reports, budgets and material indexes.

    runtime_overrides contains only explicitly supplied options. Per-agent
    overrides merge by role, preserving other YAML entries. None is a meaningful
    explicit override and is never discarded here. validators_factory is only
    checked as a reference; batch owns importing and constructing the factory.

    Integration callers supply their own collected inputs. With require_inputs
    false, the independent-run inputs declaration is ignored completely and the
    returned inputs is empty; runtime, budget and factory are still resolved.
    The standalone batch keeps the default strict nonempty-input behaviour.
    """
    root = Path(project_root).expanduser().resolve()
    config = read_config_mapping(_reproducibility_path(config_path, root))
    if unknown := set(config) - {"inputs", "budget_path", "runtime", "validators_factory"}:
        raise ValueError(f"Unknown batch configuration keys: {sorted(unknown, key=str)}")
    raw_runtime = config.get("runtime", {})
    if not isinstance(raw_runtime, Mapping):
        raise TypeError("runtime must be a mapping.")
    if runtime_overrides is not None and not isinstance(runtime_overrides, Mapping):
        raise TypeError("runtime_overrides must be a mapping.")
    runtime = dict(raw_runtime)
    for key, value in (runtime_overrides or {}).items():
        if key == "agent_reasoning_effort":
            original = runtime.get(key, {})
            if not isinstance(original, Mapping) or not isinstance(value, Mapping):
                raise TypeError("agent_reasoning_effort must be a mapping.")
            runtime[key] = {**original, **value}
        else:
            runtime[key] = value
    runtime, workers = resolve_reproducibility_batch_runtime(runtime, project_root=root)
    factory = validators_factory if validators_factory is not None else config.get("validators_factory")
    if factory is not None and (
        not isinstance(factory, str) or factory.count(":") != 1
        or any(not part or part != part.strip() for part in factory.split(":"))
    ):
        raise ValueError("validators_factory must be 'module:factory'.")

    if type(require_inputs) is not bool:
        raise TypeError("require_inputs must be a boolean.")
    raw_inputs = config.get("inputs") if require_inputs else []
    if not isinstance(raw_inputs, list) or (require_inputs and not raw_inputs):
        raise ValueError("Configuration requires a non-empty inputs list.")
    allowed = {"triage_report_path", "input_id", "selected_source_sequence_ids", "budget_path",
               "paper_materials_path", "execution_constraints", "analysis_instructions"}
    required = {"triage_report_path", "input_id", "selected_source_sequence_ids"}
    inputs = []
    for index, raw in enumerate(raw_inputs):
        if not isinstance(raw, dict) or set(raw) - allowed:
            raise ValueError(f"inputs[{index}] must be a collection mapping with known keys: {sorted(allowed)}")
        if missing := required - set(raw):
            raise ValueError(f"inputs[{index}] is missing {sorted(missing)}")
        options = deepcopy(raw)
        options.setdefault("budget_path", config.get("budget_path"))
        if options["budget_path"] is None:
            raise ValueError(f"inputs[{index}] requires budget_path, locally or at configuration top level.")
        for name in ("triage_report_path", "budget_path", "paper_materials_path"):
            if options.get(name) is not None:
                options[name] = _reproducibility_path(options[name], root)
        if options.get("execution_constraints") is not None:
            options["execution_constraints"] = ExecutionConstraints.model_validate(options["execution_constraints"])
        inputs.append(options)

    resolved = {**config, "inputs": inputs, "runtime": {**runtime, "max_job_workers": workers},
                "validators_factory": factory}
    if resolved.get("budget_path") is not None:
        resolved["budget_path"] = _reproducibility_path(resolved["budget_path"], root)
    return resolved


def _baseline_agent_config(value: Any, *, environment: bool, label: str) -> Any:
    model = EnvironmentAgentOptions if environment else BaselineAgentOptions
    if isinstance(value, model):
        return deepcopy(value)
    if not isinstance(value, Mapping):
        raise TypeError(f"{label} must be a role options mapping or {model.__name__}.")
    if unknown := set(value) - {field.name for field in fields(model)}:
        raise ValueError(f"Unknown {label} options: {sorted(unknown, key=str)}")
    return model(**deepcopy(dict(value)))


def _validate_baseline_options(options: BaselineRunOptions) -> None:
    if type(options.max_codex_per_workflow) is not int or options.max_codex_per_workflow != 1:
        raise ValueError("max_codex_per_workflow must be 1; workflow attempts run serially.")
    if options.sandbox is not None and not isinstance(options.sandbox, BaselineSandboxOptions):
        raise TypeError("sandbox must be BaselineSandboxOptions or None.")
    for name in ("total_timeout_s", "capture_timeout_s", "fork_wait_timeout_s", "clone_timeout_s",
                 "finalise_reserve_s", "lock_timeout_s"):
        value = getattr(options, name)
        allow_zero = name in {"finalise_reserve_s", "lock_timeout_s"}
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or value < 0 or (not allow_zero and value == 0)):
            raise ValueError(f"Invalid {name}: expected a finite {'nonnegative' if allow_zero else 'positive'} number.")
    if options.finalise_reserve_s >= options.total_timeout_s:
        raise ValueError("The finalisation reserve must be smaller than the total allocation.")
    for name in ("attempt_limit", "router_call_limit", "max_finalise_calls", "no_progress_limit",
                 "repeated_attempt_limit", "max_total_tokens"):
        value = getattr(options, name)
        if value is None and name in {"no_progress_limit", "repeated_attempt_limit", "max_total_tokens"}:
            continue
        if type(value) is not int or value < (0 if name == "max_finalise_calls" else 1):
            raise ValueError(f"Invalid {name}.")
    if not isinstance(options.workers, Mapping) or set(options.workers) != set(WORKER_ACTIONS):
        raise ValueError("workers must explicitly configure all four baseline actions.")
    roles = dict(inspection=options.inspection, build=options.build, router=options.router,
                 finalise=options.finalise, **options.workers)
    for name, agent in roles.items():
        model = EnvironmentAgentOptions if name in {"inspection", "build"} else BaselineAgentOptions
        if not isinstance(agent, model):
            raise TypeError(f"{name} must use {model.__name__}.")
        if (isinstance(agent.timeout_s, bool) or not isinstance(agent.timeout_s, (int, float))
                or not math.isfinite(agent.timeout_s) or agent.timeout_s <= 0):
            raise ValueError(f"{name}.timeout_s must be finite and positive.")
        if agent.reasoning_effort not in (None, *get_args(BaselineReasoningEffort)):
            raise ValueError(f"Invalid {name}.reasoning_effort.")
        if agent.web_search not in {"disabled", "cached", "live"}:
            raise ValueError(f"Invalid {name}.web_search.")
        if not isinstance(agent.network_access, bool):
            raise ValueError(f"{name}.network_access must be a boolean.")
        if name in {"inspection", "router", "finalise"} and agent.network_access:
            raise ValueError(f"{name}.network_access must be false (read-only sandbox).")
        for field in ("model", "profile", "codex_bin"):
            value = getattr(agent, field)
            if value is None and field != "codex_bin":
                continue
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name}.{field} must be nonempty text.")
        if agent.env is not None and (not isinstance(agent.env, Mapping)
                or any(not isinstance(key, str) or not isinstance(value, str) for key, value in agent.env.items())):
            raise ValueError(f"{name}.env must map strings to strings.")
    if options.finalise.web_search != "disabled":
        raise ValueError("Finalisation uses the existing read-only, no-search stage wrapper.")
    if not isinstance(options.required_extra_paths, (list, tuple)) or any(
            not isinstance(value, str) or not value or Path(value).is_absolute() or ".." in Path(value).parts
            for value in options.required_extra_paths):
        raise ValueError("required_extra_paths must contain nonempty workspace-relative paths without '..'.")


def resolve_baseline_runtime(config: BaselineRunOptions | Mapping[str, Any]) -> BaselineRunOptions:
    """Resolve one workflow allocation without filesystem or stage side effects.

    All required budgets and all four worker roles remain explicit. Unknown keys
    fail early; configured None values are retained. No inherited scientific
    execution constraint is converted into a new runtime allocation here.
    """
    if isinstance(config, BaselineRunOptions):
        options = deepcopy(config)
    else:
        if not isinstance(config, Mapping):
            raise TypeError("baseline runtime must be a mapping or BaselineRunOptions.")
        raw = deepcopy(dict(config))
        if unknown := set(raw) - {field.name for field in fields(BaselineRunOptions)}:
            raise ValueError(f"Unknown baseline runtime keys: {sorted(unknown, key=str)}")
        for role in ("inspection", "build", "router", "finalise"):
            raw[role] = _baseline_agent_config(raw.get(role), environment=role in {"inspection", "build"}, label=role)
        workers = raw.get("workers")
        if not isinstance(workers, Mapping) or set(workers) != set(WORKER_ACTIONS):
            raise ValueError("workers must explicitly configure all four baseline actions.")
        raw["workers"] = {role: _baseline_agent_config(value, environment=False, label=f"workers.{role}")
                          for role, value in workers.items()}
        if "required_extra_paths" in raw:
            paths = raw["required_extra_paths"]
            if not isinstance(paths, (list, tuple)):
                raise ValueError("required_extra_paths must be a list/tuple of workspace-relative paths.")
            raw["required_extra_paths"] = tuple(paths)
        if raw.get("sandbox") is not None:
            if not isinstance(raw["sandbox"], Mapping):
                raise TypeError("sandbox must be a mapping or null.")
            raw["sandbox"] = BaselineSandboxOptions(**raw["sandbox"])
        options = BaselineRunOptions(**raw)
    _validate_baseline_options(options)
    return options


def load_baseline_reproduction_config(
    config_path: str | Path, *, runtime_overrides: Mapping[str, Any] | None = None,
    project_root: str | Path = _PROJECT_ROOT,
) -> BaselineRunOptions:
    """Read {runtime: ...} JSON/YAML; merge only explicitly supplied overrides.

    Relative config paths use project_root, matching existing loaders. Overrides
    merge per role (and per worker action) without deleting other role settings;
    explicit None is meaningful. Callers still supply prepared inputs, repo
    requests, authorised document readers, clients and fresh run paths to stage.
    """
    root = Path(project_root).expanduser().resolve()
    config = read_config_mapping(_reproducibility_path(config_path, root))
    if set(config) != {"runtime"} or not isinstance(config["runtime"], Mapping):
        raise ValueError("Baseline configuration must contain only a runtime mapping.")
    if runtime_overrides is not None and not isinstance(runtime_overrides, Mapping):
        raise TypeError("runtime_overrides must be a mapping.")
    runtime = deepcopy(dict(config["runtime"]))
    for key, value in (runtime_overrides or {}).items():
        if key in {"inspection", "build", "router", "finalise", "workers", "sandbox"} and isinstance(value, Mapping):
            original = runtime.get(key, {})
            if not isinstance(original, Mapping):
                raise TypeError(f"runtime.{key} must be a mapping before applying role overrides.")
            merged = {**deepcopy(dict(original)), **deepcopy(dict(value))}
            if key == "workers":
                for role, settings in value.items():
                    prior = original.get(role, {})
                    if not isinstance(settings, Mapping) or not isinstance(prior, Mapping):
                        raise TypeError("Worker role overrides must be mappings.")
                    merged[role] = {**deepcopy(dict(prior)), **deepcopy(dict(settings))}
            runtime[key] = merged
        else:
            runtime[key] = deepcopy(value)
    return resolve_baseline_runtime(runtime)


def baseline_runtime_snapshot(options: BaselineRunOptions) -> dict[str, Any]:
    """JSON-ready resolved options for audit records; omit environment secrets."""
    def settings(value: BaselineAgentOptions | EnvironmentAgentOptions, role: str) -> dict[str, Any]:
        arguments = value.arguments(role, value.timeout_s) if isinstance(value, BaselineAgentOptions) else value.arguments(role)
        return {key: item for key, item in arguments.items() if key != "env"}
    values = {field.name: getattr(options, field.name) for field in fields(BaselineRunOptions)
              if field.name not in {"inspection", "build", "router", "workers", "finalise"}}
    values["required_extra_paths"] = list(options.required_extra_paths)
    values["sandbox"] = None if options.sandbox is None else asdict(options.sandbox)
    values["agents"] = dict(inspection=settings(options.inspection, "inspect_environment"),
        build=settings(options.build, "build_environment"), router=settings(options.router, "route"),
        workers={role: settings(value, role) for role, value in options.workers.items()},
        finalise=settings(options.finalise, "finalise"))
    return values
