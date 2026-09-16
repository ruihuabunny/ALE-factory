"""Agent scaffold for source environment preparation and baseline diagnosis.

Goal:
    Help construct the source environment and diagnose failures in the selected
    original experiment while retaining fixed dependencies and resource assumptions.
Planned inputs:
    RepoManifest, an admitted LicenseDecision, and ReproductionPlan.
Planned output:
    Evidence and repair proposals for EnvironmentManifest and SourceBaselineResult;
    the stage obtains build, smoke-check, and scientific outcomes from execution.
Responsibilities:
    Diagnose setup failures and propose evidence-based dependency or configuration
    repairs. Delegate building, version collection, checksums, and smoke checks to
    tools; honor software and data permissions and preserve upstream provenance.
    Diagnose baseline failures using actual observations rather than declaring
    scientific success from installation or smoke-check evidence.
Corresponding stage/contract:
    src/stages/repo_env_building/build_repo_env.py
    src/contracts/repo_env_building.py (EnvironmentManifest)

This module documents planned behavior; no agent or contract is implemented yet.
"""
