"""Goal: Describe the twelve production stages and their artifact dependencies.

Planned inputs:
    Stage entry points, contract requirements, execution scopes, and retry policies.
Planned outputs:
    Planned StageDefinition records used by the pipeline runner.

Responsibilities:
    Declare required inputs, produced artifacts, validation gates, and retry conditions.
    Distinguish source-scoped stages, task-scoped stages, and rollout attempts.
    Treat source baseline execution and task workspace construction as substeps of stages 6 and 7.
    Declare all upstream dependencies rather than assuming each stage consumes only its predecessor.

Related modules:
    src/pipeline/runner.py
    src/stages/
    src/contracts/run.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
