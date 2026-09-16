"""Goal: produce a successful trusted solution and private evidence (stage 08).

Planned inputs: TaskSpec, EnvironmentManifest, and ReproductionPlan.
Planned output: ReferenceResult for each task variant.

Responsibilities:
    Execute the reference agent against the pinned task environment and capture
    a successful implementation, patch, command trajectory, logs, and artifacts.
    Record metrics, tolerances, seeds, checksums, runtime, resource consumption,
    and repeatability evidence; verify the requested scientific targets.
    Store reference truth privately and block unverifiable or failed tasks from
    acceptance. A successful patch is evidence, not the required candidate patch.

Corresponding agent: src/agents/reference_reproduction.py.
Corresponding contract: src/contracts/reference_reproduction.py.
Previous stage: src/stages/task_mining/propose_tasks.py.
Next stage: src/stages/verifier_building/build_verifier.py.
Reference execution and evidence capture are planned, not implemented here yet.
"""
