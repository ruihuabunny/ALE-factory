"""Goal: provide the command-line entry point for paper2ale-anon runs.

Planned inputs: pipeline, model, and budget configuration; source-selection
    criteria; selected stages; output location; and optional resume/run identity.
Planned outputs: PipelineRun, FactoryReport, and references to stage artifacts.

Responsibilities:
    Validate options and configuration, then dispatch full or individual stage
    runs through src/pipeline with validated upstream artifacts.
    Support status inspection, stage retries, and resume from persisted results;
    preserve provenance and stop downstream execution after a mandatory gate fails.
    Present actionable failures and output locations using stable exit statuses.

Corresponding contracts: src/contracts/run.py and src/contracts/reports.py.
Corresponding stages: the ordered mapping in src/README.md.
Corresponding agent: none; agents are invoked by their owning stages.
CLI parsing and pipeline orchestration are planned, not implemented here yet.
"""
