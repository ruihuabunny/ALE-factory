"""Agent scaffold for diagnosing measured task difficulty and quality.

Goal:
    Explain rollout failures and recommend evidence-based task revisions while
    distinguishing genuine difficulty from broken or underspecified tasks.
Planned inputs:
    TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, ReferenceResult, VerifierSpec, RolloutResult[],
    and configured difficulty and quality criteria.
Planned output:
    Evidence-backed diagnoses and revision recommendations for DifficultyReport;
    the corresponding stage computes statistics and applies acceptance criteria.
Responsibilities:
    Analyze environment, task, candidate, and verifier failures with uncertainty
    recorded. Require successful reference evidence and additional environment and
    verifier checks for zero-success tasks; do not infer difficulty from reputation.
Corresponding stage/contract:
    src/stages/difficulty_quality_filtering/filter_difficulty_quality.py
    src/contracts/difficulty_quality_filtering.py (DifficultyReport)

This module documents planned behavior; no agent or contract is implemented yet.
"""
