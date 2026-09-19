"""Shared contracts for the planned ALE-factory production workflow.

Goal:
    Describe the validated data exchanged by stages and their agents. The
    repo_discovery package implements its contracts; other stage modules remain
    documentation scaffolds for planned types.

Planned data:
    RepoManifest and RepoAssessment -> LicenseDecision -> SuitabilityReport ->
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
    Mandatory gate failures block downstream work; stage records support
    independent retries without restarting the complete workflow.
"""
