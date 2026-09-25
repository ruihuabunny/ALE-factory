'''
load yaml files from configs/
'''

import json
from pathlib import Path
from typing import Any

import yaml

from ..contracts.models.repo_discovery import DiscoverySpec
from ..contracts.models.license_gate.common import LicenseGatePolicy
from ..contracts.models.quality_suitability_triage.triage import TriagePolicy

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


def read_config_mapping(config_path: str | Path) -> dict[str, Any]:
    """读取非空 JSON/YAML 映射，供 triage 配置、预算和本地 PDF 索引使用。

    保留既有 read_yaml 及其他 stages 的读取行为；不读取任意文件扩展名。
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


def load_quality_suitability_triage_config(
    config_path: str | Path,
) -> tuple[TriagePolicy, dict[str, Any]]:
    """分别返回 triage policy 与 runtime；顶层格式沿用现有 stages。"""
    raw_config = read_config_mapping(config_path)
    runtime_config = raw_config.pop("runtime", {})
    if not isinstance(runtime_config, dict):
        raise ValueError(f"runtime 必须是键值对：{config_path}")
    policy = TriagePolicy.model_validate(raw_config)
    return policy, runtime_config


def load_budget_profile(
    config_path: str | Path,
    *,
    expected_ref: str,
) -> dict[str, Any]:
    """读取单份固定预算，确认 profile_ref 与 policy 中的引用完全一致。

    config_path 对应一份 profile，不从多 profile 文件中猜测选择或提供默认额度。
    limits、单位及适用范围由 stage 的 budget_resolver 处理；这里不导入 evaluator。
    stage 用回调延迟调用本函数，许可 reject 的跳过路径不会读取预算。
    """
    if not isinstance(expected_ref, str) or not expected_ref.strip():
        raise ValueError("expected_ref must be a non-empty budget reference.")
    profile = read_config_mapping(config_path)
    if profile.get("profile_ref") != expected_ref:
        raise ValueError(
            f"Budget profile_ref must match policy.budget_profile_ref={expected_ref!r}: {config_path}"
        )
    return profile