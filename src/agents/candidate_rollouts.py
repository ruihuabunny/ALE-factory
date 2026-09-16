"""Evaluated-agent adapter scaffold for controlled candidate rollouts.

Goal:
    Connect the selected evaluated agent to a versioned harness so repeated,
    isolated task attempts provide comparable empirical difficulty evidence.
Planned inputs:
    TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, VerifierSpec, and target agent/harness settings.
    VerifierSpec is evaluator-only; the candidate receives only public task assets.
Planned output:
    RolloutResult[] with model and harness identity, tool policy, execution traces,
    candidate artifacts, verifier outcomes, failures, and measured costs.
Responsibilities:
    Adapt agent invocation and capture attempts within enforced execution limits.
    Bind every attempt to the same task revision, initial workspace, and effective
    environment; candidate-visible assets are selected from TaskWorkspaceManifest.
    Keep private truth and hidden checks inaccessible to the candidate; obtain
    scores from the verifier. This adapter is not an LLM judge of other candidates.
Corresponding stage/contract:
    src/stages/candidate_rollouts/run_rollouts.py
    src/contracts/candidate_rollouts.py (RolloutResult)

This module documents planned behavior; no adapter or contract is implemented yet.
"""
