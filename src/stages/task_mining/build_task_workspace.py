"""Goal: Turn an admitted task proposal into a materialized initial workspace within stage 7.

Planned inputs:
    TaskSpec, source EnvironmentManifest, SourceBaselineResult, admitted assets, and RunContext.
Planned outputs:
    TaskWorkspaceManifest or StageFailure for the task revision.

Responsibilities:
    Call src/sandbox/workspace.py to apply the declared transformation and prepare the effective task environment.
    Validate the public asset selection, task identity, initial-state artifacts, and reset procedure.
    Persist the workspace manifest and record its upstream versions before reference execution.
    Keep construction failure local to the affected task and leave unrelated source evidence reusable.

Related modules:
    src/stages/task_mining/propose_tasks.py
    src/contracts/task_mining.py
    src/sandbox/workspace.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
