"""Shared contracts for the paper2ale-anon production workflow.

Goal:
    Describe the validated data exchanged by stages and their agents. The
    repo_discovery, license_gate, quality_suitability_triage, and
    reproducibility_analysis packages define models and stage-owned schema
    exporters. Later-stage modules still contain planned contract scaffolds;
    a model or schema does not establish that its stage is implemented.

Data flow:
    RepoManifest -> LicenseInfo / LicenseGateDecision -> TriageInput /
    TriageReport -> ReproducibilityInput + TriageContext ->
    ReproducibilityAnalysis / ReproducibilityReport (including ReproductionPlan).
    RepoAssessment remains a discovery contract awaiting policy integration.

    Planned downstream data:
    ReproductionPlan -> EnvironmentManifest and SourceBaselineResult ->
    TaskSpec / TaskGraph and TaskWorkspaceManifest -> ReferenceResult ->
    VerifierSpec -> RolloutResult[] -> DifficultyReport ->
    ALEInstance. RunContext, StageRun, StageFailure, PipelineRun, and FactoryReport
    provide shared execution records and reporting contracts.

    Per-stage models are the authoritative definitions. Each stage owns its
    schema registry and export logic; cli.py delegates to registered stage
    exporters without duplicating model mappings. The validation package is
    responsible for consistency checks beyond model-level structure constraints.
    Every artifact will retain a schema version, stable source identifiers,
    upstream artifact versions, and agent, prompt, toolchain, and pipeline
    versions where applicable. Judgment fields will carry evidence, confidence,
    and unresolved assumptions. Private reference artifacts must retain explicit
    access boundaries throughout the workflow.

Producer:
    The corresponding src/stages/ entry validates inputs and emits an artifact
    or a StageFailure. Agent judgments are structured inputs to that process.

Consumers:
    Downstream stages, orchestration, artifact validators, and report builders.
    Routing uses the receiving stage's explicit policy. License allow/review
    can continue to triage analysis; triage allow/review can be handed to
    reproducibility analysis, while a root reject stops that handoff. Review
    preserves unresolved checks and obligations; it does not authorize execution
    or publication. Stage records retain failures and support independent retries.
"""
