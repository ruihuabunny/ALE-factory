"""Goal: enforce source license eligibility before further processing (stage 02).

Planned inputs: RepoManifest and the configured usage/redistribution policy.
Planned output: LicenseDecision with allow, deny, or review status and evidence.

Responsibilities:
    Apply deterministic rules to license evidence for code, data, models, and
    other required assets, including the intended commercial-use requirement.
    Record usage rights, redistribution limits, and required notices separately.
    Treat missing or ambiguous permissions as unresolved; only an explicit
    allow decision can advance. Recheck newly discovered assets before use and
    packaging against the same policy.

Corresponding agent: none; this is a deterministic gate.
Corresponding contract: src/contracts/license_decision.py.
Previous stage: src/stages/repo_discovery/discover.py.
Next stage: src/stages/paper_linking/link_paper.py.
Rule evaluation and enforcement are planned, not implemented here yet.
"""
from .connect_repo_manifest import connect_repo_manifest

