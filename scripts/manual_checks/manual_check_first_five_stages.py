"""Live continuity check: discovery -> license -> triage -> planning -> baseline.

从项目根目录运行：
    python scripts/manual_checks/manual_check_first_five_stages.py --check-only
    python scripts/manual_checks/manual_check_first_five_stages.py
    python scripts/manual_checks/manual_check_first_five_stages.py --config configs/configs.yaml
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --no-reuse --first-three-check runs/.../manual_check.json
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --no-reuse --first-three-check runs/.../manual_check.json \
        --analysis-batch runs/.../batch.json
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --rerun-check runs/.../manual_check.json --list-workflows
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --rerun-check runs/.../manual_check.json --workflow-id workflow_1

默认读取 configs/configs.yaml，统一引用各阶段 YAML 和联调选项。
优先级为显式 CLI > 总配置 > 各阶段配置/默认值。相对路径统一相对于开发
仓库根目录；从其他目录启动不会改变含义。--no-reuse 忽略总配置的 reuse
组，仍可显式传入 CLI 复用路径。配置中的未来 stage 不会由此脚本自动运行。

--check-only 只检查配置、入口、prompt/schema；不要求 token，不调用模型或
网络，不创建输出目录。正式运行会调用真实 agent、fork/clone、构建各 repo
自己的 .venv 并执行实验。GitHub token 依次取 GITHUB_TOKEN、GH_TOKEN、
gh auth token；只在内存中传给 GitHubClient，不写入配置或运行索引。

随附总配置搜索一个候选；workflow 数量和运行耗时仍由实际产物决定。模型/effort/
时间额度来自各 stage YAML。--max-job-workers 覆盖 Stage 2--5 的 workflow
并发，--max-codex-processes 覆盖五阶段进程配额。总配置对应值为 null 时
保留各阶段默认值；--max-candidates 未设置且总配置为 null 时继承 discovery。
Stage 4 YAML 的旧 inputs 不用于新链路：选择本次 triage 的全部候选序列，
包括 review/reject。Stage 5 选择 retained analysis.plan 的全部最终序列，
保留 stopped/failed 报告中的已接受计划，不执行 pending candidate 草稿。

--rerun-check 从旧 manual_check.json（也可用 progress/check-*.json）复用
Stage 1--4 的四个路径，忽略总配置 reuse；不复用旧 Stage 5 workspace/attempt。
--workflow-id 可重复，精确选择本次 Stage 5 的 workflow；--source-id 可限定
来源仓库（例如 github:123），跨仓库同名时必须指定。未指定筛选则仍跑全部。
筛选在创建 handoff/workspace、fork/clone 和启动 sandbox 之前生效，不缩减
所选 workflow 内的 sequences 或依赖 repo。未选中项不算 Stage 5 覆盖缺口。
--list-workflows 读取 --analysis-batch 或 --rerun-check 的已有报告，列出
source_id、workflow_id、Stage 4 状态和保留序列数；不要求 token/Codex，
不调用模型、网络或创建运行目录。上述筛选不改变 Stage 1--4 的执行范围；
只重跑 Stage 5 时请配合 --rerun-check 或显式复用四个上游路径。

执行目录必须在总配置或 CLI 中明确声明：source_repo_only/--source-repo-only
表示本次只登记各 workflow 的
discovery 来源 repo，不能用于依赖额外独立 repo 的 workflow。多 repo 使用
--baseline-bindings YAML/JSON；所有 source_id 必须来自本次已核验、未被许可
gate reject 的 discovery/license 产物，review 保留原状态，不能改写成 allow。
paper_ids 使用目标 workflow 的命名空间。例如：
    workflows:
      - source_id: github:123
        workflow_id: workflow_1
        repositories:
          - {repo_id: source, source_id: 'github:123', repo_path: repos/source, paper_ids: all}
          - {repo_id: helper, source_id: 'github:456', repo_path: repos/helper, paper_ids: []}
        sequence_repo_ids: all  # 或最终 sequence_id -> [repo_id, ...] 的完整映射
该文件必须覆盖本次选中且有保留计划的 workflow；不按同名 workflow_id 合并。

reference_criteria_refs 使用每条最终序列原有的全部 completion_criteria_refs；
空列表保持为空，不能支持 pass。环境检查固定覆盖 runtime/dependency/
entrypoint/smoke_test；只有 dependency 可按实际无依赖声明 not_applicable。

所有记录放在总配置 manual_check.output_root/check-*（随附值 runs/integration），
执行工作区默认在相邻 ALE-factory-workspaces/workspaces。不可覆盖的进度快照位于 progress/；
integration_config.json 保存本次配置引用及合并后的参数；
结束写 manual_check.json。默认 Stage 5 分配新 workspace，不自动 resume。
--resume-check OLD/manual_check.json [--workflow-id ID] 显式续跑旧 Stage 5；
--resume-run OLD/baseline/workflows/.../run 可直接指定单个 run。
续跑复用原 workspace、repo 环境、固定输入与完整 attempt/Git 操作历史，
不再运行 Stage 1--4、fork/clone 或 env build。新日志追加到原 run 的 calls/、
attempts/、events/；manual_check.json 和 baseline/batch.json 原位更新，
attempt 从 N+1 编号；YAML attempt_limit 表示额外允许的轮数，时间/token/
router/停滞额度重新分配。旧结果、registry 和索引快照保留；不自动重放旧 Git request。
支持 --check-only/--list-workflows；不要求 GitHub token。原 workspace 必须还在，
已有 pending dispatch 或 sandbox 清理未确认时先报错，不能跳过未结束的 attempt。
同一个 manual_check.json/run 可反复续跑；每轮预算与结果保存在原 run/resumes/。
退出码：0=五阶段衔接检查完成；1=执行/契约/衔接错误；2=覆盖未完成；130=取消。
0 不代表科学验收 pass；sequence reproduction/completion 及未关闭问题单列。
"""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from importlib import import_module
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from time import monotonic
import traceback
from typing import Any, cast

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.manual_checks import manual_check_first_three_stages as first
from src.config.baseline_options import BaselineRunOptions
from src.config.config_loader import (
    baseline_runtime_snapshot, load_baseline_reproduction_config, load_budget_profile,
    load_integration_config, load_license_gate_config, load_repo_discovery_config,
    load_reproducibility_analysis_config, read_config_mapping,
)
from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.env_build import WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef, SequenceRepositoryBinding
from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.repo_discovery import DiscoverySpec, RepoManifest
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.models.workspace import WorkflowRef
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    make_reproduction_output_check, read_verified,
)
from src.contracts.validation.reproducibility_analysis.run import StageValidators, validate_stage_validators
from src.integrations.github import GitHubClient
from src.runtime.codex_runner import CodexRunCancelled
from src.stages.env_building_and_baseline_reproduction.baseline_collection import (
    collect_baseline_reproduction_input, select_repository_input,
)
from src.stages.env_building_and_baseline_reproduction.baseline_reproduction import baseline_document_reader
from src.stages.env_building_and_baseline_reproduction.batch import BaselineBatchJob, run_baseline_reproduction_batch
from src.stages.env_building_and_baseline_reproduction.create_workspace import WorkspaceCreationRequest
from src.stages.env_building_and_baseline_reproduction.registry import read_attempt_history
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader, require_separate, write_json
from src.stages.license_gate.batch import run_license_gate_batch
from src.stages.quality_suitability_triage.batch import (
    jobs_from_license_batch, load_batch_config, run_quality_suitability_triage_batch,
)
from src.stages.repo_discovery.discover import discover
from src.stages.reproducibility_analysis.batch import run_reproducibility_batch
from src.stages.reproducibility_analysis.collection import PreparedReproducibilityInput, collect_reproducibility_input


STAGE_CONFIG_ARGS = {
    "repo_discovery": "discovery_config",
    "license_gate": "license_config",
    "quality_suitability_triage": "triage_config",
    "reproducibility_analysis": "analysis_config",
    "env_building_and_baseline_reproduction": "baseline_config",
}


def path(value: str | Path) -> Path:
    value = Path(value).expanduser()
    return (value if value.is_absolute() else PROJECT_ROOT / value).resolve()


def require(condition: object, message: str) -> None:
    if not condition:
        raise ValueError(message)


def reference(file: Path) -> DocumentRef:
    return DocumentRef(ref=str(file), sha256=sha256(file.read_bytes()).hexdigest())


def failure(exc: BaseException) -> dict[str, Any]:
    return dict(type=type(exc).__name__, message=str(exc), traceback="".join(traceback.format_exception(exc)))


def identity(*parts: str) -> str:
    return sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Settings:
    spec: DiscoverySpec
    discovery_runtime: dict[str, Any]
    analysis: dict[str, Any]
    validators: StageValidators
    baseline: BaselineRunOptions
    bindings: dict[tuple[str, str], dict[str, Any]]


@dataclass(frozen=True)
class Source:
    manifest: RepoManifest
    manifest_ref: DocumentRef
    decision: LicenseGateDecision
    decision_ref: DocumentRef


def load_bindings(file: Path | None) -> dict[tuple[str, str], dict[str, Any]]:
    if file is None:
        return {}
    raw = read_config_mapping(file)
    require(set(raw) == {"workflows"} and isinstance(raw["workflows"], list) and raw["workflows"],
            "baseline bindings requires a nonempty workflows list")
    result = {}
    for row in raw["workflows"]:
        require(isinstance(row, dict) and set(row) == {"source_id", "workflow_id", "repositories", "sequence_repo_ids"},
                "Each binding requires source_id, workflow_id, repositories, sequence_repo_ids")
        key = (row["source_id"], row["workflow_id"])
        require(all(isinstance(value, str) and value.strip() == value and value for value in key), "Invalid binding identity")
        require(key not in result, f"Duplicate workflow binding: {key}")
        require(isinstance(row["repositories"], list) and row["repositories"], "Explicit repo catalog must be nonempty")
        for repo in row["repositories"]:
            require(isinstance(repo, dict) and set(repo) == {"repo_id", "source_id", "repo_path", "paper_ids"},
                    "Each repository requires repo_id, source_id, repo_path, paper_ids")
        require(row["sequence_repo_ids"] == "all" or isinstance(row["sequence_repo_ids"], dict),
                "sequence_repo_ids must be 'all' or an explicit sequence-to-repo mapping")
        result[key] = row
    return result


def preflight(args: argparse.Namespace) -> Settings:
    spec, druntime = load_repo_discovery_config(args.discovery_config)
    if args.max_candidates is not None:
        spec = DiscoverySpec.model_validate({**spec.model_dump(mode="json"), "max_candidates": args.max_candidates})
    load_license_gate_config(args.license_config)
    load_batch_config(args.triage_config)
    overrides = {}
    for name in ("max_job_workers", "max_codex_processes"):
        if getattr(args, name) is not None:
            overrides[name] = getattr(args, name)
    analysis = load_reproducibility_analysis_config(args.analysis_config, runtime_overrides=overrides, require_inputs=False)
    require(analysis.get("budget_path") is not None, "Stage 4 config must declare a top-level budget_path")
    budget = read_config_mapping(analysis["budget_path"])
    load_budget_profile(analysis["budget_path"], expected_ref=budget["profile_ref"])
    specifier = analysis.get("validators_factory")
    require(isinstance(specifier, str) and specifier.count(":") == 1, "Stage 4 requires its real validators_factory")
    assert isinstance(specifier, str)
    module, attribute = specifier.split(":")
    validators = getattr(import_module(module), attribute)()
    validate_stage_validators(validators)
    baseline = load_baseline_reproduction_config(args.baseline_config)
    require(args.output_root.is_relative_to(PROJECT_ROOT / "runs"), "output_root must be inside PROJECT_ROOT/runs")
    require_separate(args.workspaces_dir, PROJECT_ROOT, "Execution workspaces/factory")
    snapshot_root = path(first.read_json(args.discovery_run)["snapshot_root"] if args.discovery_run is not None else
                         druntime.get("snapshot_root", PROJECT_ROOT.parent / "ALE-factory-workspaces/repo-discovery"))
    require_separate(args.output_root, snapshot_root, "Check records/source snapshots")
    require_separate(args.workspaces_dir, snapshot_root, "Execution workspaces/source snapshots")
    # Require individual adapter assets, so one missing prompt cannot hide
    # behind other files still present in the same stage directory.
    assets = {
        "repo_discovery": (("repo_discovery_search", "repo_discovery_analysis"),
                           ("repo_discovery_search", "repo_discovery_analysis")),
        "license_gate": (("license_gate",), ("license_info",)),
        "quality_suitability_triage": (("research_quality", "ALE_suitability"),
                                       ("quality_analysis", "suitability_analysis")),
        "reproducibility_analysis": (tuple("reproducibility_analysis_" + role for role in
            ("milestone_plan", "milestone_repair", "sequence_plan", "sequence_repair", "router", "plan_finalise")),
            ("milestone_planning_result", "sequence_planning_result", "reproduction_routing_decision", "reproducibility_analysis")),
        "env_building_and_baseline_reproduction": (("env_inspection", "env_build", "router", *(
            "baseline_reproduction_" + role for role in
            ("milestone_reproduce", "milestone_repair", "sequence_reproduce", "sequence_repair", "finalise"))),
            ("env_inspection_result", "env_build_result", "baseline_reproduction_attempt_result",
             "baseline_reproduction_routing_decision", "baseline_reproduction_result")),
    }
    for stage, (prompts, schemas) in assets.items():
        for folder, suffix, names in ((PROJECT_ROOT / "src/agents/prompts" / stage, ".md", prompts),
                                      (PROJECT_ROOT / "schemas" / stage, ".schema.json", schemas)):
            for name in names:
                file = folder / (name + suffix)
                raw = file.read_bytes()
                require(bool(raw.strip()), f"Empty static file: {file}")
                if suffix == ".schema.json":
                    require(isinstance(json.loads(raw), dict), f"Invalid JSON schema: {file}")
    for name in ("discovery_run", "license_batch", "triage_batch", "analysis_batch"):
        file = getattr(args, name)
        if file is not None:
            require(file.is_file(), f"Missing supplied {name}: {file}")
    return Settings(spec, druntime, analysis, cast(StageValidators, validators), baseline, load_bindings(args.baseline_bindings))


def github_token() -> str:
    for name in ("GITHUB_TOKEN", "GH_TOKEN"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    if shutil.which("gh"):
        result = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=15, check=False)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    raise ValueError("Stage 5 fork requires GITHUB_TOKEN / GH_TOKEN, or an authenticated gh CLI.")


def verify_sources(license_batch: dict[str, Any]) -> dict[str, Source]:
    sources = {}
    for item in license_batch["items"]:
        if item["status"] != "completed":
            continue
        manifest_file, decision_file = path(item["manifest_ref"]), path(item["decision_ref"])
        manifest = RepoManifest.model_validate_json(manifest_file.read_bytes())
        decision = LicenseGateDecision.model_validate_json(decision_file.read_bytes())
        key = manifest.repo_identity.source_id
        require(key not in sources, f"Duplicate source_id in this batch: {key}")
        sources[key] = Source(manifest, reference(manifest_file), decision, reference(decision_file))
    return sources


def checked_triage_reports(batch_path: Path, license_path: Path) -> list[tuple[Path, TriageReport]]:
    record = first.read_json(batch_path)
    require(record["license_batch_sha256"] == reference(license_path).sha256 and
            path(record["license_batch_ref"]) == license_path, "Triage batch belongs to a different license batch")
    jobs = jobs_from_license_batch(license_path)
    expected = {(str(job.manifest_path), job.workflow_id): job for job in jobs}
    require(record["total"] == len(expected) == len(record["items"]), "Triage batch coverage mismatch")
    seen, reports = set(), []
    for row in record["items"]:
        key = (str(path(row["manifest_ref"])), row["workflow_id"])
        require(key in expected and key not in seen, f"Unexpected/duplicate triage item: {key}")
        seen.add(key)
        job = expected[key]
        if job.license_decision == "reject":
            require(row["status"] == "skipped" and row.get("report_ref") is None, "Rejected license reached triage execution")
            continue
        if row.get("report_ref") is None:
            require(row["status"] == "failed", "A non-failed triage item is missing its report")
            continue
        report_path = path(row["report_ref"])
        report = TriageReport.model_validate_json(report_path.read_bytes())
        fixed = report.triage_input
        require(fixed.scope.workflow_id == job.workflow_id, "Triage workflow binding mismatch")
        require(path(fixed.manifest_ref) == job.manifest_path and fixed.manifest_sha256 == reference(job.manifest_path).sha256,
                "Triage manifest binding mismatch")
        manifest = RepoManifest.model_validate_json(job.manifest_path.read_bytes())
        require((fixed.source_id, fixed.commit_sha, fixed.snapshot_ref) ==
                (manifest.repo_identity.source_id, manifest.commit_sha, manifest.snapshot_ref), "Triage source binding mismatch")
        require(path(fixed.license_decision_ref) == job.license_decision_path and
                fixed.license_decision_sha256 == reference(job.license_decision_path).sha256, "Triage license binding mismatch")
        reports.append((report_path, report))
    return reports


def planning_input_id(report_path: Path, report: TriageReport) -> str:
    fixed = report.triage_input
    return "analysis-" + identity(fixed.source_id, fixed.commit_sha, fixed.scope.workflow_id,
                                  fixed.scope.scope_id, reference(report_path).sha256)


def collect_planning_inputs(reports: Sequence[tuple[Path, TriageReport]], budget: Path) -> list[PreparedReproducibilityInput]:
    return [collect_reproducibility_input(report_path, input_id=planning_input_id(report_path, report),
        selected_source_sequence_ids=[seq.sequence_id for seq in
            report.suitability_analysis.task_construction.sequential_milestone_candidates],
        budget_path=budget, project_root=PROJECT_ROOT) for report_path, report in reports]


def checked_plans(batch_path: Path, reports: Sequence[tuple[Path, TriageReport]]) -> list[tuple[Path, ReproducibilityReport]]:
    record = first.read_json(batch_path)
    expected = {planning_input_id(file, report): (file, report) for file, report in reports}
    require(len(record["items"]) == record["total"] == len(expected), "Stage 4 batch coverage mismatch")
    seen, plans = set(), []
    for row in record["items"]:
        input_id = row["input_id"]
        require(input_id in expected and input_id not in seen, "Unexpected/duplicate Stage 4 input_id")
        seen.add(input_id)
        if row.get("report_path") is None:
            require(row["status"] == "failed", "A non-failed Stage 4 item is missing its report")
            continue
        report_path = path(row["report_path"])
        report = ReproducibilityReport.model_validate_json(report_path.read_bytes())
        triage_path, triage = expected[input_id]
        require(report.input.input_id == input_id, "Stage 4 report input_id mismatch")
        # Reuse the ORIGINAL fixed budget reference; a later config edit cannot
        # silently replace the allocation inherited by an existing report.
        collect_reproducibility_input(triage_path, input_id=input_id,
            selected_source_sequence_ids=[seq.sequence_id for seq in
                triage.suitability_analysis.task_construction.sequential_milestone_candidates],
            budget_path=path(report.input.budget_profile.ref), project_root=PROJECT_ROOT,
            expected_input=report.input)
        plans.append((report_path, report))
    return plans


def prepare_baseline_job(
    report_path: Path, report: ReproducibilityReport, *, sources: Mapping[str, Source],
    check_dir: Path, source_repo_only: bool, bindings: Mapping[tuple[str, str], dict[str, Any]],
    fork_organization: str | None = None,
) -> BaselineBatchJob:
    require(report.analysis is not None and report.analysis.plan.sequences, "Report has no accepted nonempty plan")
    assert report.analysis is not None
    fixed = report.input
    key = (fixed.source_id, fixed.scope.workflow_id)
    require(fixed.source_id in sources, "Stage 4 source is absent from this discovery/license batch")
    anchor = sources[fixed.source_id].manifest
    require((anchor.commit_sha, anchor.snapshot_ref) == (fixed.commit_sha, fixed.snapshot_ref),
            "Stage 4 source version differs from discovery")
    declaration: dict[str, Any]
    if source_repo_only:
        declaration = dict(repositories=[dict(repo_id="source", source_id=fixed.source_id,
            repo_path="repos/source", paper_ids="all")], sequence_repo_ids="all")
    else:
        require(key in bindings, f"Missing complete repository binding for {key}")
        declaration = bindings[key]
    repositories = []
    for row in declaration["repositories"]:
        require(row["source_id"] in sources, f"Unregistered repository source: {row['source_id']}")
        source = sources[row["source_id"]]
        require(source.decision.decision != "reject", f"Repository rejected by license gate: {row['source_id']}")
        repositories.append(EnvRepositoryRef(repo_id=row["repo_id"], repo_path=row["repo_path"],
            paper_ids=list(fixed.scope.paper_ids) if row["paper_ids"] == "all" else row["paper_ids"],
            source_id=source.manifest.repo_identity.source_id, commit_sha=source.manifest.commit_sha,
            snapshot_ref=source.manifest.snapshot_ref))
    catalog = {repo.repo_id: repo for repo in repositories}
    require(len(catalog) == len(repositories), "Duplicate repo_id in workflow catalog")
    require(any(repo.source_id == fixed.source_id for repo in repositories), "Catalog must retain the report's source repo")
    sequence_ids = [seq.sequence_id for seq in report.analysis.plan.sequences]
    mapping = declaration["sequence_repo_ids"]
    if mapping == "all":
        mapping = {sequence_id: list(catalog) for sequence_id in sequence_ids}
    require(isinstance(mapping, dict) and set(mapping) == set(sequence_ids), "Repo bindings must cover every final sequence")
    sequence_bindings = []
    for sequence_id in sequence_ids:
        repo_ids = mapping[sequence_id]
        require(isinstance(repo_ids, list) and repo_ids and len(set(repo_ids)) == len(repo_ids)
                and set(repo_ids) <= set(catalog), f"Invalid repo selection for {sequence_id}")
        sequence_bindings.append(SequenceRepositoryBinding(sequence_id=sequence_id,
            repositories=[catalog[repo_id] for repo_id in repo_ids]))
    report_ref = reference(report_path)
    namespace = identity(check_dir.name, fixed.input_id, report_ref.sha256)
    handoff = check_dir / "handoffs" / namespace
    handoff.mkdir(parents=True, exist_ok=False)
    definition_ref = write_json(handoff / "workflow.json", dict(workflow_id=fixed.scope.workflow_id,
        paper_ids=fixed.scope.paper_ids, source_report_ref=report_ref,
        repositories=repositories, sequence_repository_bindings=sequence_bindings,
        source_records=[dict(manifest_ref=sources[repo.source_id].manifest_ref,
            license_decision_ref=sources[repo.source_id].decision_ref) for repo in repositories]), record_root=handoff)
    workflow = WorkflowRef(workflow_id=fixed.scope.workflow_id, paper_ids=list(fixed.scope.paper_ids), definition_ref=definition_ref)
    # Only caller-selected local evidence roots are authorized; symlinks are
    # rejected by the existing stage reader. Do not use an unrestricted open().
    roots = {PROJECT_ROOT, check_dir, report_path.parent, path(report.context_ref.ref).parent,
             path(report.materials_ref.ref).parent, path(fixed.upstream_triage.ref).parent,
             path(fixed.budget_profile.ref).parent}
    for repo in repositories:
        roots.update((path(repo.snapshot_ref), path(sources[repo.source_id].manifest_ref.ref).parent,
                      path(sources[repo.source_id].decision_ref.ref).parent))
    reader = local_reader(*sorted(roots))

    def read(reference: DocumentRef) -> bytes:
        return reader(DocumentRef(ref=str(path(reference.ref)), sha256=reference.sha256))

    criteria = {seq.sequence_id: list(seq.completion_criteria_refs) for seq in report.analysis.plan.sequences}
    prepared = collect_baseline_reproduction_input(report_path, stage_input_id="baseline-" + namespace,
        reproduction_id="reproduction-" + namespace, sequence_ids=sequence_ids, reference_criteria_refs=criteria,
        inspection_scope="Verify this fixed workflow's repo-local runtime, dependencies and executable entrypoints.",
        workflow=workflow, repositories=repositories, sequence_repository_bindings=sequence_bindings,
        expected_report_ref=report_ref, read_document=read, project_root=PROJECT_ROOT)
    requests, verification = [], {}
    workspace_id = "manual-" + namespace[:32]
    for repo in repositories:
        manifest = sources[repo.source_id].manifest
        requests.append(WorkspaceCreationRequest(prepared=select_repository_input(prepared, repo.repo_id),
            owner=manifest.repo_identity.owner, repo=manifest.repo_identity.name, workspace_id=workspace_id,
            branch="baseline-" + namespace[:24], fork_organization=fork_organization,
            fork_name=f"ruihuabunny-{manifest.repo_identity.name[:65]}-{identity(repo.source_id)[:12]}"))
        scopes = [row.sequence_id for row in sequence_bindings if any(item.repo_id == repo.repo_id for item in row.repositories)]
        verification[repo.repo_id] = [dict(requirement_id=f"{repo.repo_id}-{number}-{kind}", kind=kind,
            sequence_id=sequence_id, requirement_ids=[], allow_not_applicable=kind == "dependency")
            for number, sequence_id in enumerate(scopes, 1)
            for kind in ("runtime", "dependency", "entrypoint", "smoke_test")]
    write_json(handoff / "selection.json", dict(stage_input_id=prepared.fixed_parameters["stage_input_id"],
        reproduction_id=prepared.fixed_parameters["reproduction_id"], workspace_id=workspace_id,
        workflow=workflow, repositories=repositories, sequence_repository_bindings=sequence_bindings,
        sequence_ids=sequence_ids, reference_criteria_refs=criteria, verification_requirements=verification,
        source_report_ref=report_ref), record_root=handoff)
    return BaselineBatchJob(prepared=prepared, workspace_requests=requests, verification_requirements=verification,
        read_document=read, runtime_context={"manual_check_dir": str(check_dir)})


def check_baseline_item(item: Mapping[str, Any], job: BaselineBatchJob) -> dict[str, Any]:
    """Read back hash-bound reports using the stage's archived-material reader."""
    require(item["stage_input_id"] == job.prepared.fixed_parameters["stage_input_id"], "Baseline item identity changed")
    if item.get("record_ref") is None:
        return dict(stage_input_id=item["stage_input_id"], checked=False, reason="No stage terminal record")
    run_dir = path(item["run_dir"])
    own = local_reader(run_dir)
    materials_ref = DocumentRef.model_validate(item["materials_ref"])
    reader = baseline_document_reader(run_dir, materials_ref=materials_ref, read_document=job.read_document)
    record = json.loads(read_verified(DocumentRef.model_validate(item["record_ref"]), own))
    require(record["status"] == item["execution_status"], "Baseline run/batch execution status mismatch")
    for name in ("stage_input_ref", "registry_ref", "materials_ref", "result_ref"):
        require(record[name] == item[name], f"Baseline run/batch {name} mismatch")
    if item.get("result_ref") is None:
        return dict(stage_input_id=item["stage_input_id"], checked=False, reason="No validated final result", record_ref=item["record_ref"])
    result = BaselineReproductionResult.model_validate_json(read_verified(DocumentRef.model_validate(item["result_ref"]), reader))
    fixed = json.loads(read_verified(DocumentRef.model_validate(item["stage_input_ref"]), reader))
    require(result.input_id == fixed["stage_input_id"] == item["stage_input_id"] and
            result.reproduction_id == fixed["reproduction_id"] == item["reproduction_id"], "Baseline fixed IDs changed")
    require(result.execution_status == item["execution_status"], "Final result execution status changed")
    require(json.loads(read_verified(result.context_ref, reader)) == job.prepared.reproduction_context.model_dump(mode="json"),
            "Saved baseline context differs from collection")
    require(fixed["sequence_ids"] == job.prepared.fixed_parameters["sequence_ids"] and
            fixed["reference_criteria_refs"] == job.prepared.fixed_parameters["reference_criteria_refs"], "Fixed baseline selection changed")
    build = WorkflowEnvBuildResult.model_validate_json(read_verified(result.env_build_ref, reader))
    _, attempts = read_attempt_history(DocumentRef.model_validate(item["registry_ref"]), read_document=reader)
    check = make_reproduction_output_check(job.prepared.reproduction_context,
        sequence_ids=fixed["sequence_ids"], reference_criteria_refs=fixed["reference_criteria_refs"],
        env_build_result=build, attempt_records=attempts, read_document=reader,
        workspaces={} if result.workspace is None else {result.workspace.workspace_id: result.workspace})
    check(result)
    return dict(stage_input_id=item["stage_input_id"], checked=True, execution_status=result.execution_status,
        result_ref=item["result_ref"], attempt_count=len(attempts),
        sequences=[dict(sequence_id=seq.sequence_id, reproduction=seq.reproduction.status,
                        completion=seq.completion.status) for seq in result.sequences],
        issue_counts=dict(Counter(issue.status for issue in result.issues)),
        plan_completion=None if result.plan_completion is None else result.plan_completion.status)


def select_baseline_plans(
    plans: Sequence[tuple[Path, ReproducibilityReport]], *,
    workflow_ids: Sequence[str] = (), source_id: str | None = None,
) -> list[tuple[Path, ReproducibilityReport]]:
    """Select exact workflow identities before any Stage 5 side effects."""
    available = {(report.input.source_id, report.input.scope.workflow_id) for _, report in plans}
    choices = ", ".join(f"{source} / {workflow}" for source, workflow in sorted(available)) or "(none)"
    candidates = {key for key in available if source_id is None or key[0] == source_id}
    if source_id is not None:
        require(bool(candidates), f"Unknown --source-id {source_id!r}; available: {choices}")
    selected = set()
    for workflow_id in dict.fromkeys(workflow_ids):
        matches = {key for key in candidates if key[1] == workflow_id}
        require(bool(matches), f"Unknown --workflow-id {workflow_id!r} in the selected source; available: {choices}")
        require(len(matches) == 1,
                f"Ambiguous --workflow-id {workflow_id!r}; use --source-id to choose from: "
                + ", ".join(sorted(source for source, _ in matches)))
        selected.update(matches)
    if not workflow_ids:
        selected = candidates
    return [(file, report) for file, report in plans
            if (report.input.source_id, report.input.scope.workflow_id) in selected]


def list_workflows(args: argparse.Namespace) -> None:
    """Inspect saved Stage 4 reports without preflight, credentials or execution."""
    require(args.analysis_batch is not None,
            "--list-workflows requires --analysis-batch or --rerun-check")
    record = first.read_json(args.analysis_batch)
    plans, statuses, missing = [], {}, []
    for row in record["items"]:
        if row.get("report_path") is None:
            missing.append(f"{row['input_id']} ({row['status']})")
            continue
        report_path = path(row["report_path"])
        report = ReproducibilityReport.model_validate_json(report_path.read_bytes())
        require(report.input.input_id == row["input_id"], "Stage 4 report input_id mismatch")
        plans.append((report_path, report))
        statuses[report.input.input_id] = row["status"]
    selected = select_baseline_plans(plans, workflow_ids=args.workflow_ids, source_id=args.source_id)
    print("source_id\tworkflow_id\tstage4_status\tretained_sequences")
    for _, report in selected:
        count = 0 if report.analysis is None else len(report.analysis.plan.sequences)
        print(f"{report.input.source_id}\t{report.input.scope.workflow_id}\t"
              f"{statuses[report.input.input_id]}\t{count}")
    if missing:
        print("Stage 4 items without a report (no reusable plan): " + ", ".join(missing))


def selection_id(value: str) -> str:
    if not value or value != value.strip():
        raise argparse.ArgumentTypeError("IDs must be nonempty and have no surrounding whitespace")
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    result.add_argument("--config", type=path, default=PROJECT_ROOT / "configs/configs.yaml",
                        help="Integration configuration (default: configs/configs.yaml)")
    for name in STAGE_CONFIG_ARGS.values():
        result.add_argument("--" + name.replace("_", "-"), type=path, help="Override this stage's configured YAML path")
    reuse_check = result.add_mutually_exclusive_group()
    reuse_check.add_argument("--first-three-check", type=path, help="Reuse the explicit discovery/license/triage refs in a saved check")
    reuse_check.add_argument("--rerun-check", type=path,
                            help="Reuse Stage 1--4 paths from a saved check; rerun Stage 5 in new workspaces")
    reuse_check.add_argument("--resume-check", type=path,
                            help="Continue selected Stage 5 workflows in their existing workspaces with a new allocation")
    reuse_check.add_argument("--resume-run", type=path,
                            help="Continue one explicit Stage 5 run directory (or its run.json)")
    for name in ("discovery-run", "license-batch", "triage-batch", "analysis-batch"):
        result.add_argument(f"--{name}", type=path)
    result.add_argument("--no-reuse", action="store_true", help="Ignore reuse entries from the total config; explicit CLI refs still apply")
    result.add_argument("--max-candidates", type=int)
    result.add_argument("--max-job-workers", type=int)
    result.add_argument("--max-codex-processes", type=int)
    result.add_argument("--output-root", type=path)
    result.add_argument("--workspaces-dir", type=path)
    result.add_argument("--fork-organization", help="Explicit GitHub fork destination; default is the authenticated user")
    result.add_argument("--workflow-id", dest="workflow_ids", type=selection_id, action="append", default=[],
                        help="Run only this exact workflow ID in Stage 5; repeat to select several")
    result.add_argument("--source-id", type=selection_id,
                        help="Limit Stage 5 selection to this source_id; disambiguates workflow IDs across repos")
    result.add_argument("--list-workflows", action="store_true",
                        help="List workflows from a saved Stage 4 batch without running any stage")
    selection = result.add_mutually_exclusive_group()
    selection.add_argument("--source-repo-only", action=argparse.BooleanOptionalAction, default=None,
                           help="Explicitly declare a one-repo catalog per workflow")
    selection.add_argument("--baseline-bindings", type=path, help="Complete multi-repo catalog and sequence bindings")
    result.add_argument("--check-only", action="store_true")
    return result


def apply_integration_config(args: argparse.Namespace) -> None:
    """Apply defaults without letting argparse overwrite explicit YAML values."""
    config = load_integration_config(args.config, required_stages=tuple(STAGE_CONFIG_ARGS), project_root=PROJECT_ROOT)
    for stage, name in STAGE_CONFIG_ARGS.items():
        if getattr(args, name) is None:
            setattr(args, name, config["stages"][stage]["config"])
    options = config["manual_check"]
    for name, value in options.items():
        if name not in {"source_repo_only", "baseline_bindings"} and getattr(args, name) is None:
            setattr(args, name, value)
    # Selection is one group: a CLI catalog replaces a configured source-only
    # mode, and an explicit CLI source-only mode clears a configured catalog.
    if args.baseline_bindings is not None:
        args.source_repo_only = False
    elif args.source_repo_only is True:
        args.baseline_bindings = None
    else:
        args.baseline_bindings = options["baseline_bindings"]
        if args.source_repo_only is None:
            args.source_repo_only = options["source_repo_only"]
    if not args.no_reuse and args.rerun_check is None and args.resume_check is None and args.resume_run is None:
        for name, value in config["reuse"].items():
            if getattr(args, name) is None:
                setattr(args, name, value)


def resolve_reuse(args: argparse.Namespace) -> None:
    saved_check = args.rerun_check or args.first_three_check
    if saved_check is not None:
        prior = first.read_json(saved_check)
        names = ("discovery_run", "license_batch", "triage_batch")
        if args.rerun_check is not None:
            names += ("analysis_batch",)
        for name in names:
            require(prior.get(name) is not None, f"Saved check has no {name}")
            previous = path(prior[name])
            require(getattr(args, name) in (None, previous), f"Conflicting supplied {name}")
            setattr(args, name, previous)
    for name, dependency in (("license_batch", "discovery_run"), ("triage_batch", "license_batch"), ("analysis_batch", "triage_batch")):
        require(getattr(args, name) is None or getattr(args, dependency) is not None,
                f"--{name.replace('_', '-')} requires the matching --{dependency.replace('_', '-')}")


def note_batch(
    summary: dict[str, Any], label: str, record: Mapping[str, Any], *,
    input_ids: set[str] | None = None,
) -> None:
    if input_ids is None and record.get("status") == "cancelled":
        raise CodexRunCancelled(f"{label} batch cancelled")
    for row in record.get("items", []):
        if input_ids is not None and row.get("input_id") not in input_ids:
            continue
        if row["status"] == "cancelled":
            raise CodexRunCancelled(f"{label} job cancelled")
        if row["status"] == "failed":
            summary["errors"].append(dict(stage=label, item=row))
        elif row["status"] in {"stopped", "skipped"}:
            summary["incomplete"].append(dict(stage=label, item=row))


def main(argv: Sequence[str] | None = None) -> int:
    cli = parser()
    args = cli.parse_args(argv)
    for name in ("max_candidates", "max_job_workers", "max_codex_processes"):
        value = getattr(args, name)
        if value is not None and value < 1:
            cli.error(f"--{name.replace('_', '-')} must be positive")
    try:
        apply_integration_config(args)
        if args.resume_check is not None or args.resume_run is not None:
            from scripts.manual_checks.manual_check_baseline_resume import resume_manual_check
            return resume_manual_check(args)
        if args.list_workflows:
            # Listing is read-only and needs only the Stage 4 batch. Normal
            # execution still checks the complete upstream reuse chain below.
            if args.rerun_check is not None or args.first_three_check is not None:
                resolve_reuse(args)
            list_workflows(args)
            return 0
        if not args.check_only and not args.source_repo_only and args.baseline_bindings is None:
            cli.error("Declare source_repo_only or baseline_bindings in configs.yaml or CLI; Stage 4 does not supply the catalog.")
        resolve_reuse(args)
        settings = preflight(args)
        if args.check_only:
            print("前五阶段配置、入口及静态文件检查通过；未调用模型、网络或创建运行目录。")
            return 0
        binaries = {"codex", settings.baseline.inspection.codex_bin, settings.baseline.build.codex_bin,
                    settings.baseline.router.codex_bin, settings.baseline.finalise.codex_bin,
                    *(role.codex_bin for role in settings.baseline.workers.values())}
        require(all(shutil.which(binary) for binary in binaries), "Required Codex executable is unavailable")
        require(shutil.which("git") is not None, "git is unavailable")
        token = github_token()
    except Exception as exc:
        print(f"Preflight failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    args.output_root.mkdir(parents=True, exist_ok=True)
    check_dir = Path(mkdtemp(prefix="check-", dir=args.output_root))
    (check_dir / "progress").mkdir()
    summary: dict[str, Any] = dict(status="running", started_at=datetime.now(timezone.utc).isoformat(),
        check_dir=str(check_dir), errors=[], incomplete=[], baseline_checks=[])
    started, progress = monotonic(), 0

    def checkpoint() -> None:
        nonlocal progress
        summary["elapsed_seconds"] = monotonic() - started
        write_json(check_dir / "progress" / f"check-{progress:04d}.json", summary, record_root=check_dir)
        progress += 1

    print(f"检查目录：{check_dir}", flush=True)
    try:
        checkpoint()
        configuration_ref = write_json(check_dir / "integration_config.json", dict(
            source_config_ref=reference(args.config),
            stage_config_refs={stage: reference(getattr(args, name)) for stage, name in STAGE_CONFIG_ARGS.items()},
            arguments={key: str(value) if isinstance(value, Path) else value for key, value in vars(args).items()},
        ), record_root=check_dir)
        summary["integration_config_ref"] = configuration_ref.model_dump(mode="json")
        write_json(check_dir / "baseline_runtime.json", baseline_runtime_snapshot(settings.baseline), record_root=check_dir)
        print("[1/5] Repo discovery" + (" (reuse)" if args.discovery_run else ""), flush=True)
        if args.discovery_run is None:
            options = {key: settings.discovery_runtime[key] for key in (
                "snapshot_root", "search_result", "timeout_s", "search_model", "analysis_model",
                "search_reasoning_effort", "analysis_reasoning_effort", "max_repo_workers", "max_codex_processes")
                if key in settings.discovery_runtime}
            for key in ("snapshot_root", "search_result"):
                if options.get(key) is not None:
                    options[key] = path(options[key])
            if args.max_codex_processes is not None:
                options["max_codex_processes"] = args.max_codex_processes
            discover(settings.spec, run_dir=check_dir / "discovery", **options)
            args.discovery_run = check_dir / "discovery/run.json"
        summary["discovery_run"] = str(args.discovery_run)
        discovery_record, license_jobs, empty = first.discovery_jobs(args.discovery_run)
        summary["empty_workflow_manifests"] = empty
        if discovery_record["status"] in {"failed", "partial"}:
            summary["errors"].append(dict(stage="discovery", reason="Failed candidates", record=str(args.discovery_run)))
        if not license_jobs:
            summary["incomplete"].append("Discovery yielded no workflow candidates")
            return 1 if summary["errors"] else 2
        snapshot_root = path(discovery_record["snapshot_root"])
        require_separate(check_dir, snapshot_root, "Check records/source snapshots")
        checkpoint()
        print("[2/5] License gate" + (" (reuse)" if args.license_batch else ""), flush=True)
        if args.license_batch is None:
            license_record = run_license_gate_batch(args.license_config, license_jobs,
                output_root=check_dir / "license", max_job_workers=args.max_job_workers,
                max_codex_processes=args.max_codex_processes)
            args.license_batch = Path(license_record["batch_dir"]) / "batch.json"
        else:
            license_record = first.read_json(args.license_batch)
        summary["license_batch"] = str(args.license_batch)
        note_batch(summary, "license", license_record)
        first.check_license_batch(license_record, license_jobs)
        sources = verify_sources(license_record)
        checkpoint()
        print("[3/5] Quality/suitability triage" + (" (reuse)" if args.triage_batch else ""), flush=True)
        if args.triage_batch is None:
            runtime: dict[str, Any] = {"output_root": check_dir / "triage"}
            if args.max_job_workers is not None:
                runtime["max_workflow_workers"] = args.max_job_workers
            if args.max_codex_processes is not None:
                runtime["max_codex_processes"] = args.max_codex_processes
            triage_record = run_quality_suitability_triage_batch(args.triage_config, args.license_batch,
                runtime_overrides=runtime, snapshot_root=snapshot_root)
            args.triage_batch = Path(triage_record["batch_dir"]) / "batch.json"
        else:
            triage_record = first.read_json(args.triage_batch)
        summary["triage_batch"] = str(args.triage_batch)
        note_batch(summary, "triage", triage_record)
        triage_reports = checked_triage_reports(args.triage_batch, args.license_batch)
        if not triage_reports:
            summary["incomplete"].append("No retained triage report reached planning (including license rejections)")
            return 1 if summary["errors"] else 2
        checkpoint()
        print("[4/5] Reproducibility analysis" + (" (reuse)" if args.analysis_batch else ""), flush=True)
        if args.analysis_batch is None:
            budget = check_dir / "planning_budget.json"
            write_json(budget, read_config_mapping(settings.analysis["budget_path"]), record_root=check_dir)
            prepared = collect_planning_inputs(triage_reports, budget)
            write_json(check_dir / "planning_inputs.json", [item.reproducibility_input for item in prepared], record_root=check_dir)
            runtime = {**settings.analysis["runtime"], "output_root": check_dir / "analysis"}
            result = run_reproducibility_batch(prepared, validators=settings.validators, runtime_config=runtime)
            args.analysis_batch = result.batch_path
        summary["analysis_batch"] = str(args.analysis_batch)
        analysis_record = first.read_json(args.analysis_batch)
        filtered = bool(args.workflow_ids or args.source_id is not None)
        if not filtered:
            note_batch(summary, "analysis", analysis_record)
        plans = checked_plans(args.analysis_batch, triage_reports)
        selected_plans = select_baseline_plans(plans, workflow_ids=args.workflow_ids, source_id=args.source_id)
        selected_input_ids = {report.input.input_id for _, report in selected_plans}
        if filtered:
            note_batch(summary, "analysis", analysis_record, input_ids=selected_input_ids)
        summary["baseline_selection"] = dict(
            workflow_ids=args.workflow_ids, source_id=args.source_id,
            selected=[dict(source_id=report.input.source_id, workflow_id=report.input.scope.workflow_id,
                           input_id=report.input.input_id, report_ref=str(file)) for file, report in selected_plans],
            excluded=[dict(source_id=report.input.source_id, workflow_id=report.input.scope.workflow_id,
                           input_id=report.input.input_id, report_ref=str(file)) for file, report in plans
                      if report.input.input_id not in selected_input_ids],
        )
        if filtered:
            print(f"Stage 5 workflow selection: {len(selected_plans)}/{len(plans)}", flush=True)
        checkpoint()
        jobs = []
        for report_path, report in selected_plans:
            if report.analysis is None or not report.analysis.plan.sequences:
                summary["incomplete"].append(dict(input_id=report.input.input_id, reason="No accepted nonempty plan", report_ref=str(report_path)))
                continue
            try:
                jobs.append(prepare_baseline_job(report_path, report, sources=sources, check_dir=check_dir,
                    source_repo_only=args.source_repo_only, bindings=settings.bindings, fork_organization=args.fork_organization))
            except Exception as exc:
                summary["errors"].append(dict(stage="baseline_collection", report_ref=str(report_path), error=failure(exc)))
        if not jobs:
            summary["incomplete"].append("No baseline job could be prepared")
            return 1 if summary["errors"] else 2
        checkpoint()
        print(f"[5/5] Environment and baseline reproduction ({len(jobs)} workflows)", flush=True)
        baseline = run_baseline_reproduction_batch(jobs, run_dir=check_dir / "baseline",
            options=settings.baseline, github_factory=lambda: GitHubClient(token=token),
            workspaces_dir=args.workspaces_dir, max_job_workers=args.max_job_workers or 2,
            max_codex_processes=args.max_codex_processes or 2)
        summary["baseline_batch"] = str(baseline.batch_path)
        baseline_record = first.read_json(baseline.batch_path)
        note_batch(summary, "baseline", baseline_record)
        by_id = {job.prepared.fixed_parameters["stage_input_id"]: job for job in jobs}
        for item in baseline.items:
            try:
                checked = check_baseline_item(item, by_id[item["stage_input_id"]])
                summary["baseline_checks"].append(checked)
                if not checked["checked"] or item["status"] != "completed":
                    summary["incomplete"].append(dict(stage_input_id=item["stage_input_id"], status=item["status"], reason=item["stop_reason"]))
            except Exception as exc:
                summary["errors"].append(dict(stage="baseline_readback", stage_input_id=item["stage_input_id"], error=failure(exc)))
        summary["reproduction_counts"] = dict(Counter(seq["reproduction"] for item in summary["baseline_checks"]
            for seq in item.get("sequences", [])))
        return 1 if summary["errors"] else 2 if summary["incomplete"] else 0
    except (KeyboardInterrupt, SystemExit, CodexRunCancelled) as exc:
        summary.update(status="cancelled", cancellation=str(exc))
        return 130
    except Exception as exc:
        summary["errors"].append(failure(exc))
        return 1
    finally:
        if summary["status"] != "cancelled":
            summary["status"] = "failed" if summary["errors"] else "incomplete" if summary["incomplete"] else "passed"
        summary["exit_code"] = {"passed": 0, "failed": 1, "incomplete": 2, "cancelled": 130}[summary["status"]]
        summary["elapsed_seconds"] = monotonic() - started
        summary["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_json(check_dir / "manual_check.json", summary, record_root=check_dir)
        print(f"检查状态：{summary['status']}；结果：{check_dir / 'manual_check.json'}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
