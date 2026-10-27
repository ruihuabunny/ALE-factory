"""Stage 6 hard-verifier construction agent 的输入与输出草案（0.1）。

Agent 读取公开任务、复现上下文、candidate 起点及 Stage 5 私有参考材料，
寻找可自动验证的科学目标，复用或编写检查程序，并保存实际自检证据。
agent_numerical_solutions/ 是参考材料入口之一，不自动视为无误的真值。

本模块仅声明字段、类型、基础约束及字段语义，不实现 agent、文件操作、
科学验收、评分执行或跨字段 validation。允许保存部分构造结果及具体缺口；
不要求引用唯一、历史对象逐字相等、hash 相等或重新运行整个 workflow。

职责约定：
- Stage 固定本次输入，管理 task/workflow 身份、版本、预算和实际路径。
- 大型数组、脚本和日志落盘，contract 只保存规格及可定位的引用。
- 数值检查通过 input_bindings 显式绑定公式操作数、实例身份及实际文件对象；
  原问题残差检查绑定问题数据，参考解比较绑定同一实例的参考结果。
- 公开任务与提交接口在 candidate rollout 前协调、固定；私有检查不增加
  未向 candidate 声明的科学要求、文件格式或必做步骤。
- 参考答案、verifier 程序和自检记录默认私有，只有明确的公开提交要求
  交给 task-prompt agent 或 stage 合入 TASK.md。
- 执行 candidate 代码时由运行层隔离私有参考材料；字段本身不提供隔离。
- 本文件是构造 agent 的 contract，不是运行时评分结果或 RL reward contract。
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ...quality_suitability_triage.common import ContractModel, NonEmptyStr


class HardVerifierSourceRef(ContractModel):
    """材料、公开任务字段或已写入文件的定位，不要求 agent 计算 hash。"""

    ref: NonEmptyStr = Field(description="调用方提供的材料引用或实际文件位置。")
    pointer: str = Field(
        default="",
        description="JSON Pointer、数组成员、函数、章节等内部位置；空值表示整份材料。",
    )


class HardVerifierRepositoryRoot(ContractModel):
    """Stage 提供的 candidate repo 入口；不由构造 agent 编造。"""

    repo_id: NonEmptyStr
    path: NonEmptyStr = Field(description="构造环境中该 candidate 初始 repo 的实际位置。")


class HardVerifierMaterialRoot(ContractModel):
    """可按需查找的私有参考目录，不要求预先展开全部文件。"""

    path: NonEmptyStr
    description: NonEmptyStr = Field(
        description="说明所属 repo 和材料用途，如成功 repo、agent_numerical_solutions/ 或运行记录。",
    )


class HardVerifierConstructionInput(ContractModel):
    """Stage 装配的一次固定输入；不是 agent 自行生成的字段。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr
    task_prompt_ref: HardVerifierSourceRef = Field(
        description="本次公开任务草案，含实际 completion criteria；输入 context 不能替代它。",
    )
    reproducibility_context_ref: HardVerifierSourceRef
    candidate_roots: list[HardVerifierRepositoryRoot] = Field(default_factory=list)
    reference_roots: list[HardVerifierMaterialRoot] = Field(
        default_factory=list,
        description="选定 Stage 5 成功状态、数值结果、问题数据及必要记录的私有入口。",
    )
    environment_ref: HardVerifierSourceRef = Field(
        description="可用依赖、solver、许可和运行约束；不能凭空假定联网或许可证可用。",
    )
    output_root: NonEmptyStr = Field(
        description="Stage 指定的私有输出目录；新 verifier 文件和自检产物在此落盘。",
    )


class HardVerifierCandidateArtifact(ContractModel):
    """Verifier 需要读取的候选产物，可通过一个结果索引定位大型文件。"""

    repo_id: NonEmptyStr
    path: NonEmptyStr = Field(
        description="相对于对应 candidate repo 的路径，如 reproduction/ 下的结果索引。",
    )
    selector: str = Field(
        default="",
        description="文件内的键、数组或记录选择方式；空值表示整个文件。",
    )
    description: NonEmptyStr = Field(description="对象的科学含义及读取范围。")


class HardVerifierInputBinding(ContractModel):
    """一个验证实例中，判据操作数与候选、原问题或参考文件的显式对应。

    各输入字典以 acceptance_rule 使用的操作数名称为键，例如 x_candidate、
    y_candidate、P、q、A 或 x_reference；值定位实际文件及内部对象。
    同一绑定内的对象属于同一实例，变量顺序、单位及缩放按 input_alignment
    解释。原问题与参考结果由构造端固定，candidate 按公开接口提供对应输出。

    原文或 repo 有适用误差定义时，绑定该计算实际需要的问题数据或参考量，
    不强制依赖 Stage 5 解。未提供适用误差定义而采用 Stage 5 sup-norm 比较时，
    显式绑定两端的可比较数值对象；Stage 5 结果的适用依据仍由 reference_artifacts
    记录。
    本模型不读取文件、不计算误差，也不新增跨字段一致性 validation。
    """

    instance_id: NonEmptyStr = Field(
        description=(
            "验证对象的稳定标识，通常沿用原问题的 instance ID。汇总检查可使用"
            "已定义的实例组标识，其成员及覆盖范围必须可定位；不按目录顺序猜测身份。"
        ),
    )
    candidate_inputs: dict[NonEmptyStr, HardVerifierCandidateArtifact] = Field(
        default_factory=dict,
        description="判据使用的候选操作数及其 repo、提交文件和内部 selector。",
    )
    problem_inputs: dict[NonEmptyStr, HardVerifierSourceRef] = Field(
        default_factory=dict,
        description="对应原问题的数值操作数，例如 QP 的 P、q、A、l、u；引用固定的问题数据。",
    )
    reference_inputs: dict[NonEmptyStr, HardVerifierSourceRef] = Field(
        default_factory=dict,
        description=(
            "判据使用的参考数值操作数，例如同一 instance 的 Stage 5 解及其数组位置；"
            "无参考解的原问题检查可为空。公式来源另由 reference_refs 记录。"
        ),
    )


class HardVerifierSubmissionInterface(ContractModel):
    """与公开任务协调的最小提交接口，不包含私有答案。"""

    public_requirements: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "需要写入 TASK.md 的明确提交要求。只声明验证实际需要的对象、格式和入口；"
            "不要求复制参考代码、固定解题路线或保存所有中间文件。"
        ),
    )
    required_artifacts: list[HardVerifierCandidateArtifact] = Field(default_factory=list)
    result_schema: NonEmptyStr = Field(
        description=(
            "候选结果的结构约定，包括实例标识、字段、形状、单位和变量顺序等必要定义。"
            "有适用论文或 repo 判据时，按其所需操作数确定提交文件和格式；采用 Stage 5 "
            "参考解距离比较时，默认沿用对应 agent_numerical_solutions 结果的数值结构，"
            "明确必要转换，并将格式要求公开而不公开参考答案。"
            "可描述现成格式，不要求统一 JSON；必须足够支持确定性读取。"
        ),
    )
    reader_ref: HardVerifierSourceRef | None = Field(
        default=None,
        description="实际读取程序的位置；若读取逻辑内置于 verifier 入口，可指向相应函数。",
    )


class HardVerifierReferenceArtifact(ContractModel):
    """实际采用的参考结果及其适用范围，不是扫描得到的全量文件列表。"""

    artifact_ref: HardVerifierSourceRef
    scope: NonEmptyStr = Field(description="对应的问题实例、实验条件、solver 或运行范围。")
    quantities: list[NonEmptyStr] = Field(
        default_factory=list,
        description="采用的数值量，例如解、目标值、残差或汇总统计量。",
    )
    verification_basis: NonEmptyStr = Field(
        description=(
            "选用该参考的实际依据，如问题数据上的残差核验、可信现成测试或相同问题的"
            "solver 交叉比较。仅存在文件或 Stage 5 声称成功，不自动证明数值正确。"
        ),
    )
    evidence_refs: list[HardVerifierSourceRef] = Field(default_factory=list)
    limitations: list[NonEmptyStr] = Field(
        default_factory=list,
        description="已知异常、精度限制、不一致实例或尚未核实的条件。",
    )


class HardVerifierTolerance(ContractModel):
    """某项数值阈值；具体使用公式由对应 acceptance_rule 明确。"""

    name: NonEmptyStr = Field(description="如 objective_atol、objective_rtol 或 feasibility_tol。")
    value: float = Field(ge=0, allow_inf_nan=False)
    definition: NonEmptyStr = Field(
        description="误差度量、范数、单位和归一化方式；相对误差还需说明接近零时的处理。",
    )
    basis: NonEmptyStr = Field(
        description="来自任务精度、科学定义或实际校准的依据，不为使参考通过而任意放宽。",
    )
    source_refs: list[HardVerifierSourceRef] = Field(default_factory=list)


class HardVerifierCheck(ContractModel):
    """一项可执行科学检查；方法由任务决定，不限定为参考解比较。"""

    check_id: NonEmptyStr
    target_refs: list[HardVerifierSourceRef] = Field(
        default_factory=list,
        description="定位公开任务中对应的 milestone 或 completion criterion，允许多对多映射。",
    )
    claim: NonEmptyStr = Field(description="明确检查什么科学命题及其适用范围。")
    method: NonEmptyStr = Field(
        description="如 existing_test、reference_comparison、invariant、residual 或它们的组合。",
    )
    required: bool = Field(default=True, description="是否必须通过；与 aggregation 一起固定。")
    candidate_inputs: list[HardVerifierCandidateArtifact] = Field(
        default_factory=list,
        description="本检查需要的候选产物；实例及判据操作数的具体对应由 input_bindings 表达。",
    )
    reference_refs: list[HardVerifierSourceRef] = Field(
        default_factory=list,
        description=(
            "实际使用的参考解、问题输入、定义或现成测试的来源；数值对象的具体对应由"
            "input_bindings 表达。无参考答案的性质检查可为空。"
        ),
    )
    input_bindings: list[HardVerifierInputBinding] | HardVerifierSourceRef = Field(
        default_factory=list,
        description=(
            "逐实例绑定候选输出与原问题或参考结果，并为 acceptance_rule 的数值操作数命名。"
            "可内联绑定列表，或引用已落盘、元素符合 HardVerifierInputBinding 的 JSON 数组；"
            "pointer 可定位文件内的该数组，批量实例不必全部内联。完整数值检查应覆盖实际"
            "判据需要的操作数和实例范围；空值仅表示尚未绑定或该检查不需要数值输入绑定。"
        ),
    )
    input_alignment: NonEmptyStr = Field(
        description=(
            "解释 input_bindings 中候选与参考或问题数据如何对齐，包括实例身份、覆盖范围、"
            "变量顺序、单位、缩放和实验协议等相关条件；不能仅按目录遍历顺序匹配。"
        ),
    )
    acceptance_rule: NonEmptyStr = Field(
        description=(
            "完整通过条件，写明比较量、公式、适用条件及非有限数值的处理。"
            "数值操作数沿用 input_bindings 中的名称，并说明组合及聚合方式。"
            "容差从 tolerances 引用；自然语言不直接作为 eval 代码执行。"
            "不默认解唯一或要求逐元素相等；随机结果写明种子、重复次数和统计判据。"
        ),
    )
    tolerances: list[HardVerifierTolerance] = Field(default_factory=list)
    implementation_ref: HardVerifierSourceRef = Field(
        description="已落盘的执行实现或复用测试的实际位置；仅有文字设计不等于已实现。",
    )


class HardVerifierExecution(ContractModel):
    """确定性 verifier 的调用约定；实际执行和预算控制由运行层负责。"""

    argv: list[NonEmptyStr] = Field(
        default_factory=list,
        description=(
            "参数数组，不是待 shell 展开的命令串。入口文件相对 output_root 定位；"
            "占位符及多 repo 输入映射在 argument_description 说明，由 stage 注入实际路径。"
        ),
    )
    argument_description: NonEmptyStr = Field(
        description="逐项说明 candidate 根、私有参考根、报告路径等参数及占位符替换规则。",
    )
    working_directory: str = Field(
        default=".",
        description="相对 output_root 的工作目录；不硬编码原 Stage 5 host 路径。",
    )
    requirements: list[NonEmptyStr] = Field(
        default_factory=list,
        description="实际依赖、运行环境及必要许可；优先复用已有数值结果，避免无依据的全量重跑。",
    )
    network_requirements: list[NonEmptyStr] = Field(
        default_factory=list,
        description="确需联网的操作或许可服务；无需求时为空，是否放行由 stage 配置决定。",
    )
    suggested_timeout_s: float | None = Field(
        default=None, gt=0, allow_inf_nan=False,
        description="建议的单次 verifier wall-time 上限，不是 candidate 预算或 agent 等待时间。",
    )
    report_description: NonEmptyStr = Field(
        description=(
            "机器可读报告的结构和写入位置。至少包含逐 check 的 pass/fail/error、"
            "实际指标、证据及整体结论；candidate 缺失或错误产物与 verifier 自身故障分别记录。"
            "退出码为零不能单独表示科学验收通过。"
        ),
    )


class HardVerifierAggregation(ContractModel):
    """在 rollout 前固定的汇总规则；空检查集合或未覆盖目标不自动通过。"""

    rule: NonEmptyStr = Field(
        description=(
            "如何汇总各 check，如所有 required checks 通过；说明检查范围和完整任务的关系。"
            "仅部分目标可验证时只能报告相应覆盖范围的结论，不能据此宣称完整任务通过。"
        ),
    )
    missing_submission_policy: NonEmptyStr = Field(
        description="缺少必要实例、遗漏产物或无法按公开接口读取时如何判定及汇总。",
    )
    execution_error_policy: NonEmptyStr = Field(
        description="Verifier 崩溃、依赖不可用、许可错误或自身超时如何保留 error；不能静默转为科学 fail/pass。",
    )


class HardVerifierSpec(ContractModel):
    """实际构建的 verifier 规格；是否已通过自检看独立 validation_runs。"""

    summary: NonEmptyStr
    submission_interface: HardVerifierSubmissionInterface
    reference_artifacts: list[HardVerifierReferenceArtifact] = Field(default_factory=list)
    checks: list[HardVerifierCheck] = Field(default_factory=list)
    execution: HardVerifierExecution
    aggregation: HardVerifierAggregation
    artifact_refs: list[HardVerifierSourceRef] = Field(
        default_factory=list,
        description="下游装配需要的实际程序、配置、reader 和必要私有数据；不内联大型文件。",
    )


class HardVerifierUncoveredTarget(ContractModel):
    """暂不能 hard-verify 的公开目标；不会自动降低或删除原任务要求。"""

    target_refs: list[HardVerifierSourceRef] = Field(default_factory=list)
    reason: NonEmptyStr
    needed_information: NonEmptyStr = Field(
        description="补充哪些信息、产物或检查方法后才可能验证；不自行补造答案。",
    )


class HardVerifierValidationRun(ContractModel):
    """构造端的实际自检记录；not_run 表示未执行，不能声称校准已通过。"""

    description: NonEmptyStr = Field(
        description="采用了什么输入及如何修改，例如参考结果、解扰动、遗漏实例或损坏产物。",
    )
    check_ids: list[NonEmptyStr] = Field(default_factory=list)
    input_refs: list[HardVerifierSourceRef] = Field(default_factory=list)
    expected_outcome: Literal["pass", "fail", "error"]
    observed_outcome: Literal["pass", "fail", "error", "not_run"]
    report_ref: HardVerifierSourceRef | None = None
    execution_record_ref: HardVerifierSourceRef | None = None
    note: str = Field(
        default="",
        description="预期与观察的差异、已知限制或未执行原因；不能把计划中的测试写成已执行。",
    )


class HardVerifierConstructionIssue(ContractModel):
    """具体缺口或冲突，不因非关键元数据缺失扩大阻塞范围。"""

    description: NonEmptyStr
    affected_target_refs: list[HardVerifierSourceRef] = Field(default_factory=list)
    source_refs: list[HardVerifierSourceRef] = Field(default_factory=list)
    needed_information: NonEmptyStr


class HardVerifierConstructionResult(ContractModel):
    """一次构造 agent 调用的输出；不是发布成功或候选通过的结论。"""

    schema_version: Literal["0.1"] = "0.1"
    input_id: NonEmptyStr
    verifier: HardVerifierSpec | None = Field(
        description="允许部分构建或为 null，保留已完成产物及缺口；非 null 不证明已可发布。",
    )
    uncovered_targets: list[HardVerifierUncoveredTarget] = Field(default_factory=list)
    validation_runs: list[HardVerifierValidationRun] = Field(
        default_factory=list,
        description=(
            "保存参考应通过、实际错误结果应失败、必要产物缺失等有意义的自检证据。"
            "这些是 verifier 质检样例，不扩展成新的 candidate 任务 variants。"
        ),
    )
    issues: list[HardVerifierConstructionIssue] = Field(default_factory=list)


__all__ = [
    "HardVerifierSourceRef",
    "HardVerifierRepositoryRoot",
    "HardVerifierMaterialRoot",
    "HardVerifierConstructionInput",
    "HardVerifierCandidateArtifact",
    "HardVerifierInputBinding",
    "HardVerifierSubmissionInterface",
    "HardVerifierReferenceArtifact",
    "HardVerifierTolerance",
    "HardVerifierCheck",
    "HardVerifierExecution",
    "HardVerifierAggregation",
    "HardVerifierSpec",
    "HardVerifierUncoveredTarget",
    "HardVerifierValidationRun",
    "HardVerifierConstructionIssue",
    "HardVerifierConstructionResult",
]