"""Goal: Export accepted ALEInstance artifacts in the factory's versioned internal format.

Planned inputs:
    An accepted ALEInstance and its public and evaluator-only artifact references.
Planned outputs:
    Internal manifests, bundle indexes, and separated task/evaluator deliverables.

Responsibilities:
    Resolve only the already accepted versions and preserve their provenance.
    Keep public and private resources in separately controlled outputs.
    Preserve the evaluated task environment and workspace instead of rebuilding task content.
    Report missing required artifacts and let packaging own acceptance gates.

Related modules:
    src/stages/task_packaging/package_instance.py
    src/contracts/task_packaging.py
    src/storage/artifacts.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
