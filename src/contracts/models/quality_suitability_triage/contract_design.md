# Quality–suitability–triage contracts and handoff

This stage performs static quality and suitability analysis for a fixed source, commit, and workflow scope. Paper materials supply evidence for methods and experiments; passing static analysis does not mean experiments have run, implementations have been repaired, paper results have been reproduced, or a task scorer has been completed.

| File | Responsibility |
| --- | --- |
| `common.py` | Shared types, raw `CheckResult`, `CheckRule`, and `DeferredCheck` |
| `quality_policy.py`, `research_quality.py` | Quality rules and per-paper `QualityAnalysis` |
| `suitability_policy.py`, `ALE_suitability.py` | Execution, materials, construction, and scoring rules and workflow `SuitabilityAnalysis` |
| `triage.py` | `TriagePolicy`, `TriageScope`, and stage-assembled `TriageInput` |
| `report.py` | Per-paper bindings, sequence decisions, admission reasons, and complete `TriageReport` |
| `run.py` | Export and structural validation of the five stage schemas |

## Upstream inputs

The caller reads the fixed `RepoManifest` and complete `LicenseGateDecision`, preserving file references, raw-byte hashes, source identity, and scope. Factory license admission directly admits both `allow` and `review`, and returns a skip record for `reject`. License `review`, pending items, and obligations remain unchanged but no longer block subsequent analysis, build, and reproduction; quality/suitability results cannot rewrite them as verified license facts. Triage's own review/reject follows independent rules.

`TriageInput` holds bindings and this invocation's policy; agents must also actually receive papers, snapshots, license context, and resolved budgets for that scope. A reference string does not itself prove the material was read. Input preparation, structural errors, and source conflicts are handled separately from business-level `review/reject`.

## Analysis, aggregation, and report

The quality agent outputs `QualityAnalysis` per paper, which the stage binds using `PaperQualityAnalysis.paper_id`; the suitability agent outputs `SuitabilityAnalysis` for the fixed workflow scope. Construction retains candidates and milestones, while verification relates them by `sequence_id/milestone_id`, preserving original checks and evidence.

The evaluator produces each `SequenceDecision`, the root decision, reasons, `viable_sequence_ids`, and `DeferredCheck` according to policy; the stage then assembles the report. Normal `TriageReport` objects may be saved for `allow/review/reject`; agent call failures or invalid structures remain runtime/validation errors.

`viable_sequence_ids` lists exactly all sequence-level `allow` decisions for the `min_viable_sequences` count. It is not a list of all candidates that can continue to analysis. Local `review/reject` decisions do not count and do not directly veto other alternatives; common rules, coverage, and candidate counts still aggregate into the root decision.

## Handoff to reproducibility analysis

| Root `TriageReport.decision` | Handoff convention |
| --- | --- |
| `allow` | Continue refining the plan and checking relevant deferred items, pending matters, and existing acceptance evidence |
| `review` | Continue analyzing defects, evidence gaps, or conflicts and form a verification/repair plan |
| `reject` | Preserve the original report and reasons and enter repair planning, with the router/stage selecting specific objects and actions |

The receiving stage checks the root decision, then explicitly selects candidates; it may include `review/reject` candidates needing repair and must not read only `viable_sequence_ids`. `selected_source_sequence_ids=[]` means none has yet been specified and does not automatically select all sequences.

The handoff preserves relevant original `fail/unknown`, `pass` with pending checks, checks with `required=False`, evaluator-only reasons, and genuine deferred records by scope. `required=False` affects mandatory admission but does not erase facts; `review` is not `fail`; ordinary pending text does not automatically become a `DeferredCheck`. Preserve provenance and explanations for out-of-scope or unattributed issues.

Reproducibility-analysis collection aggregates these materials into an independent `TriageContext`, passed to the agent separately from `ReproducibilityInput`. `SequenceContext` embeds milestones, with verification embedded in each milestone; checks, reasons, deferred records, concerns, and evidence are defined centrally and referenced. The full `TriageReport` remains the source of record, and all JSON Pointers refer to the original report without renumbering after projection. Record missing or unassociable material as preparation gaps.

Reproducibility analysis outputs `ReproducibilityAnalysis`: the complete revised `ReproductionPlan`, required `plan_changes`, and analysis-coverage explanation. `IssueResolutionPlan` records issues and closure conditions; scheduling a repair/verify milestone does not mean the issue has been resolved.

Reproducibility-analysis handoff reads the report's `decision` and preserves the respective planning/revision routes. `TriageStageResult.can_proceed` requires completed execution, license allow/review, and triage report allow; this convenience property cannot replace the routing rules allowing reproducibility analysis to process triage review/reject.

## Export and validation

```bash
python -m src.contracts.models.quality_suitability_triage.run
python -m src.contracts.models.quality_suitability_triage.run validate triage_report /path/to/report.json
```

Export the five schemas `triage_policy`, `triage_input`, `quality_analysis`, `suitability_analysis`, and `triage_report`. Structural validation does not replace validation of cross-object references, evidence, scope, and aggregation results; these are handled by `src/contracts/validation/quality_suitability_triage/`, the evaluator, and the caller.
