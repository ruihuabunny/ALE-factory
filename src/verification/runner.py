"""Goal: Run a task's private verifier against a specific submitted solution.

Planned inputs:
    VerifierSpec, TaskSpec, TaskWorkspaceManifest, submission artifacts, and private evaluator assets.
Planned outputs:
    Version-bound check observations and execution evidence for reference or rollout records.

Responsibilities:
    Execute submissions in the task's effective environment and checks in the evaluator context.
    Apply the same observable acceptance criteria to reference and candidate solutions.
    Capture invalid verifier or environment executions separately from valid failing submissions.
    Bind every result to the submitted artifacts, task revision, workspace, and verifier version.

Related modules:
    src/verification/checks.py
    src/sandbox/runner.py
    src/contracts/verifier_building.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
