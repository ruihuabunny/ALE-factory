"""Reporting contract scaffold for factory-level result aggregation.

Goal:
    Specify the planned FactoryReport summarizing stage outcomes, source
    acceptance, task production, evaluation quality, and execution cost.
    This module describes a report artifact; it does not execute the pipeline.

Planned data:
    Report identifier and version, covered run identifiers and time window,
    PipelineRun and StageRun references, source and task counts, gate outcomes,
    StageFailure categories, retry counts, successful source baselines and
    task reference reproductions, workspace construction outcomes,
    verifier health, rollout counts and success rates by model and harness,
    difficulty decisions, produced ALEInstance references, timings, and costs.
    Retain separate research-quality and ALE-suitability signals, clearly
    distinguish invalid evaluations from valid task failures, and link summary
    findings to their evidence and upstream artifact versions.
    Reports must preserve private artifact access boundaries instead of
    embedding reference solutions or hidden evaluation data in public summaries.

Producer:
    Factory reporting aggregates validated stage artifacts and execution records
    described in src/contracts/run.py after or during pipeline execution.

Consumers:
    Factory operators, development-set analysis, dataset quality review, and
    export summaries. Reports inform inspection and iteration without replacing
    mandatory stage acceptance decisions.
"""
