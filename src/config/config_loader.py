'''
load yaml files from configs/
'''

from pathlib import Path
from typing import Any

import yaml

from ..contracts.models.repo_discovery import DiscoverySpec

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

def load_discovery_spec(config_path: str | Path) -> DiscoverySpec:
    """读取 repo discovery 配置，返回经过校验的配置对象。"""

    raw_config = read_yaml(config_path)

    return DiscoverySpec.model_validate(raw_config)