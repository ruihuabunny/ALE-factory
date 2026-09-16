"""Goal: Execute bounded commands in isolated source, reference, candidate, or verifier contexts.

Planned inputs:
    An environment reference, workspace, command specification, access policy, and execution limits.
Planned outputs:
    Exit status, logs, produced artifacts, measured resources, and categorized execution failures.

Responsibilities:
    Apply the requested filesystem, network, time, and resource boundaries through the sandbox backend.
    Keep evaluator resources outside candidate execution contexts.
    Capture execution evidence without deciding scientific correctness or task difficulty.
    Clean up per-attempt state and preserve evidence needed for replay and diagnosis.

Related modules:
    src/sandbox/resources.py
    src/verification/runner.py
    src/stages/candidate_rollouts/run_rollouts.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
