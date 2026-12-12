"""Shared Python validation types; no dispatch, rules, stage or runtime imports.

run.py re-exports these types as the stage-facing API. Keeping them here lets
run.py import semantics.py without a reverse import or a circular dependency.
These dataclasses are not agent output contracts and do not export JSON schemas.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ...models.quality_suitability_triage.report import TriageReport
from ...models.reproducibility_analysis.agent_context import (
    LocalResult, MilestonePlanningRequest, ReproducibilityMaterials,
    RoutingHandoff, SequencePlanningRequest,
)
from ...models.reproducibility_analysis.context import TriageContext
from ...models.reproducibility_analysis.report import ReproducibilityAnalysis
from ...models.reproducibility_analysis.revision_context import PlanningRevisionContext


@dataclass(frozen=True, kw_only=True)
class ValidationIssue:
    message: str
    blocks_planning: bool = True
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class ValidationOutcome:
    """Returned by a trusted semantic validation adapter; agents cannot generate it directly.

    accepted: the candidate satisfies relevant semantic constraints and may enter the result directory/become a draft; gaps may remain.
    semantic_key: a stable semantic identifier for validated content, ignoring request/hash/new ID naming and
    reason/summary wording while retaining substantive objective, dependency, acceptance, evidence, and issue-disposition changes.
    complete: only global validation may set this; check full scope, upstream issues, and all planning feedback.
    Together with agent coverage=pass and no unresolved blockers, it determines stage completion.

    Local validation must also check namespace, authorization, retired objects, references, change proposals, and
    whether selected results were incorporated or explicitly handed off; global validation handles DAG/producers, budget, all/any,
    objective/acceptance/issue coverage, net changes, and shared-definition consolidation. Returning None does not mean validation passed.
    Values of resolved_feedback / superseded_results must be evidence-backed disposition explanations.
    Planning alone cannot mark future execution problems as fixed.
    """
    accepted: bool
    semantic_key: str | None = None
    complete: bool = False
    issues: tuple[ValidationIssue, ...] = ()
    resolved_feedback: Mapping[str, str] = field(default_factory=dict)
    superseded_results: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True, kw_only=True)
class ValidationContext:
    """Contains only contract data and a frozen call; does not depend on the stage's prepared container.

    revision_context is optional worker/finalizer input and does not enter the router.
    revision_documents are original request/result/validation bytes read by the stage,
    including source documents referenced by earlier revision_context in the original request, to validate lineage;
    keyed by DocumentRef.ref; only for validation, not sent to the agent or serialized into prompts.
    worker_request_id supplies the finalizer's logical identity; local calls may reuse worker_request.
    Without revision context, preserve the existing call behavior; do not read documents or expand ID inheritance.
    """
    triage_report: TriageReport
    triage_context: TriageContext
    materials: ReproducibilityMaterials
    routing: RoutingHandoff
    worker_request: MilestonePlanningRequest | SequencePlanningRequest | None
    plan_id: str
    id_namespace: str
    revision_context: PlanningRevisionContext | None = None
    revision_documents: Mapping[str, bytes] = field(default_factory=dict)
    worker_request_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class StageValidators:
    local: Callable[[LocalResult, ValidationContext], ValidationOutcome]
    analysis: Callable[[ReproducibilityAnalysis, ValidationContext], ValidationOutcome]


__all__ = ["ValidationIssue", "ValidationOutcome", "ValidationContext", "StageValidators"]