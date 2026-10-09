"""Pure validation for collection, fork provenance and environment call policy.

Stage performs all filesystem/Git/API observations and persistence. These
functions only check the supplied data and are re-exported by validation.run.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import urlsplit

from ...models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, EnvBuildCheckKind
from ...models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope
from ...models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from ...models.reproducibility_analysis.report import ReproducibilityReport
from ...models.workspace import WorkspaceRef
from .common import nonempty_text, snapshot_payload, unique_ids
from .result_semantics import require, validate_context_projection, validate_context
from .workspace_semantics import validate_workspace, repository_data
from .repository_reproduction import context_catalog


def validate_environment_scope(scope: EnvInspectionScope, context: ReproductionContext,
                               fixed: Mapping[str, Any]) -> None:
    validate_context(context)
    catalog, bindings = context_catalog(context)
    require(scope.workflow == context.workflow, "inspection_scope.workflow", "differs from the fixed workflow")
    require(scope.repo_id in catalog and repository_data(scope) == repository_data(catalog[scope.repo_id]),
            "inspection_scope", "differs from the explicit fixed repo catalog entry")
    selected = unique_ids(list(fixed["sequence_ids"]), "fixed.sequence_ids")
    unique_ids(scope.sequence_ids, "inspection_scope.sequence_ids")
    require(scope.sequence_ids == selected, "inspection_scope.sequence_ids", "differs from fixed repo selection")
    expected = {seq for seq, repos in bindings.items() if scope.repo_id in repos}
    require(set(selected) == expected, "inspection_scope.sequence_ids", "must cover this repo's assigned context sequences")
    if "source_report_ref" in fixed:
        require(fixed["source_report_ref"] == context.source.report_ref.model_dump(mode="json"),
                "source_report_ref", "differs from the fixed context")


def validate_environment_workspace(scope: EnvInspectionScope, workspace: WorkspaceRef) -> None:
    catalog = validate_workspace(workspace, workflow=scope.workflow)
    require(scope.repo_id in catalog and repository_data(catalog[scope.repo_id]) == repository_data(scope),
            "workspace.repositories", "repo source/path/paper binding differs from the fixed scope")


def validate_github_source(scope: EnvInspectionScope, metadata: Mapping[str, Any]) -> None:
    identity = metadata.get("id")
    require(type(identity) is int and identity > 0 and scope.source_id == f"github:{identity}",
            "source_id", "GitHub repository differs from discovery's stable repository ID")
    _github_clone_url(metadata.get("clone_url"))


def _github_clone_url(value: Any) -> None:
    require(isinstance(value, str), "clone_url", "missing GitHub clone URL")
    url = urlsplit(value)
    require(url.scheme == "https" and url.hostname == "github.com" and url.port is None
            and url.username is None and url.password is None and not url.query and not url.fragment
            and len(url.path.strip("/").split("/")) == 2 and url.path.endswith(".git"),
            "clone_url", "must be a credential-free GitHub HTTPS repository URL")


def validate_workspace_fork(source: Mapping[str, Any], fork: Mapping[str, Any]) -> None:
    require(type(fork.get("id")) is int and fork["id"] != source.get("id") and fork.get("fork") is True,
            "fork", "must be a distinct fork repository")
    source_network = (source.get("source") or source).get("id")
    fork_network = (fork.get("source") or fork.get("parent") or {}).get("id")
    require(fork_network == source_network, "fork", "belongs to another repository network")
    _github_clone_url(fork.get("clone_url"))


def validate_collection_handoff(
    report: ReproducibilityReport, context: ReproductionContext, materials: Mapping[str, Any], *,
    stage_input_id: str, reproduction_id: str, reference_criteria_refs: Mapping[str, Sequence[str]],
    inspection_scope: EnvInspectionScope,
) -> tuple[dict[str, Any], dict[str, list[str]]]:
    for label, value in (("stage_input_id", stage_input_id), ("reproduction_id", reproduction_id)):
        nonempty_text(value, label)
    validate_context_projection(context, report, report_ref=context.source.report_ref,
                                sequence_ids=[item.sequence_id for item in context.sequences])
    validate_environment_scope(inspection_scope, context, {"sequence_ids": inspection_scope.sequence_ids})
    saved = snapshot_payload(materials, "terminal_materials")
    require(saved.get("reproducibility_input") == report.input.model_dump(mode="json"),
            "terminal_materials.reproducibility_input", "differs from report.input")
    require(isinstance(saved.get("budget_profile"), dict) and bool(saved["budget_profile"]),
            "terminal_materials.budget_profile", "must retain the actual experiment budget")
    require(isinstance(saved.get("source_materials"), dict), "terminal_materials.source_materials", "must be explicit")
    nonempty_text(saved.get("source_dir"), "terminal_materials.source_dir")
    require(report.analysis is not None and saved.get("base_plan") == report.analysis.plan.model_dump(mode="json"),
            "terminal_materials.base_plan", "differs from the retained accepted plan")
    require(isinstance(saved.get("base_plan_ref"), dict), "terminal_materials.base_plan_ref", "missing retained plan reference")
    require(isinstance(reference_criteria_refs, Mapping) and set(reference_criteria_refs) == {item.sequence_id for item in context.sequences},
            "reference_criteria_refs", "must explicitly cover every selected sequence")
    known = {item.criterion_id for item in context.acceptance_criteria}
    criteria = {}
    for seq, refs in reference_criteria_refs.items():
        require(not isinstance(refs, (str, bytes)), "reference_criteria_refs", "expected criterion ID lists")
        criteria[seq] = unique_ids(list(refs), f"reference_criteria_refs[{seq}]")
        require(set(criteria[seq]) <= known, "reference_criteria_refs", "contains an unprojected criterion")
    return saved, criteria


def prepare_environment_verification(requirements: Sequence[Mapping[str, Any]], *,
                                     sequence_ids: Sequence[str]) -> list[dict[str, Any]]:
    """Rows: requirement_id, kind, sequence_id, requirement_ids, allow_not_applicable.

    Every row is required coverage for its declared scope. kind uses the existing
    EnvBuildCheckKind; requirement_ids refer to this repo's inspection only.
    """
    if isinstance(requirements, (str, bytes)):
        raise TypeError("verification_requirements must be a sequence of rows.")
    from typing import get_args

    rows = []
    for item in requirements:
        row = snapshot_payload(item, "verification_requirement")
        nonempty_text(row.get("requirement_id"), "verification_requirement.requirement_id")
        require(row.get("kind") in get_args(EnvBuildCheckKind), "verification_requirement.kind", "unknown check kind")
        require("sequence_id" in row and (row["sequence_id"] is None or row["sequence_id"] in sequence_ids),
                "verification_requirement.sequence_id", "outside the fixed repo scope")
        unique_ids(row.get("requirement_ids"), "verification_requirement.requirement_ids")
        require(type(row.get("allow_not_applicable")) is bool, "verification_requirement.allow_not_applicable", "must be explicit")
        rows.append(row)
    unique_ids([row["requirement_id"] for row in rows], "verification_requirements.requirement_id")
    return rows


def validate_environment_verification(result: EnvBuildResult, policy: Sequence[Mapping[str, Any]]) -> None:
    """An omitted mandatory scope cannot acquire ready from optional checks."""
    for assessment in result.readiness:
        if assessment.status != "ready":
            continue
        required = [row for row in policy if row["sequence_id"] in {None, assessment.sequence_id}]
        require(bool(required), "readiness", "ready requires a fixed verification policy for this scope")
        selected = [check for check in result.checks if check.check_id in assessment.check_ids]
        for row in required:
            candidates = [check for check in selected if check.required_for_readiness and check.kind == row["kind"]
                          and check.sequence_id == row["sequence_id"]]
            passed = [check for check in candidates if check.result.status == "pass"
                      or row["allow_not_applicable"] and check.result.status == "not_applicable"]
            require(bool(passed) and set(row["requirement_ids"]) <= {key for check in passed for key in check.requirement_ids},
                    "readiness", f"mandatory coverage missing for {row['requirement_id']!r}")


__all__ = ["validate_environment_scope", "validate_environment_workspace", "validate_github_source",
           "validate_workspace_fork", "validate_collection_handoff", "prepare_environment_verification",
           "validate_environment_verification"]