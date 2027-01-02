"""Stage 5 Router 和 Worker 共用的环境与尝试摘要。完整报告独立留存。"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Literal

from ..quality_suitability_triage.common import ContractModel, NonEmptyStr
from ..reproducibility_analysis.common import DocumentRef
from .env_build import EnvBuildExecutionStatus, EnvBuildResult, EnvReadinessStatus
from .env_inspection import EnvInspectionResult, EnvInspectionStatus, EnvSourceKind
from .reproduction_common import BaselineExecutionStatus
from .reproduction_history_context import ReproductionAttemptDiagnostic


class AttemptSummary(ContractModel):
    attempt_id: NonEmptyStr
    attempt_index: int
    summary: NonEmptyStr
    execution_status: BaselineExecutionStatus
    contract_status: Literal["valid", "needs_revision", "unavailable"]
    result_ref: DocumentRef | None
    raw_output_ref: DocumentRef | None
    validation_ref: DocumentRef | None
    execution_log_ref: DocumentRef | None
    runtime_ref: DocumentRef | None = None
    artifact_report_ref: DocumentRef | None = None
    diagnostics: list[ReproductionAttemptDiagnostic]


class EnvironmentScope(ContractModel):
    repo_id: NonEmptyStr


class DependencyFile(ContractModel):
    path: NonEmptyStr
    kind: EnvSourceKind
    ecosystem: str | None


class EnvironmentReadiness(ContractModel):
    sequence_id: str | None
    status: EnvReadinessStatus
    reason: str | None = None


class DependencyGap(ContractModel):
    status: Literal["open", "deferred", "fail", "unknown"]
    description: NonEmptyStr
    sequence_ids: list[str]
    related_requirements: list[str] | None = None
    follow_up: list[str] | None = None


class WorkerDependencies(ContractModel):
    """仅提供定位安装与构建入口的线索。实际运行入口以 resume 为准。"""

    files: list[DependencyFile]
    requirements: list[str]
    constraints: list[str]
    managers: list[str]


class RepositoryEnvironmentContext(ContractModel):
    scope: EnvironmentScope
    inspection_status: EnvInspectionStatus | None
    build_status: EnvBuildExecutionStatus | None
    readiness: list[EnvironmentReadiness]
    unresolved_dependencies: list[DependencyGap]
    dependencies: WorkerDependencies | None = None

    @staticmethod
    def _dependency_gaps(
        inspection: EnvInspectionResult | None, build: EnvBuildResult | None,
        *, router: bool,
    ) -> list[DependencyGap]:
        specs = {r.requirement_id: r.specification for r in inspection.requirements} if inspection else {}
        original = {i.issue_id: i for i in inspection.issues} if inspection else {}

        def related(ids: Iterable[str]) -> list[str] | None:
            return list(dict.fromkeys(specs[key] for key in ids if key in specs)) or None

        issues = build.issues if build else []
        checks = build.checks if build else []
        # 处置记录优先，已解决的旧失败和原 inspection 问题不再重复派发。
        handled = {key for issue in issues for key in issue.inspection_issue_ids}
        diagnosed = build.checks_with_disposition if build else set()
        relevant = {
            check.check_id: check for check in checks
            if check.requirement_ids
            or check.kind in {"runtime", "dependency", "compilation", "entrypoint", "rebuild"}
            or (check.required_for_readiness and check.result.status in {"fail", "unknown"})
        }
        gaps = []
        for issue in issues:
            if issue.status == "resolved":
                continue
            linked = [relevant[key] for key in issue.check_ids if key in relevant]
            if not linked and not issue.inspection_issue_ids:
                # 完成构建后的论文、工作区采集等交接项没有依赖关联。
                # 构建中断或未留下检查时，仍保留可能是唯一线索的未关联问题。
                if issue.check_ids or (checks and build and build.execution_status == "completed"):
                    continue
            related_issues = [original[key] for key in issue.inspection_issue_ids if key in original]
            gaps.append(DependencyGap(
                status=issue.status, description=issue.description,
                sequence_ids=list(dict.fromkeys(c.sequence_id for c in linked if c.sequence_id)),
                related_requirements=related(key for item in [*related_issues, *linked]
                                             for key in item.requirement_ids),
                follow_up=None if router else [issue.disposition],
            ))
        for check in relevant.values():
            result = check.result
            if check.check_id in diagnosed or result.status == "not_applicable":
                continue
            if result.status == "pass" and not result.pending_checks:
                continue
            gaps.append(DependencyGap(
                status="unknown" if result.status == "pass" else result.status,
                description=result.reason if result.status != "pass" else " ".join(result.pending_checks),
                sequence_ids=[check.sequence_id] if check.sequence_id else [],
                related_requirements=related(check.requirement_ids),
                follow_up=None if router or result.status == "pass" else result.pending_checks or None,
            ))
        for item in original.values():
            if item.issue_id not in handled:
                gaps.append(DependencyGap(
                    status="open", description=item.description, sequence_ids=[],
                    related_requirements=related(item.requirement_ids),
                    follow_up=None if router else [item.required_follow_up],
                ))
        return gaps

    @classmethod
    def from_reports(
        cls, repo_id: str, inspection: EnvInspectionResult | None, build: EnvBuildResult | None,
        *, router: bool,
    ) -> RepositoryEnvironmentContext:
        gaps = cls._dependency_gaps(inspection, build, router=router)
        dependencies = None
        if not router:
            sources = inspection.sources if inspection else []
            requirements = inspection.requirements if inspection else []
            dependencies = WorkerDependencies(
                files=[DependencyFile.model_validate(s, from_attributes=True) for s in sources
                       if s.kind != "source_code"],
                requirements=[r.specification for r in requirements if r.role == "requirement"],
                constraints=[r.specification for r in requirements if r.role == "constraint"],
                managers=build.environment.managers if build and build.environment else [],
            )
        return cls(
            scope=EnvironmentScope(repo_id=repo_id),
            inspection_status=inspection.inspection_status if inspection else None,
            build_status=build.execution_status if build else None,
            readiness=[EnvironmentReadiness(sequence_id=r.sequence_id, status=r.status,
                                            reason=r.reason if r.status != "ready" and not gaps else None)
                       for r in build.readiness] if build else [],
            unresolved_dependencies=gaps, dependencies=dependencies,
        )


class WorkflowEnvironmentContext(ContractModel):
    repositories: list[RepositoryEnvironmentContext]


class BaselineAgentContext(ContractModel):
    """仅投影环境与历史记录。调度、预算和工作区状态另由 stage 提供。"""

    environment: RepositoryEnvironmentContext | WorkflowEnvironmentContext
    latest: AttemptSummary | None
    history: list[AttemptSummary]
