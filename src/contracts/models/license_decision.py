"""Contract scaffold for the license_gate stage.

Goal:
    Specify the planned LicenseDecision used to enforce the commercial-use
    gate for source code, data, models, and generated artifacts.

Planned data:
    RepoManifest reference, asset-specific license identifiers and file
    evidence, commercial-use and redistribution permissions, required notices
    and obligations, policy version, unresolved permissions, and a structured
    allow, deny, or review decision with reasons.

    Missing or ambiguous permission requires review and must not be treated as
    permission to proceed. A denial or pending review blocks downstream work.
    Preserve separate asset decisions instead of assuming the repository's
    code license also covers its data, models, and outputs.

Producer:
    src/stages/license_gate/hard_license_gate.py applies deterministic rules to
    RepoManifest and license evidence. This stage has no src/agents module.

Consumers:
    src/stages/paper_linking/link_paper.py requires an approved decision.
    src/stages/task_packaging/package_instance.py retains the decision and relevant
    obligations when selecting resources for the final ALEInstance.
"""
