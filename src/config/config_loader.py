'''
load yaml files from configs/
'''

from pathlib import Path
from typing import Any

import yaml

from ..contracts.models.repo_discovery import DiscoverySpec
from ..contracts.models.license_gate.common import LicenseGatePolicy

def read_yaml(config_path: str | Path) -> dict[str, Any]:
    '''
    read yaml configs and return the dictionary
    '''
    config_text = Path(config_path).read_text(encoding="utf-8")

    raw_config = yaml.safe_load(config_text)

    if not isinstance(raw_config, dict):
        raise ValueError(
            f"配置文件的顶层必须是键值对：{config_path}"
        )
    return raw_config

def load_repo_discovery_config(
    config_path: str | Path,
) -> tuple[DiscoverySpec, dict[str, Any]]:
    """读取 YAML，分别返回检索配置和运行配置。"""

    raw_config = read_yaml(config_path)

    # 取出运行配置，并从检索配置中移除。
    # YAML 没有 runtime 时，使用空字典。
    runtime_config = raw_config.pop("runtime", {})

    if not isinstance(runtime_config, dict):
        raise ValueError(
            f"runtime 必须是键值对：{config_path}"
        )

    # 剩下的字段全部交给 DiscoverySpec 校验。
    spec = DiscoverySpec.model_validate(raw_config)

    return spec, runtime_config


def load_discovery_spec(
    config_path: str | Path,
) -> DiscoverySpec:
    """只返回检索配置，保留原有调用方式。"""

    spec, _ = load_repo_discovery_config(config_path)
    return spec


def load_license_gate_config(
    config_path: str | Path,
) -> tuple[LicenseGatePolicy, dict[str, Any]]:
    raw_config = read_yaml(config_path)
    runtime_config = raw_config.pop("runtime", {})

    if not isinstance(runtime_config, dict):
        raise ValueError("runtime 必须是键值对")

    policy = LicenseGatePolicy.model_validate(raw_config)
    return policy, runtime_config