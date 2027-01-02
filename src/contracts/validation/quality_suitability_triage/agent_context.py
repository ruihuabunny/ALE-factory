"""Minimal evidence check for Stage 3 agent context."""

from ...models.quality_suitability_triage.agent_context import TriageAgentContext
from .common import TriageSemanticError


def validate_agent_context(context: TriageAgentContext) -> None:
    """每条已有的论文结果引用须附至少一条证据。允许没有结果引用。"""
    issues = [
        f"context.workflow_info.paper_result_refs[{i}].evidence must be non-empty"
        for i, ref in enumerate(context.workflow_info.paper_result_refs)
        if not ref.evidence
    ]
    if issues:
        raise TriageSemanticError(issues)
