"""Goal: build and calibrate an outcome-based task verifier (stage 09).

Planned inputs: TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, and a successful ReferenceResult.
Planned output: VerifierSpec.

Responsibilities:
    Use the agent to design domain-specific checks for scientific invariants,
    numerical tolerances, hidden cases, required artifacts, and resource limits.
    Validate the executable checks against the reference and meaningful failing
    cases; accept alternative implementations that satisfy the same contract.
    Keep hidden inputs and truth in the evaluator environment, and record verifier
    versions and calibration evidence before candidate evaluation can proceed.

Corresponding agent: src/agents/verifier_building.py.
Corresponding contract: src/contracts/verifier_building.py.
Previous stage: src/stages/reference_reproduction/ref_reproduction_trajectory.py.
Next stage: src/stages/candidate_rollouts/run_rollouts.py.
Verifier construction and calibration are planned, not implemented here yet.
"""
