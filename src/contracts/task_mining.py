"""Contract scaffold for the task_mining stage.

Goal:
    Specify the planned TaskSpec and TaskGraph describing bounded research
    tasks and their meaningful workflow dependencies.

Planned data:
    Task identifiers and versions, source and environment artifact references,
    selected reproduction targets, instructions, initial workspace and public
    resources, required outputs, objective acceptance criteria, allowed tools,
    execution budgets, and the intended task transformation.
    TaskGraph records TaskSpec nodes, dependency edges, prerequisite artifacts,
    and valid execution ordering. Preserve the scientific workflow's semantics
    when proposing reproduce, repair, complete, port, extend, diagnose, ablate,
    or generalize variants. Record task-family provenance and keep private
    reference solutions out of public task resources.

Producer:
    src/stages/task_mining/propose_tasks.py, using
    src/agents/task_mining.py to identify task boundaries and transformations.

Consumers:
    src/stages/reference_reproduction/ref_reproduction_trajectory.py proves the
    proposed task solvable. Verifier construction, rollouts, calibration, and
    packaging use the same versioned task definition and observable criteria.
"""
