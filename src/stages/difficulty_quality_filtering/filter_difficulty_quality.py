"""Goal: decide whether a task meets empirical difficulty and quality (stage 11).

Planned inputs: TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, ReferenceResult, VerifierSpec,
    RolloutResult[], and the configured acceptance policy.
Planned output: DifficultyReport with accept, revise, or reject status.

Responsibilities:
    Compute success rates and cost statistics from valid rollout evidence, retaining
    the target model, harness, sample counts, and infrastructure-failure policy.
    Use the agent to diagnose failures and suggest revisions; apply acceptance
    thresholds deterministically together with solvability and quality gates.
    Require successful reference evidence plus additional environment and verifier
    checks for zero-success tasks. Revised tasks must repeat affected downstream
    stages before packaging; record reasons for every decision.

Corresponding agent: src/agents/difficulty_quality_filtering.py.
Corresponding contract: src/contracts/difficulty_quality_filtering.py.
Previous stage: src/stages/candidate_rollouts/run_rollouts.py.
Next stage: src/stages/task_packaging/package_instance.py.
Calibration and acceptance checks are planned, not implemented here yet.
"""
