"""Shared execution-record contract scaffolds for pipeline runs.

Goal:
    Specify planned RunContext, StageRun, StageFailure, and PipelineRun records
    for auditable orchestration, independent retries, and localized failures.
    This module describes execution data; it is not a script runner.

Planned data:
    RunContext: run and source identifiers, configuration and pipeline versions,
    artifact locations, execution budgets, and relevant toolchain identity.
    StageRun: stage identifier, attempt number, upstream artifact versions,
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

Producer:
    Pipeline orchestration and every src/stages/ entry record validated attempts
    and failures. Agents provide versioned judgment evidence to their stage.

Consumers:
    Retry and resume orchestration, stage input validation, artifact provenance,
    and the FactoryReport aggregation described in src/contracts/reports.py.
"""
