"""Task-suitability requirements for quality_suitability_triage.

规则保存用户要求；ALE_suitability.py 保存候选内容和 CheckResult。
本模块只依赖 common.py，不导入分析模型，不执行语义验证或准入判断。

triage.py 从本模块导入 SuitabilityPolicy、ExecutionConstraints；common.py
只提供共享基础类型。execution_constraints 和固定版本 budget_profile_ref
在 TriagePolicy 配置一次；本模块不重复预算数值。

准入聚合约定（由 stage evaluator 实现）：
1. execution、materials 和整体 coverage 面向 TriageInput 的固定 scope。
2. sequential_milestone_candidates 是同一 scope 的备选方案。每个方案分别
   应用 construction 规则及其 verification；某个备选失败不否决其他方案。
3. 方案必须覆盖既定 scope，不能通过删除困难目标、遗漏评分或扩大材料范围
   获得通过。新增材料和用途仍需经过上游相应检查。
4. viable 仅指序列级 decision=allow 的候选，用于 min_viable_sequences
   计数；不是下游全部可分析候选。整体 allow/review 可进入复现分析，
   显式选择可包含 review/reject 候选；整体 reject 进入 repair 规划。合法 defer 保留
   unknown，由 evaluator 生成 DeferredCheck，不表示已复现或达到发布条件。
5. 空列表、非法引用、缺失检查和不满足数量要求必须分别处理。引用和结构错误
   不能靠关闭 CheckRule 绕过；覆盖不足按 TriagePolicy.on_incomplete 处理。

基础字段约束由模型负责；ID、条件适用性、证据、范围、计数和模式一致性
统一交给 src/contracts/validation/quality_suitability_triage/ 及 evaluator。
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import Field

from .common import (
    BlockingAction,
    CheckRule,
    ContractModel,
    _coverage_rule,
    _deferred_rule,
)


# 由规则和结果共同使用，暂放本文件以保持 common.py 无需新增类型。
# "unknown" 不属于允许值；分析端尚未确定 grading mode 时使用 None。
GradingMode = Literal["hard", "llm", "hybrid"]

VariationAxis = Literal[
    "mathematical_assumptions",
    "problem_formulation",
    "problem_structure",
    "problem_scale",  # 维度、样本量、时间跨度；不自动等于 agent 难度增加。
    "numerical_regime",  # 条件数、刚性、尺度差异、接近退化等。
    "data_distribution",
    "data_quality",
    "algorithmic_component",
    "implementation_state",  # 起始代码的完成度或缺陷状态。
    "resource_budget",
    "accuracy_requirement",
    "interface_contract",
    "evaluation_metric",
    "comparison_baseline",
    "evaluation_protocol",  # 划分、重复实验、验证协议；避免泛指整个 setup。
    "boundary_initial_conditions",
]


def _applicable_deferred_rule() -> CheckRule:
    """仅在已证明不适用时允许 N/A；信息不足仍为 unknown。"""

    return CheckRule(
        on_unknown="defer",
        defer_to="reproducibility_analysis",
        allow_not_applicable=True,
    )


class ExecutionConstraints(ContractModel):
    """选定工作流的实验与评测要求；不限制调用 agent 模型的推理硬件。

    runtime 指实验与评测运行期。准备阶段的下载或登录需求另在分析中记录，
    不能据此假定运行期也允许联网、登录或访问外部服务。
    """

    require_cpu_only: bool = True
    require_code_only: bool = True
    allow_login_at_runtime: bool = False
    allow_live_service_at_runtime: bool = False


class ExecutionPolicy(ContractModel):
    """对应 SuitabilityAnalysis.execution。

    cpu/code 约束关闭时，相应检查可说明理由后使用 not_applicable；
    未确认硬件或实验需求不能当作不适用。资源预算解析失败属于输入准备
    错误，不是可延期的资源需求未知。安装和执行结果由后续阶段核验。
    """

    cpu_compatibility: CheckRule = Field(default_factory=_applicable_deferred_rule)
    code_only_compatibility: CheckRule = Field(
        default_factory=_applicable_deferred_rule
    )
    runtime_accessibility: CheckRule = Field(default_factory=_deferred_rule)
    resource_feasibility: CheckRule = Field(default_factory=_deferred_rule)


class MaterialPolicy(ContractModel):
    """对应 SuitabilityAnalysis.materials；材料可获得性不代替许可判断。"""

    data_availability: CheckRule = Field(
        default_factory=_applicable_deferred_rule,
        description="仅确认无需数据材料时可为 N/A；清单为空不能证明无数据依赖。",
    )
    dependency_feasibility: CheckRule = Field(default_factory=_deferred_rule)


class MilestonePolicy(ContractModel):
    """统一应用到每个候选序列的每个 PotentialMilestone。"""

    task_boundary_clarity: CheckRule = Field(default_factory=CheckRule)


class VariantPolicy(ContractModel):
    """统一应用到每个候选序列内部的备选 VariantProbe。

    feasibility 判定每个 probe 是否可用于支持 variant_potential，而非要求
    每个备选变体都成功。只有 construction.variant_potential.required=True
    时，下方最低数量才参与候选序列的强制准入。可计数 probe 必须有真实
    改动、合法目标引用、适用的验证思路，且 feasibility=pass；unknown、
    重复描述或 allowed_axes 之外的 probe 不计数。未允许的轴可以保留在报告。
    required=False 不关闭 probe 结构、引用和证据自洽性校验。
    """

    allowed_axes: list[VariationAxis] = Field(
        default_factory=lambda: list(get_args(VariationAxis)), min_length=1
    )
    feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review")
    )
    min_feasible_variants: int = Field(default=1, ge=1)


class TaskConstructionPolicy(ContractModel):
    """统一规则，应用到每个 SequentialMilestonesCandidate。

    scope_alignment 检查整个候选是否覆盖输入要求；sequence_boundary_clarity
    检查整个序列的起点、终点和完成标准；milestones.task_boundary_clarity
    检查单个里程碑的输入、可修改部分和输出，三者不互相代替。
    min_milestones 约束每个候选；有两个编号并不证明存在实质的顺序依赖。
    """

    scope_alignment: CheckRule = Field(default_factory=CheckRule)
    sequence_boundary_clarity: CheckRule = Field(default_factory=CheckRule)
    sequential_dependency_clarity: CheckRule = Field(default_factory=CheckRule)
    substantive_work_potential: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="检查有意义的任务工作量，不据此声称已测得 agent 难度。",
    )
    milestones: MilestonePolicy = Field(default_factory=MilestonePolicy)
    min_milestones: int = Field(default=2, ge=1)
    variant_potential: CheckRule = Field(
        default_factory=lambda: CheckRule(
            required=False, on_fail="review", allow_not_applicable=True
        ),
        description="默认作为分析信息；启用后须有符合 variants 要求的具体 probe。",
    )
    variants: VariantPolicy = Field(default_factory=VariantPolicy)


class MilestoneVerificationPolicy(ContractModel):
    """逐里程碑应用，字段对应 MilestoneVerificationPotential。

    默认允许 hard/hybrid。proposed_grading_mode=None 表示尚未确定，不能
    自动推断为 hard，也不能因此给模式相关检查填 N/A。

    模式已确认后：
    - hard：硬验证器检查适用；LLM 和 hybrid aggregation 检查为 N/A。
    - llm：LLM 检查适用；硬验证器和 hybrid aggregation 检查为 N/A。
    - hybrid：硬验证器、LLM 和 aggregation 三项均适用。

    CheckRule 决定适用检查如何参与准入；allow_not_applicable 不允许跳过
    当前模式需要的检查。模式与 N/A 的一致性不是可以关闭的规则。
    oracle 可以是数学性质、参考实现、可信求解器、已知答案或评价准则。
    不强制每个任务使用论文/原仓库作为参考，也不重复评判其授权。
    """

    allowed_grading_modes: list[GradingMode] = Field(
        default_factory=lambda: ["hard", "hybrid"], min_length=1
    )
    grading_mode_compatibility: CheckRule = Field(default_factory=CheckRule)
    hard_verifier_feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(allow_not_applicable=True)
    )
    llm_judge_feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(
            on_fail="review", allow_not_applicable=True
        )
    )
    hybrid_aggregation_clarity: CheckRule = Field(
        default_factory=lambda: CheckRule(allow_not_applicable=True)
    )
    oracle_feasibility: CheckRule = Field(default_factory=CheckRule)
    reference_material_sufficiency: CheckRule = Field(
        default_factory=lambda: CheckRule(
            required=False, on_fail="review", allow_not_applicable=True
        ),
        description="仅评估参考论文/代码的技术充分性；不是 license gate。",
    )
    hidden_test_feasibility: CheckRule = Field(
        default_factory=lambda: CheckRule(on_fail="review"),
        description="检查隐藏评测输入/条件及其判定依据的构建潜力。",
    )


class TaskVerificationPolicy(ContractModel):
    """统一应用到每个 TaskVerificationPotential，按 sequence_id 关联。

    每个候选序列恰有一份 verification；其中每个 milestone 恰有一份
    评分分析。coverage 检查里程碑及需要验收的输出覆盖，不代表检查均通过。
    原始产物是否存在、运行是否稳定和隔离是否实际生效，仍须后续执行验证。
    """

    milestones: MilestoneVerificationPolicy = Field(
        default_factory=MilestoneVerificationPolicy
    )
    grading_repeatability: CheckRule = Field(default_factory=_deferred_rule)
    answer_isolation_feasibility: CheckRule = Field(default_factory=CheckRule)
    coverage: CheckRule = Field(default_factory=_coverage_rule)


class SuitabilityPolicy(ContractModel):
    """一个固定 workflow scope 的适用性准入规则。

    全局检查先按各自 CheckRule 处理。候选序列的 construction 与其对应的
    verification 联合形成该候选的局部 decision。只有序列级 allow 计入
    min_viable_sequences；review/reject 不计入，合法延期不改写 unknown。
    该计数不负责选定后续分析候选：整体报告允许交接时，调用方可显式选择
    待修复的 review 候选，并保留其问题与原始决定。

    候选覆盖完整但序列级 allow 的方案数量不足时，使用
    on_insufficient_viable_sequences。缺失本应报告的检查/verification 则按
    TriagePolicy.on_incomplete 处理；非法引用仍是验证错误。
    本模型不保存 viable_sequence_ids、最终 decision 或 DeferredCheck。
    """

    execution: ExecutionPolicy = Field(default_factory=ExecutionPolicy)
    materials: MaterialPolicy = Field(default_factory=MaterialPolicy)
    task_construction: TaskConstructionPolicy = Field(
        default_factory=TaskConstructionPolicy
    )
    task_verification: TaskVerificationPolicy = Field(
        default_factory=TaskVerificationPolicy
    )
    min_viable_sequences: int = Field(default=1, ge=1)
    on_insufficient_viable_sequences: BlockingAction = "review"
    coverage: CheckRule = Field(default_factory=_coverage_rule)


# 左侧相对 TriagePolicy.suitability；右侧相对 SuitabilityAnalysis。
# [*] 只表示声明式逐项展开，不能用 eval 执行。
# verification 必须按 sequence_id/milestone_id 连接，不能按列表的位置连接。
# 此表不是“所有展开结果取 AND”：候选和变体按上述备选语义分别聚合。
SUITABILITY_CHECK_PATHS: dict[str, str] = {
    "execution.cpu_compatibility": "execution.cpu_compatibility",
    "execution.code_only_compatibility": "execution.code_only_compatibility",
    "execution.runtime_accessibility": "execution.runtime_accessibility",
    "execution.resource_feasibility": "execution.resource_feasibility",
    "materials.data_availability": "materials.data_availability",
    "materials.dependency_feasibility": "materials.dependency_feasibility",
    "task_construction.scope_alignment":
        "task_construction.sequential_milestone_candidates[*].scope_alignment",
    "task_construction.sequence_boundary_clarity":
        "task_construction.sequential_milestone_candidates[*].sequence_boundary_clarity",
    "task_construction.sequential_dependency_clarity":
        "task_construction.sequential_milestone_candidates[*].sequential_dependency_clarity",
    "task_construction.substantive_work_potential":
        "task_construction.sequential_milestone_candidates[*].substantive_work_potential",
    "task_construction.milestones.task_boundary_clarity":
        "task_construction.sequential_milestone_candidates[*].milestones[*].task_boundary_clarity",
    "task_construction.variant_potential":
        "task_construction.sequential_milestone_candidates[*].variant_potential",
    "task_construction.variants.feasibility":
        "task_construction.sequential_milestone_candidates[*].variant_probes[*].feasibility",
    "task_verification.milestones.grading_mode_compatibility":
        "task_verification[*].milestones[*].grading_mode_compatibility",
    "task_verification.milestones.hard_verifier_feasibility":
        "task_verification[*].milestones[*].hard_verifier_feasibility",
    "task_verification.milestones.llm_judge_feasibility":
        "task_verification[*].milestones[*].llm_judge_feasibility",
    "task_verification.milestones.hybrid_aggregation_clarity":
        "task_verification[*].milestones[*].hybrid_aggregation_clarity",
    "task_verification.milestones.oracle_feasibility":
        "task_verification[*].milestones[*].oracle_feasibility",
    "task_verification.milestones.reference_material_sufficiency":
        "task_verification[*].milestones[*].reference_material_sufficiency",
    "task_verification.milestones.hidden_test_feasibility":
        "task_verification[*].milestones[*].hidden_test_feasibility",
    "task_verification.grading_repeatability":
        "task_verification[*].grading_repeatability",
    "task_verification.answer_isolation_feasibility":
        "task_verification[*].answer_isolation_feasibility",
    "task_verification.coverage": "task_verification[*].coverage",
    "coverage": "coverage",
}


# 键相对 TaskVerificationPolicy.milestones。仅对已确定的 mode 生效；
# 未列入当前 mode 的条件检查须有合理 N/A，mode=None 时须保留未知。
GRADING_MODE_CHECK_APPLICABILITY: dict[str, tuple[GradingMode, ...]] = {
    "hard_verifier_feasibility": ("hard", "hybrid"),
    "llm_judge_feasibility": ("llm", "hybrid"),
    "hybrid_aggregation_clarity": ("hybrid",),
}


__all__ = [
    "ExecutionConstraints",
    "ExecutionPolicy",
    "MaterialPolicy",
    "MilestonePolicy",
    "VariantPolicy",
    "TaskConstructionPolicy",
    "MilestoneVerificationPolicy",
    "TaskVerificationPolicy",
    "SuitabilityPolicy",
    "GradingMode",
    "VariationAxis",
    "SUITABILITY_CHECK_PATHS",
    "GRADING_MODE_CHECK_APPLICABILITY",
]

