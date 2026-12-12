# Reproducibility-analysis contract draft

## 1. Core hierarchy

| Model | Responsibility |
| --- | --- |
| `ReproductionPlan` | Overall plan and object catalogs for fixed workflow scope |
| `MilestoneSequence` | Complete dependency graph, start, end, and overall acceptance for an explicit goal |
| `MilestonePlan` | Inputs, preconditions, operations, outputs, and local acceptance for one step |

`ReproductionPlan.sequences` holds sequences, which hold steps through `milestones`. Target, protocol, artifact, oracle, criterion, and issue definitions are centralized in the plan and referenced elsewhere by ID. This retains typed objects while avoiding repeated embedding of the same materials and rules under each milestone.

## 2. Files and reading order

| File | Content |
| --- | --- |
| `common.py` | Reuse shared types; document, upstream sequence/step, current step, and upstream check references |
| `artifact.py` | `ArtifactSource`, `ArtifactSpec` |
| `acceptance.py` | `OracleSpec`, `ExpectedOutcome`, `ComparisonRule`, `AcceptanceCriterion` |
| `target.py` | `ClaimRef`, `ReproductionTarget` |
| `protocol.py` | Parameters, assumptions, and `ReproductionProtocol` |
| `milestone.py` | Input-artifact binding and `MilestonePlan` |
| `sequence.py` | `MilestoneSequence`, `SequenceGroup` |
| `issues.py` | `IssueResolutionPlan` |
| `changes.py` | `PlanChange`, old/new object references, and change types |
| `plan.py` | Overall `ReproductionPlan` |
| `input.py` | Upstream report references and `ReproducibilityInput` |
| `context.py` | Independent `TriageContext` input view assembled by collection |
| `report.py` | Agent `ReproducibilityAnalysis` and stage `ReproducibilityReport` |
| `handoff.py` | Stage terminal status, unintegrated candidate references, deferred work, and error summary |
| `run.py` | Top-level schema export and model structural validation |
| `__init__.py` | Explicitly exports package models |
| `context.py` | Cropped `TriageReport` context |

For review, start with `artifact.py` and `acceptance.py`, then `milestone.py`, `sequence.py`, and `plan.py`. Input and report wrappers can be adjusted last. This round emphasizes `changes.py`, `report.py`, and the revision example in section 9.

## 3. Analysis versus execution

This stage defines how to reproduce, repair, and verify, and records static material checks actually completed. Future run records save actual commands, artifact paths and hashes, check results, resource measurements, and checkpoints.

- `ArtifactSpec.origin=milestone_output` declares a future artifact, not that it already exists.
- `AcceptanceCriterion` expresses an acceptance proposition, without post-execution pass/fail.
- `ResourceEstimate` remains a justified static interval estimate.
- `IssueResolutionPlan.disposition=open` means unresolved; planning steps does not close it.
- `ReproducibilityAnalysis.coverage=pass` means only analytical completeness within its declared scope.
- `ReproducibilityAnalysis.plan_changes` describes how the plan was revised this round, not source modifications or completed repair.

`run.py` exports eight top-level schemas and supports model structural validation. Collection, agent, stage, and semantic validation are wired; no stage-level admission policy or `ready/reject` aggregation rule was added. The agent analysis output schema does not serve as a runtime report.

Every started workflow able to persist its result outputs `reproducibility_report.json` on termination, including router stop, repeated tasks triggering no progress, exhausted call / round / time budgets, and caught exceptions. Stage performs finalization deterministically without another finalizer call or exceeding agent budgets.

- `status` / `stop_reason` record actual termination; only `completed` means planning with current materials is complete.
- `analysis` is the latest version passing global semantic validation, or `null` if none; do not fabricate an empty successful plan.
- `pending_result_refs` retains available/stale candidates passing local validation, actual content hashes, and original bases. Candidates produced after an older analysis must also be handed off; rejected or repeated results retain diagnostics only, not executable plans.
- `deferred_items` hands off incomplete planning, unresolved feedback, and candidates awaiting integration individually, with source file/hash/pointer, responsible stage, next action, closure condition, and execution-blocking status. Context/materials/feedback snapshots preserve actual materials.
- `open_issue_refs` references all existing open plan issues, reusing their `owner_stage`, blocked steps, and acceptance requirements rather than copying issue facts. Completed planning may still have open issues awaiting execution.
- `failed` / `cancelled` reports carry `error`; the original exception is re-raised with `reproducibility_stage_result`, allowing batch to save a report index while retaining the actual failure/cancellation status. A preparation failure before startup must not fabricate a workflow report.

Stage 5 `repo_env_building` should first read report status and pending work, then consume planned execution issues. Unintegrated or conflicting plans remain the responsibility of `reproducibility_analysis`; related candidates cannot be directly executed until addressed. This change does not add automatic cross-process resume or a Stage 5 scheduler. Reports and referenced files must be retained together; consumers check hashes. If disk is unwritable or a process is forcibly killed, only previously persisted audit materials can be relied on, and a terminal report is not guaranteed.

Report semantics are checked by `validation/reproducibility_analysis/semantics.py`; structural/binding validation and invocation are in that directory's `run.py`. Old reports lack these required handoff fields; their existence does not imply completion. Rerun or explicitly migrate from historical run materials rather than defaulting to completed.

## 4. Inputs and upstream handoff

`ReproducibilityInput` is caller-assembled fixed input containing:

- upstream report reference, SHA-256, report ID, and original decision;
- source ID, commit, snapshot, and reused `TriageScope`;
- explicitly selected upstream candidate sequence IDs;
- currently applicable `ExecutionConstraints` and pinned budget-file reference;
- supplemental requirements for this analysis.

The input does not embed the complete `TriageReport`. The caller must still resolve references and actually supply materials to the agent; a path in JSON does not mean upstream content was read.

`allow`, `review`, and `reject` can all continue to analysis; `reject` enters repair planning while preserving original decisions and issues. `unknown` is a check status, not a fourth report decision. `selected_source_sequence_ids=[]` means no candidates have yet been specified, not automatically select all.

The above review/reject routing applies to triage decisions. License admission separately admits `allow/review` equally and skips `reject`; do not create experimental hard/precondition criteria, blocked milestones, or planning gaps from license review or its pending checks. Append the shared [license admission policy](../../../agents/prompts/shared/license_admission.md) to all planning, revision, router, and finalizer calls, preserving original license facts.

Collecting upstream issues requires reading relevant original quality/suitability checks, deferred checks, and reasons. `required=False` affects mandatory admission only, not the underlying facts; reading only `decision_reasons` misses these issues. Handle issues by relevance to selected targets; retain sources and reasons for inapplicability for out-of-scope issues.

### Upstream routing and cropped views

Upstream `TriageReport` and `SequenceDecision` support handoff of all three overall decisions, with overall `reject` entering repair planning. `viable_sequence_ids` still contains only sequence-level `allow` for upstream counts; explicit selection in this stage may include `review/reject` candidates and cannot rely solely on that list.

`TriageContext` is assembled by collection and passed separately from `ReproducibilityInput`. `SequenceContext` embeds `MilestoneContext`, which embeds `VerificationContext`; checks, concerns, reasons, deferred records, and evidence are defined and referenced in their respective catalogs. All source JSON Pointers point to the complete original report; the caller actually resolves source bindings and budget content. `preparation_gaps` retains missing or unassociated materials without fabricating verification or factual status.

## 5. Targets and protocols

`ReproductionTarget.target_kind` has three values:

| Value | Goal |
| --- | --- |
| `paper_result` | Reconstruct an explicit experimental result from the paper |
| `method_property` | Verify a mathematical / computational property of the method |
| `workflow_behavior` | Verify local behavior of a fixed workflow |

Each target stores scope, existing component references, and specific source claims. Express experimental validity separately from whether the source claim is supported; record contrary conclusions honestly. A proposed scope change requires explanation, but that explanation is not authorization to expand.

`ReproductionProtocol` fixes inputs, parameters, assumptions, process, evaluation methods, and randomness controls. It reuses upstream `ExecutionRequirement`, `MaterialRequirement`, and `ResourceEstimate`, recording missing materials or evidence rather than redefining resource units or budget thresholds. Express concurrency assumptions in `schedule_assumptions`; do not add wall times of alternatives.

## 6. Artifacts and acceptance

Each artifact is defined once in the plan; `content_spec` describes semantics. Beyond file paths, specify applicable fields, format, units, variable identity, dimensions, and so on. A new state produced by modifying the same path receives a new artifact ID so downstream can distinguish versions.

Acceptance rules comprise:

| Object | Question answered |
| --- | --- |
| `OracleSpec` | What is the basis, where is it, is it independent, and what are its limitations? |
| `ExpectedOutcome` | What value, relationship, property, or reference artifact is expected? |
| `ComparisonRule` | How is comparison performed, and what justifies tolerance and normalization? |
| `AcceptanceCriterion` | Which observable is checked, how is it obtained, and what evidence is retained? |

When expected/tolerance is undetermined, explicitly retain a pending issue. `null` does not automatically become 0; reference implementations and independent mathematical grounds are not automatically equivalent evidence. `intended_exposure=protected` expresses task-packaging intent, not that actual file isolation has been implemented.

Target/plan-level acceptance references conditions common to all applicable alternatives. Acceptance specific to an alternative's artifact belongs to its sequence, avoiding implicitly turning an any group into all.

## 7. Milestone and sequence relationships

Consider a local plan to construct a detection fixture, then reuse it to check cuts:

| Object | Draft expression |
| --- | --- |
| Existing source material | `ArtifactSpec(artifact_id="source", origin="provided", ...)` |
| First-step fixture | `ArtifactSpec(artifact_id="fixture", origin="milestone_output", ...)` |
| Second-step check artifact | `ArtifactSpec(artifact_id="cut_audit", origin="milestone_output", ...)` |
| First step | `milestone_id="m1"`, input source, output fixture |
| Second step | `milestone_id="m2"`, `depends_on=["m1"]`, consumes fixture |
| Second-step input binding | `artifact_ref="fixture"`, `producer_milestone_id="m1"` |
| Requirement before consumption | Input `required_criteria_refs` references conditions fixture must satisfy |
| Sequence endpoint | `final_output_refs=["cut_audit"]`, plus overall completion criteria |

Ellipses illustrate structure; this is not a complete executable example.

`depends_on` expresses ordering; input references express actual artifact dependencies. Execution must bind real preceding artifacts that passed acceptance, not create a same-named replacement. List order is presentation only; dependencies govern allowed execution, and independent nodes can run concurrently.

`MilestonePlan.kind` describes prepare/repair/clarify/reproduce/verify/aggregate. `purpose` distinguishes reference_preparation, task_candidate, and both. Internal factory work such as environment preparation is not automatically part of the final training/evaluation task.

Each sequence's `source_sequence_refs` and step's `source_milestone_refs` record source lineage only, including unchanged objects. `rationale` explains the current object's design purpose and boundary. Split, merge, add, revision, and other operations and reasons are centralized in `analysis.plan_changes`, not duplicated as change logs in each `rationale`. Consumers must not infer modifications from source references alone.

The first version supports artifact dependencies within sequences only. Steps requiring a shared intermediate state belong in one sequence as a branched DAG; cross-sequence relationships mainly express alternatives or independent joint components.

### Multiple-sequence composition

`SequenceGroup.completion_mode` explicitly means:

- `any`: group members are alternatives; at least one must complete to satisfy the group objective.
- `all`: group members jointly form the objective; all must complete.

All groups in a plan are required, and each sequence belongs to only one group in the first version. A single-sequence plan still uses a one-member group for consistent composition semantics. This defines planning relationships only; it does not automatically select or run candidates.

## 8. Issue handling and closure conditions

`IssueResolutionPlan` retains upstream `SourceCheckRef`, locating factual records using report ID and JSON Pointer, and separately stores rule path and original check status. Review is not automatically interpreted as fail. One root cause may link multiple checks and later be addressed by several milestones.

| action | When applicable |
| --- | --- |
| `repair` | Confirmed implementation, configuration, or material defect |
| `verify` | Missing execution, numerical, resource, or other evidence |
| `clarify` | Conflicts among documentation, paper, code, or reference values |
| `handoff` | Another stage must handle it, retaining responsible stage and needed evidence |
| `out_of_scope` | Unrelated to selected objectives, with explicit rationale |

`resolving_milestone_refs` identifies handling steps; `blocked_milestone_refs` identifies steps that cannot start until resolution; `closure_criteria_refs` and `required_evidence` define closure. Writing a repair plan does not permit marking an issue resolved.

`PlanChange.issue_refs` references issue IDs in `plan.issue_resolutions` one way; issues no longer carry reverse change-ID lists. Milestone references in issues point to the final plan; do not use change IDs as execution steps or reference deleted old milestones.

`resolved_by_analysis` applies only to claims already resolved by this stage's static evidence, with scope and evidence recorded in `analysis_check`. Measured resources, successful repairs, and similar matters require later execution results.

## 9. Repair output format

One analysis outputs both the complete final plan and net-change record:

| Field | Content |
| --- | --- |
| `analysis.plan` | Complete revised plan, including retained and added/modified objects |
| `analysis.plan_changes` | `PlanChange` list from upstream candidate to final plan |
| `analysis.plan.issue_resolutions` | Issue facts, disposition, responsible steps, and closure conditions |

Conceptually, `R(upstream candidate, issues, constraints) = (complete new plan, changes)`. The executor uses the new plan directly; it need not apply a patch to obtain a readable plan.

### Distinguish changes from repair steps

- `PlanChange` changes plan expression, such as inserting a repair step, splitting a sequence, or adjusting artifact dependencies.
- `MilestonePlan.kind="repair"` declares future work actually modifying code, configuration, or materials.
- `IssueResolutionPlan` defines closure; writing the preceding two does not establish resolution.

A repair milestone specifies the repair input, operation, new post-repair artifact, and acceptance. Even changes at the same path use distinct pre/post artifact IDs; the repair result may be checked by the step's acceptance or a subsequent verify step.

### Before and after namespaces

`SourcePlanObjectRef` contains `report_id`, `result_pointer`, `object_kind`, and nullable `object_id`. In this version before references only the fixed upstream report bound by this round's `input.upstream_triage`, with version fixed by input SHA-256. JSON Pointer is always relative to the complete report, not a subsequently cropped view. Locate fragments such as upstream acceptance text lacking an ID by pointer with `object_id=null`; do not invent IDs.

`PlanObjectRef` contains `object_kind`, `object_id`, and nullable `sequence_id`. After references only final objects in this round's `analysis.plan`; milestones require their owning sequence ID, while other IDs resolve within their corresponding plan collections. Criterion corresponds to `acceptance_criteria`, sequence_group to `sequence_groups`, and plan references root `plan_id`.

Old/new references do not re-embed complete objects. The change list is a net difference against the same upstream baseline; there is no implicit patch order, and this round's intermediate drafts are not used as before. There is currently no general patch API based on the previous round's ReproductionPlan.

### Operation semantics

| operation | before → after | Purpose |
| --- | --- | --- |
| `add` | 0 → one or more | Add steps, sequences, or related plan objects |
| `revise` | 1 → 1 | Modify plan content of an object with the same role |
| `split` | 1 → multiple | Split a milestone or sequence |
| `merge` | multiple → 1 | Merge milestones or sequences |
| `remove` | one or more → 0 | Remove inapplicable objects, retaining reasons |
| `relink` | 1 → 1 | Modify dependencies, input bindings, protocol/acceptance references, or group relationships |

Before/after roles match for `revise` and `relink`; all `split` / `merge` endpoints also have the same kind. Before/after describe the entire object sets for one change, not batches paired by array position. A split/merge parent need not generate duplicate changes for every child without independent changes. Genuinely new or changed shared objects and their final references must still be defined clearly in the complete plan. Removal cannot eliminate required goals, acceptance requirements, or unclosed issues.

Normal schema projection and ID normalization are not separately recorded as substantive changes, which would otherwise misclassify all modeling as repair. A reasonable plan extension without a related issue may use `issue_refs=[]`, but must explain the reason.

### Example: add repair and verification to an original experiment step

Suppose upstream `seq_original` has only `seq_original.m_run` and analysis identifies an argument parsing defect. Final `seq_repaired` has the following steps (illustrative IDs, not actual run evidence):

| Final milestone | Work | depends_on |
| --- | --- | --- |
| `m_fix` | Modify argument parsing and produce `repaired_code` | `[]` |
| `m_check` | Check normal and boundary inputs, producing `repair_check_record` | `["m_fix"]` |
| `m_run` | Run the original experiment using validated code | `["m_fix", "m_check"]` |

`m_run` declares both production dependency on repaired code and dependency on the check record, with input bindings pointing to the actual artifacts.

Record two adds for repair/verification steps and their new artifacts, then a relink. The following illustrates one complete `PlanChange`; it is not a complete analysis result. Actual output also needs the final plan objects, corresponding issue, protocol, and acceptance criteria:

```json
{
  "change_id": "change_relink_run",
  "issue_refs": ["issue_argument_parser"],
  "operation": "relink",
  "before_refs": [
    {
      "report_id": "triage-example",
      "result_pointer": "/suitability_analysis/task_construction/sequential_milestone_candidates/0/milestones/0",
      "object_kind": "milestone",
      "object_id": "seq_original.m_run"
    }
  ],
  "after_refs": [
    {
      "object_kind": "milestone",
      "object_id": "m_run",
      "sequence_id": "seq_repaired"
    }
  ],
  "reason": "The original experiment step now consumes repaired_code and waits for m_check to verify the repair; the original experiment objective retains its scope.",
  "evidence": []
}
```

The issue's `resolving_milestone_refs` may include `m_fix` and `m_check`, `blocked_milestone_refs` includes `m_run`, and `closure_criteria_refs` points to repair acceptance. Even after these plans are written, issue.disposition remains `open` until actual closure evidence is obtained.

### Interface changes in this round

Added `changes.py` and required `ReproducibilityAnalysis.plan_changes` list; explicitly pass `[]` for no substantive change. If an old draft JSON lacks this field, the caller must supply it according to actual analysis rather than automatically interpreting omission as no change. Keep existing source/rationale field names with narrowed responsibilities; no validator or automatic migration code was introduced.

## 10. Integration and dependencies

Models are in `src/contracts/models/reproducibility_analysis/`. The package depends on existing project modules:

- `quality_suitability_triage.common`: base models, evidence, status, and string/summary types;
- `quality_suitability_triage.ALE_suitability`: component references, execution/material requirements, and resource estimates;
- `quality_suitability_triage.suitability_policy`: execution constraints and grading modes;
- `quality_suitability_triage.triage`: `TriageScope`.

`context.py` also reuses upstream paper/dataset identities, quality-component materials, `DecisionReason`, and related types. If shared types later move into a cross-stage common package, update imports and schemas accordingly. This description reflects the 2026-09-29 `reproducibility-analysis` branch interface; defined contracts do not imply corresponding collection, validator, or stage execution occurred.
