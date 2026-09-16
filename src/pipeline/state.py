"""Goal: Track stage attempts and determine what must rerun after failures or revisions.

Planned inputs:
    Persisted StageRun records, artifact dependencies, current versions, and retry policy.
Planned outputs:
    Current run status, runnable work, blocked dependencies, and invalidation decisions.

Responsibilities:
    Index progress by source, optional task and revision, stage, and attempt.
    Keep successful upstream work reusable when an independent task fails.
    Invalidate downstream evidence when an input, task environment, or acceptance rule changes.
    Persist state through storage without owning model calls or sandbox execution.

Related modules:
    src/contracts/run.py
    src/storage/registry.py
    src/pipeline/runner.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
