"""Contract scaffold for the reference_reproduction stage.

Goal:
    Specify the planned ReferenceResult establishing at least one successful
    execution of a task under its pinned environment and acceptance criteria.

Planned data:
    TaskSpec or TaskGraph and EnvironmentManifest references, trusted executor
    identity, successful implementation or patch reference, execution commands
    and trajectory, intermediate states, seeds, output artifacts and schemas,
    observed metrics, tolerances, invariant checks, logs, checkpoints, runtime,
    and resource consumption. Retain evidence of task-level success, tool and
    model versions, and any human fallback provenance.
    Successful implementations and expected outputs are private truth; they
    must remain inaccessible to evaluated candidate agents. Failed attempts
    use StageFailure or execution records, not a fabricated successful result.

Producer:
    src/stages/reference_reproduction/ref_reproduction_trajectory.py, using
    src/agents/reference_reproduction.py as the trusted reference executor.

Consumers:
    src/stages/verifier_building/build_verifier.py derives and checks scientific
    acceptance rules. Difficulty calibration confirms solvability, and
    packaging retains the result only within private instance resources.
"""
