"""Per-repo execution facts inside one shared workflow workspace.

Repo rows use explicit repo_id/source/path bindings. Their states select an entry
in a whole-workspace manifest; they never allocate separate workspace identities.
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


class RepositoryExecutionState(ContractModel):
    """One repo's before/after observations, selected from whole workspace states.

    Each selector refers to an existing nonempty saved state for this repo in
    the bound workspace. It may retain an earlier checkpoint independently of
    the enclosing input/output checkpoint. A new whole-workspace observation
    does not require a new repo selector or different Git contents.
    """

    repository: EnvRepositoryRef
    input_state_ref: RepositoryStateRef | None = Field(description="repo 输入状态引用；目标记录须存在且非空，可独立于根级 input_state_ref 和该 repo 的 resume.state_ref 选择已有前序 checkpoint。多个准备来源由对应 resume.source_state_refs 记录。")
    output_state_ref: RepositoryStateRef | None = Field(description="repo 输出状态引用；目标记录须存在且非空，可沿用已有 checkpoint，不要求与根级 output_state_ref 相同。")
    environment: BuiltEnvironment | None = Field(description="当前 repo 的独立环境；workspace_id 和 repo_id 匹配外层 workspace 及本条登记。")
    capture_gaps: list[NonEmptyStr] = Field(description="该 repo 未准备或未取得状态/环境的实际缺口，不借用其他 repo 的成功。")


class RepositoryResumeState(ContractModel):
    """One repo in the shared workspace handed to the next worker."""

    repository: EnvRepositoryRef
    state_ref: RepositoryStateRef | None = Field(description="该 repo 的状态引用；目标记录须存在且非空，可沿用已有 checkpoint，不要求与外层 resume.state_ref 相同；未取得时 null 并保留待办。")
    environment: BuiltEnvironment | None = Field(description="该 repo 当前实际环境；不能从 workspace 或另一 repo 推断 ready。")
    source_state_refs: list[RepositoryStateRef] = Field(description="实际准备当前 repo 时采用的一个或多个前序 checkpoint；逐项引用存在且非空的记录，可来自登记派生来源。来源列表不表示已完成合并，实际操作由准备日志记录。")
    preparation_log_ref: DocumentRef | None
    pending_checks: list[NonEmptyStr]


__all__ = ["RepositoryExecutionState", "RepositoryResumeState"]
