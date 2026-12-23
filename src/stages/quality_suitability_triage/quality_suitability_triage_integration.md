# Quality–Suitability–Triage Stage Integration

This document describes the actual integration of `src/stages/quality_suitability_triage/`, following **contracts → schemas and structural validation → connectors → collection → agents → stage integration, semantic validation, and batch**.

It has been updated for the concurrency implementation on `reproducibility-analysis` (based on `f259599`). See [Concurrency](concurrency.md) for configuration, dependency boundaries, and execution. Validation uses offline integration tests and real local subprocesses without calling online models; actual speedup must be measured on real tasks.

## 1. Stage objective and granularity

The stage consumes repo-discovery and license-gate outputs, analyzes research quality and ALE task suitability for one fixed **workflow scope**, and produces a `TriageReport`.

Processing has three levels:

| Level | Unit | Main output |
| --- | --- | --- |
| Research quality | Each paper in scope, in the context of the current workflow and source | `QualityAnalysis`, then bound as `PaperQualityAnalysis` |
| ALE suitability | One complete workflow scope using all per-paper quality analyses | `SuitabilityAnalysis` |
| Triage | Common checks and alternative milestone sequences within the same scope | `TriageReport` |

When one paper participates in different workflows, its quality analysis must still correspond to each scope. Multiple suitability milestone sequences are alternatives judged separately; rejection of one does not directly reject the others.

The stage reads and analyzes materials statically, identifying task construction, variant, and grading potential. It does not install target dependencies, run target experiments, or complete reference reproduction. `allow` means current rules permit continuation; it does not prove reproduction or measured agent difficulty.

The runtime data flow is below. Contracts and schemas constrain inputs, analysis, and reporting.

```mermaid
flowchart TD
    U["Discovery manifest and license decision"] --> C["Connectors and collection"]
    P["Policy, budget, source, and paper materials"] --> C
    C --> G{"License reject?"}
    G -->|Yes| K["SkippedTriageInput and run record"]
    G -->|No| Q["Per-paper quality agent and semantic validation"]
    G -->|No| D["Scope suitability research draft"]
    Q --> S["Suitability reference binding and semantic validation"]
    D --> S
    S --> E["Deterministic evaluator"]
    E --> R["Assemble and validate TriageReport"]
    R --> H["Combine upstream license to calculate can_proceed"]
```

## 2. Contracts: boundaries between rules, facts, and final reports

Contracts are in `src/contracts/models/quality_suitability_triage/`. They define fields, types, and basic constraints shared by configuration, agent outputs, and stage artifacts.

| File | Main contents | Integration responsibility |
| --- | --- | --- |
| `common.py` | `ContractModel`, `CheckResult`, `CheckRule`, shared enums, `DeferredCheck` | Unified representation of checks and rules |
| `quality_policy.py` | `QualityPolicy`, `QUALITY_CHECK_PATHS` | Quality admission requirements and mapping from rules to result fields |
| `suitability_policy.py` | `SuitabilityPolicy`, `ExecutionConstraints`, `SUITABILITY_CHECK_PATHS` | Suitability, execution, construction, and grading requirements |
| `research_quality.py` | `QualityAnalysis` and experiment, evaluation, paper–code alignment models | Per-paper analysis facts |
| `ALE_suitability.py` | `SuitabilityAnalysis`, candidate sequences, milestones, variants, grading potential | Scope-wide suitability facts |
| `triage.py` | `TriagePolicy`, `TriageScope`, `TriageInput` | Fixed rules, scope, and source bindings |
| `report.py` | `PaperQualityAnalysis`, `DecisionReason`, `SequenceDecision`, `TriageReport` | Per-paper analyses and evaluator decisions |
| `run.py` | Top-level model registration, schema export, and JSON structural parsing | Contract utility entry point |

### 2.1 Separate policy from analysis results

`CheckResult` records a factual judgment within a stated scope:

- `status`: `pass`, `fail`, `unknown`, or `not_applicable`.
- `scope`, `reason`: proposition actually checked and basis for judgment.
- `evidence`, `pending_checks`: evidence and pending work.

`CheckRule` determines how that judgment affects admission via `required`, `on_fail`, `on_unknown`, `allow_not_applicable`, and `defer_to`.

Thus agents output checks; the evaluator reads policy and computes admission effects. A valid `fail` or `unknown` may pass structural and semantic validation and then produce `review`, `reject`, or allowed deferral under the rules.

### 2.2 TriageInput fixes analysis scope

`TriageInput` contains:

- Upstream `manifest_ref`, `license_decision_ref`, and their SHA-256 values.
- `source_id`, `commit_sha`, `snapshot_ref`.
- `scope`: one `workflow_id`, selected `paper_ids`, `dataset_ids`, `scope_id`, and a scope description.
- `policy`: the complete `TriagePolicy` actually used.

These bind output to specific upstream files, source version, and policy. `TriageInput` itself does not contain the full manifest, paper PDFs, or actual budget content; collection passes these through its preparation result.

### 2.3 Analysis and report have distinct responsibilities

`QualityAnalysis` has no final admission decision or top-level `paper_id` binding key. After validation, the stage explicitly binds it as `PaperQualityAnalysis(paper_id=..., analysis=...)`.

`SuitabilityAnalysis.scope_id` binds the scope and contains execution, materials, task construction, task verification, and coverage.

`TriageReport` holds the full `triage_input`, per-paper quality analyses, suitability analysis, and five kinds of evaluator output:

1. `sequence_decisions`.
2. `viable_sequence_ids`.
3. Root `decision`.
4. Root `decision_reasons`.
5. `deferred_checks`.

The stage supplies `report_id`, `created_at`, and root `reason_summary`. Runtime errors, skipped status, and batch counts remain in run records.

## 3. Schemas and structural validation

### 3.1 Export five top-level schemas from models

`models/quality_suitability_triage/run.py` registers:

| Name | Model | File |
| --- | --- | --- |
| `triage_policy` | `TriagePolicy` | `triage_policy.schema.json` |
| `triage_input` | `TriageInput` | `triage_input.schema.json` |
| `quality_analysis` | `QualityAnalysis` | `quality_analysis.schema.json` |
| `suitability_analysis` | `SuitabilityAnalysis` | `suitability_analysis.schema.json` |
| `triage_report` | `TriageReport` | `triage_report.schema.json` |

`export_schemas()` calls each model's `model_json_schema(mode="validation")` and writes to `schemas/quality_suitability_triage/`. Nested models enter each schema's `$defs` and use `$ref`; no separate file is needed for every submodel.

From the development repository root:

```bash
python -m src.contracts.models.quality_suitability_triage.run export --output-dir schemas
```

Omitting the subcommand also exports the five schemas. After changing a contract, re-export corresponding schemas so on-disk files used by agents agree with Python models.

### 3.2 Where structural constraints apply

| Location | Structural parsing |
| --- | --- |
| Configuration loading | `TriagePolicy.model_validate(...)` |
| Reading upstream artifacts | `RepoManifest.model_validate_json(...)`, `LicenseGateDecision.model_validate_json(...)` |
| Assembling stage input | Construct `TriageScope`, `TriageInput` |
| Invoking an agent | Supply its analysis schema to `run_codex` |
| Parsing agent output | `output_validator=...model_validate_json`; parse result file again after return |
| Assembling official report | Construct `TriageReport(...)` |

A saved contract JSON can also be parsed independently:

```bash
python -m src.contracts.models.quality_suitability_triage.run validate triage_report /absolute/path/to/triage_report.json
```

Pydantic structural validation checks fields, types, enums, and basic constraints. **Schema export is not business-semantic validation; parseable JSON does not establish correct references, coverage, or decisions.** This entry point does not establish paper identity matches, component IDs exist, or final decisions agree with policy.

## 4. Connectors: read and join upstream stages

Three connectors turn validated upstream artifacts and the local workspace into usable objects. They do not rerun discovery screening or the license evaluator, but still parse file structures and perform new selection/path checks.

### 4.1 connect_repo_discovery.py

`connect_repo_discovery()` parses `RepoManifest` and computes SHA-256 from the same original manifest bytes, then:

1. Selects one workflow by `workflow_id`.
2. Selects papers and datasets associated with that workflow.
3. Constructs `TriageScope`.
4. Returns `PreparedRepoDiscoveryInput`, retaining the full manifest and selected workflow, paper, and dataset objects.

`paper_ids=None` and `dataset_ids=None` use all associated materials; explicit lists can select subsets. Narrowing materials requires a nonempty `description`. The current contract requires at least one paper, so `paper_ids=[]` is invalid; `dataset_ids=[]` only means the selected list is empty and does not prove absence of data dependencies.

Probes, evidence, and pending items from complete upstream objects continue to later analysis.

### 4.2 connect_license_gate.py

`connect_license_gate()` reads original license-file bytes, parses `LicenseGateDecision`, computes the file hash, and returns `PreparedLicenseGateInput`.

`passes_license_filter()` actually behaves as follows:

| Upstream license decision | Enter triage analysis? |
| --- | --- |
| `allow` | Yes |
| `review` | Yes, retaining the original decision and pending items |
| `reject` | No; collection returns skipped |

Factory admission directly admits license `review` and `allow` equally, retaining original facts and pending records. `can_proceed` independently checks run status and triage's own decision.

### 4.3 connect_ale_workspace.py

`connect_ale_workspace()` locates source and paper cache using manifest `snapshot_ref` and configured `snapshot_root`. `PROJECT_ROOT` points to the inner development repository containing `src`, `configs`, etc.; its sibling `paper2ale-anon-workspaces/repo-discovery` is the default external workspace.

| Path | Purpose |
| --- | --- |
| `<snapshot_root>/<run>/<candidate>/snapshot/<archive-root>` | Target source `source_dir` |
| `<snapshot_root>/<run>/<candidate>/papers/` | Candidate paper cache `papers_dir` |

Multiple workflows of one candidate share the paper cache, while workflow analysis run records are saved independently.

The connector checks directory existence, layout, and path boundaries. It neither guesses source locations by searching for `.git` or scanning historical runs nor rebuilds missing snapshots. Path existence does not prove snapshot contents still fully match `commit_sha`.

## 5. Collection: assemble inputs and prepare materials

`collection.py` exposes:

```python
collect_triage_input(...) -> PreparedTriageInput | SkippedTriageInput
```

The process:

1. Resolve relative paths against the development repository root.
2. Call discovery and license connectors.
3. Check license-result `manifest_sha256`, `commit_sha`, and `source_id` against the manifest and confirm the selected workflow is included.
4. If license is `reject`, return `SkippedTriageInput` immediately.
5. Construct `TriageInput` with source, hashes, scope, and policy.
6. Check `local_pdfs` contains only selected paper IDs.
7. Load the actual budget through `budget_loader(policy.budget_profile_ref)` and save a separate JSON snapshot.
8. Connect ALE workspace with `create_papers_dir=False`.
9. Prepare each paper with `src/integrations/papers.py` `PaperClient.prepare_paper()`.
10. Return complete `PreparedTriageInput`.

The license-reject collection path does not load budget, connect workspace, or prepare papers. Independent batch global-configuration preflight loads budget first, so this short circuit does not mean the whole batch never reads budget.

### 5.1 PreparedTriageInput contents

| Field | Content | Later use |
| --- | --- | --- |
| `triage_input` | Official input contract | Fixed scope, source, and policy |
| `discovery` | Full manifest and selected objects | Upstream context for agents and reference for validators |
| `license_gate` | Full license decision and file binding | Retain status, obligations, and pending items |
| `workspace` | Source and paper-cache paths | Material access locations |
| `budget_profile` | Actually loaded budget | Supplied to suitability and converted to evaluator budget |
| `paper_materials` | Preparation records for all selected papers | Locate papers and material gaps by `paper_id` |

`PreparedTriageInput` is an internal stage dataclass, not a new external JSON contract. Prepared only means collection completed; it does not mean all papers are readable or the candidate admitted.

Paper statuses `ready`, `needs_resolution`, and `failed` are all retained. Papers that fail retrieval are not silently removed from scope; file-configuration and program exceptions propagate.

### 5.2 Collection assembles data; agents assemble prompts

Collection does not generate prompts, call LLMs, or generate reports. It returns structured inputs and material context.

The stage calls `write_paper_materials()` to write this workflow's material index to `paper_materials.json` in the run directory. Paper cache and source snapshot remain separate.

## 6. Agents: two substages

`src/agents/quality_suitability_triage.py` provides:

| Function | Call count | Additional input | Output |
| --- | --- | --- | --- |
| `analyze_research_quality()` | Once per selected paper | Current `paper_id` | `QualityAnalysis` |
| `analyze_ale_suitability()` | Once per scope | Validated `quality_analyses` and actual `budget_profile` | `SuitabilityAnalysis` |

Both agents share `triage_input`, full manifest, license decision, paper materials, and source access paths. Agents do not import stages; the stage unpacks collection output to preserve one-way dependencies.

### 6.1 Prompt and schema pairing

| Substage | Prompt | Output schema |
| --- | --- | --- |
| Quality | `src/agents/prompts/quality_suitability_triage/research_quality.md` | `quality_analysis.schema.json` |
| Suitability | `src/agents/prompts/quality_suitability_triage/ALE_suitability.md` | `suitability_analysis.schema.json` |

`_build_prompt()` combines the template with structured inputs. Quality explicitly specifies its sole current paper; suitability `draft` receives fixed scope, materials, and budget only, while `finalize` receives the draft plus validated per-paper bindings. Original `full` mode remains available for serial execution.

The current single stage calls suitability only after all paper analyses complete successfully. Although the suitability interface can express partially missing analyses, the stage does not invent missing records and continue after a paper agent invocation fails.

### 6.2 Model runtime boundaries

Both entry points call `run_codex()` with `sandbox="read-only"`, `skip_git_repo_check=True`, and the corresponding Pydantic `output_validator`.

`source_dir` is target source, `workspace` is Codex's working directory, and `run_dir` stores invocation logs. Source evidence is relative to `source_dir`; papers are read using absolute paths from material records.

Agents handle prompts, model calls, and structural output parsing. The stage handles output semantic validation, rule aggregation, and report assembly. Model or structural parsing errors propagate directly, rather than being replaced by fabricated `unknown` analyses.

## 7. Stage: connect analysis, validation, decisions, and reports

The business entry point in `quality_suitability_triage.py` consumes collection output directly:

```python
run_quality_suitability_triage(
    prepared,
    *,
    runtime_config=None,
    budget_resolver=resolve_budget_profile,
) -> TriageStageResult
```

The only business input is `prepared`; the stage does not reread upstream files or prepare papers again.

### 7.1 Single-run order

1. Deep-copy preparation output, parse runtime, and check the output directory is outside source snapshot and paper cache.
2. Create a separate `quality-suitability-*` run directory and write `run.json`.
3. For `SkippedTriageInput`, save license decision and skip reason, return `status="skipped"`, and do not produce a report.
4. Preserve independent `expected_input`; validate policy and scope.
5. Convert actual budget to `ResolvedBudget` and save input, upstream context, budget, and material index.
6. `_run_analyses()` concurrently starts `_run_quality()` and the scope suitability draft. Quality analyzes papers with bounded `max_quality_workers` concurrency, validates each semantically, and saves bindings in original `scope.paper_ids` order.
7. After both branches join, supply draft, all validated quality results, and original budget to suitability finalization, bind real component/step IDs, check quality-dependent judgments, and perform existing semantic validation. With `parallel_analyses=false`, use the original serial quality → full suitability path.
8. Call `evaluate_triage()` for deterministic aggregation.
9. Construct `TriageReport`, validating it against independent input and evaluator output.
10. After successful validation write `triage_report.json`, update the run record, and return.

A valid quality `fail` does not automatically stop quality→suitability; facts remain for the evaluator. Structural, reference, or execution errors interrupt the run.

### 7.2 Actual semantic validation integration points

Semantic validation is in `src/contracts/validation/quality_suitability_triage/`.

| Function | Call point in current stage | Main checks |
| --- | --- | --- |
| `validate_triage_policy_semantics()` | Before agents | Rule combinations, enum lists, configuration consistency |
| `validate_triage_scope_semantics()` | Before agents | Scope association with manifest workflow and materials |
| `validate_quality_analysis_semantics()` | After each quality result | Paper/repo identity, component/step IDs, evidence fields, internal consistency |
| `validate_suitability_analysis_semantics()` | After suitability returns | Scope, quality component references, sequence dependencies, artifacts, grading relations |
| `validate_triage_report_semantics()` | After evaluator and report assembly | Report bindings, reasons and deferral locations, and consistency of five decision fields with evaluator |

`validation/.../run.py` additionally exposes `validate_triage_analyses_semantics()` and `validate_quality_suitability_triage_semantics()` for combined validation, evaluator injection, and full-report rechecking. **The current single stage calls the steps above individually, not this unified entry point, and does not directly call `validate_triage_input_semantics()`.** Collection performs upstream file-pairing checks.

Final report validation uses `expected_input` retained before agents and independently computed `expected_evaluation`, rather than copying decisions from the report being validated.

These Python validators check determinable references and consistency; truth of natural-language propositions, evidence sufficiency, and scientific reasoning still depend on analysis quality.

### 7.3 Evaluator: compute decisions under policy

`evaluator.py` `evaluate_triage()` calls no LLM, reads/writes no files, and does not assemble reports. It receives validated inputs, both analyses, and fixed budget.

It expands checks via `QUALITY_CHECK_PATHS` and `SUITABILITY_CHECK_PATHS`, applies `CheckRule`, and adds parameterized count, coverage, grading-mode, and budget rules.

| Case | Handling |
| --- | --- |
| `required=False` | Not a mandatory admission condition for that check; structure and references must still be consistent |
| `pass` | Satisfies the check |
| `fail` | Produces a blocking reason per `on_fail` |
| `unknown` | Review per `on_unknown` or a valid `DeferredCheck` |
| `not_applicable` | Allowed according to the rule; otherwise handled by `on_incomplete` |
| Missing required analysis, coverage, or candidates | Handled by relevant coverage/count rules, not automatically pass or deferrable unknown |

Common quality, execution, and material checks apply to the root report; construction and verification checks apply to their candidate sequence. Blocking actions at the same level aggregate as `reject > review > allow`.

`viable_sequence_ids` contains locally allowed candidates and participates in root judgment with `min_viable_sequences`. It may remain nonempty when the root is review/reject, so downstream must not rely on that list alone.

`defer` is not a fourth final decision and does not turn unknown into pass. Ordinary `pending_checks` text does not automatically create deferral records.

### 7.4 Two budget representations

The suitability agent receives the complete original `budget_profile`; the evaluator receives `ResolvedBudget` from `resolve_budget_profile()`.

The default resolver requires `profile_ref` to match policy and nonempty `limits`. Each limit uses `phase`, `resource`, `unit`, and `maximum`:

| Dimension | Currently supported values |
| --- | --- |
| Phase | `setup`, `experiment`, `grading` |
| Resource/unit | `cpu_cores/cores`, `memory/GiB`, `disk/GiB`, `wall_time/seconds` |

The default requires canonical units, performs no automatic conversion, and provides no unlimited budget. Experiment/grading resource limits differ from `runtime.timeout_s`, the per-agent-call timeout.

### 7.5 Outputs and failure records

| Path relative to one run_dir | Content |
| --- | --- |
| `run.json` | Current phase, status, upstream bindings, runtime, errors, `can_proceed` |
| `upstream_license_decision.json` | Original license decision, also saved when skipped |
| `triage_input.json`, `upstream_manifest.json` | Fixed input and upstream context |
| `budget_profile.json`, `resolved_budget.json` | Original and evaluator budgets |
| `paper_materials.json` | Current workflow material index |
| `quality/0001/paper.json` | Paper ID for numbered directory |
| `quality/0001/analysis.raw.json` | Structurally parsed quality output awaiting semantic validation |
| `quality/0001/agent/` | Corresponding model-call artifacts |
| `quality_analyses.json` | Accumulated semantically validated paper bindings |
| `suitability_draft.raw.json`, `suitability_draft/agent/` | Concurrent research draft and trajectory, intermediate only |
| `suitability_analysis.raw.json`, `suitability_analysis.json` | Suitability analysis before/after semantic validation |
| `suitability/agent/` | Suitability model-call artifacts |
| `triage_report.json` | Official assembled and finally validated report |

Except for skipped runs, artifacts appear progressively; failed runs need not contain all files. These `.raw.json` files are already Pydantic-parsed outputs, not unparsed raw model text.

Runtime exceptions are recorded as `failed` and reraised; interruption is recorded as `cancelled`. Existing diagnostics remain; no substitute admission report is created.

### 7.6 completed, decision, and can_proceed

`TriageStageResult.status="completed"` means the process produced a valid report; its business decision may still be allow, review, or reject.

Actual continuation requires:

```python
status == "completed"
and license_decision.decision in {"allow", "review"}
and report is not None
and report.decision == "allow"
```

License review plus triage allow yields `can_proceed=true`, while the original license decision remains review. Triage's own review/reject does not become allow because license admission passed. Preserve complete license context in downstream persisted handoff.

## 8. Configuration and batch processing

### 8.1 Configuration and single-run entry

`src/config/config_loader.py` `load_quality_suitability_triage_config()` removes `runtime` from YAML/JSON and parses remaining top-level fields as `TriagePolicy`. Do not wrap configuration in an extra `policy:`.

| Configuration | Consumer |
| --- | --- |
| Top-level policy fields | validators, agents, evaluator |
| `runtime.collection` | connector/collection paths, scope, and material parameters |
| `runtime.budget_profile` | `load_budget_profile()` reads the budget file |
| Other runtime fields | stage and model runner |

Single-run `main()` connects loader → collection → run. Fill `runtime.collection` fields `manifest_path`, `license_decision_path`, `workflow_id`, and `scope_id`, then run:

```bash
python -m src.stages.quality_suitability_triage.quality_suitability_triage --config /absolute/path/to/triage_config.yaml
```

The repository template still sets these four fields to null and is not a ready-configured single task. A workflow-specific `triage_config.yaml` generated by batch or manual check may be used.

### 8.2 Batch expands workflows from a license batch

`batch.py` exposes `run_quality_suitability_triage_batch()`. It consumes an explicitly specified license-gate `batch.json`, without scanning historical run directories.

Process:

1. `load_batch_config()` parses policy, runtime, optional collection parameters, and fixed budget, detecting global configuration errors early.
2. `_expand_jobs()` reads the finished upstream batch and expands each completed license job's `workflow_ids` into independent `TriageJob` entries; upstream failures remain `upstream_failures`.
3. Create `quality-suitability-batch-*`, saving effective configuration, budget, and original upstream batch file.
4. Sequentially create job directories and independent scope IDs per workflow, writing individually rerunnable `triage_config.yaml`.
5. Check batch-index decisions and workflow sets against actual license files; after collection check again whether license-file hashes changed.
6. Complete collection sequentially to avoid concurrent writes to shared paper cache; then run the same single stage with `max_workflow_workers` concurrency, sharing `max_codex_processes` across workflows.
7. After each completion, skip, or failure, the main thread updates this batch's `batch.json`. `items` preserves input order; each job has independent directory and scope ID.

Concurrent scheduling does not automatically retry. Per-item preparation/runtime exceptions go to that job's `error.json` and `traceback.log`, canceling only other calls for that workflow while others continue. Batch interruption cancels the shared runner, waits for threads, and records queued-item cancellation. Global configuration or batch-index errors terminate directly.

The four source/scope fields in batch configuration are supplied by upstream expansion and should be omitted or null; do not set them to another workflow's fixed values. Optional material filters apply to every workflow.

```bash
python -m src.stages.quality_suitability_triage.batch --config configs/_shared/quality_suitability_triage.yaml --license-batch /absolute/path/to/license-gate-batch/batch.json
```

Alternatively set `runtime.license_batch` in batch config; explicit CLI takes precedence. Batch consumes this field; do not pass it directly to single-stage runtime.

### 8.3 Batch index and official business results

Batch `batch.json` records each job's source, workflow, scope, configuration, run directory, report reference, business decision, skip reason, and error, plus:

- `counts`: preparing, queued, running, completed, skipped, failed, cancelled.
- `decision_counts`: allow, review, reject in official reports.
- `can_proceed_count`: count satisfying both license and triage admission.
- `upstream_failed_count`: retained upstream failure count.

Official business results remain each workflow's `TriageReport`. A completed batch does not require every report to be allow; successful execution and business admission are counted separately.

| Exit code | Single stage | Independent batch |
| --- | --- | --- |
| `0` | Can proceed | All tasks can proceed |
| `1` | Execution exception | Execution error or retained upstream failure |
| `2` | Triage review | Completed but non-proceedable tasks exist, without higher-priority errors/reject |
| `3` | Triage reject | Triage reject exists and no execution error |
| `4` | Skipped | Empty batch or skipped exists without a higher-priority result above |
| `130` | — | Batch interrupted |

Upstream license reject produces skipped, not a fabricated triage-reject report.

### 8.4 First-three-stage continuity check

`scripts/manual_checks/manual_check_first_three_stages.py` checks discovery → license batch → collection → triage continuity:

```bash
python scripts/manual_checks/manual_check_first_three_stages.py --check-only
python scripts/manual_checks/manual_check_first_three_stages.py --discovery-run /absolute/path/to/discovery/run.json --license-batch /absolute/path/to/license/batch.json
```

The manual check's third stage calls the same triage batch entry point and uses `result_validator=check_triage` to check input bindings, paper order, license status, and saved reports item by item. YAML concurrency applies both to batch and first-three-stage integration.

Manual-check success differs: at least one complete report and no execution/handoff errors suffice; valid review/reject is not execution failure. `--check-only` checks only configuration, entry points, and static-file availability.

## 9. Boundaries when reading the current implementation

1. **Follow actual code imports.** Some `common.py` and `triage.py` descriptions retain older wording that suitability policy has yet to migrate; current `SuitabilityPolicy` and `ExecutionConstraints` are defined in and imported from `suitability_policy.py`.
2. **Separate license admission from other stage decisions.** License allow/review are always equally admitted; `can_proceed` separately requires completed execution and triage allow. Preserve license pending records without reestablishing a license gate; triage review/reject still follow downstream planning/revision rules.
3. **A unified validation entry point existing does not mean the stage invokes it.** Current integration validates stepwise and collection performs added upstream pairing checks. The documented call order matches the implementation.
4. **Input binding and static analysis both have limits.** Hash binding fixes files read; the workspace connector does not verify source snapshot content integrity. Python validators do not prove natural-language evidence true, and static resource estimates are not measurements.
5. **Deferred items have ownership.** Downstream should receive common deferred items from overall-admitted reports and deferrals associated with actually selected sequences; do not unconditionally execute the entire report list.

The integration assigns responsibilities across layers: contracts fix exchange structures, schemas support generation/parsing, connectors link sources, collection prepares inputs, agents supply evidence-based analysis, validators check consistency, the evaluator applies rules, and stage/batch manage execution and artifacts.
