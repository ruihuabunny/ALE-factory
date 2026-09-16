"""Documentation scaffolds for stage-specific judgment and evaluated agents.

Goal:
    Describe each agent's responsibility and connect it to its owning stage and
    planned contract without implementing orchestration or importing agent modules.
Planned inputs:
    Validated upstream contracts and stage-specific execution configuration.
Planned output:
    Evidence-backed contract content or evaluated-agent traces for owning stages.
Responsibilities:
    Reserve model judgment for semantic decisions and diagnosis; stages own input
    validation, deterministic operations, failure records, provenance, and retries.
    Candidate rollouts use an evaluated-agent adapter rather than a judging agent.
Corresponding stage/contract:
    Matching modules under src/stages/ and src/contracts/ document each pairing.
    License gating and task packaging are deterministic stages with no agent module.

These modules document planned behavior; runtime agents and contracts are not
implemented yet.
"""
