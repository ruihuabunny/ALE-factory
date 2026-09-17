"""Contract scaffold for the candidate_rollouts stage.

Goal:
    Specify the planned RolloutResult for one measured execution of the target
    candidate agent in an isolated task environment.

Planned data:
    Rollout and attempt identifiers, task revision, TaskWorkspaceManifest and
    effective environment versions, VerifierSpec reference,
    target model identity, harness version, prompt and tool-policy versions,
    seeds, execution limits, trajectory and logs, candidate patch or artifact
    references, verifier observations, success status, failure category,
    execution cost, timing, and resource use.
    A stage may produce multiple RolloutResult records. Distinguish valid task
    failures from environment, harness, and verifier failures. Record isolation
    and artifact access boundaries so private reference truth is never part of
    the candidate agent's task inputs.

Producer:
    src/stages/candidate_rollouts/run_rollouts.py controls isolated execution;
    src/agents/candidate_rollouts.py defines the evaluated candidate agent role.

Consumers:
    src/stages/difficulty_quality_filtering/filter_difficulty_quality.py
    aggregates repeated results for the specified target agent. Factory reports
    retain attempt-level outcomes and costs; packaging retains accepted
    evaluation provenance.
"""
