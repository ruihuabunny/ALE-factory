"""Goal: assemble accepted tasks into versioned ALE instances (stage 12).

Planned inputs: RepoManifest, LicenseDecision, PaperManifest, SuitabilityReport,
    ReproductionPlan, source EnvironmentManifest, SourceBaselineResult, TaskSpec,
    TaskWorkspaceManifest, ReferenceResult, VerifierSpec,
    RolloutResult[], an accepted DifficultyReport, and PipelineRun provenance.
Planned output: ALEInstance with immutable public/private artifact references.

Responsibilities:
    Check all required gates and upstream versions, revalidate permissions for the
    complete asset set, and pin manifests, checksums, environment, and lineage.
    Assemble public instructions and starter resources separately from private
    reference implementations, hidden tests, and verifier truth.
    Check package completeness and isolation before producing a release-ready
    artifact; retain resource limits and empirical difficulty metadata.
    Reuse the exact evaluated workspace and effective task environment; do not
    rebuild task content or accept evidence bound to earlier artifact versions.

Corresponding agent: none; assembly and final checks are deterministic.
Corresponding contract: src/contracts/task_packaging.py.
Previous stage: src/stages/difficulty_quality_filtering/filter_difficulty_quality.py.
Next consumer: downstream exporters and task runners.
Packaging and final validation are planned, not implemented here yet.
"""
