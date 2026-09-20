"""Contract scaffold for the task_mining stage.

Goal:
    Specify TaskSpec and TaskGraph for bounded research tasks, and
    TaskWorkspaceManifest for each task's materialized initial state.

Planned data:
    Task identifiers and revisions, source baseline and environment references,
    selected reproduction targets, instructions, initial workspace and public
    resources, required outputs, objective acceptance criteria, allowed tools,
    execution budgets, and the intended task transformation.
    TaskGraph records TaskSpec nodes, dependency edges, prerequisite artifacts,
    and valid execution ordering. Preserve the scientific workflow's semantics
    when proposing reproduce, repair, complete, port, extend, diagnose, ablate,
    or generalize variants. Record task-family provenance and keep private
    reference solutions out of public task resources.
    TaskWorkspaceManifest records the task revision, source and baseline versions,
    applied transformations and parameters, effective environment, initial workspace
    snapshot, public asset list, and reset procedure. Task-specific dependencies
    may differ from the source baseline. Keep schema_version and task_revision
    distinct; all downstream evidence binds to these exact artifacts.

Producer:
    src/stages/task_mining/propose_tasks.py, using
    src/agents/task_mining.py to identify task boundaries and transformations.
    src/stages/task_mining/build_task_workspace.py delegates actual construction
    to src/sandbox/workspace.py and emits a manifest for each task revision.

Consumers:
    src/stages/reference_reproduction/ref_reproduction_trajectory.py proves the
    proposed task solvable from its materialized workspace. Verifier construction,
    rollouts, calibration, and packaging use the same task revision, effective
    environment, initial state, and observable acceptance criteria.
"""
