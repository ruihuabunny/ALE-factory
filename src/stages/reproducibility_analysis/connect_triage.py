"""Load a fixed triage report for reproducibility-analysis input preparation.

输入是上游已经验证过的 TriageReport 文件。本模块从同一份原始字节解析
完整报告并计算 SHA-256，生成可直接用于 ReproducibilityInput 的来源引用。
若调用方已有固定引用，同时核对文件位置、哈希、report_id 和原始 decision。

connector 不重跑上游 semantic validator / evaluator，不选择候选、不裁剪
TriageContext、不解析快照或预算。选定 workflow、检查、证据、许可引用及延期
事项原样交给 collection；与其他材料的绑定由 collection / validation 核验。
allow / review / reject 均交给下游；reject 进入 repair 规划，具体动作和
目标由 router / stage 确定。本模块不按 decision 过滤，也不改写原始决定。
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.reproducibility_analysis.input import TriageReportRef


@dataclass(frozen=True)
class PreparedTriageInput:
    """Stage 内部的读取结果，不新增 JSON contract。

    upstream_triage 可直接赋给 ReproducibilityInput.upstream_triage；source_id、
    commit_sha、snapshot_ref 和 scope 从 triage_report.triage_input 读取，避免
    复制出多份可能冲突的绑定。reject 报告也完整保留，供下游定位 repair
    所需的问题、候选、证据及范围；进入 repair 不代表原问题已经解决。

    frozen 仅禁止重绑容器字段；内部 Pydantic 模型仍须作为只读上下文传递。
    """

    upstream_triage: TriageReportRef
    triage_report: TriageReport


def connect_triage(
    report_path: str | Path,
    *,
    expected_ref: TriageReportRef | None = None,
) -> PreparedTriageInput:
    """读取一份完整报告，保留原始判断并固定本次交接的来源版本。

    首次读取时不传 expected_ref，生成绝对路径引用。恢复已有输入时可传入
    固定引用：ref 必须解析到同一文件路径，sha256 必须匹配实际读取字节，
    report_id / decision 必须匹配报告。匹配后保留 expected_ref.ref 原值，
    避免规范化路径改写已有输入绑定；返回的引用是新对象，不复用调用方模型。

    report_path 和 expected_ref.ref 均按本地文件路径处理，相对路径相对于
    当前工作目录解析，支持 ~；本函数不下载 URL、不猜测其他产物的相对根目录。
    同内容的另一位置不能静默替代已绑定来源，需由调用方显式建立新输入绑定。

    allow / review / reject 均返回完整结果，reject 留待 stage 进入 repair。
    不使用 viable_sequence_ids 过滤候选，也不因 unknown、pending checks
    或空候选而丢弃报告；本函数不将上游事实判断重新解释为路由决定。
    原文件读取及 Pydantic 解析错误原样抛出；绑定不符抛出 ValueError，
    不将准备错误包装为业务上的 review / reject 或空报告。
    """

    path = Path(report_path).expanduser().resolve(strict=True)
    if expected_ref is not None:
        if not isinstance(expected_ref, TriageReportRef):
            raise TypeError("expected_ref must be a TriageReportRef.")
        expected_path = Path(expected_ref.ref).expanduser().resolve(strict=True)
        if expected_path != path:
            raise ValueError(
                "Triage report path does not match expected_ref.ref: "
                f"{path} != {expected_path}"
            )

    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    if expected_ref is not None and digest != expected_ref.sha256:
        raise ValueError(
            "Triage report SHA-256 does not match expected_ref.sha256: "
            f"{digest} != {expected_ref.sha256}"
        )

    report = TriageReport.model_validate_json(raw)
    # 旧报告缺少 workflow_context 时继续使用原分析。只核对新增交接的归属。
    workflow = report.workflow_context
    if workflow is not None and (
        workflow.workflow_info.workflow_id != report.triage_input.scope.workflow_id
        or workflow.repo_identity.source_id != report.triage_input.source_id
        or workflow.manifest_ref != report.triage_input.manifest_ref
    ):
        raise ValueError("workflow_context belongs to a different workflow or source.")
    if expected_ref is not None:
        for field_name in ("report_id", "decision"):
            actual = getattr(report, field_name)
            expected = getattr(expected_ref, field_name)
            if actual != expected:
                raise ValueError(
                    f"Triage report {field_name} does not match expected_ref: "
                    f"{actual!r} != {expected!r}"
                )

    return PreparedTriageInput(
        upstream_triage=TriageReportRef(
            ref=str(path) if expected_ref is None else expected_ref.ref,
            sha256=digest,
            report_id=report.report_id,
            decision=report.decision,
        ),
        triage_report=report,
    )


__all__ = ["PreparedTriageInput", "connect_triage"]
