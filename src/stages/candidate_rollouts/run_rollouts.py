"""Goal: measure target-agent performance through isolated trials (stage 10).

Planned inputs: TaskSpec, TaskWorkspaceManifest, effective EnvironmentManifest, VerifierSpec, and rollout settings.
Planned output: RolloutResult[] with one result per attempted trial.

Responsibilities:
    Start every candidate rollout from a fresh transformed workspace using the
    configured model, harness, tools, seeds, budgets, and network policy.
    Restore the exact TaskWorkspaceManifest for each attempt; never start from a
    completed reference workspace or the preceding candidate's working state.
    Expose only public task resources to the candidate adapter; run private
    verifier checks separately on its submission and record observed outcomes.
    Capture trajectories, costs, timeouts, and categorized failures, distinguishing
    infrastructure failures from task failures and preserving retry history.

Corresponding agent: src/agents/candidate_rollouts.py (target-agent adapter).
Corresponding contract: src/contracts/candidate_rollouts.py.
Previous stage: src/stages/verifier_building/build_verifier.py.
Next stage: src/stages/difficulty_quality_filtering/filter_difficulty_quality.py.
Rollout execution and scoring are planned, not implemented here yet.
"""
