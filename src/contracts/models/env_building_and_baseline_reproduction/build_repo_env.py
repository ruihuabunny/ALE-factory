"""Contract scaffold for the repo_env_building stage.

Goal:
    Specify EnvironmentManifest for the source environment and SourceBaselineResult
    for the selected original experiment's successful scientific reproduction.

Planned data:
    RepoManifest and ReproductionPlan references, immutable environment or
    image reference, versioned setup specification, pinned dependencies,
    operating system and toolchain versions, hardware assumptions, seeds,
    permitted network access, resource limits, and required data references.
    Include setup and smoke-execution commands, logs, exit status, produced
    artifacts, and any repair evidence.
    SourceBaselineResult: source, experiment, data, and environment versions;
    commands, seeds, scientific metrics, declared acceptance criteria, checks,
    runtime, and private evidence references. Reuse only with compatible inputs.
    Installation or smoke-check success is not scientific reproduction, and a
    source baseline does not replace a transformed task's ReferenceResult.

Producer:
    src/stages/repo_env_building/build_repo_env.py and its
    run_source_baseline.py substep, with failure diagnosis and
    repair proposals supported by src/agents/repo_env_building.py.

Consumers:
    src/stages/task_mining/propose_tasks.py uses the environment and baseline
    to define tasks. Workspace construction pins each variant's effective
    environment; reference replay, candidate rollouts, and packaging use that
    TaskWorkspaceManifest rather than assuming the source environment is unchanged.
"""
