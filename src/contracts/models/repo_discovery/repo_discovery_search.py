"""Repo discovery 的 search 子步骤 contract（首版 0.1）。

放置位置：src/contracts/models/repo_discovery/repo_discovery_search.py
依赖：同包 common.py 中的公共类型；DiscoverySpec 的 schema 版本为 0.2。
运行要求：Python >= 3.10，Pydantic >= 2；按包导入本模块。

边界
----
DiscoverySpec -> search agent -> RepoDiscoverySearchResult
    -> 调用方核验仓库身份、去重、准备固定快照 -> analysis agent

Search 根据 DiscoverySpec 寻找仓库，在仓库侧只阅读 README 和许可文件；
允许读取论文元数据页面以核对论文身份、venue 和年份。输出初步信息及证据。
完整源码、论文正文的深入核验、数据集和 workflow 分析属于 analysis。
Search 不运行实验，也不作最终准入或商业使用许可决定。

字段归属：每项业务信息只有一个存储位置
--------------------------------------
- 输入配置：复用 DiscoverySpec；输出不重复保存配置。
- 仓库地址：RepoSearchCandidate.repo_url；子对象不再保存 repo_url。
- 仓库用途：RepoReadmeSearchInfo.summary；候选顶层不另设 repo_summary。
- 主题匹配：RepoSearchCandidate.topic_match；不另设 relevance_reason。
- 论文元数据：RepoPaperSearchHint.paper_identity；不平铺 title / venue / year。
- Venue / year 匹配：各自放在同一个 RepoPaperSearchHint 中。
- 初步关联声明：RepoPaperSearchHint.repo_relation_claim；不预先填分析结论。
- 许可内容：RepoLicenseSearchInfo.declarations；不另设顶层 license_name。
- 材料读取状态：各自的 read_status；它与匹配结果、论文身份状态分别表达。
- 证据：嵌入其支持的对象；scan_scope 只描述实际检查范围，不复述业务结论。

公共类型直接 import，不复制定义。RepoIdentity 的稳定 ID、owner / name，
运行 ID、时间、工具轨迹和配置记录由 integrations / collector / runner 保存。
Search 输出 repo_url，调用方将其解析为已有 RepoIdentity；不要求模型生成 ID。
Search 与 analysis 直接从 .common 导入共享类型，保持单一定义。

版本与接入
----------
本输出 schema 的版本为 0.1；输入 DiscoverySpec 继续使用已有的 0.2，
两个不同模型分别版本化。不要据此改写现有 analysis 的 schema_version。
输出 schema 统一由 schema_export.py 注册，通过同包 run.py 导出。
对应 prompt：src/agents/prompts/repo_discovery/repo_discovery_search.md；
analysis prompt 单独规定固定快照的后续核验，不直接沿用 search 的状态。

语义校验交给现有 validation 模块 / 调用方
------------------------------------------
1. repo_url 是仓库根 URL。结合 GitHub 元数据规范化并按稳定 repository ID 去重；
   无稳定 ID 时按已核实的根 URL 去重。不同 fork 不自动合并。
   max_candidates 限制本轮最终交给 analysis 的去重仓库数，包含保留的 seeds。
2. PaperIdentity 至少有 title、url、doi、arxiv_id 之一作为具体线索；
   同一仓库下，同一篇同一版本论文合并为一个 hint。版本确实不同才分别保留。
   identity_status=confirmed 需要身份依据，不能同时确认 repo-paper 实现关系。
3. venue_match 和 year_match 核对同一篇论文的相应发表版本，不能跨论文拼接。
   venues 必填，因此 venue_match 不使用 not_applicable；年份未限制时 year_match
   为 not_applicable；subjects 为空时 topic_match 为 not_applicable。
   keywords 用于扩展检索，不新增要求逐字匹配全部关键词的 gate。
4. 所有 ProbeResult 的 pass / fail 有证据；unknown 说明缺口和补查动作。
   README 自述按 declared 记录；元数据未知用 null，不用字符串 "unknown"。
   没找到信息不自动等于 fail。Search 不输出汇总准入 decision。
5. read_status 只描述声明范围内的读取；read 不证明材料正确或仓库已准入。
   not_found / unavailable / not_checked 时说明范围和缺口；不把未读内容写成事实。
   未读 README 时 summary 保持 null。许可文件未找到时仍可保留 README 中的
   许可声明，但其 evidence 必须明确来自 README，而非不存在的许可文件。
6. scan_scope 记录实际查过的目录、文件、元数据页面及读取范围；查找过、找到过、
   部分读取、全文读取分别说明。没有读到的内容写入 pending_checks。
7. 仓库证据优先使用包含工具返回完整 commit SHA 的文件 URL；不能让 agent
   编造 SHA。无法固定版本时记录实际 URL 和版本缺口，后续 analysis 重新核验。
   搜索时的证据不能自动当作后续另一 commit 的事实。
8. evidence_id 在单个 candidate 内标识证据；复用同一 ID 时完整内容须一致。
   不同 candidate 的局部证据 ID 不互相引用。证据分别就地嵌入，无全局引用表。
9. 同一范围下重复的许可声明合并证据。不同范围或相互矛盾的声明分别保留，
   用 code_license.pending_checks 指出冲突；不擅自合成为一个许可证表达式。
10. 局部缺口只放在对应对象；candidate.pending_checks 记录仓库整体缺口；
    result.pending_checks 记录本轮搜索整体缺口，避免逐层重复复制待办。

Pydantic 负责类型、必填字段及基本约束；它不会验证网络事实或代替上述语义校验。
"""

from typing import Literal

from pydantic import Field, HttpUrl

from .common import (
    ContractModel,
    DiscoverySpec,
    EvidenceRef,
    PaperIdentity,
    ProbeResult,
    ResolutionStatus,
)


SearchSchemaVersion = Literal["0.1"]
MaterialReadStatus = Literal[
    "read",          # 已完成 scan_scope 所声明范围内的内容读取。
    "partial",       # 只读到部分内容 / 所选材料，仍有读取缺口。
    "not_found",     # 已在声明范围内查找，没有找到目标材料。
    "unavailable",   # 有明确材料位置，但没有成功读取内容。
    "not_checked",   # 尚未检查内容；包括已发现位置但未尝试读取。
]


class RepoReadmeSearchInfo(ContractModel):
    """README 的读取情况及基于已读内容形成的仓库概述。

    实际检查的路径、URL 和范围统一记在 candidate.scan_scope。
    本对象的 evidence 仅支持 summary；README 中的论文、许可声明分别保存
    到 paper_hints、code_license，避免在本对象中另建重复的子列表。
    """

    read_status: MaterialReadStatus
    summary: str | None = Field(
        min_length=1,
        description="基于已读 README 的用途、研究问题及实现声明概述；无法概述用 null",
    )
    evidence: list[EvidenceRef] = Field(
        description="支持 summary 的 README 证据；未读取时使用 []",
    )
    pending_checks: list[str] = Field(
        description="README 访问、读取或概述的缺口；不重复论文、许可的局部待办",
    )


class RepoLicenseDeclaration(ContractModel):
    """一项有材料支持的许可声明，限定到它实际声明的范围。

    一个仓库可有多项声明，例如根目录代码和某个子目录分别适用不同许可。
    这里只记录来源所声明的内容；不推导 commercial_use_allowed 一类结论。
    """

    license_expression: str | None = Field(
        min_length=1,
        description="有依据的许可证标识或表达式；自定义 / 无法识别时用 null，"
        "在 evidence.summary 说明实际条款；AND / OR 关系须有来源依据",
    )
    applies_to: str | None = Field(
        min_length=1,
        description="来源明确说明的覆盖范围，如根目录代码或某个子目录；未知用 null，"
        "不默认覆盖数据、模型权重、论文或第三方组件",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="支持本项声明及范围的许可文件 / README 证据，明确来源和实际内容",
    )


class RepoLicenseSearchInfo(ContractModel):
    """许可文件读取情况与本次发现的许可声明。

    read_status 专指许可文件的查找 / 读取，不包括只看到 README 的许可徽标。
    因此 not_found 与非空 declarations 可以并存：有 README 声明但未找到文件。
    缺失、无法识别和相互矛盾由 pending_checks 解释，不转化为最终准入决定。
    """

    read_status: MaterialReadStatus
    declarations: list[RepoLicenseDeclaration] = Field(
        description="实际发现的许可声明；没有声明时 []，不伪造一个 unknown 许可证",
    )
    pending_checks: list[str] = Field(
        description="许可文件读取缺口、声明识别问题、覆盖范围未知及相互冲突等",
    )


class RepoPaperSearchHint(ContractModel):
    """当前父级仓库下的一篇论文线索；不包含 analysis 的科研质量评估。

    不重复保存父级 repo_url，也不需要 paper_id：Search 内没有引用论文 ID
    的 workflow / dataset 对象，analysis 可在接收线索后分配自己的局部 ID。
    """

    paper_identity: PaperIdentity = Field(
        description="唯一存放论文元数据的位置；各字段允许按现有类型保留未知",
    )
    identity_status: ResolutionStatus = Field(
        description="论文身份未确认 / 已确认 / 有冲突；不表示实现关联已验证",
    )
    repo_relation_claim: str | None = Field(
        min_length=1,
        description="README / 论文元数据页面如何描述当前仓库与该论文的关系；"
        "写明声明来源，未知用 null；不声称已核验实现忠实性或覆盖程度",
    )
    venue_match: ProbeResult = Field(
        description="仅核对本篇论文的 publication_venue 与 DiscoverySpec.venues",
    )
    year_match: ProbeResult = Field(
        description="仅核对本篇论文相应发表版本的年份；输入未限制年份时 not_applicable",
    )
    evidence: list[EvidenceRef] = Field(
        min_length=1,
        description="支持论文身份线索和 repo_relation_claim 的已读取来源；"
        "venue / year 判断的证据分别放在对应 ProbeResult 内",
    )
    pending_checks: list[str] = Field(
        description="论文身份或关联声明的缺口；venue / year 的缺口放在对应 ProbeResult",
    )


class RepoSearchCandidate(ContractModel):
    """单个候选仓库的 search 结果；字段按对象组合，不平铺重复事实。

    candidate 被返回仅表示本次保留了这个候选，不等于满足全部范围条件、
    许可可用或可以复现。材料缺失时允许返回部分结果，并明确各项缺口。
    """

    repo_url: HttpUrl = Field(
        description="候选仓库根 URL；不使用某个文件、issue 或个人主页的 URL",
    )
    readme: RepoReadmeSearchInfo
    code_license: RepoLicenseSearchInfo
    paper_hints: list[RepoPaperSearchHint] = Field(
        description="当前仓库的具体论文线索，可为多篇；[] 表示本轮未识别，非证明不存在",
    )
    topic_match: ProbeResult = Field(
        description="基于 README 等允许材料初查仓库主题是否符合 subjects；"
        "subjects=[] 时 not_applicable；venue / year 在每篇论文内单独检查",
    )
    discovery_evidence: list[EvidenceRef] = Field(
        description="候选仓库如何被发现，如实际访问的论文页代码链接；"
        "输入 seed 本身不伪造为外部证据，只有 seed 时本列表可以为空",
    )
    scan_scope: list[str] = Field(
        description="本仓库实际检查的目录、README、许可文件、论文元数据页面及范围；"
        "包括已尝试但未成功的读取，明确区分搜索、目录检查、部分读取和全文读取",
    )
    pending_checks: list[str] = Field(
        description="仓库整体未决事项，如 URL 身份或读取版本未核实；不复制子对象待办",
    )


class RepoDiscoverySearchResult(ContractModel):
    """一次 search agent 调用的结构化输出；包含零个或多个候选仓库。

    列表数量可少于 max_candidates。空列表不证明符合条件的仓库不存在。
    所有本模块输出字段均要求显式提供，未知标量填 null、空列表填 []；
    导入的公共模型保留其原有字段默认值，不在此重新定义。
    """

    schema_version: SearchSchemaVersion = Field(
        description="本 search 输出的独立版本，显式填写 0.1",
    )
    candidates: list[RepoSearchCandidate]
    search_scope: list[str] = Field(
        description="本轮实际采用的检索路线、查询范围及完成情况摘要；"
        "各仓库的材料读取范围在 candidate.scan_scope；详细工具轨迹由 runner 保存",
    )
    pending_checks: list[str] = Field(
        description="搜索整体的未决事项，如某个 venue 目录访问失败或预算耗尽；"
        "不重复各 candidate 的局部待办",
    )


__all__ = [
    "DiscoverySpec",
    "SearchSchemaVersion",
    "MaterialReadStatus",
    "RepoReadmeSearchInfo",
    "RepoLicenseDeclaration",
    "RepoLicenseSearchInfo",
    "RepoPaperSearchHint",
    "RepoSearchCandidate",
    "RepoDiscoverySearchResult",
]