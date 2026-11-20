"""A/B 共用的单次合成 agent 契约。

Stage 将输入的五项内容渲染到主提示词，另附 input_id，并用输出模型生成 Codex
JSON Schema、解析返回值。
B 的各次调用使用相同的科学输入和独立的干净工作区。目录、尝试编号、累计预算、
best-of-K 选择以及 C 的首轮限制由宿主 stage 管理。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..quality_suitability_triage.common import ContractModel, GitCommitSha, NonEmptyStr
from ..task_construction.eval.judge_rubrics import JudgeRubricsSourceRef, JudgeRubricsSpec
from ..task_construction.eval.task_prompt import EvalPromptDocument, EvalTaskPrompt
from ..task_construction.harbor_env_requirement import HarborEnvRequirementResult


class SingleRolloutSourceRepository(ContractModel):
    """本次合成可读取的固定源码。"""

    repo_id: NonEmptyStr
    url: NonEmptyStr = Field(description="原始源码仓库地址。")
    commit_sha: GitCommitSha = Field(description="源代码快照对应的完整 Git commit SHA。")
    snapshot_ref: JudgeRubricsSourceRef = Field(
        description="本次 sandbox 中可访问的源码入口，由 stage 绑定到指定 commit。",
    )


class SingleRolloutTargetExperiment(ContractModel):
    """在启动各条件之前固定的科学目标。"""

    target_id: NonEmptyStr = Field(description="A–D 共用的目标实验标识。")
    objective: NonEmptyStr
    scope: NonEmptyStr = Field(
        description="预先固定的实验范围，如论文表图、选定实例集或需要覆盖的实验配置。",
    )
    data_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list,
        description="已准许访问的原始数据入口。适用时在 ref 或 pointer 中固定版本和子集。",
    )


class SingleRolloutExecutionContext(ContractModel):
    """本次合成 rollout 可用的运行条件。"""

    environment: NonEmptyStr = Field(
        description="Sandbox 初始环境、资源和可用权限，包括必要的网络与求解器访问说明。",
    )
    allowed_tools: list[NonEmptyStr] = Field(description="本次 rollout 可调用的工具。")
    budget: NonEmptyStr = Field(
        description="本次连续 rollout 的已分配预算，明确单位与上限。",
    )


class SingleRolloutSynthInput(ContractModel):
    """由宿主固定，对应 single_rollout_task_compiler_prompt.md 的五个占位符。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="宿主分配的输入标识，由 agent 原样返回。")
    paper: JudgeRubricsSourceRef = Field(description="论文的固定版本及可读入口。")
    repository_and_revision: list[SingleRolloutSourceRepository] = Field(
        min_length=1, description="主仓库排在首位，可附上目标实验所需的其他固定版本仓库。",
    )
    target_experiment: SingleRolloutTargetExperiment
    execution_context: SingleRolloutExecutionContext
    shared_construction_contract: NonEmptyStr = Field(
        description="宿主注入共同交付约定、Stage 6 评分规范及 SingleRolloutSynthResult 的 JSON Schema（含 EvalTaskPrompt 和 JudgeRubricsSpec 定义）。",
    )


class SingleRolloutReferenceFile(ContractModel):
    """从本次复现产物中选出的 verifier 私有证据入口。"""

    path: NonEmptyStr = Field(
        description="实际存在的文件，使用相对于本次 rollout 工作区根目录的 POSIX 路径。",
    )
    kind: Literal[
        "final_result", "intermediate_result", "protocol", "uncertainty",
        "reproduction_script", "execution_log",
    ]
    description: NonEmptyStr = Field(description="该文件支持的科学结论、约定或执行事实。")
    source_refs: list[JudgeRubricsSourceRef] = Field(
        default_factory=list,
        description="可核对的原文、固定源码或数据位置。文件内定位使用 rubric 引用的 pointer。",
    )


class SingleRolloutSynthIssue(ContractModel):
    """本次复现或交付中尚未解决的具体问题。"""

    component: Literal["reproduction", "task_prompt", "candidate_environment", "references", "rubrics"]
    description: NonEmptyStr
    needed_information: NonEmptyStr = Field(description="补齐该缺口所需的材料、运行结果或澄清。")


class SingleRolloutSynthResult(ContractModel):
    """合成 agent 的交付声明，由 stage 核验并按现有任务包接口落盘。

复用 rubric 中的 Stage 5 参考字段时，以本次 rollout 实际生成的复现证据为准。
Stage 解析路径并确认文件位于本次工作区内，核对实验范围和评分条件，再绑定
verifier 私有路径。只将 task_prompt、supporting_documents 与候选环境用于公开包。
"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr = Field(description="与本次调用的 input_id 一致。")
    status: Literal["completed", "partial", "failed"] = Field(
        description="Agent 的交付状态。完成指定范围的复现且四类交付物齐全时填 completed。",
    )
    task_prompt: EvalTaskPrompt | None = Field(
        description="按 Stage 6 的 EvalTaskPrompt 填写公开任务正文，覆盖固定实验范围及对应完成条件。尚未形成时填 null。",
    )
    supporting_documents: list[EvalPromptDocument] = Field(
        default_factory=list, description="Candidate 完成任务所需的补充公开规格。",
    )
    candidate_environment: HarborEnvRequirementResult | None = Field(
        description=(
            "Harbor candidate 初始环境提案。copy_files 引用获准公开的初始输入，"
            "环境文件只能包含启动候选任务所需的配置和依赖。尚未形成时填 null。"
        ),
    )
    private_reference_files: list[SingleRolloutReferenceFile] = Field(
        default_factory=list,
        description="只交付本次实际生成且评测需要的结果、科学约定和执行证据。",
    )
    rubrics: JudgeRubricsSpec | None = Field(
        description=(
            "按 Stage 6 的 JudgeRubricsSpec 填写私有评分正文。指向本次复现证据的 ref 使用 private_reference_files 中的 path，"
            "pointer 定位文件内的具体位置。尚未形成时填 null。"
        ),
    )
    issues: list[SingleRolloutSynthIssue] = Field(default_factory=list)


__all__ = [
    "SingleRolloutExecutionContext",
    "SingleRolloutReferenceFile",
    "SingleRolloutSourceRepository",
    "SingleRolloutSynthInput",
    "SingleRolloutSynthIssue",
    "SingleRolloutSynthResult",
    "SingleRolloutTargetExperiment",
]
