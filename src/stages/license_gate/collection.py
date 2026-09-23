from .connect_repo_manifest import connect_repo_manifest, PreparedLicenseInput
from pathlib import Path
from ...config.config_loader import load_license_gate_config





def collect(config_path: str | Path, manifest_path: str | Path, *, workflow_ids: list[str]):
    policy, runtime_config = load_license_gate_config(config_path)

    prepared = connect_repo_manifest(
        manifest_path,
        workflow_ids=workflow_ids,
    )

    expected_input = prepared.license_info.model_copy(deep=True)
    repo_manifest = prepared.manifest.model_copy(deep=True)

    return policy, runtime_config, expected_input, repo_manifest



