"""Stage-owned terminal handoff; candidates never become executable by export."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import ContractModel, DocumentRef, NonEmptyStr


StageStatus = Literal["completed", "stopped", "failed", "cancelled"]


class PendingPlanningResult(ContractModel):
    """已通过局部校验、尚未整合的候选；stale 保留原 base，不自动重绑定。"""

    request_id: NonEmptyStr
    result_type: Literal["milestone", "sequence"]
    result_ref: DocumentRef = Field(description="实际保存的候选正文及 SHA-256；不是可执行 plan。")
    base_plan_ref: DocumentRef | None = Field(description="候选当时绑定的草稿版本；直接基于上游时为 null。")
    status: Literal["available", "stale"] = Field(description="available 待整合；stale 须重新规划或有依据地处置。")


class DeferredWorkItem(ContractModel):
    """未进入最终 plan 的待办；已有执行问题由 report.open_issue_refs 引用。"""

    item_id: NonEmptyStr
    source_kind: Literal["planning", "feedback", "candidate"]
    source_id: NonEmptyStr = Field(description="对应 input_id、feedback_id 或候选 request_id。")
    source_ref: DocumentRef
    source_pointer: str = Field(description="相对于 source_ref 的 JSON Pointer；空字符串表示整个文档。")
    owner_stage: NonEmptyStr = Field(description="实际处理责任；交给 stage 5 不会把未完成规划自动改为执行任务。")
    reason: NonEmptyStr
    required_action: NonEmptyStr
    closure_condition: NonEmptyStr = Field(description="未来关闭待办所需的结果或证据；不是已完成声明。")
    blocks_execution: bool = Field(description="是否须先处理此规划缺口；false 也不单独授权执行。")


class StageError(ContractModel):
    type: NonEmptyStr
    message: str


__all__ = ["StageStatus", "PendingPlanningResult", "DeferredWorkItem", "StageError"]
