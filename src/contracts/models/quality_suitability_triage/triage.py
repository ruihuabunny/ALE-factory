"""Top-level triage policy, selected scope, and stage-assembled input.

TriagePolicy 组合质量规则、适用性规则和执行要求，是 YAML 的配置模型。
TriageScope / TriageInput 由 stage 根据上游材料组装，不直接从 policy YAML
产生。配置中的 runtime 应由 loader 取出后再校验剩余的 policy 字段。

使用本模块导入 TriagePolicy、TriageScope、TriageInput；质量专用规则及
QUALITY_CHECK_PATHS 从 quality_policy.py 导入。research_quality.py 中的
共享类型继续由 common.py 提供。

SuitabilityPolicy 和 ExecutionConstraints 目前从 common.py 导入；待
suitability_policy.py 实现后再调整这一处依赖。跨对象和跨产物校验仍由
src/contracts/validation/quality_suitability_triage/ 负责。
"""

from __future__ import annotations

from pydantic import Field

from .common import (
    SCHEMA_VERSION,
    BlockingAction,
    ContractModel,
    GitCommitSha,
    NonEmptyStr,
    Sha256,
)
from .quality_policy import QualityPolicy

from .suitability_policy import ExecutionConstraints, SuitabilityPolicy


class TriagePolicy(ContractModel):
    """用户配置的准入规则，不保存具体候选及其核验结果。

    结构与语义验证成功后，由 evaluator 按当前范围的最顶层结构应用这些规则：
    execution_constraints 收到 reject 则整个 workflow 被 reject，
    suitability 字段内的boardline pass条件是整个 SuitabilityPolicy 内只有 variants 字段被拒绝，其他字段均通过，
    若有 variants 之外的字段遭到拒绝则整个 workflow 被 review/defer，
    quality 字段要求全部通过核验，否则整个 workflow 被 review/defer。
    结构合法但必查材料/范围不完整时使用 on_incomplete；缺必填字段或非法
    引用仍属于验证错误，不能通过调整 policy 绕过。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    policy_id: NonEmptyStr
    policy_version: NonEmptyStr = Field(description="规则内容版本，与 schema_version 分开。")
    quality: QualityPolicy = Field(default_factory=QualityPolicy)
    suitability: SuitabilityPolicy = Field(default_factory=SuitabilityPolicy)
    execution_constraints: ExecutionConstraints = Field(
        default_factory=ExecutionConstraints
    )
    budget_profile_ref: NonEmptyStr = Field(
        description=(
            "可解析的固定版本预算引用，供 stage 加载；不得当作未配置即无限制。"
            "解析失败应阻断准备过程；资源需求尚不清楚则记录 unknown。"
            "不在本文件预设运行时间、内存或磁盘阈值。"
        ),
    )
    on_incomplete: BlockingAction = "review"


class TriageScope(ContractModel):
    """一个 workflow 的调用方选定范围；ID 沿用固定 manifest。

    paper_ids 是本次需要核验的论文集合，不能默默取第一篇。现有
    QualityAnalysis 是单论文模型，未来报告应使用 paper_id 与 analysis
    的绑定记录逐份保存；相关质量分析共同覆盖本范围。
    dataset_ids=[] 仅表示输入当前列出的数据集为空，不能据此证明没有
    未识别的数据依赖；这一点由 dataset_coverage 及语义验证处理。
    """

    scope_id: NonEmptyStr
    workflow_id: NonEmptyStr
    paper_ids: list[NonEmptyStr] = Field(min_length=1)
    dataset_ids: list[NonEmptyStr]
    description: NonEmptyStr = Field(
        description="选定方法、工作流部分或候选目标的边界；不能代替结构化 ID。",
    )


class TriageInput(ContractModel):
    """由 stage 组装的单个 workflow 输入，不直接从 policy YAML 生成。

    stage 解析引用并向 agent 提供该范围的实际材料。它须验证：
    - manifest/许可决定的文件哈希、source_id、commit 和源码快照一致；
    - scope 中的 workflow/paper/dataset ID 可解析且关联关系正确；
    - LicenseGateDecision 为 allow，并覆盖本次全部材料、用途和义务；
    - 新增、替换或扩大的材料范围重新经过许可核验；
    - policy 的预算引用可解析，不能只凭引用字符串假定预算已经配置。
    这些跨产物条件不是本模型的格式校验能够独立证明的。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    manifest_ref: NonEmptyStr
    manifest_sha256: Sha256
    license_decision_ref: NonEmptyStr
    license_decision_sha256: Sha256
    source_id: NonEmptyStr
    commit_sha: GitCommitSha
    snapshot_ref: NonEmptyStr
    scope: TriageScope
    policy: TriagePolicy