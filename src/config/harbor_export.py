"""Read the YAML configuration for the local Harbor dataset exporter."""
from pathlib import Path

import yaml


def load_config(path: Path) -> dict:
    project = Path(__file__).resolve().parents[2]
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Expected a YAML mapping.")
    cfg = dict(raw)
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
