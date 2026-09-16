"""Agent scaffold for designing executable scientific-result verification.

Goal:
    Define checks that accept valid alternative implementations and detect
    incorrect scientific results, missing deliverables, and resource violations.
Planned inputs:
    TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, and a successful ReferenceResult.
Planned output:
    VerifierSpec with executable checks, hidden inputs, tolerances, resource
    limits, stochastic-run policy, and validation evidence.
Responsibilities:
    Translate scientific semantics into tests, invariants, and artifact checks.
    Calibrate checks against the reference and relevant failures; never require
    patch equality. Keep reference outputs, hidden tests, and verifier secrets private.
Corresponding stage/contract:
    src/stages/verifier_building/build_verifier.py
    src/contracts/verifier_building.py (VerifierSpec)

This module documents planned behavior; no agent or contract is implemented yet.
"""
