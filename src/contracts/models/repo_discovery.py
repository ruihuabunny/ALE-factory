"""Contract scaffold for the repo_discovery stage.

Goal:
    Specify the planned RepoManifest describing a candidate source repository
    using objective, traceable metadata rather than an unstructured summary.

Planned data:
    Repository identity and URL, owner, discovery source, frozen commit SHA,
    repository snapshot reference, language and topic metadata, relevant files,
    README and paper links, available workflows, and evidence references.
    Record discovery time and upstream provenance so later stages examine the
    same source version. Discovery does not establish license approval or
    scientific quality.

Producer:
    src/stages/repo_discovery/discover.py, with semantic discovery judgments
    supported by src/agents/repo_discovery.py. Deterministic collectors remain
    responsible for repository metadata and commit identity.

Consumers:
    src/stages/license_gate/hard_license_gate.py applies the mandatory license
    gate. Subsequent stages retain RepoManifest as the repository identity and
    provenance for their own artifacts.
"""

from typing import Literal
from datetime import datetime, timezone
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl
)

class DiscoverySpec(BaseModel):
    """一次搜索的输入；对应 repo_discovery.yaml 中的检索配置。"""

    model_config = ConfigDict(extra="forbid")

    # 多个 venues / 年份各自取并集，再组合筛选；年份指论文发表年份。
    venues: list[str] = Field(min_length=1, description="论文发表所在的journal/conference/...")
    publication_years: list[int] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list, description="相关性判断的研究主题")
    keywords: list[str] = Field(default_factory=list, description="搜索扩展词，不要求全部出现")

    # 可以不填；没有 seed 时得到 []。HttpUrl 检查 URL 形式，不检查实际可访问性。
    seed_repositories: list[HttpUrl] = Field(default_factory=list)
    max_candidates: int = Field(default=20, ge=1, description="最多处理的去重后仓库数，含 seeds")
    schema_version: Literal["0.1"] = "0.1"



class EvidenceRef(BaseModel):
    """一条可定位的证据；ID 供相关性判断或 workflow 引用。"""

    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(min_length=1)
    location: str = Field(
        min_length=1,
        description="固定快照内的相对文件路径及位置，或外部来源 URL",
    )
    summary: str = Field(min_length=1, description="说明证据内容，以及它支持哪个判断")
    basis: Literal["observed", "declared", "inferred"] = Field(
        description="直接观察、文档声明、或基于材料的推断；均不代表实验已运行成功",
    )

class WorkflowCandidate(BaseModel):
    """一个候选实验工作流；需求判断仅适用于该工作流。"""

    model_config = ConfigDict(extra="forbid")

    workflow_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    entrypoint: str | None = Field(default=None, description="候选脚本路径；未确认时为 None")

    # True / False 表示当前证据支持的结论；None 表示尚未确定。
    # 限制针对实验执行，不针对调用 LLM 所使用的推理硬件。
    requires_gpu: bool | None = None
    requires_physical_experiment: bool | None = None
    requires_login_at_runtime: bool | None = None
    requires_live_service_at_runtime: bool | None = None

    # 一次性的输入准备条件单独记录，不混同于实验运行时的服务依赖。
    preparation_notes: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)



class AssessmentCheck(BaseModel):
    """一项有证据支持的检查；pass 不代表实验已经成功运行。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    check_id: str = Field(
        min_length=1,
        description="稳定检查名；在同一组 repo_checks 或 workflow.checks 内唯一",
    )
    status: Literal["pass", "fail", "unknown", "not_applicable"] = Field(
        description="通过、不通过、尚未确定、不适用；未发现信息不能自动算作 fail",
    )
    reason: str = Field(min_length=1, description="判断原因，并说明实际检查范围")
    evidence_refs: list[str] = Field(
        default_factory=list,
        description="引用本份 RepoAssessment.evidence 中的 evidence_id",
    )
    pending_checks: list[str] = Field(
        default_factory=list,
        description="尚需核验的问题或动作；unknown 时应说明如何进一步确认",
    )

class WorkflowAssessment(BaseModel):
    """一个候选实验的评估；使用 manifest 中已有的 workflow_id。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    workflow_id: str = Field(min_length=1)
    checks: list[AssessmentCheck] = Field(default_factory=list)
    decision: Literal["advance", "reject", "needs_review"] = Field(
        description="继续后续分析、当前策略下拒绝、需要补充核验；由 stage 计算",
    )
    decision_reason: str = Field(min_length=1)
    blocking_check_ids: list[str] = Field(
        default_factory=list,
        description="当前阻止继续的本 workflow 检查项；由 stage 按准入配置填写",
    )


class RepoAssessment(BaseModel):
    """固定版本仓库的前期评估报告；允许只保留部分候选 workflow。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # 1. 身份、输入和策略溯源；由 stage 填写。
    schema_version: Literal["0.1"] = "0.1"
    assessment_id: str = Field(min_length=1)
    manifest_ref: str = Field(
        min_length=1,
        description="输入 RepoManifest 的固定版本工件引用，不使用含义可变的 latest",
    )
    source_id: str = Field(min_length=1, description="与输入 manifest.source_id 相同")
    commit_sha: str = Field(min_length=1, description="与输入 manifest.commit_sha 相同")
    assessed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    policy_ref: str = Field(
        min_length=1,
        description="本次实际采用的版本化准入配置引用；应能恢复必选检查和判断规则",
    )

    # 2. 仓库层面与 workflow 层面的检查结果。
    # repo_checks 建议从 source_inspectable、license_policy_compatible 开始。
    # 授权检查的 reason/evidence 应写明检查范围；仓库代码的授权结论不能
    # 自动覆盖外部数据、模型权重或依赖，必要时为它们增加单独检查项。
    repo_checks: list[AssessmentCheck] = Field(default_factory=list)
    workflow_assessments: list[WorkflowAssessment] = Field(default_factory=list)

    # 3. 汇总结论，由 stage 按 policy_ref 计算。
    # advance：仓库当前必选项满足，且至少一个 workflow 可以继续。
    # reject：存在确定的仓库级阻塞，或已确认没有可继续的候选 workflow。
    # needs_review：尚不能得出上述结论，需要补充材料或核验。
    # 未评估的候选 workflow 不应被默认为 reject。
    decision: Literal["advance", "reject", "needs_review"]
    decision_reason: str = Field(min_length=1)

    # 4. 证据与执行日志。
    # EvidenceRef 复用上一版的定义，不要在原文件中再定义一次。
    # 沿用 manifest 的证据时，将所引用的 EvidenceRef 也复制到此列表；
    # 这让报告内部的 evidence_refs 可以独立解析。
    # 仓库内 location 相对于输入 manifest.snapshot_ref；外部材料用 URL。
    evidence: list["EvidenceRef"] = Field(default_factory=list)
    stage_run_ref: str | None = Field(default=None, min_length=1)


class RepoDiscoveryAnalysis(BaseModel):
    """对单个固定版本仓库的一次分析，由 repo discovery agent 输出。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # Agent 必须显式输出版本；它描述本分析对象的格式。
    schema_version: Literal["0.1"]
    is_relevant: bool | None = Field(
        description="是否符合输入 DiscoverySpec 的研究范围；尚不能确定时填写 null",
    )
    relevance_reason: str = Field(
        min_length=1,
        description="说明相关、不相关或无法判断的原因，以及实际检查范围",
    )
    relevance_evidence_refs: list[str] = Field(
        description="引用本对象 evidence 列表中的 evidence_id",
    )
    candidate_workflows: list[WorkflowCandidate] = Field(
        description="本次识别出的候选实验；[] 不代表整个仓库不存在可用实验",
    )
    paper_hints: list[str] = Field(
        description="待 paper_linking 核实的论文标题、标识或 URL；尚未确认绑定关系",
    )
    dataset_hints: list[str] = Field(
        description="识别到的数据集名称、快照内相对路径或外部 URL，供后续核验",
    )
    evidence: list[EvidenceRef] = Field(
        description="本次分析的证据；仓库内位置相对于 stage 提供的固定源码快照",
    )
    scan_scope: list[str] = Field(
        description="Agent 实际检查的文件、目录及范围；仅列目录不代表读过全部文件",
    )
    pending_checks: list[str] = Field(
        description="分析中的未决事项、读取失败或需要进一步检查的材料",
    )

class RepoManifest(BaseModel):
    """固定版本仓库档案，由 discovery stage 组装并保存。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    # 仓库身份及版本由确定性 collector / stage 填写。
    schema_version: Literal["0.1"] = "0.1"
    source_id: str = Field(
        min_length=1, description="例如 github:<稳定 repository ID>",
    )
    repo_url: HttpUrl
    commit_sha: str = Field(
        min_length=1, description="完整固定 commit SHA；实际存在性由 stage 核验",
    )
    snapshot_ref: str = Field(
        min_length=1,
        description="固定源码快照的持久位置或工件引用；文件路径均相对于解压后的源码根目录",
    )
    discovered_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
    )

    # 程序采集记录。发现文件不等于 agent 已阅读，也不等于许可证已批准。
    readme_files: list[str] = Field(default_factory=list)
    dependency_files: list[str] = Field(default_factory=list)
    license_files: list[str] = Field(default_factory=list)
    collection_scope: list[str] = Field(
        default_factory=list,
        description="程序实际扫描的目录、文件及操作范围；与 analysis.scan_scope 分开",
    )
    collection_status: Literal["partial", "complete"] = Field(
        default="partial",
        description="complete 仅表示声明的 collection_scope 内采集完成，不代表完成科研分析",
    )
    collection_pending_checks: list[str] = Field(
        default_factory=list, description="程序采集中的遗漏、失败及待补充材料",
    )

    # 组合而非复制字段；调用方必须显式提供本次 agent 分析。
    analysis: RepoDiscoveryAnalysis

    # 配置快照、实际策略引用和运行溯源由 stage 填写。
    discovery_config: DiscoverySpec
    policy_ref: str | None = Field(
        default=None, description="本次使用的版本化准入策略引用；可暂未设置",
    )
    stage_run_ref: str | None = Field(
        default=None, description="生成本档案的 StageRun 引用",
    )