"""Semantic-validation entry points for quality_suitability_triage.

Separate from the models/.../run.py structure parsing/schema export entry point;
this module reads/writes no files, loads no config, invokes no LLM, produces no report,
and offers no JSON CLI without upstream context.

Prerequisites: all models have passed structural validation; the stage verified upstream
hashes from pinned raw bytes, loaded manifest/license decision, checked license uses and
obligations, confirmed the source snapshot, and resolved the fixed budget. expected_input
must be an independent input retained before the agent call, not taken from the report.
This entry point cannot prove file existence, license interpretation, or truth of
natural-language evidence.

Two call patterns:
1. Generate report: validate_triage_analyses_semantics -> evaluator -> stage assembles
   report -> report.validate_triage_report_semantics(expected_evaluation=just-computed result).
2. Validate an assembled report: validate_quality_suitability_triage_semantics validates
   input and analysis in dependency order, recomputes evaluator output, then validates report.

evaluate is the caller-injected deterministic evaluator; validation does not import stages.
Budget dependencies may be bound by the stage using closure/partial and must match the
fixed budget in expected_input. Do not inject a lambda copying decisions from the report.
Without evaluator integration, final-report admission correctness cannot be claimed;
existing input and analysis validators can still be called separately.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Protocol

from .common import TriageSemanticError, check_unique
from .report import TriageEvaluation, validate_triage_report_semantics
from .research_quality import validate_quality_analysis_semantics
from .suitability import validate_suitability_analysis_semantics
from .triage import validate_triage_input_semantics

if TYPE_CHECKING:
    from ...models.license_gate.common import LicenseGateDecision
    from ...models.quality_suitability_triage.ALE_suitability import SuitabilityAnalysis
    from ...models.quality_suitability_triage.report import PaperQualityAnalysis, TriageReport
    from ...models.quality_suitability_triage.triage import TriageInput
    from ...models.repo_discovery.repo_discovery_analysis import RepoManifest


class TriageEvaluator(Protocol):
    """Adapted by the stage for its evaluator; the return satisfies TriageEvaluation's five-field interface."""

    def __call__(
        self, *, triage_input: TriageInput,
        quality_analyses: Sequence[PaperQualityAnalysis],
        suitability_analysis: SuitabilityAnalysis,
    ) -> TriageEvaluation: ...


def validate_triage_analyses_semantics(
    *, expected_input: TriageInput, manifest: RepoManifest,
    license_decision: LicenseGateDecision,
    quality_analyses: Sequence[PaperQualityAnalysis],
    suitability_analysis: SuitabilityAnalysis,
) -> None:
    """Validate evaluator inputs, allowing honestly expressed incomplete/fail/unknown.

    First validate upstream bindings, then per-paper bindings and all quality analyses;
    inspect suitability only after these dependencies are valid. Each phase aggregates
    independently checkable issues; failure stops dependent phases. A missing unreferenced
    analysis is not an invalid reference; the evaluator handles it using on_incomplete.
    A ComponentRef pointing to a missing analysis fails suitability validation.
    """
    validate_triage_input_semantics(
        expected_input, manifest=manifest, license_decision=license_decision,
    )
    issues: list[str] = []
    paper_ids = check_unique((item.paper_id for item in quality_analyses),
                             "quality_analyses.paper_id", issues)
    extra = sorted(paper_ids - set(expected_input.scope.paper_ids))
    if extra:
        issues.append(f"quality_analyses: paper IDs outside expected_input scope {extra!r}")
    for i, binding in enumerate(quality_analyses):
        try:
            validate_quality_analysis_semantics(
                binding.analysis, paper_id=binding.paper_id,
                expected_input=expected_input, manifest=manifest,
            )
        except TriageSemanticError as exc:
            issues.extend(f"quality_analyses[{i}] (paper_id={binding.paper_id!r}): {issue}"
                          for issue in exc.issues)
    if issues:
        raise TriageSemanticError(issues)
    validate_suitability_analysis_semantics(
        suitability_analysis, expected_input=expected_input,
        quality_analyses=quality_analyses,
    )


def validate_quality_suitability_triage_semantics(
    report: TriageReport, *, expected_input: TriageInput, manifest: RepoManifest,
    license_decision: LicenseGateDecision, evaluate: TriageEvaluator,
) -> None:
    """Complete semantic-validation entry point without a switch to skip the evaluator.

    Structural/semantic errors remain errors and are not wrapped as ordinary review/reject.
    Evaluator program errors and resource/preparation exceptions propagate unchanged;
    do not hide them in broad except. Give the evaluator deep copies to prevent accidental
    mutation of the report or trusted inputs. Original analyses, report, and expected_input
    remain unchanged; return None on success.
    """
    if report.triage_input.model_dump(mode="json") != expected_input.model_dump(mode="json"):
        raise TriageSemanticError([
            "report.triage_input: differs from independent expected_input",
        ])
    validate_triage_analyses_semantics(
        expected_input=expected_input, manifest=manifest, license_decision=license_decision,
        quality_analyses=report.quality_analyses,
        suitability_analysis=report.suitability_analysis,
    )
    expectation = evaluate(
        triage_input=expected_input.model_copy(deep=True),
        quality_analyses=[item.model_copy(deep=True) for item in report.quality_analyses],
        suitability_analysis=report.suitability_analysis.model_copy(deep=True),
    )
    validate_triage_report_semantics(
        report, expected_input=expected_input, expected_evaluation=expectation,
    )


__all__ = [
    "TriageEvaluator",
    "validate_triage_analyses_semantics",
    "validate_quality_suitability_triage_semantics",
]
