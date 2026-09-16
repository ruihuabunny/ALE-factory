"""Goal: propose bounded ALE tasks and materialize their initial states (stage 07).

Planned inputs: RepoManifest, PaperManifest, ReproductionPlan, EnvironmentManifest,
    and SourceBaselineResult.
Planned outputs: TaskSpec[] or TaskGraph, plus TaskWorkspaceManifest per task.

Responsibilities:
    Use the agent to extract workflow boundaries and propose meaningful reproduce,
    repair, complete, port, extend, diagnose, ablate, or generalize variants.
    Define instructions, starter-workspace transformations, deliverables, tools,
    resource limits, observable success criteria, and public/private boundaries.
    Validate dependencies and solvability assumptions; avoid exposing completed
    solutions or one-command answer paths. Expand graph dependencies into task
    definitions and call build_task_workspace.py for each admitted proposal.
    Persist the transformed initial state and effective environment before
    reference execution. Each variant needs a fresh reference and calibration.

Stage substep: src/stages/task_mining/build_task_workspace.py.
Corresponding agent: src/agents/task_mining.py.
Corresponding contract: src/contracts/task_mining.py.
Previous stage: src/stages/repo_env_building/build_repo_env.py.
Next stage: src/stages/reference_reproduction/ref_reproduction_trajectory.py.
Task generation and validation are planned, not implemented here yet.
"""
