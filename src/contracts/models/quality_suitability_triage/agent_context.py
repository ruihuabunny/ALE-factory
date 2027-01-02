"""Stage 3 的模型输入视图。完整来源、许可决定与 evaluator 规则由 stage 保存。"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import Field

from ..repo_discovery.common import PaperIdentity
from ..repo_discovery.repo_discovery_analysis import (
    CandidatePaper,
    DatasetIdentity,
    RepoIdentity,
    RepoManifest,
    WorkflowCandidate,
)
from .common import ContractModel, GitCommitSha, NonEmptyStr
from .quality_policy import AlignmentRequirements, QualityPolicy
from .suitability_policy import ExecutionConstraints, GradingMode, VariationAxis
from .triage import TriageInput, TriagePolicy, TriageScope


class PaperContext(ContractModel):
    paper_id: NonEmptyStr
    paper_identity: PaperIdentity


class DatasetContext(ContractModel):
    """保留登记身份供引用。选中范围由 scope.dataset_ids 单独给出。"""

    dataset_id: NonEmptyStr
    dataset_identity: DatasetIdentity
    paper_refs: list[NonEmptyStr]
    usage_summary: str | None
    access_notes: list[str]


class QualityRequirements(ContractModel):
    min_experiments: int = Field(ge=1)
    min_evaluations: int = Field(ge=1)
    require_experiment_evaluation_alignments: bool
    require_paper_code_checks: bool
    required_aspects: AlignmentRequirements

    @classmethod
    def from_policy(cls, policy: QualityPolicy) -> QualityRequirements:
        return cls(
            min_experiments=policy.min_experiments,
            min_evaluations=policy.min_evaluations,
            require_experiment_evaluation_alignments=policy.experiment_evaluation_alignments.required,
            require_paper_code_checks=policy.paper_code_alignment.checks.required,
            required_aspects=policy.paper_code_alignment.required_aspects,
        )


class SuitabilityRequirements(ContractModel):
    execution_constraints: ExecutionConstraints
    budget_profile_ref: NonEmptyStr
    min_viable_sequences: int = Field(ge=1)
    min_milestones: int = Field(ge=1)
    require_variant_potential: bool
    allowed_axes: list[VariationAxis] = Field(min_length=1)
    min_feasible_variants: int = Field(ge=1)
    allowed_grading_modes: list[GradingMode] = Field(min_length=1)

    @classmethod
    def from_policy(cls, policy: TriagePolicy) -> SuitabilityRequirements:
        construction = policy.suitability.task_construction
        return cls(
            execution_constraints=policy.execution_constraints,
            budget_profile_ref=policy.budget_profile_ref,
            min_viable_sequences=policy.suitability.min_viable_sequences,
            min_milestones=construction.min_milestones,
            require_variant_potential=construction.variant_potential.required,
            allowed_axes=construction.variants.allowed_axes,
            min_feasible_variants=construction.variants.min_feasible_variants,
            allowed_grading_modes=policy.suitability.task_verification.milestones.allowed_grading_modes,
        )


class WorkflowContext(ContractModel):
    """供分析和下游规划共用的单个 workflow 及数据索引，选中范围仍由 scope 指定。"""

    workflow_info: WorkflowCandidate
    repo_identity: RepoIdentity
    repo_summary: str | None
    manifest_ref: NonEmptyStr
    datasets: list[DatasetContext]

    @classmethod
    def from_inputs(cls, triage_input: TriageInput, manifest: RepoManifest) -> WorkflowContext:
        analysis = manifest.analysis
        workflow_id = triage_input.scope.workflow_id
        workflow = next((w.workflow_info for w in analysis.candidate_workflows
                         if w.workflow_info.workflow_id == workflow_id), None)
        if workflow is None:
            raise ValueError(f"Unknown workflow_id: {workflow_id!r}")
        return cls.from_selection(manifest, workflow, manifest_ref=triage_input.manifest_ref)

    @classmethod
    def from_selection(
        cls, manifest: RepoManifest, workflow: WorkflowCandidate, *, manifest_ref: str,
    ) -> WorkflowContext:
        return cls(
            workflow_info=workflow,
            repo_identity=manifest.repo_identity,
            repo_summary=manifest.analysis.repo_summary,
            manifest_ref=manifest_ref,
            datasets=[DatasetContext.model_validate(d, from_attributes=True) for d in manifest.analysis.dataset_hints],
        )


class TriageAgentContext(WorkflowContext):
    """仅在调用时生成。质量分析只附本篇身份，适用性分析按 scope 顺序附全部选定论文。"""

    scope: TriageScope
    commit_sha: GitCommitSha
    papers: list[PaperContext] = Field(min_length=1)
    requirements: QualityRequirements | SuitabilityRequirements

    @classmethod
    def from_inputs(
        cls, triage_input: TriageInput, manifest: RepoManifest, *, paper_id: str | None = None,
    ) -> TriageAgentContext:
        """独立调用时从 manifest 解析，stage 已有选择结果时直接使用 from_selection。"""
        papers = {p.paper_id: p for p in manifest.analysis.paper_hints}
        return cls.from_selection(
            triage_input, WorkflowContext.from_inputs(triage_input, manifest),
            [papers[key] for key in triage_input.scope.paper_ids], paper_id=paper_id,
        )

    @classmethod
    def from_selection(
        cls, triage_input: TriageInput, workflow: WorkflowContext, papers: Sequence[CandidatePaper],
        *, paper_id: str | None = None,
    ) -> TriageAgentContext:
        """使用 connector 的选定顺序，每次调用只复制本次模型可见的内容。"""
        scope = triage_input.scope
        policy = triage_input.policy
        if paper_id is not None and paper_id not in scope.paper_ids:
            raise ValueError(f"paper_id is outside the selected scope: {paper_id!r}")
        return cls(
            **dict(workflow),
            scope=scope,
            commit_sha=triage_input.commit_sha,
            papers=[PaperContext.model_validate(p, from_attributes=True) for p in papers
                    if paper_id is None or p.paper_id == paper_id],
            requirements=(QualityRequirements.from_policy(policy.quality) if paper_id is not None
                          else SuitabilityRequirements.from_policy(policy)),
        ).model_copy(deep=True)
