"""Goal: associate an eligible repository with its research paper (stage 03).

Planned inputs: RepoManifest and an allowed LicenseDecision.
Planned output: PaperManifest.

Responsibilities:
    Extract DOI/arXiv identifiers and citations with deterministic parsers.
    Use the agent to distinguish official, author, and third-party implementations
    and verify the paper-to-code relationship with evidence and confidence.
    Pin paper versions, venues, supplements, and asset references; record
    unresolved links and return new asset permissions to the license gate.

Corresponding agent: src/agents/paper_linking.py.
Corresponding contract: src/contracts/paper_linking.py.
Previous stage: src/stages/license_gate/hard_license_gate.py.
Next stage: src/stages/quality_suitability_triage/check_quality_suitability.py.
Linking and contract validation are planned, not implemented here yet.
"""
