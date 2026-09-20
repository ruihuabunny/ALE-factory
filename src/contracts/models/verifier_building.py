"""Contract scaffold for the verifier_building stage.

Goal:
    Specify the planned VerifierSpec for checking observable scientific results
    while accepting different implementations that satisfy the same task.

Planned data:
    Versioned TaskSpec, TaskWorkspaceManifest, effective environment, and
    ReferenceResult references;
    verifier implementation and entry point; tests and scientific invariants;
    expected artifact schemas; numerical metrics and tolerances; hidden inputs;
    resource limits; repeated-run statistics; scoring rules; and validation
    evidence from the trusted reference execution.
    Record deterministic checks and any justified judge-based assessment
    separately. Hidden tests, expected outputs, and reference implementation
    remain private. Patch equality is not a valid scientific success criterion.

Producer:
    src/stages/verifier_building/build_verifier.py, using
    src/agents/verifier_building.py to design domain-specific verification.

Consumers:
    src/stages/candidate_rollouts/run_rollouts.py grades candidate executions
    using the versioned verifier. Difficulty calibration diagnoses verifier
    errors, and packaging preserves public and private access boundaries.
"""
