"""Live continuity check: discovery -> license -> triage -> planning -> baseline.

Run from the project root:
    python scripts/manual_checks/manual_check_first_five_stages.py --check-only
    python scripts/manual_checks/manual_check_first_five_stages.py
    python scripts/manual_checks/manual_check_first_five_stages.py --config configs/osqp/_presets/first_five_stages.yaml
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --no-reuse --first-three-check runs/.../manual_check.json
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --no-reuse --first-three-check runs/.../manual_check.json \
        --analysis-batch runs/.../batch.json
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --rerun-check runs/.../manual_check.json --list-workflows
    python scripts/manual_checks/manual_check_first_five_stages.py \
        --rerun-check runs/.../manual_check.json --workflow-id workflow_1

By default read configs/osqp/_presets/first_five_stages.yaml, which references each stage YAML and integration options.
Precedence is explicit CLI > integration config > stage config/defaults. Relative paths are relative to the development
repository root, regardless of launch directory. --no-reuse ignores the integration config's reuse
section; reuse paths can still be specified explicitly via CLI. Future configured stages are not automatically run by this script.

--check-only loads configuration only; it requires no token, makes no model or
network calls, and creates no output directory. A full run calls actual agents, forks/clones, builds each repo's
own .venv, and runs experiments. GitHub token precedence is GITHUB_TOKEN, GH_TOKEN, then
gh auth token; it is passed to GitHubClient only in memory, not written to configuration or run indices.

The supplied integration config searches one candidate; workflow counts and elapsed time depend on actual artifacts. Model/effort/
time budgets come from each stage YAML. --max-job-workers overrides Stage 2–5 workflow
concurrency, and --max-codex-processes overrides process quotas for all five stages. If the integration value is null,
stage defaults apply; if --max-candidates is unset and the integration value is null, inherit discovery.
Old Stage 4 YAML inputs are not used in the new chain: select all candidate sequences from this triage,
including review/reject. Stage 5 selects all final sequences in retained analysis.plan,
retains accepted plans in stopped/failed reports, and does not execute pending candidate drafts.

--rerun-check reuses from an old manual_check.json (or progress/check-*.json)
the four Stage 1–4 paths, ignoring integration-config reuse; it does not reuse old Stage 5 workspaces/attempts.
Repeat --workflow-id to select Stage 5 workflows exactly; --source-id can restrict
source repositories (e.g. github:123) and is required for identical names across repos. Without filters, run all.
Filtering applies before creating handoff/workspace, fork/clone, and sandbox startup; it does not reduce
sequences or dependent repos within a selected workflow. Unselected items are not Stage 5 coverage gaps.
--list-workflows reads existing --analysis-batch or --rerun-check reports and lists
source_id, workflow_id, Stage 4 status, and retained sequence count; it needs no token/Codex,
does not call models/network, and creates no run directories. Filtering does not alter Stage 1–4 scope;
when rerunning Stage 5 alone, use --rerun-check or explicitly reuse the four upstream paths.

Execution directory bindings must be declared explicitly in integration config or CLI: source_repo_only/--source-repo-only
means registering only each workflow's
discovery source repo for this run; it cannot be used for workflows with additional independent repos. For multiple repos use
--baseline-bindings YAML/JSON; all source_id values must come from this run's verified discovery/license artifacts,
not rejected by the license gate. Preserve review as-is; do not rewrite it as allow.
paper_ids uses the target workflow's namespace. For example:
    workflows:
      - source_id: github:123
        workflow_id: workflow_1
        repositories:
          - {repo_id: source, source_id: 'github:123', repo_path: repos/source, paper_ids: all}
          - {repo_id: helper, source_id: 'github:456', repo_path: repos/helper, paper_ids: []}
        sequence_repo_ids: all  # or the complete final sequence_id -> [repo_id, ...] mapping
The file must cover selected workflows with retained plans; do not merge by identical workflow_id.

reference_criteria_refs uses all original completion_criteria_refs for each final sequence;
empty lists remain empty and cannot support pass. Environment inspection always covers runtime/dependency/
entrypoint/smoke_test; only dependency may be not_applicable when there are genuinely no dependencies.

All records go to manual_check.output_root/check-* in the integration config (supplied value runs/integration),
with execution workspaces by default in adjacent paper2ale-anon-workspaces/workspaces. Non-overwritable progress snapshots are in progress/;
integration_config.json stores this run's config references and merged parameters;
manual_check.json is written at completion. Stage 5 allocates a new workspace by default and does not automatically resume.
--resume-check OLD/manual_check.json [--workflow-id ID] explicitly resumes an old Stage 5;
--resume-run OLD/baseline/workflows/.../run directly selects a single run.
Resume reuses the original workspace, repo environment, fixed inputs, and complete attempt/Git operation history;
it does not rerun Stage 1–4, fork/clone, or env build. New logs append to the original run's calls/,
attempts/, events/; manual_check.json and baseline/batch.json update in place,
attempts are numbered from N+1; YAML attempt_limit is additional allowed rounds, and time/token/
router/stagnation budgets are reallocated. Old results, registry, and index snapshots remain; old Git requests are not automatically replayed.
Supports --check-only/--list-workflows; no GitHub token is required. The original workspace must exist;
pending dispatch or unconfirmed sandbox cleanup raises first; an unfinished attempt cannot be skipped.
The same manual_check.json/run can be resumed repeatedly; each round's budget and results are saved in the original run/resumes/.
Exit codes: 0 = five-stage handoff check completed; 1 = execution/contract/handoff error; 2 = incomplete coverage; 130 = canceled.
0 does not imply scientific acceptance pass; sequence reproduction/completion and unresolved issues are listed separately.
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
from typing import Annotated, Any, Union, get_args, get_origin
from types import UnionType

from pydantic import BaseModel

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.manual_checks import manual_check_first_three_stages as first
from src.config.baseline_options import BaselineRunOptions
from src.config.config_loader import (
    baseline_runtime_snapshot, load_baseline_reproduction_config,
    load_integration_config, load_repo_discovery_config,
    load_reproducibility_analysis_config, read_config_mapping,
)
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef, SequenceRepositoryBinding
from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.repo_discovery import DiscoverySpec, RepoManifest
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.models.workspace import WorkflowRef
from src.contracts.validation.reproducibility_analysis.run import StageValidators
from src.integrations.github import GitHubClient
from src.runtime.codex_runner import CodexRunCancelled
from src.stages.env_building_and_baseline_reproduction.baseline_collection import (
    collect_baseline_reproduction_input, select_repository_input,
)
from src.stages.env_building_and_baseline_reproduction.batch import BaselineBatchJob, run_baseline_reproduction_batch
from src.stages.env_building_and_baseline_reproduction.create_workspace import WorkspaceCreationRequest
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader, write_json
from src.stages.license_gate.batch import run_license_gate_batch
from src.stages.quality_suitability_triage.batch import (
    run_quality_suitability_triage_batch,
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


def construct_model(model, value):
    """Restore nested model objects from JSON without running validators."""
    def construct(annotation, data):
        if data is None:
            return None
        origin, arguments = get_origin(annotation), get_args(annotation)
        if origin is Annotated:
            return construct(arguments[0], data)
        if origin in (Union, UnionType):
            for candidate in arguments:
                if candidate is type(None):
                    continue
                if isinstance(candidate, type) and issubclass(candidate, BaseModel) and isinstance(data, dict):
                    return construct(candidate, data)
                if ((get_origin(candidate) in (list, tuple) and isinstance(data, (list, tuple)))
                        or (get_origin(candidate) is dict and isinstance(data, dict))):
                    return construct(candidate, data)
            return data
        if origin is list:
            return [construct(arguments[0], item) for item in data]
        if origin is dict:
            return {key: construct(arguments[1], item) for key, item in data.items()}
        if origin is tuple:
            return tuple(construct(arguments[0] if len(arguments) == 2 and arguments[1] is Ellipsis else arguments[index], item)
                         for index, item in enumerate(data))
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            if isinstance(data, annotation):
                return data
            return annotation.model_construct(**{
                key: construct(annotation.model_fields[key].annotation, item)
                if key in annotation.model_fields else item for key, item in data.items()})
        return data
    return construct(model, value)


def reference(file: Path) -> DocumentRef:
    return DocumentRef.model_construct(ref=str(file), sha256=sha256(file.read_bytes()).hexdigest())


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
    return {(row["source_id"], row["workflow_id"]): row
            for row in read_config_mapping(file)["workflows"]}


def preflight(args: argparse.Namespace) -> Settings:
    spec, druntime = load_repo_discovery_config(args.discovery_config)
    if args.max_candidates is not None:
        spec = spec.model_copy(update={"max_candidates": args.max_candidates})
    overrides = {}
    for name in ("max_job_workers", "max_codex_processes"):
        if getattr(args, name) is not None:
            overrides[name] = getattr(args, name)
    analysis = load_reproducibility_analysis_config(args.analysis_config, runtime_overrides=overrides, require_inputs=False)
    module, attribute = analysis["validators_factory"].split(":")
    validators = getattr(import_module(module), attribute)()
    baseline = load_baseline_reproduction_config(args.baseline_config)
    return Settings(spec, druntime, analysis, validators, baseline, load_bindings(args.baseline_bindings))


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
        manifest = construct_model(RepoManifest, first.read_json(manifest_file))
        decision = construct_model(LicenseGateDecision, first.read_json(decision_file))
        key = manifest.repo_identity.source_id
        sources[key] = Source(manifest, reference(manifest_file), decision, reference(decision_file))
    return sources


def checked_triage_reports(batch_path: Path, license_path: Path) -> list[tuple[Path, TriageReport]]:
    record = first.read_json(batch_path)
    return [(path(row["report_ref"]), construct_model(TriageReport, first.read_json(path(row["report_ref"]))))
            for row in record["items"] if row.get("report_ref") is not None]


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
    return [(path(row["report_path"]), construct_model(ReproducibilityReport, first.read_json(path(row["report_path"]))))
            for row in record["items"] if row.get("report_path") is not None]


def prepare_baseline_job(
    report_path: Path, report: ReproducibilityReport, *, sources: Mapping[str, Source],
    check_dir: Path, source_repo_only: bool, bindings: Mapping[tuple[str, str], dict[str, Any]],
    fork_organization: str | None = None,
) -> BaselineBatchJob:
    fixed = report.input
    key = (fixed.source_id, fixed.scope.workflow_id)
    declaration: dict[str, Any]
    if source_repo_only:
        declaration = dict(repositories=[dict(repo_id="source", source_id=fixed.source_id,
            repo_path="repos/source", paper_ids="all")], sequence_repo_ids="all")
    else:
        declaration = bindings[key]
    repositories = []
    for row in declaration["repositories"]:
        source = sources[row["source_id"]]
        repositories.append(EnvRepositoryRef.model_construct(repo_id=row["repo_id"], repo_path=row["repo_path"],
            paper_ids=list(fixed.scope.paper_ids) if row["paper_ids"] == "all" else row["paper_ids"],
            source_id=source.manifest.repo_identity.source_id, commit_sha=source.manifest.commit_sha,
            snapshot_ref=source.manifest.snapshot_ref))
    catalog = {repo.repo_id: repo for repo in repositories}
    sequence_ids = [seq.sequence_id for seq in report.analysis.plan.sequences]
    mapping = declaration["sequence_repo_ids"]
    if mapping == "all":
        mapping = {sequence_id: list(catalog) for sequence_id in sequence_ids}
    sequence_bindings = []
    for sequence_id in sequence_ids:
        repo_ids = mapping[sequence_id]
        sequence_bindings.append(SequenceRepositoryBinding.model_construct(sequence_id=sequence_id,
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
    workflow = WorkflowRef.model_construct(workflow_id=fixed.scope.workflow_id, paper_ids=list(fixed.scope.paper_ids), definition_ref=definition_ref)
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
        return reader(DocumentRef.model_construct(ref=str(path(reference.ref)), sha256=reference.sha256))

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
            fork_name=f"reproduction-{manifest.repo_identity.name[:65]}-{identity(repo.source_id)[:12]}"))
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
    """Read saved result summaries without validating reports or bindings."""
    if item.get("record_ref") is None:
        return dict(stage_input_id=item["stage_input_id"], reason="No stage terminal record")
    if item.get("result_ref") is None:
        return dict(stage_input_id=item["stage_input_id"], reason="No final result", record_ref=item["record_ref"])
    result = first.read_json(path(item["result_ref"]["ref"]))
    registry = first.read_json(path(item["registry_ref"]["ref"]))
    return dict(stage_input_id=item["stage_input_id"], execution_status=result["execution_status"],
        result_ref=item["result_ref"], attempt_count=len(registry["attempt_record_refs"]),
        sequences=[dict(sequence_id=seq["sequence_id"], reproduction=seq["reproduction"]["status"],
                        completion=seq["completion"]["status"]) for seq in result["sequences"]],
        issue_counts=dict(Counter(issue["status"] for issue in result["issues"])),
        plan_completion=None if result.get("plan_completion") is None else result["plan_completion"]["status"])


def select_baseline_plans(
    plans: Sequence[tuple[Path, ReproducibilityReport]], *,
    workflow_ids: Sequence[str] = (), source_id: str | None = None,
) -> list[tuple[Path, ReproducibilityReport]]:
    """Select exact workflow identities before any Stage 5 side effects."""
    available = {(report.input.source_id, report.input.scope.workflow_id) for _, report in plans}
    candidates = {key for key in available if source_id is None or key[0] == source_id}
    selected = set()
    for workflow_id in dict.fromkeys(workflow_ids):
        matches = {key for key in candidates if key[1] == workflow_id}
        selected.update(matches)
    if not workflow_ids:
        selected = candidates
    return [(file, report) for file, report in plans
            if (report.input.source_id, report.input.scope.workflow_id) in selected]


def list_workflows(args: argparse.Namespace) -> None:
    """Inspect saved Stage 4 reports without preflight, credentials or execution."""
    record = first.read_json(args.analysis_batch)
    plans, statuses, missing = [], {}, []
    for row in record["items"]:
        if row.get("report_path") is None:
            missing.append(f"{row['input_id']} ({row['status']})")
            continue
        report_path = path(row["report_path"])
        report = construct_model(ReproducibilityReport, first.read_json(report_path))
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
    return value


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    result.add_argument("--config", type=path, default=PROJECT_ROOT / "configs/osqp/_presets/first_five_stages.yaml",
                        help="Integration configuration (default: configs/osqp/_presets/first_five_stages.yaml)")
    for name in STAGE_CONFIG_ARGS.values():
        result.add_argument("--" + name.replace("_", "-"), type=path, help="Override this stage's configured YAML path")
    reuse_check = result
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
    selection = result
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
            previous = path(prior[name])
            setattr(args, name, previous)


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
        resolve_reuse(args)
        settings = preflight(args)
        if args.check_only:
            print("First five stage configurations loaded; no model/network call or run directory creation.")
            return 0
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

    print(f"Check directory: {check_dir}", flush=True)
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
                if item["status"] != "completed":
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
        print(f"Check status: {summary['status']}; result: {check_dir / 'manual_check.json'}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
