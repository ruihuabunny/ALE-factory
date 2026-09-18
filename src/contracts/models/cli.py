"""Shared execution-record contract scaffolds for pipeline runs.

Goal:
    Specify planned RunContext, StageRun, StageFailure, and PipelineRun records
    for auditable orchestration, independent retries, and localized failures.
    This module describes execution data; it is not a script runner.

Planned data:
    RunContext: pipeline run and source identifiers, source revision, optional
    task_id and task_revision, configuration and pipeline versions, artifact
    locations, execution budgets, and relevant toolchain identity.
    StageRun: source and optional task revision, stage_name, attempt_id and
    attempt number, upstream artifact versions,
    validation results, agent and prompt versions where applicable, timestamps,
    status, output artifact references, logs, and consumed resources.
    StageFailure: failing stage and attempt, typed failure category, evidence,
    retryability, missing prerequisites, and downstream blocking reason.
    PipelineRun: ordered stage records, dependency and retry relationships,
    overall status, accepted artifact references, and unresolved failures.

    Failure categories distinguish source quality, license rejection, broken
    environments, invalid task definitions, reference failures, verifier errors,
    and candidate execution outcomes. A failed mandatory gate blocks dependent
    stages; successful upstream artifacts remain available for independent retry.
    Stages 1-6 prepare source evidence, stage 7 expands tasks and workspaces,
    and stages 8-12 progress per task revision. Rollouts retain their own
    attempt and model/harness identity. Changed input versions invalidate only
    dependent evidence; sibling tasks must not overwrite each other's records.

Producer:
    Pipeline orchestration and every src/stages/ entry record validated attempts
    and failures. Agents provide versioned judgment evidence to their stage.

Consumers:
    Retry and resume orchestration, stage input validation, artifact provenance,
    and the FactoryReport aggregation described in src/contracts/reports.py.
"""
