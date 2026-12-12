"""Collect fixed inputs and local materials for reproducibility analysis.

Call connect_triage to read the pinned triage report and assemble ReproducibilityInput; then
triage_context.py generates an independent TriageContext. Triage handles discovery integration and license
screening; this module does not reread manifest/license decisions or repeat admission.
Returned materials can go directly to the six existing agent entry points without embedding full triage again.

Inputs: saved TriageReport, this round's input_id/explicit candidate selection, and an actual budget file.
Source path comes directly from report snapshot_ref; the paper index defaults to
paper_materials.json beside the report. Do not infer discovery layout again or download/parse papers.
Hash/version/scope mismatches raise preparation errors; recoverable material issues such as missing papers remain gaps.
Pass triage allow/review/reject unchanged; do not filter by viable_sequence_ids or decision.

Prepare static materials only: do not call agents, create run directories, write snapshots or reports,
or arrange router requests, draft recovery, retries, or runtime budgets. Source and runner workspaces are separate.
Path existence does not prove snapshot content unchanged; upstream/execution environment must ensure integrity.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
from typing import Any

import yaml

from src.contracts.models.quality_suitability_triage.suitability_policy import ExecutionConstraints
from src.contracts.models.quality_suitability_triage.triage import TriageInput, TriageScope
from src.contracts.models.reproducibility_analysis.agent_context import ReproducibilityMaterials
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.context import PreparationGap, ReportRecordRef, TriageContext
from src.contracts.models.reproducibility_analysis.input import ReproducibilityInput
from src.stages.quality_suitability_triage.evaluator import ResolvedBudget, ResourceLimit
from .connect_triage import PreparedTriageInput, connect_triage
from .triage_context import build_triage_context


PROJECT_ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class PreparedReproducibilityInput:
    """Stage-internal container reusing existing JSON contracts without exporting another schema.

    triage retains complete provenance for stage verification/traceability; do not embed it entirely in prompts again.
    materials.reproducibility_input is the sole storage location for input; properties are access conveniences.
    materials.source_dir is the source directory handed off by the report; do not recreate discovery workspace.
    All gaps are kept in triage_context.preparation_gaps; the stage decides whether they block
    invocation. frozen does not freeze nested models/dicts; subsequent users should treat this result as read-only.
    """

    triage: PreparedTriageInput
    triage_context: TriageContext
    materials: ReproducibilityMaterials

    @property
    def reproducibility_input(self) -> ReproducibilityInput:
        return self.materials.reproducibility_input


def _path(value: str | Path, project: Path) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else project / path).resolve()


def _json_snapshot(value: Any) -> Any:
    """Strictly copy JSON contents without hiding unresolved objects with default=str."""
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("Material mappings must have string keys.")
        value = {key: _json_snapshot(item) for key, item in value.items()}
    elif isinstance(value, list):
        value = [_json_snapshot(item) for item in value]
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _read_mapping(path: Path) -> tuple[dict[str, Any], DocumentRef]:
    """Parse contents and compute SHA-256 from the same read to avoid binding different versions."""
    raw = path.read_bytes()
    if path.suffix.lower() == ".json":
        data = json.loads(raw)
    elif path.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.safe_load(raw)
    else:
        raise ValueError(f"Expected a JSON/YAML mapping: {path}")
    if not isinstance(data, dict) or not data:
        raise ValueError(f"Expected a non-empty mapping: {path}")
    return _json_snapshot(data), DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())


def _read_budget(path: Path) -> tuple[dict[str, Any], DocumentRef]:
    """Use the single-profile format of configs/_shared/budgets.yaml, reusing only budget type validation.

    profile_ref is the logical version name in the file; DocumentRef.ref is the file location read this round;
    do not conflate them. This round may explicitly choose a budget different from triage policy, without applying old limits.
    Do not call evaluate_triage or treat experiment wall_time as a Codex call timeout.
    """
    profile, ref = _read_mapping(path)
    name = profile.get("profile_ref")
    if not isinstance(name, str) or not name.strip() or name != name.strip():
        raise ValueError("Budget profile_ref must be an explicit, trimmed string.")
    raw_limits = profile.get("limits")
    if not isinstance(raw_limits, list) or not raw_limits:
        raise ValueError("Budget profile requires a non-empty limits list.")
    limits = []
    for i, item in enumerate(raw_limits):
        if not isinstance(item, dict) or set(item) != {"phase", "resource", "unit", "maximum"}:
            raise ValueError(f"Budget limits[{i}] requires phase, resource, unit, maximum only.")
        limits.append(ResourceLimit(**item))
    ResolvedBudget(profile_ref=name, limits=tuple(limits))
    return profile, ref


def _file_hash(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _paper_gap(index: int, description: str) -> PreparationGap:
    # source_refs may refer only to the complete triage report; put external index/file locations in description
    # and source_materials, not fabricated report pointers into external paper_materials.json.
    return PreparationGap(kind="unresolved_reference", source_refs=[
        ReportRecordRef(result_pointer=f"/triage_input/scope/paper_ids/{index}")], description=description)


def _paper_materials(
    index_path: Path, *, explicit_path: bool, fixed: TriageInput, source_dir: Path, project: Path,
) -> tuple[DocumentRef | None, list[dict[str, Any]], list[dict[str, Any]], list[PreparationGap]]:
    """Reuse the upstream index, preserving original preparation status and current local file accessibility separately.

    Original status=ready does not prove the file still exists. Missing files/changed hashes create gaps without changing
    the original PaperMaterial.status. Index binding mismatch or invalid structure raises an error; do not mix scopes.
    """
    selected = fixed.scope.paper_ids
    if not index_path.exists() and not explicit_path:
        gaps = [_paper_gap(i, f"No upstream paper-material index is available at {index_path}; paper_id={pid!r}.")
                for i, pid in enumerate(selected)]
        return None, [], [{"paper_id": pid, "status": "missing_index", "local_path": None} for pid in selected], gaps
    index, ref = _read_mapping(index_path)
    # Compare only bindings handed off in the triage report and material index; do not open these source references.
    for name in ("manifest_ref", "manifest_sha256", "license_decision_ref", "license_decision_sha256",
                 "source_id", "commit_sha", "snapshot_ref"):
        if index.get(name) != getattr(fixed, name):
            raise ValueError(f"paper_materials.json has a different fixed binding: {name}.")
    if TriageScope.model_validate(index.get("scope")) != fixed.scope:
        raise ValueError("paper_materials.json scope differs from the fixed triage scope.")
    if not isinstance(index.get("source_dir"), str) or _path(index["source_dir"], project) != source_dir:
        raise ValueError("paper_materials.json source_dir differs from the triage snapshot_ref.")
    # Use each record's local_path for papers; this stage does not create or infer a papers cache directory.
    records = index.get("paper_materials")
    if not isinstance(records, list):
        raise TypeError("paper_materials.json must contain a paper_materials list.")
    by_id = {}
    for item in records:
        if not isinstance(item, dict):
            raise TypeError("Every paper_materials entry must be a mapping.")
        pid = item.get("paper_id")
        if not isinstance(pid, str) or pid not in selected or pid in by_id:
            raise ValueError(f"Unknown or duplicate paper_id in material index: {pid!r}.")
        if item.get("manifest_sha256") != fixed.manifest_sha256:
            raise ValueError(f"Paper material belongs to another manifest: {pid!r}.")
        if item.get("status") not in {"ready", "needs_resolution", "failed"}:
            raise ValueError(f"Invalid upstream paper-material status: {pid!r}.")
        by_id[pid] = item
    access: list[dict[str, Any]] = []
    gaps: list[PreparationGap] = []
    for i, pid in enumerate(selected):
        entry: dict[str, Any] = {"paper_id": pid, "status": "unavailable", "local_path": None}
        item = by_id.get(pid)
        if item is None:
            entry["status"] = "missing_record"
            gaps.append(_paper_gap(i, f"Material index {index_path} has no record for paper_id={pid!r}."))
        elif item["status"] != "ready":
            entry["status"] = "upstream_" + item["status"]
            gaps.append(_paper_gap(i, f"Upstream paper material {pid!r} has status={item['status']!r}; see its preserved error/pending_checks."))
        else:
            local, expected = item.get("local_path"), item.get("sha256")
            if not isinstance(local, str) or not local.strip() or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise ValueError(f"Ready paper material requires a local_path and SHA-256: {pid!r}.")
            path = _path(local, project)
            entry.update(local_path=str(path), expected_sha256=expected)
            try:
                actual = _file_hash(path)
            except OSError as exc:
                entry.update(status="unavailable", error=str(exc))
                gaps.append(_paper_gap(i, f"Paper file {pid!r} cannot be read at {path}: {exc}"))
            else:
                entry["actual_sha256"] = actual
                entry["status"] = "verified_local_file" if actual == expected else "hash_mismatch"
                if actual != expected:
                    gaps.append(_paper_gap(i, f"Paper file {pid!r} no longer matches its indexed SHA-256: {path}."))
        access.append(entry)
    return ref, records, access, gaps


def collect_reproducibility_input(
    triage_report_path: str | Path,
    *,
    input_id: str,
    selected_source_sequence_ids: Sequence[str],
    budget_path: str | Path,
    project_root: str | Path = PROJECT_ROOT,
    paper_materials_path: str | Path | None = None,
    execution_constraints: ExecutionConstraints | None = None,
    analysis_instructions: Sequence[str] = (),
    expected_input: ReproducibilityInput | None = None,
) -> PreparedReproducibilityInput:
    """Prepare materials for one fixed-scope analysis; caller owns input_id and candidate selection.

    All explicit relative paths and report-internal relative references use project_root; the default project
    is the inner development repository. Resolve source directly from triage_input.snapshot_ref, without relying on
    discovery layout or original manifest/license decision files; do not search for .git.
    If paper_materials_path is omitted, read the same-named index beside the report; missing default index creates a gap,
    while an explicitly supplied unreadable index raises an error. Reuse existing files only; do not start PaperClient.

    budget_path must be an actual JSON/YAML file with profile_ref/limits; its bytes'
    SHA-256 is bound to input.budget_profile; resource rules reuse existing ResourceLimit.
    With execution_constraints=None, inherit upstream configuration; explicit values bind this round's constraints.
    selected_source_sequence_ids must be explicit; [] remains an empty selection and does not select all.

    expected_input rechecks existing pinned input, including original report/budget file hashes,
    scope, selection, and instructions. It should come from this function's previous output; current hashes of
    extra materials such as the paper index are in source_materials, not claimed bound by expected_input.
    Returned materials have base_plan/base_plan_ref None; the stage manages draft loading and round state.
    This function does not create router requests or decide which gaps permit continuation.
    """
    project = Path(project_root).expanduser()
    if not project.is_absolute():
        raise ValueError("project_root must be an absolute development-repository path.")
    project = project.resolve(strict=True)
    if not project.is_dir():
        raise NotADirectoryError(project)
    if not isinstance(input_id, str) or not input_id.strip() or input_id != input_id.strip():
        raise ValueError("input_id must be an explicit, trimmed string.")
    for label, values in (("selected_source_sequence_ids", selected_source_sequence_ids),
                          ("analysis_instructions", analysis_instructions)):
        if isinstance(values, (str, bytes)) or not isinstance(values, Sequence):
            raise TypeError(f"{label} must be a sequence of strings.")
        if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in values):
            raise ValueError(f"{label} must contain trimmed, non-empty strings.")
    if expected_input is not None and not isinstance(expected_input, ReproducibilityInput):
        raise TypeError("expected_input must be a ReproducibilityInput.")
    if execution_constraints is not None and not isinstance(execution_constraints, ExecutionConstraints):
        raise TypeError("execution_constraints must be an ExecutionConstraints.")

    report_path = _path(triage_report_path, project)
    triage = connect_triage(report_path, expected_ref=expected_input.upstream_triage if expected_input else None)
    upstream = triage.triage_report.triage_input
    budget, budget_ref = _read_budget(_path(budget_path, project))
    fixed = ReproducibilityInput(
        input_id=input_id, upstream_triage=triage.upstream_triage.model_copy(deep=True),
        source_id=upstream.source_id, commit_sha=upstream.commit_sha, snapshot_ref=upstream.snapshot_ref,
        scope=upstream.scope.model_copy(deep=True), selected_source_sequence_ids=list(selected_source_sequence_ids),
        execution_constraints=(execution_constraints if execution_constraints is not None
                               else upstream.policy.execution_constraints).model_copy(deep=True),
        budget_profile=budget_ref, analysis_instructions=list(analysis_instructions))
    if expected_input is not None and fixed != expected_input:
        raise ValueError("Prepared input differs from expected_input; create a new input binding for intentional changes.")
    context = build_triage_context(triage, reproducibility_input=fixed)

    source_dir = _path(upstream.snapshot_ref, project).resolve(strict=True)
    if not source_dir.is_dir():
        raise NotADirectoryError(source_dir)
    index_path = (_path(paper_materials_path, project) if paper_materials_path is not None
                  else report_path.parent / "paper_materials.json")
    index_ref, paper_records, paper_access, paper_gaps = _paper_materials(
        index_path, explicit_path=paper_materials_path is not None,
        fixed=upstream, source_dir=source_dir, project=project)
    context.preparation_gaps.extend(paper_gaps)
    source_materials = {
        "paper_materials_document": index_ref.model_dump(mode="json") if index_ref else None,
        "paper_materials": paper_records,
        "paper_access": paper_access,
        "access_notes": [
            "paper_materials preserves upstream records; paper_access describes this collection's local file checks.",
            "verified_local_file means readable bytes match the indexed hash, not that the PDF identity/content or license is verified.",
            "The source snapshot path is available; snapshot integrity and scientific semantics are not revalidated here.",
        ],
    }
    materials = ReproducibilityMaterials(
        reproducibility_input=fixed, budget_profile=budget, source_dir=source_dir,
        source_materials=_json_snapshot(source_materials))
    return PreparedReproducibilityInput(triage=triage, triage_context=context,
                                        materials=materials)


__all__ = ["PreparedReproducibilityInput", "collect_reproducibility_input"]
