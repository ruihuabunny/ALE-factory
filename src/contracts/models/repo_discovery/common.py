"""Repo discovery 内部共享的输入、证据、论文身份和初筛类型。

Search 与 analysis 直接引用本模块；不依赖这两个业务模块，也不执行阶段流程。
字段、默认值和版本沿用现有 contract，跨对象业务语义由 validation / 调用方核验。
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


SchemaVersion = Literal["0.2"]
ProbeStatus = Literal["pass", "fail", "unknown", "not_applicable"]
ResolutionStatus = Literal["unconfirmed", "confirmed", "conflicting"]


class ContractModel(BaseModel):
    """共享基础配置；跨对象规则由 validation 模块核验。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DiscoverySpec(ContractModel):
    """一次搜索的输入；对应 repo_discovery.yaml 中的检索配置。"""

    schema_version: SchemaVersion = "0.2"
    # 各列表内部取并集，venue/year/subject 等不同维度按搜索策略组合。
    venues: list[str] = Field(default_factory=list, description="目标期刊或会议，留空表示不限制发表场所")
    publication_years: list[int] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list, description="目标研究主题")
    keywords: list[str] = Field(default_factory=list, description="搜索扩展词")
    seed_repositories: list[HttpUrl] = Field(default_factory=list)
    max_candidates: int = Field(
        default=20, ge=1, description="最多处理的去重后仓库数，含 seeds"
    )


class EvidenceRef(ContractModel):
    """可定位的仓库、论文、数据集或外部材料证据。"""

    evidence_id: str = Field(
        min_length=1,
        description=(
            "所属分析内的证据记录标识，不是全局材料 ID。采用编号规范化的 stage "
            "会在保存原始输出后按命名空间和完整证据内容生成最终 ID；"
            "此时 agent 填写非空临时标签即可。"
        ),
    )
    location: str = Field(
        min_length=1,
        description="源码快照内的相对路径及位置，或外部来源 URL 加章节/页码等位置",
    )
    summary: str = Field(min_length=1, description="证据内容及它支持的具体判断")
    basis: Literal["observed", "declared", "inferred"] = Field(
        description="直接观察、来源声明、基于材料推断；均不自动证明实验成功"
    )
    source_version: str | None = Field(
        default=None,
        description="外部材料版本，如 arXiv v2、数据集 release；仓库证据由 commit 绑定",
    )


class ProbeResult(ContractModel):
    """一个维度的结果；显式给出状态和原因，不构成最终准入决定。"""

    status: ProbeStatus
    reason: str = Field(
        min_length=1,
        description="说明结论、实际检查范围及局限；未发现信息不自动等于 fail",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class PaperIdentity(ContractModel):
    """单篇论文的身份线索；字段允许尚未确定，是否确认由 CandidatePaper 记录。"""

    title: str | None = None
    url: HttpUrl | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    version: str | None = Field(default=None, description="如 arXiv v2 或出版版本")
    authors: list[str] = Field(default_factory=list)
    publication_venue: str | None = None
    publication_year: int | None = Field(default=None, ge=1)
