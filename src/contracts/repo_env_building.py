"""Contract scaffold for the repo_env_building stage.

Goal:
    Specify the planned EnvironmentManifest proving that the pinned source
    repository can execute in a reproducible environment.

Planned data:
    RepoManifest and ReproductionPlan references, immutable environment or
    image reference, versioned setup specification, pinned dependencies,
    operating system and toolchain versions, hardware assumptions, seeds,
    permitted network access, resource limits, and required data references.
    Include setup and smoke-execution commands, logs, exit status, produced
    artifacts, and any repair evidence. Keep environment failures distinct from
    task difficulty; successful setup alone is not a ReferenceResult.

Producer:
    src/stages/repo_env_building/build_repo_env.py, with failure diagnosis and
    repair proposals supported by src/agents/repo_env_building.py.

Consumers:
    src/stages/task_mining/propose_tasks.py uses the working environment to
    define feasible tasks. Reference reproduction, candidate rollouts, and
    packaging reuse its pinned execution specification and provenance.
"""
