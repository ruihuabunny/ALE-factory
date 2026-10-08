"""Repo-local workspace and environment facts shared by baseline records.

The source triple identifies a fixed repository version; workspace_id identifies
its actual writable workspace. A workflow keeps one row for every required repo,
including missing/blocked preparation, rather than merging environments or
silently dropping unavailable repositories. Each repo uses its own runtime and
repo/.venv; data moves between repos through explicit artifact records.

These additive types do not replace the existing single-repo fields. When repo
rows are present, those legacy fields remain the anchor repo projection defined
by ReproductionContext.source. Empty arrays retain legacy single-repo behavior;
the joint semantic validator requires complete rows for workflow inputs.
"""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import WorkspaceRef, WorkspaceStateRef
from .env_build import BuiltEnvironment
from .env_inspection import EnvRepositoryRef


class RepositoryExecutionState(ContractModel):
    """Actual before/after facts for one repo in an attempt or final result.

    The terminal workspace/environment belong to this repo. A final result's
    initial state may retain a prior workspace after a recorded migration;
    attempt input/output bindings are checked against that round's resume.
    Missing observations remain null and do not imply that a repo was ready.
    """

    repository: EnvRepositoryRef
    workspace: WorkspaceRef | None = Field(description="当前 repo 实际绑定的独立工作区；未成功准备时 null，不能借用其他 repo 的工作区。")
    input_state_ref: WorkspaceStateRef | None = Field(description="本轮或本 stage 开始时该 repo 的实际状态；未记录时 null。")
    output_state_ref: WorkspaceStateRef | None = Field(description="本轮或本 stage 结束时该 repo 的实际状态，包含未完成修复；未记录时 null。")
    environment: BuiltEnvironment | None = Field(description="该 repo 结束状态实际记录的独立环境；不把其他 repo 的依赖或解释器合并进来。")


class RepositoryResumeState(ContractModel):
    """One repo's actual handoff to the next worker, not an old best result."""

    repository: EnvRepositoryRef
    workspace: WorkspaceRef | None = Field(description="下一轮实际绑定的当前 repo 工作区；未绑定时 null 并保留待办。")
    state_ref: WorkspaceStateRef | None = Field(description="该 repo 本次交接前实际记录的状态；不以历史状态冒充当前状态。")
    environment: BuiltEnvironment | None = Field(description="该 repo 当前状态实际观察的独立环境；初始 ready 不证明修改后仍适用。")
    source_state_refs: list[WorkspaceStateRef] = Field(description="准备该 repo 当前状态所采用的已记录来源；不表示多个历史状态同时生效，跨 repo 材料转移另由 artifact 绑定记录。")
    preparation_log_ref: DocumentRef | None = Field(description="该 repo 恢复、复制、合并、环境调整和核验的真实记录；没有单独准备操作时 null。")
    pending_checks: list[NonEmptyStr] = Field(description="该 repo 的状态、材料和环境仍待确认的事项；缺失或不可用的 repo 也须保留。")


__all__ = ["RepositoryExecutionState", "RepositoryResumeState"]
