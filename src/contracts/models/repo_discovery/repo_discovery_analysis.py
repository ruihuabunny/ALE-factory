"""Repo discovery 与论文关联阶段的 contracts（设计修订版 0.2）。

运行要求：Python >= 3.10，Pydantic >= 2。

数据流：
    DiscoverySpec -> agent -> RepoDiscoveryAnalysis
    collector 身份/快照 + analysis -> stage -> RepoManifest
    manifest + assessment_policy -> stage -> RepoAssessment

本版约定：
    1. AssessmentProbe 是一个对象的一组评估，每个维度使用 ProbeResult。
    2. 论文身份确认、repo-paper 关系确认、workflow-result 关系确认分别记录。
    3. EvidenceRef 直接嵌入使用它的对象；不再使用悬空的 evidence_refs。
    4. Agent 不输出准入 decision；stage 依据版本化策略计算决定。
    5. Discovery 的可靠性判断仅限声明的材料和检查范围；科研质量深评、
       正式许可准入、实际复现分别交给后续对应阶段。

迁移说明：
    这是结构变更，schema_version 更新为 0.2；接入项目时同步配置、prompt、
    schema 导出及调用代码。RepoManifest 的稳定仓库 ID 位于
    repo_identity.source_id。candidate_workflows 现在包含 WorkflowAnalysis。

本模块只负责字段、类型和基础约束。以下语义校验留在现有 validation 模块：
    - paper_id、dataset_id、workflow_id 在一次 analysis 内分别唯一；引用可解析。
    - paper_result_refs 的 paper_id 必须同时出现在该 workflow.paper_refs 中。
    - 同一 analysis 中重复出现的 evidence_id 必须指向同一份证据记录。
    - pass/fail 有支持证据；unknown 说明未决问题；未检查不能默认为 pass。
    - confirmed 身份/关系有对应来源；论文版本与结果引用保持一致。
    - RepoAssessment 的 source_id/commit_sha 与所引用 manifest 一致；
      repo_probe 和 workflow_probe 转存对应的 agent 判断，不独立重判。
    - blocking_check_ids 和 decision 符合 assessment_policy_ref 声明的规则。
      任一局部 fail 不自动拒绝整个 repo；未评估的 workflow 不视为 reject。
"""

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


SchemaVersion = Literal["0.2"]
ProbeStatus = Literal["pass", "fail", "unknown", "not_applicable"]
AdmissionDecision = Literal["proceed", "reject", "needs_review"]
ResolutionStatus = Literal["unconfirmed", "confirmed", "conflicting"]


class ContractModel(BaseModel):
    """共享基础配置；跨对象规则由 validation 模块核验。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DiscoverySpec(ContractModel):
    """一次搜索的输入；对应 repo_discovery.yaml 中的检索配置。"""

    schema_version: SchemaVersion = "0.2"
    # 各列表内部取并集，venue/year/subject 等不同维度按搜索策略组合。
    venues: list[str] = Field(min_length=1, description="目标 journal/conference 等")
    publication_years: list[int] = Field(default_factory=list)
    subjects: list[str] = Field(default_factory=list, description="目标研究主题")
    keywords: list[str] = Field(default_factory=list, description="搜索扩展词")
    seed_repositories: list[HttpUrl] = Field(default_factory=list)
    max_candidates: int = Field(
        default=20, ge=1, description="最多处理的去重后仓库数，含 seeds"
    )


class EvidenceRef(ContractModel):
    """可定位的仓库、论文、数据集或外部材料证据。"""

    evidence_id: str = Field(min_length=1)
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


def _unassessed_probe() -> ProbeResult:
    """为尚未评估的维度生成独立的 unknown 记录。"""
    return ProbeResult(
        status="unknown", reason="本次尚未评估；需检查对应材料并补充依据。"
    )


class AssessmentProbe(ContractModel):
    """一个 repo/paper/dataset/workflow 的一组初步评估；外层提供对象身份。

    维度名就是稳定名称，不再给整组配置一个含义模糊的 check_id。
    不适用的维度显式填写 not_applicable，适用但未检查的填写 unknown。
    pass 只表示该维度在已声明的初筛范围内得到支持，不是科研结论认证。
    """

    topic_relevance: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="研究主题/用途是否符合 DiscoverySpec.subjects；venue/year 单独检查",
    )
    source_reliability: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="对象来源是否可追溯，身份与来源声明是否一致；第三方来源不自动失败",
    )
    data_reliability: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="初查数据来源、版本、处理说明是否清楚一致；不表示已审计数据真实性",
    )
    method_rigor: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="初查方法、假设、实验条件的说明及明显矛盾；深层正确性留待质量评估",
    )
    result_reliability: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="初查结果、方法和实验是否可对应，以及已有验证记录；不表示已复现",
    )


class RepoIdentity(ContractModel):
    """由 collector/stage 填写的单个仓库身份。"""

    source_id: str = Field(min_length=1, description="如 github:<稳定 repository ID>")
    repo_url: HttpUrl
    owner: str = Field(min_length=1)
    name: str = Field(min_length=1)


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


class DatasetIdentity(ContractModel):
    """单个数据集的身份；对应论文通过 paper_refs 关联。"""

    name: str | None = None
    url: HttpUrl | None = None
    persistent_id: str | None = Field(default=None, description="如 DOI 或数据源稳定标识")
    version: str | None = None


class RepoPaperRelation(ContractModel):
    """当前固定版本仓库与一篇候选论文版本的关系。

    relation_type 表达关系内容，status 表达该关系是否已经核实。
    confirmed + cites_only 仅确认引用关系，不满足实现关系要求。
    作者身份与实现覆盖程度分别表达；README 的自述须按 declared 记录。
    """

    relation_type: Literal[
        "implements",
        "partially_implements",
        "extends",
        "uses_method",
        "cites_only",
        "unknown",
    ] = "unknown"
    implementation_origin: Literal["author", "third_party", "unknown"] = "unknown"
    status: ResolutionStatus = "unconfirmed"
    implementation_scope: str | None = Field(
        default=None, description="涉及的算法、模块或实验，以及尚未覆盖的部分"
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class CandidatePaper(ContractModel):
    """一篇可能相关的论文；论文身份和 repo-paper 关联分别核验。"""

    paper_id: str = Field(min_length=1, description="本次 analysis 内唯一，如 paper_1")
    paper_identity: PaperIdentity
    identity_status: ResolutionStatus = "unconfirmed"
    research_problem: str | None = None
    contribution_summary: str | None = None
    repo_relation: RepoPaperRelation = Field(default_factory=RepoPaperRelation)
    paper_probe: AssessmentProbe = Field(default_factory=AssessmentProbe)
    venue_match: ProbeResult = Field(
        default_factory=_unassessed_probe, description="venue 是否符合本次 DiscoverySpec"
    )
    year_match: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="发表年份是否符合本次 DiscoverySpec；无年份限制可填 not_applicable",
    )
    evidence: list[EvidenceRef] = Field(
        default_factory=list, description="论文身份、研究内容和贡献概述的来源"
    )
    pending_checks: list[str] = Field(default_factory=list)


class CandidateDataset(ContractModel):
    """一个候选数据集；被论文提到不表示已下载或可以再分发。"""

    dataset_id: str = Field(min_length=1, description="本次 analysis 内唯一，如 data_1")
    dataset_identity: DatasetIdentity
    identity_status: ResolutionStatus = "unconfirmed"
    usage_summary: str | None = None
    paper_refs: list[str] = Field(
        default_factory=list, description="关联的 CandidatePaper.paper_id；线索由 evidence 支持"
    )
    access_notes: list[str] = Field(default_factory=list)
    dataset_probe: AssessmentProbe = Field(default_factory=AssessmentProbe)
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class PaperResultRef(ContractModel):
    """一个 workflow 候选对应的论文结果；不表示该结果已经复现。"""

    paper_id: str = Field(min_length=1, description="引用本次 analysis 的 paper_id")
    location: str = Field(min_length=1, description="如 Table 2 / Figure 3 / Section 4.1")
    summary: str = Field(min_length=1, description="结果含义，以及与该 workflow 的关系")
    status: ResolutionStatus = "unconfirmed"
    evidence: list[EvidenceRef] = Field(default_factory=list)
    pending_checks: list[str] = Field(default_factory=list)


class WorkflowCandidate(ContractModel):
    """单个候选实验的内容和需求；不包含 stage 的准入决定。"""

    workflow_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    summary: str = Field(min_length=1, description="实验目的和涉及的科学问题")
    entrypoint: str | None = Field(default=None, description="快照内候选入口；未确认用 None")
    paper_refs: list[str] = Field(default_factory=list, description="关联的候选 paper_id")
    dataset_refs: list[str] = Field(default_factory=list, description="关联的候选 dataset_id")
    paper_result_refs: list[PaperResultRef] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list, description="候选输入、配置、权重等")
    expected_outputs: list[str] = Field(
        default_factory=list, description="预期文件、指标或图表；不等于已经设计好 verifier"
    )

    # True/False 是需求判断，None 是未知；是否准入取决于执行策略。
    # 这些需求针对实验执行，不针对调用 LLM 的推理硬件。
    requires_gpu: bool | None = None
    requires_physical_experiment: bool | None = None
    requires_login_at_runtime: bool | None = None
    requires_live_service_at_runtime: bool | None = None

    preparation_notes: list[str] = Field(
        default_factory=list, description="一次性数据/权重准备条件，与运行时依赖分开"
    )
    evidence: list[EvidenceRef] = Field(
        default_factory=list, description="入口、资源需求、输入输出及关联线索的证据"
    )
    pending_checks: list[str] = Field(default_factory=list)


class WorkflowAnalysis(ContractModel):
    """Agent 对单个 workflow 的输出：候选信息 + 成组评估。"""

    workflow_info: WorkflowCandidate
    workflow_probe: AssessmentProbe = Field(default_factory=AssessmentProbe)


class RepoDiscoveryAnalysis(ContractModel):
    """Agent 对 stage 提供的固定仓库快照的分析；不重填 collector 的仓库身份。"""

    schema_version: SchemaVersion  # Agent 显式输出格式版本。
    repo_summary: str | None = Field(
        default=None, description="仓库用途、实现内容及覆盖范围的概述"
    )
    repo_probe: AssessmentProbe
    candidate_workflows: list[WorkflowAnalysis] = Field(
        description="本次识别的候选实验；[] 不证明整个仓库不存在可用实验"
    )
    paper_hints: list[CandidatePaper] = Field(
        description="含已确认或尚未确认的候选论文；状态在各候选对象内表达"
    )
    dataset_hints: list[CandidateDataset]
    evidence: list[EvidenceRef] = Field(
        default_factory=list,
        description="支持 repo_summary 等仓库整体描述的证据；不是其他对象的引用注册表",
    )
    scan_scope: list[str] = Field(
        description="实际读取的材料和范围；包括论文/外部来源，目录名不代表全部读过"
    )
    pending_checks: list[str] = Field(description="未决事项、读取失败及后续核验动作")


class RepoManifest(ContractModel):
    """Stage 组装的固定版本仓库档案：确定性身份/快照 + agent 分析。"""

    schema_version: SchemaVersion = "0.2"
    repo_identity: RepoIdentity
    commit_sha: str = Field(min_length=1, description="完整固定 SHA；实际存在性由 stage 核验")
    snapshot_ref: str = Field(
        min_length=1, description="固定源码快照引用；仓库相对路径均以此快照根目录为起点"
    )
    discovered_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    readme_files: list[str] = Field(default_factory=list)
    dependency_files: list[str] = Field(default_factory=list)
    license_files: list[str] = Field(default_factory=list)
    collection_scope: list[str] = Field(
        default_factory=list, description="collector 扫描范围，与 agent 的 scan_scope 区分"
    )
    collection_status: Literal["partial", "complete"] = Field(
        default="partial", description="complete 只表示声明的采集范围完成"
    )
    collection_pending_checks: list[str] = Field(default_factory=list)

    analysis: RepoDiscoveryAnalysis
    discovery_config: DiscoverySpec
    discovery_policy_ref: str | None = Field(
        default=None, description="版本化的搜索、采集及分析策略引用"
    )
    stage_run_ref: str | None = Field(default=None, min_length=1)


class WorkflowAssessment(ContractModel):
    """Stage 对单个已有 workflow 的准入评估；详细候选信息保存在 manifest。"""

    workflow_id: str = Field(
        min_length=1, description="对应 manifest.analysis.candidate_workflows 中的 workflow_id"
    )
    workflow_probe: AssessmentProbe = Field(
        description="转存相应 WorkflowAnalysis.workflow_probe；不另行生成一套同名判断"
    )
    decision: AdmissionDecision = Field(description="由 stage 根据 assessment_policy 计算")
    decision_reason: str = Field(min_length=1)
    blocking_check_ids: list[str] = Field(
        default_factory=list,
        description="策略中定义的稳定检查名，如 topic_relevance、cpu_only；不是证据 ID",
    )


class RepoAssessment(ContractModel):
    """Stage 依据固定 manifest 和准入策略生成的前期报告。

    proceed：仓库级必选检查满足，且至少一个 workflow 可继续。
    reject：有确定的仓库级阻塞，或已经充分核验没有可继续的 workflow。
    needs_review：证据不足或冲突，尚不能作出上述决定。

    具体必选维度、资源限制、论文关联要求、unknown/not_applicable 的处理，
    由 assessment_policy_ref 规定；仅本次必选项参与硬准入。
    未完成的科研深评不自动阻止 discovery 进入后续质量评估。
    """

    schema_version: SchemaVersion = "0.2"
    assessment_id: str = Field(min_length=1)
    manifest_ref: str = Field(min_length=1, description="输入 RepoManifest 的固定版本引用")
    source_id: str = Field(
        min_length=1, description="与输入 manifest.repo_identity.source_id 相同"
    )
    commit_sha: str = Field(min_length=1, description="与输入 manifest.commit_sha 相同")
    assessed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    assessment_policy_ref: str = Field(
        min_length=1, description="本次实际使用的版本化准入规则，含检查名、必选项及聚合规则"
    )

    repo_probe: AssessmentProbe = Field(
        description="转存 manifest.analysis.repo_probe；论文/数据集评估从 manifest 读取"
    )
    repo_code_license_precheck: ProbeResult = Field(
        default_factory=_unassessed_probe,
        description="可选的仓库代码商业使用许可初筛；证据须说明范围，不覆盖数据/权重，"
        "不替代 license_gate 的正式决定；尚未检查保持 unknown",
    )
    workflow_assessments: list[WorkflowAssessment] = Field(default_factory=list)

    decision: AdmissionDecision
    decision_reason: str = Field(min_length=1)
    blocking_check_ids: list[str] = Field(
        default_factory=list,
        description="仓库级策略检查名；workflow 级阻塞记录在各自 WorkflowAssessment",
    )
    stage_run_ref: str | None = Field(default=None, min_length=1)