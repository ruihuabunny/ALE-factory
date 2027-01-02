from pathlib import Path

from ...config.config_loader import load_license_gate_config
from .connect_repo_manifest import connect_repo_manifest


def collect_prepared(config_path: str | Path, manifest_path: str | Path, *, workflow_ids: list[str]):
    policy, runtime_config = load_license_gate_config(config_path)
    return policy, runtime_config, connect_repo_manifest(manifest_path, workflow_ids=workflow_ids)


def collect(config_path: str | Path, manifest_path: str | Path, *, workflow_ids: list[str]):
    """Preserve the original full-manifest return value for standalone consumers."""
    policy, runtime_config, prepared = collect_prepared(config_path, manifest_path, workflow_ids=workflow_ids)
    return policy, runtime_config, prepared.license_info, prepared.manifest
