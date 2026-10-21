"""Per-repo execution facts inside one shared workflow workspace.

Repo rows resolve nonempty repo_id references against the registered catalog;
copied source/path metadata is not an exact-equality binding. The stage-owned
catalog supplies actual execution paths. States select an entry in a
whole-workspace manifest; they never allocate separate workspace identities.
The enclosing attempt/result/resume owns the common WorkspaceRef and whole state.
An unavailable repo stays in the fixed catalog with null observations and gaps.
"""
from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from ..workspace import RepositoryStateRef
from .env_build import BuiltEnvironment
from .env_inspection import EnvRepositoryRef


# A direct saved-document reference is sufficient. Retain BuiltEnvironment for
# existing histories; only its manifest_ref is evidence here, not live authority.
RepositoryEnvironment = DocumentRef | BuiltEnvironment
_ENVIRONMENT_HISTORY = (
    "环境历史来源；可直接用 DocumentRef 引用已保存文档，也兼容 BuiltEnvironment 的 manifest_ref。"
    "引用只须存在且非空，不要求等于当前 checkpoint、resume 或 env build 的清单，"
    "不据此检查当前环境路径、归属或可执行性。首次 attempt 可为 null；首次直接文档引用仅允许 "
    "env_build/env_inspection 结果（单 repo 或 workflow），存在且非空即可，不引用上游 context 或 workspace 初始状态。"
    "后续已上报 repo 须提供非空历史引用，可引用前面 attempt 的记录。"
)


class RepositoryExecutionState(ContractModel):
    """One repo's before/after observations, selected from whole workspace states.

    Each selector refers to an existing nonempty saved state for this repo in
    the bound workspace. It may retain an earlier checkpoint independently of
    the enclosing input/output checkpoint. A new whole-workspace observation
    does not require a new repo selector or different Git contents.
    """

    repository: EnvRepositoryRef = Field(description="引用登记 repo：repo_id 须存在且非空；不逐字比较复制的来源、路径、paper_ids 等元数据。真实执行路径和读写权限由 stage 的登记目录决定。")
    input_state_ref: RepositoryStateRef | None = Field(description="repo 输入状态引用；目标记录须存在且非空，可独立于根级 input_state_ref 和该 repo 的 resume.state_ref 选择已有前序 checkpoint。多个准备来源由对应 resume.source_state_refs 记录。")
    output_state_ref: RepositoryStateRef | None = Field(description="repo 输出状态引用；目标记录须存在且非空，可沿用已有 checkpoint，不要求与根级 output_state_ref 相同。")
    environment: RepositoryEnvironment | None = Field(description=_ENVIRONMENT_HISTORY)
    capture_gaps: list[NonEmptyStr] = Field(description="该 repo 未准备或未取得状态/环境的实际缺口，不借用其他 repo 的成功。")


class RepositoryResumeState(ContractModel):
    """One repo in the shared workspace handed to the next worker."""

    repository: EnvRepositoryRef = Field(description="引用登记 repo：repo_id 须存在且非空；复制的元数据不作为整体相等条件，也不改变 stage 登记的实际执行路径。")
    state_ref: RepositoryStateRef | None = Field(description="该 repo 的状态引用；目标记录须存在且非空，可沿用已有 checkpoint，不要求与外层 resume.state_ref 相同；未取得时 null 并保留待办。")
    environment: RepositoryEnvironment | None = Field(description=_ENVIRONMENT_HISTORY)
    source_state_refs: list[RepositoryStateRef] = Field(description="实际准备当前 repo 时采用的一个或多个前序 checkpoint；逐项引用存在且非空的记录，可来自登记派生来源。来源列表不表示已完成合并，实际操作由准备日志记录。")
    preparation_log_ref: DocumentRef | None
    pending_checks: list[NonEmptyStr]


__all__ = ["RepositoryEnvironment", "RepositoryExecutionState", "RepositoryResumeState"]
