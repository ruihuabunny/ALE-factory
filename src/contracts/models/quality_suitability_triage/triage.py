"""Top-level triage policy, selected scope, and stage-assembled input.

TriagePolicy 组合质量规则、适用性规则和执行要求，是 YAML 的配置模型。
TriageScope / TriageInput 由 stage 根据上游材料组装，不直接从 policy YAML
产生。配置中的 runtime 应由 loader 取出后再校验剩余的 policy 字段。

使用本模块导入 TriagePolicy、TriageScope、TriageInput；质量专用规则及
QUALITY_CHECK_PATHS 从 quality_policy.py 导入。research_quality.py 中的
共享类型继续由 common.py 提供。

SuitabilityPolicy 和 ExecutionConstraints 从 suitability_policy.py 导入。
跨对象和跨产物校验由 src/contracts/validation/quality_suitability_triage/
及调用方按职责处理；模型结构校验不读取引用文件或执行入口过滤。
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

    evaluator 对固定 scope 内的检查应用 CheckRule，并处理数量和覆盖要求，
    生成报告与序列级决定。allow/review/reject 保留各自含义；报告的下游
    分析路由另按接收阶段的入口约定处理，不改写原始检查。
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
    QualityAnalysis 是单论文模型，TriageReport.quality_analyses 通过
    PaperQualityAnalysis 将 paper_id 与 analysis 逐份绑定；相关分析共同
    覆盖本范围，缺失论文的分析按 policy 的覆盖规则处理。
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
    - manifest 的文件哈希、source_id、commit 和源码快照一致；
    - scope 中的 workflow/paper/dataset ID 可解析且关联关系正确；
    - 直连工作流可省略许可决定。提供时，allow/review 放行，reject 跳过；
    - 若提供许可决定，成对保存原始引用及哈希，保留许可事实和待查记录；
    - policy 的预算引用可解析，不能只凭引用字符串假定预算已经配置。
    许可 review 及附带待查记录不再阻断后续分析、构建和复现；来源绑定和
    其他阶段的准入规则独立核对。许可事实原样保留，不因放行自动消除。
    这些跨产物条件不是本模型的格式校验能够独立证明的。
    """

    schema_version: SCHEMA_VERSION = "0.1"
    manifest_ref: NonEmptyStr
    manifest_sha256: Sha256
    license_decision_ref: NonEmptyStr | None = Field(default=None, exclude_if=lambda v: v is None)
    license_decision_sha256: Sha256 | None = Field(default=None, exclude_if=lambda v: v is None)
    source_id: NonEmptyStr
    commit_sha: GitCommitSha
    snapshot_ref: NonEmptyStr
    scope: TriageScope
    policy: TriagePolicy
