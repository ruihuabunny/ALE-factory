"""Goal: discover and freeze candidate research repositories (stage 01).

Planned inputs: discovery criteria and RunContext from src/contracts/run.py.
Planned outputs: RepoManifest and RepoAssessment for each candidate repository.

Responsibilities:
    Collect repository metadata, commit SHA, license evidence, dependency files,
    data references, and executable entry points using deterministic tools.
    Ask the agent to assess relevance to the requested field, subject, journal,
    or conference; retain its evidence, confidence, and unresolved assumptions.
    Use search results as preliminary leads, verify analysis against the pinned
    snapshot, assemble manifests, and compute assessments from versioned policy.
    Validate and persist each manifest with provenance and deduplicate sources.

Corresponding agent: src/agents/repo_discovery.py.
Corresponding contracts: src/contracts/models/repo_discovery/.
Next stage: src/stages/license_gate/hard_license_gate.py.
Execution, validation, and persistence are planned, not implemented here yet.
"""
