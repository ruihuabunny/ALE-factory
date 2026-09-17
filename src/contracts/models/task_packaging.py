"""Contract scaffold for the task_packaging stage.

Goal:
    Specify the planned ALEInstance: a versioned, publishable environment, task,
    and verifier bundle with strict public and private resource separation.

Planned data:
    Instance and task identifiers and versions; source repository URL, frozen
    commit, license decision and obligations; paper identity; complete upstream
    artifact provenance, SourceBaselineResult and TaskWorkspaceManifest references;
    immutable effective task environment and setup specification;
    network policy and resource limits; public instructions, workspace, allowed
    tools, starter resources, and deliverable requirements.
    Keep private reference implementations, expected results, hidden tests, and
    verifier secrets in separately identified resources. Include the verifier
    specification, accepted DifficultyReport, bundle paths and checksums, and
    schema and pipeline versions. All mandatory license, reference, verifier,
    and difficulty gates must pass before an instance is releasable. Preserve the
    exact initial workspace and environment used for accepted reference replay and
    rollouts; packaging must not silently rebuild different task content.

Producer:
    src/stages/task_packaging/package_instance.py validates and assembles approved
    artifacts deterministically. This stage has no src/agents module.

Consumers:
    Dataset export, task execution harnesses, evaluation services, and factory
    reporting. Candidate agents receive only the public task resources; trusted
    evaluation services access the separately controlled private resources.
"""
