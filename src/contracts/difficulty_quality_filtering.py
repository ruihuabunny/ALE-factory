"""Contract scaffold for the difficulty_quality_filtering stage.

Goal:
    Specify the planned DifficultyReport measuring empirical difficulty for a
    particular target agent and deciding whether to accept, revise, or reject
    a task after diagnosing evaluation failures.

Planned data:
    Task revision, TaskWorkspaceManifest, ReferenceResult, VerifierSpec, and
    RolloutResult references; evaluated
    model, harness, and tool policy; rollout and success counts; pass rate;
    failure categories; evaluation costs; acceptance policy and version;
    environment and verifier health evidence; decision and supporting reasons.
    Keep invalid evaluations distinguishable from valid task failures. Difficulty
    is conditional on the measured agent and configuration, not paper reputation
    or repository size. A zero-success task requires a successful trusted
    reference and additional environment and verifier checks before acceptance.
    Reject stale evidence that refers to an earlier workspace, environment, or
    verifier version.

Producer:
    src/stages/difficulty_quality_filtering/filter_difficulty_quality.py, with
    diagnostic judgments supported by src/agents/difficulty_quality_filtering.py.

Consumers:
    src/stages/task_packaging/package_instance.py accepts only tasks that pass the
    configured quality and difficulty gates. Earlier stages may receive explicit
    revision requests; FactoryReport aggregates decisions and failure causes.
"""
