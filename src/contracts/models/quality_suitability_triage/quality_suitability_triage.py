"""Contract scaffold for the quality_suitability_triage stage.

Goal:
    Specify the planned SuitabilityReport, keeping research quality separate
    from suitability for producing executable, verifiable ALE tasks.

Planned data:
    Repository and paper artifact references; research-quality signals for
    venue, method clarity, and experimental completeness; and ALE-suitability
    signals for reproducibility, objective metrics, machine-checkable outputs,
    implementation alignment, proprietary data or API requirements, and
    excessive compute requirements.
    Include evidence, confidence, unresolved assumptions, acceptance decision,
    and rejection or review reasons. Scientific reputation alone must not
    substitute for the suitability assessment.

Producer:
    src/stages/quality_suitability_triage/check_quality_suitability.py, supported
    by src/agents/quality_suitability_triage.py for semantic assessments.

Consumers:
    src/stages/reproducibility_analysis/reproducibility_analysis.py plans
    meaningful reproduction targets for suitable sources. Factory reports use
    the separate quality and suitability fields for ranking and analysis.
"""
