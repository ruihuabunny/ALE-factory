"""Contract scaffold for the paper_linking stage.

Goal:
    Specify the planned PaperManifest linking an approved repository version
    to its scientific paper and associated research materials.

Planned data:
    RepoManifest and LicenseDecision references, canonical paper identifier,
    title, authors, venue, publication version, material locations and hashes,
    supplementary materials, and repository-to-paper evidence.
    Distinguish official implementation, author implementation, and third-party
    reproduction, recording confidence and unresolved alignment assumptions.
    Versioned paper and repository references must remain stable downstream.

Producer:
    src/stages/paper_linking/link_paper.py, using semantic relationship judgments
    from src/agents/paper_linking.py and deterministically collected identifiers.

Consumers:
    src/stages/quality_suitability_triage/check_quality_suitability.py evaluates
    the linked research and repository. Reproduction planning, task mining,
    verification, and packaging retain paper evidence and provenance.
"""
