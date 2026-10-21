"""License evidence, policy, and decisions for fixed workflow materials.

LicenseInfo 保存许可事实及覆盖缺口；LicenseGatePolicy 定义所需用途和动作；
LicenseGateDecision 由 evaluator 生成。工厂许可准入对 allow/review 同等
直接放行，reject 跳过；后续分析、构建和复现不因许可 review 再次阻塞。
放行不改写原始许可决定、权限证据、待查项或义务的事实状态。
"""

from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field

from ..repo_discovery.common import PaperIdentity
from ..repo_discovery.repo_discovery_analysis import DatasetIdentity, RepoIdentity


SCHEMA_VERSION = Literal["0.2"]
NonEmptyStr = Annotated[str, Field(min_length=1)]
UseScenario = Literal["academic", "commercial"]
UseAction = Literal["execute", "modify", "redistribute"]
MaterialType = Literal["paper", "repo", "dataset"]
PermissionStatus = Literal["allowed", "conditional", "prohibited", "unknown"]
GateOutcome = Literal["allow", "review", "reject"]
ObligationType = Literal[
    "attribution",
    "include_license",
    "include_notices",
    "mark_changes",
    "provide_source",
    "same_license",
    "other",
]


class ContractModel(BaseModel):
    """共享基础配置；跨对象及业务规则由 validation / evaluator 核验。"""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_default=True,
    )


class EvidenceRef(ContractModel):
    """可定位到指定版本材料的证据；summary 是解释，quote 是原文摘录。"""

    evidence_id: NonEmptyStr
    location: NonEmptyStr = Field(
        description="快照内相对路径加行号、外部 URL 加章节/页码，或履行义务的产物定位。"
    )
    summary: NonEmptyStr = Field(description="证据内容及其支持的具体判断。")
    quote: NonEmptyStr | None = Field(default=None, description="可选的原文摘录。")
    source_version: NonEmptyStr | None = Field(
        default=None,
        description="外部材料的版本或内容哈希；仓库快照证据使用 LicenseInfo.commit_sha。",
    )


class ApplicableScope(ContractModel):
    """许可证覆盖的材料范围；用途和动作由 PermissionAssessment 表达。"""

    scope_id: NonEmptyStr = Field(description="本次 LicenseInfo 内唯一的材料范围标识。")
    applicable_scope: NonEmptyStr = Field(
        description="覆盖范围说明，如仓库自有源码、论文全文或某个数据子集。"
    )
    locations: list[NonEmptyStr] = Field(
        min_length=1,
        description="该范围对应的文件、目录、章节、URL 或数据子集定位；不解释为 glob。",
    )
    applicable_evidence: list[EvidenceRef] = Field(
        description="支持覆盖范围的证据；空列表表示范围声明尚未得到证实。"
    )


class UserObligation(ContractModel):
    """在父权限评估的用途和动作下，已确认适用的一项许可义务。

    obligation_trigger 保留触发条件说明，evaluator 不自行解析这段自然语言。
    如果触发条件尚未确定，父 PermissionAssessment 应为 unknown，并记录待查项。
    other 表示当前枚举未覆盖的义务，应进入人工或专门规则检查。
    """

    obligation_id: NonEmptyStr
    obligation_type: ObligationType
    trigger_actions: list[UseAction] = Field(min_length=1)
    obligation_trigger: NonEmptyStr = Field(description="许可原文所规定的触发条件。")
    obligation_description: NonEmptyStr = Field(description="具体需要履行的内容及范围。")
    evidence: list[EvidenceRef] = Field(min_length=1)


class PermissionAssessment(ContractModel):
    """针对父 LicenseAssessment 的范围及所选授权路径，评估一个用途和动作。

    execute 指运行代码或将数据用于实验；不将其视为复制、训练或再分发等
    其他权利的通用授权。超出 UseAction 的用途需扩展 contract 或进入 review。
    academic / commercial 是用途标签，两者并非互斥的法律分类；需要时分别评估。

    allowed：该动作已确认获准，且没有在该上下文触发的许可义务。
    conditional：该动作获准且存在适用义务；即使已履行，也保留义务及此状态。
    prohibited：有证据明确不允许该动作。
    unknown：证据、解释或条件尚不充分；未发现许可证也属于此类。
    """

    scenario: UseScenario
    action: UseAction
    status: PermissionStatus
    reason_summary: NonEmptyStr
    evidence: list[EvidenceRef]
    obligations: list[UserObligation] = Field(
        description="明确提交列表；空列表仅在权限评估完成后表示没有适用义务。"
    )
    pending_checks: list[NonEmptyStr] = Field(description="仅记录影响本条权限判断的待查事项。")


class LicenseAssessment(ContractModel):
    """一个明确材料范围及一条所选授权路径的评估。

    license_expression 记录来源声明，如 MIT OR Apache-2.0。
    selected_expression 记录实际评估采用的路径，如 MIT。没有选择项时两者相同。
    AND 要求完整保留累计义务，WITH 必须保留例外；自定义条款可使用 LicenseRef。
    多个 LicenseAssessment 不自动构成 OR；不同文件的授权范围必须分别说明。
    """

    assessment_id: NonEmptyStr
    license_name: NonEmptyStr | None = Field(default=None, description="便于展示的许可名称。")
    license_expression: NonEmptyStr | None = Field(
        default=None,
        description="完整 SPDX 表达式；未知时为 null。语法及条款对应关系由 validation 核验。",
    )
    selected_expression: NonEmptyStr | None = Field(
        default=None,
        description="所有 permissions 共同采用的授权路径；尚未选定时为 null。",
    )
    license_evidence: list[EvidenceRef] = Field(description="支持许可声明及表达式的来源证据。")
    applicable_scope: ApplicableScope
    permissions: list[PermissionAssessment] = Field(min_length=1)



class PaperLicenseInfo(ContractModel):
    """本次使用的一篇论文及其许可评估。"""

    paper_id: NonEmptyStr = Field(
        description="沿用输入 manifest.analysis.paper_hints 中的 paper_id。"
    )
    paper_identity: PaperIdentity
    paper_licenses: list[LicenseAssessment] = Field(
        description="空列表表示尚无可用评估，不表示论文可以自由使用。"
    )


class DatasetLicenseInfo(ContractModel):
    """本次使用的一个数据集及其许可评估。"""

    dataset_id: NonEmptyStr = Field(
        description="沿用输入 manifest.analysis.dataset_hints 中的 dataset_id。"
    )
    dataset_identity: DatasetIdentity
    dataset_licenses: list[LicenseAssessment] = Field(
        description="空列表表示尚无可用评估，不表示数据集可以自由使用。"
    )


class LicenseInfo(ContractModel):
    """固定 manifest 下，指定 workflows 所涉及材料的许可信息。

    来源、commit、workflow 与材料身份沿用调用方绑定；agent 提供评估事实，
    evaluator 再生成 LicenseGateDecision。覆盖缺口和未知权限必须保留，
    后续分析继续进行不使这些字段自动变为 complete 或 allowed。
    """

    schema_version: SCHEMA_VERSION

    manifest_ref: NonEmptyStr = Field(
        description="输入 RepoManifest JSON 的可解析路径或 URI。"
    )
    manifest_sha256: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="输入 manifest 文件原始字节的 SHA-256。"
    )

    workflow_ids: list[NonEmptyStr] = Field(
        min_length=1,
        description=(
            "调用方指定的本次评估目标；"
            "沿用 manifest 中的 workflow_id，列表内不得重复。"
        ),
    )

    repo_identity: RepoIdentity
    commit_sha: str = Field(
        pattern=r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$",
        description="与输入 manifest.commit_sha 一致的完整 Git commit ID。",
    )
    repo_licenses: list[LicenseAssessment]

    papers: list[PaperLicenseInfo] = Field(
        description="本次实际使用的论文清单；必须显式提交。"
    )
    datasets: list[DatasetLicenseInfo] = Field(
        description="本次实际使用的数据集清单；必须显式提交。"
    )

    coverage_status: Literal["complete", "incomplete"] = Field(
        description="预定检查范围的材料覆盖是否完整；不表示授权获准。"
    )
    checked_scope: list[NonEmptyStr] = Field(
        description="已完成证据检查的 scope_id，可包含权限仍未知的范围。"
    )
    pending_checks: list[NonEmptyStr] = Field(
        description="缺失材料、未知范围、版本未固定等整体待查项。"
    )


class LicenseUseRequirement(ContractModel):
    """对某类材料要求的用途和动作；evaluator 展开到本次实际使用的各个范围。

    repo、paper、dataset 可指定不同动作。不得只遍历已有评估来判断覆盖完整，
    还必须与工作流的材料清单核对。datasets=[] 只有确实不使用数据集时才可满足
    数据集要求；不等同于数据集清单尚未采集。
    """

    material_type: MaterialType
    scenario: UseScenario
    actions: list[UseAction] = Field(min_length=1)


class LicenseGatePolicy(ContractModel):
    """准入规则，不包含某个仓库的评估结果。

    allow_with_plan 允许接纳具有明确义务处理计划的材料；不能代替实际履行。
    accepted_obligations 只列出流程有能力落实的义务类型，不表示豁免。
    同一义务类型的具体要求仍需核验，不能只按类型名称自动认可。
    默认将未知、覆盖不完整及有条件授权记录为 review。工厂下游准入
    将 allow/review 同等放行；原始 review 和未决事实不会因此改为 allow。
    """

    schema_version: SCHEMA_VERSION
    policy_id: NonEmptyStr
    policy_version: NonEmptyStr = Field(description="规则内容版本，与 schema_version 分开。")
    required_uses: list[LicenseUseRequirement] = Field(min_length=1)
    accepted_obligations: list[ObligationType] = Field(default_factory=list)
    on_unknown: Literal["review", "reject"] = "review"
    on_incomplete: Literal["review", "reject"] = "review"
    on_conditional: Literal["review", "allow_with_plan"] = "review"


class ObligationHandling(ContractModel):
    """义务的履行记录或处理计划；通过 obligation_id 关联被选中路径中的义务。"""

    obligation_id: NonEmptyStr
    status: Literal["fulfilled", "planned", "unresolved"]
    handling_description: NonEmptyStr = Field(description="履行措施、实施计划或当前阻碍。")
    due_before: UseAction = Field(description="必须在该动作首次发生前完成，不隐含动作顺序。")
    evidence: list[EvidenceRef] = Field(description="履行证据；计划或未解决状态可为空。")


class LicenseGateDecision(ContractModel):
    """evaluator 生成的许可准入结果，保留实际规则及评估依据。

    allow 表示满足本次 policy 的准入要求，仍须遵守适用义务及履行时点；
    review 表示尚有待核对事实或义务；reject 表示未满足当前 policy。不能
    仅凭 reject 推断某许可证在法律上禁止商用，reason_summary 须说明原因。

    工厂许可准入将 allow/review 同等直接放行，reject 跳过；后续阶段
    不再以同一许可 review 或附带待查项阻止分析、环境构建和复现实验。
    这不把 review 改为 allow，也不宣称许可事实已核实或义务已履行。
    下游须保留 policy、license_info、pending_checks 和 obligation_handling
    的原始范围及状态。其他阶段的 review 不适用本许可准入规则。
    模型结构校验不代替跨对象 semantic validation 或 evaluator 的决定。
    """

    schema_version: SCHEMA_VERSION
    decision: GateOutcome
    reason_summary: NonEmptyStr
    policy: LicenseGatePolicy
    license_info: LicenseInfo
    evaluated_scope: list[NonEmptyStr] = Field(
        description="本次决策实际覆盖的 scope_id；必须覆盖 policy 所需材料，不能自行缩小。"
    )
    obligation_handling: list[ObligationHandling]
    pending_checks: list[NonEmptyStr] = Field(description="本次许可判断仍未解决的待查项；allow/review 放行后继续保留，不重新阻断下游，也不视为已关闭。")