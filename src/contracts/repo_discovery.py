"""Contract scaffold for the repo_discovery stage.

Goal:
    Specify the planned RepoManifest describing a candidate source repository
    using objective, traceable metadata rather than an unstructured summary.

Planned data:
    Repository identity and URL, owner, discovery source, frozen commit SHA,
    repository snapshot reference, language and topic metadata, relevant files,
    README and paper links, available workflows, and evidence references.
    Record discovery time and upstream provenance so later stages examine the
    same source version. Discovery does not establish license approval or
    scientific quality.

Producer:
    src/stages/repo_discovery/discover.py, with semantic discovery judgments
    supported by src/agents/repo_discovery.py. Deterministic collectors remain
    responsible for repository metadata and commit identity.

Consumers:
    src/stages/license_gate/hard_license_gate.py applies the mandatory license
    gate. Subsequent stages retain RepoManifest as the repository identity and
    provenance for their own artifacts.
"""
