"""Read the YAML configuration for the local Harbor dataset exporter."""
from pathlib import Path

import yaml


def load_config(path: Path) -> dict:
    project = Path(__file__).resolve().parents[2]
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Expected a YAML mapping.")
    cfg = dict(raw)
    profile = cfg.get("verifier_apparmor_profile")
    if profile is not None and (not isinstance(profile, str) or not profile.strip()):
        raise ValueError("verifier_apparmor_profile must be a nonempty string or null.")
    # Older files used reasoning_effort exclusively for the private judge.
    if "reasoning_effort" in cfg:
        legacy = cfg.pop("reasoning_effort")
        if "judge_reasoning_effort" in cfg and cfg["judge_reasoning_effort"] != legacy:
            raise ValueError("Conflicting judge efforts; keep only judge_reasoning_effort.")
        cfg.setdefault("judge_reasoning_effort", legacy)
    common_efforts = ("minimal", "low", "medium", "high", "xhigh", "max")
    for key, allowed in (("rollout_reasoning_effort", (*common_efforts, "none")),
                         ("judge_reasoning_effort", (*common_efforts, "ultra"))):
        if cfg.get(key) is not None and cfg[key] not in allowed:
            raise ValueError(f"{key} must be one of {allowed} or null.")
    for key in ("output_root", "taskspaces_root"):
        if key in cfg:
            cfg[key] = (project / Path(cfg[key]).expanduser()).resolve()
    if ("manifests" in cfg) == ("taskspaces_root" in cfg):
        raise ValueError("Choose either taskspaces_root or manifests.")
    if "manifests" in cfg:
        if not isinstance(cfg["manifests"], list):
            raise ValueError("manifests must be a list of construction manifests.")
        cfg["manifests"] = [(project / Path(p).expanduser()).resolve() for p in cfg["manifests"]]
    else:
        cfg["manifests"] = sorted(cfg["taskspaces_root"].glob("*/*/construction_manifest.json"))
    if not cfg["manifests"]:
        raise ValueError("No Stage 6 construction manifests found.")
    cfg.setdefault("output_root", project / "runs/harbor_export")
    return cfg
