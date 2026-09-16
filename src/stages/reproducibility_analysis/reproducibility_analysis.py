"""Goal: select bounded reproduction targets and plan their execution (stage 05).

Planned inputs: RepoManifest, PaperManifest, and an accepted SuitabilityReport.
Planned output: ReproductionPlan.

Responsibilities:
    Use the agent to map tables, figures, algorithms, and metrics to code and data.
    Specify commands, dependencies, seeds, hardware assumptions, resource budgets,
    expected outputs, tolerances, and an execution order for worthwhile targets.
    Record missing evidence and blockers. A plausible plan is not proof of a
    successful reproduction; that evidence must come from reference execution.

Corresponding agent: src/agents/reproducibility_analysis.py.
Corresponding contract: src/contracts/reproducibility_analysis.py.
Previous stage: src/stages/quality_suitability_triage/check_quality_suitability.py.
Next stage: src/stages/repo_env_building/build_repo_env.py.
Analysis and plan validation are planned, not implemented here yet.
"""
