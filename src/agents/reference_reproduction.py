"""Agent scaffold for obtaining a trusted successful task implementation.

Goal:
    Demonstrate that each proposed task is solvable in its fixed environment and
    produce private scientific reference results from an actual successful run.
Planned inputs:
    TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, and ReproductionPlan.
Planned output:
    ReferenceResult with a successful implementation, commands, execution trace,
    artifacts, metrics, tolerances, seeds, and measured resource use.
Responsibilities:
    Execute and diagnose the reference workflow using available trusted tools.
    Preserve private reference assets and provenance; report failed reproduction
    for repair or rejection rather than fabricating success or approving release.
    Find a solution using the trusted search budget, then replay the final solution
    from the frozen workspace under the task's execution limits and allowed resources.
    Reference-only resources must not be necessary for that replay.
Corresponding stage/contract:
    src/stages/reference_reproduction/ref_reproduction_trajectory.py
    src/contracts/reference_reproduction.py (ReferenceResult)

This module documents planned behavior; no agent or contract is implemented yet.
"""
