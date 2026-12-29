"""Load a license decision and filter entry into quality-suitability triage.


工厂许可准入规则：allow / review 同等放行，reject 跳过。后续阶段不能
因同一许可 review、覆盖缺口或待查项再次拦截；原始许可事实与义务记录保留。

connector 负责读取和解析；passes_license_filter 是纯 Python 过滤函数，
由 collection 或批量入口调用。本模块不重复调用上游 validator / evaluator。
与 manifest、commit、workflow 的绑定检查由本阶段现有输入验证统一完成。
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.validation.repo_discovery import validate_repo_identity_semantics


@dataclass(frozen=True)
class PreparedLicenseGateInput:
    """Stage 内部的读取结果，不新增 JSON contract。

    frozen 只禁止重新赋值容器字段；内部模型作为只读上下文传递。
    拒绝项也保留完整决定，便于批量入口记录跳过原因和来源。
    """

    license_decision_ref: str
    license_decision_sha256: str
    license_decision: LicenseGateDecision


def connect_license_gate(
    decision_path: str | Path,
) -> PreparedLicenseGateInput:
    """读取上游已验证的许可决定，从同一份原始字节解析模型并计算哈希。

    无论 allow / review / reject，都返回完整结果，由调用方执行过滤。
    文件不存在、JSON 损坏或结构非法时原样抛出异常，不把错误当成 review。
    路径和哈希描述实际读取的文件；不重算许可，不修改原有 decision。
    """

    path = Path(decision_path).expanduser().resolve(strict=True)
    raw = path.read_bytes()
    decision = LicenseGateDecision.model_validate_json(raw)
    validate_repo_identity_semantics(decision.license_info.repo_identity)
    return PreparedLicenseGateInput(
        license_decision_ref=str(path),
        license_decision_sha256=sha256(raw).hexdigest(),
        license_decision=decision,
    )


def passes_license_filter(decision: LicenseGateDecision) -> bool:
    """当前 triage 入口策略：有效的 allow / review 放行，reject 过滤。

    等价于在现有三态 contract 内判断 decision != 'reject'。
    不另按 pending_checks、coverage_status 或单条 permission 重新过滤，
    不把 review 改成 allow。该结果也用于后续工厂许可准入；其他阶段的
    决定仍单独判断，许可放行不等于质量、复现或数值检查通过。
    """

    return decision.decision in {"allow", "review"}


__all__ = [
    "PreparedLicenseGateInput",
    "connect_license_gate",
    "passes_license_filter",
]