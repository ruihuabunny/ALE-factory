"""Goal: Define shared artifact, version, and evidence records used by all stage contracts.

Planned inputs:
    Versioned source, task, environment, and execution metadata.
Planned outputs:
    Planned ArtifactRef, version metadata, and EvidenceRef definitions.

Responsibilities:
    Give every artifact a stable identity, location, producer, version, and visibility.
    Keep schema_version distinct from task_revision and retain upstream references.
    Represent evidence locations and uncertainty consistently across stage models.
    Describe public versus evaluator-only resources without granting access through metadata alone.

Related modules:
    src/contracts/validation.py
    src/storage/artifacts.py

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
