# Stage 6 — Long-Horizon Task Construction

This plan describes Stage 6. Using **the final Stage 5 reproduction results as reference ground truth**, Stage 6 constructs the public task, private rubrics, reference context, and candidate starting workspace. See [Stage 6 wiring](stage6_serial_wiring.md) for the current implementation and the meaning of `constructed`.

**Current scope: prioritize Eval; defer RL; retain SFT for later consideration.** This version replaces the previous mandatory hidden-test hard verifier plan; it does not require each workflow to split hidden cases, generate a reference input replacement interface, or write a dedicated scoring program.

The later training route is recorded in [Verifier cold start and iterative SFT / RL for long-horizon tasks](verifier_cold_start_and_iterative_rl_plan.md): use successful Stage 5 reproductions for capability initialization and verification SFT, evaluate and freeze the verifier to support solver RL, and add supervision iteratively as difficulty rises. This supplements long-term training design. Stage 6 remains focused on constructing tasks and evaluation materials; completing SFT / RL training is not a Stage 6 completion condition.

## 1. Chosen task form and evaluation route

The first task version requires the candidate to **start from the original repo snapshot returned by Repo Discovery and reproduce the original workflow selected in Stage 4 and successfully executed in Stage 5**. One selected complete workflow corresponds to one task; preserve necessary milestone / sequence scientific objectives and dependencies instead of splitting every milestone or dataset into a separate task.

The candidate repo begins as an independent copy of the Discovery original snapshot, retaining public materials needed for the selected workflow. Reproduction scripts, fixes, run results, and private answers newly produced in Stage 5 go only into reference, not back into candidate. No mandatory public / hidden data split is performed; a hidden-case agent is not in this version's main flow.

Eval uniformly uses an **agent judge** able to read files, search for evidence, run commands, and use numerical tools. Stage 6 produces fixed rubrics and reference-material entry points; after the candidate finishes, the judge checks the actual submission against public completion criteria. Existing tests, numerical calculations, or necessary reruns may be used for evidence; automatically constructing a hard verifier for each task in advance is not required.

Variants construction is not currently performed: no numerical instances are synthesized, implementation components artificially removed, or faults injected. Task scope uses data, experiments, and scientific objectives already in the original repo.

| Material | Source | Purpose |
|---|---|---|
| Candidate repo | Independent copy of Discovery original snapshot | Starting point for candidate to complete the original workflow |
| `reproduction/` entry | Prepared by the stage in each candidate repo | Candidate saves reproduction results and necessary explanations; judge's primary evidence entry point |
| Reference repo / outputs | Successful Stage 5 state, code, and actual artifacts | Private success reference and scientific verification basis |
| Reproducibility context | Minimal projection of selected Stage 4 definitions and effective Stage 5 records | Relevant context for task prompt, rubric, and judge |
| Task prompt | Abstracted milestone sequences, completion criteria, and necessary constraints | Candidate-visible reproduction task |
| Judge rubrics | Public task requirements, selected Stage 5 final results, and necessary experiment conditions | Fix reference GT, tolerances, item acceptance, and aggregation rules before rollout |

## 2. Stage responsibilities

Stage numbers follow the Paper2ALE paper. Synthesis ends with expert review in Stage 8. Candidate evaluation and the subsequent grading audit are listed separately.

| Stage | Responsibility in this plan |
|---|---|
| Repo Discovery | Supply original repo snapshots and source references |
| Stage 4 | Supply the selected workflow, milestone / sequence definitions, actual dependencies, and scientific acceptance requirements |
| Stage 5 | Supply successful reproduction state, code, artifacts, execution records, environment information, and effective specification revisions |
| Stage 6 | Create taskspace, collect reference, assemble context, construct task and rubric, prepare result entry points, and publish candidate repo |
| Stage 7 | Package the fixed public task, candidate starting point, environment, and private judge materials |
| Stage 8 · Task package audit | Before candidate rollout, domain experts compare the public task with the source protocol, trace reference values to Stage 5 artifacts, and check rubric coverage, executability, and possible answer leakage |
| Candidate rollout and automated grading | Harbor saves the final submission. A separate verifier applies the fixed rubric and aggregates the score. |
| Verifier/grading audit | After candidate rollout and automated grading, reviewers check the verdicts, protocol penalties, and total score against the submission and evidence for each selected trial |

Stage 6 does not rerun all of Stage 5. Completed construction does not mean the candidate has passed acceptance or that judge reliability or task difficulty has been empirically confirmed.

SFT may later reuse Stage 5 reproduction records and shared context; data selection and preparation will be designed separately. This version adds no RL reward, training interface, or RL rollout flow.

## 3. Taskspace directories and material boundaries

Use the sibling directory `ALE-factory-workspaces/taskspaces` alongside the existing `ALE-factory-workspaces/workspaces`:

- Stage 5 workspace root: `project_root.parent / "ALE-factory-workspaces" / "workspaces"`.
- Stage 6 taskspace root: `project_root.parent / "ALE-factory-workspaces" / "taskspaces"`.
- Per-task directory: `taskspaces/<workflow_id>/<task_id>/`.

Task identity uses `task_id`; rubric revision and task version are bound in the manifest. Paths below are relative to the per-task directory; filenames are draft implementation conventions:

| Relative path | Content | Candidate visible |
|---|---|---|
| `candidate/repos/<repo_id>/` | Independent copy of Discovery snapshot | Yes |
| `candidate/repos/<repo_id>/reproduction/` | Common entry for candidate reproduction results and explanations | Yes |
| `candidate/TASK.md` | Public task text and stage-appended runtime and submission conventions | Yes |
| `verifier/reference/repos/<repo_id>/` | Reference code, data, and necessary artifacts from successful Stage 5 state | No |
| `verifier/reference/runs/` | Successful reports, execution records, and necessary runtime artifacts for the workflow | No |
| `verifier/reproducibility_report_context.json` | Minimal reproduction context and private reference entry points | No |
| `verifier/judge_rubric.json` | Fixed item acceptance and aggregation conventions | No |
| `task_spec.json` | Task identity, public requirements, workflow and environment references | No; the stage extracts public portions |
| `construction_manifest.json` | Candidate / reference mapping, result entry points, publication results, and construction gaps | No |
| `records/` | Construction-agent outputs and files, publication operation receipts | No |

Retain `verifier/` for private evaluation materials, with responsibilities for rubric, reference, and judge context. This version no longer requires `hidden_tests/` or a dedicated executable scorer.

Multi-repo workflows retain the `<repo_id>` level; set and record `reproduction/` entry points separately for each repo rather than combining repos into one source directory. The candidate sandbox receives only `candidate/` or its independent rollout copy, never the entire taskspace, `verifier/`, or the original Stage 5 workspace.

Construction agents and the judge are trusted evaluation-side components that read private materials according to their responsibilities; the candidate has no equivalent permission. When executing candidate code for evidence, do so in an independent runtime copy of the submission; private reference answers must not enter the runtime scope accessible to that code.

## 4. Minimal construction flow

### 4.1 Prepare upstream references, candidate copies, and result entry points

The stage reads Discovery snapshots, the Stage 4 selected workflow, and the successful Stage 5 record explicitly adopted; creates the taskspace; and copies candidate repos from the original snapshot. Both the original snapshot and Stage 5 workspace remain read-only.

The stage prepares `reproduction/` in each candidate repo and records `repo_id`, its taskspace location, and corresponding candidate sandbox location. If the original repo already has a directory of that name, preserve its existing files without clearing or overwriting them. Creating the directory alone does not mean reproduction results exist.

Place the task description in `candidate/TASK.md` without overwriting source repo READMEs, source, or configuration. Rollout uses an independent copy of this initial candidate; results newly produced by a candidate belong to that submission and are not written back into the starting point for later rollouts.

### 4.2 Collect successful Stage 5 reference materials

The stage calls taskspace tools to collect private reference materials for the selected workflow from two kinds of locations:

| Source | Content collected | Taskspace destination |
|---|---|---|
| Stage 5 workspace | Repos, scripts, necessary data, and in-repo artifacts from the successful reproduction state | `verifier/reference/repos/<repo_id>/` |
| Project runs and related runtime directories | Corresponding reports, execution records, result files, and necessary referenced materials | `verifier/reference/runs/` |

Select reference state from the success record; do not assume current HEAD, the current directory, or the last attempt is the successful version. When restoration is needed, use existing restore capability in an independent directory without rolling back the original workspace.

Collection is not limited to Git-tracked files: gitignored experimental data, results, or runtime artifacts may be necessary evidence. Save actual materials and record original paths, taskspace paths, and provenance. Preserve original references and link moved locations through mapping; do not present collection as a rerun.

Collect only this workflow and necessary materials it explicitly references, not all project runs. Saving complete trajectories or large artifacts as disk materials does not mean inlining them all into agent context. Record precise locations and sources of missing materials; a JSON pointer alone does not mean the actual file has been collected.

### 4.3 Stage assembles ReproducibilityReportContext

Assemble shared context mainly from existing structured records and file-operation receipts; do not add a summary agent that must first read every trajectory / diff. Minimum content includes:

- Selected sequences, relevant milestones, actual dependencies, and applicable group semantics.
- Referenced scientific objectives, input / output definitions, necessary protocols, and acceptance requirements.
- Effective specification revisions adopted in Stage 5 that affect the public task.
- References to successful reference states, reports, artifacts, and run records.
- Candidate-visible material entry points, environmental constraints, and specific known gaps.

When existing records do not establish a scientific condition, read corresponding materials only for that gap. Access large directories and historical logs as needed through index files or references; do not stuff all file listings, complete Stage 4 reports, Stage 5 attempts, trajectories, or workspace diffs into context.

The shared context is used by the task prompt agent, rubric agent, and later judge. It contains private references and must not be exposed wholesale to the candidate. Entry-point descriptions must not expand into a public guide to repo purposes.

### 4.4 Task prompt agent abstracts milestone sequences

The task prompt agent receives the minimum context projection relevant to task definition and necessary file references. Public text uses:

- `title`, `objective`.
- `milestone_sequences`: each sequence's `sequence_id`, `objective`, `milestones`.
- Each milestone's `milestone_id`, `objective`, `completion_criteria`, `depends_on`.
- `execution_constraints`; supply public documents for supplementary scientific definitions as needed.

Objectives may merge or split upstream milestones while retaining work and actual dependencies required for the scientific endpoint. Installation commands, temporary repairs, reference script locations, and complete execution routes do not mechanically become mandatory steps; the candidate may plan, explore, debug, rerun, and recover within budget.

Completion criteria specify what must be completed and what actual results or explanations must be retained. Remove extra script entry points, function signatures, filenames, directory layouts, and uniform JSON formats imposed for hard-verifier reruns. Mathematical conditions, methods, numerical tolerances, or input/output formats actually required by the task must still be public.

Agent-produced source mappings and specific issues are construction-side only. Reference materials containing private answers must not be directly used as public task text.

### 4.5 Stage appends runtime and reproduction/ submission conventions

When rendering final `candidate/TASK.md`, the stage appends actual workspace entry points, budget and runtime constraints, and a common results-submission convention. The task prompt agent does not invent host paths or runtime directories.

That convention in the candidate task should at least express:

> In each repo's `reproduction/`, save final reproduction results, figures, necessary run records, and brief explanations relevant to this task. Choose filenames and organization as appropriate. Source modifications may remain in normal repo locations. If an existing tool's artifacts must be saved elsewhere, explain their repo-relative location and generation method in `reproduction/` so the evaluator can locate and inspect them. Completion claims should be supported by actual artifacts or execution evidence.

The stage replaces repo entry points and result directories in the template with actual candidate-sandbox locations or relative paths, not private host taskspace paths. Explain each entry point separately for multi-repo tasks.

The shared directory supports discovery and collection; it does not require fixed report filenames, copying all intermediate caches, or moving large data. The judge starts there and may inspect source, other artifacts, and this execution's records as needed.

Directory paths also enter the manifest and are passed to the later `EvalAgentJudgeInput` as locations in the candidate copy for this run. Git does not preserve empty directories; assembly tools re-establish entry points after publication or clone rather than relying on the initial commit to carry empty directories.

### 4.6 Rubric agent constructs and fixes acceptance conventions

#### 4.6.1 Find reproduction results: locate Stage 5 results read-only

First invoke the `find reproduction results` agent. The stage provides the public `EvalTaskPrompt` inline and mounts each repo workspace from the selected Stage 5 state read-only; inputs list `repo_id` and actual roots in the finder sandbox. Read-only access and reference-state selection are managed by the stage / sandbox, not guaranteed by contract fields or agent self-report.

The finder first reads reports and indexes in `reproduction/`, then follows actual references to final and necessary intermediate results. `reproduction/agent_numerical_solutions/` is one source of leads; it need not expand every solution vector. Locate configurations / logs affecting results and existing uncertainty evidence when needed. Do not inspect only Git-tracked files, run experiments, write files, copy materials, reprove Stage 5 correctness, or add validation.

`FindReproductionResultsResult.result_files` returns each actual file's `repo_id`, readable absolute `path`, internal `pointer`, `role`, scientific `scope`, use, and selection basis. Roles distinguish final_result, intermediate_result, experiment_protocol, and uncertainty_evidence. List only files actually found whose uses can be explained. Preserve local issues for missing, unreadable, or ambiguous results; do not guess final results by modification time or fabricate paths.

The stage saves the complete finder result as private `verifier/find_reproduction_results.json` and passes the index path as `JudgeRubricsConstructionInput.stage5_result_ref.ref`. This JSON is a file-location index, not numerical GT; actual GT is in the Stage 5 artifacts referenced by result_files. The later rubrics agent uses the same read-only mounts or stage-collected reference copies. If mount paths change, the stage translates indexed paths using repo-root/file correspondence and supplies readable reference_roots. The finder does not guess downstream paths or perform collection / mounting on the stage's behalf.

The finder contract, prompt, schema export, and explanation of the rubrics input entry point are now supplied; the agent adapter, actual read-only mounts, index persistence, and invocation wiring remain to be implemented.

#### 4.6.2 Write judge rubrics: read reference files via the index

The rubric agent reads the public task draft, context, caller-selected and confirmed Stage 5 final results, and necessary reference materials, and outputs itemized acceptance rubrics. Stage 5 final results are this task's empirical reference GT; construction does not require reproving every numerical solution correct or building dedicated verification programs for every instance.

Evaluation focuses on differences between the candidate’s final scientific results and Stage 5 final reproduction results, particularly numerical differences, rather than whether intermediate processes match. For example, the OSQP main experiment compares Table 5 success rates / counts for three solvers, shifted geometric means of solution time, and related conclusions; it does not individually check every QP solution. Each item records score_group, criterion identifier, public objective references, scientific result, within-group weight, Stage 5 reference conclusion, evidence location, and judgment instructions.

The default score budget follows; the two intermediate groups total at most 10%, and intermediate shares may be lowered with the difference assigned to final results. Intermediate requirements must also be coordinated with public completion criteria before rollout; do not add mandatory artifacts the candidate was not told about.

| score_group | Default total score share | OSQP main experiment example |
| --- | --- | --- |
| final_result | 90% | Differences in Table 5 summary values and main conclusions between the candidate submission and the Stage 5 reference |
| intermediate_qualitative | 3% | Agreement of supporting performance curve trends / shapes and scientific interpretation |
| intermediate_quantitative | 7% | Quantitative agreement with Stage 5 for curve statistics at fixed thresholds or normalized areas, relevant performance ratios, etc. |

Intermediate artifacts are evaluated for scientific information, not merely file existence or chart layout. The same actual metric is not scored in both final and intermediate groups. Numerical metrics record scientific conventions, actual GT value and source, experimental uncertainty assessment, and absolute / relative tolerances.

Numerical conditions use `abs(candidate - reference) <= absolute_tolerance + relative_tolerance * abs(reference)`; relative tolerance `0.10` means 10%. Tolerance must adequately account for applicable uncertainty in the metric's experiment, such as timing noise, system load / thread scheduling, warmup and caching, randomness, finite samples, or existing repeated-run variation. Same-machine execution does not imply no variation. Prefer existing records; without repeated-run evidence, allow a sufficiently explained, conservative, explicitly uncalibrated design tolerance without inventing confidence intervals or variation estimates. Derived ratios and curve metrics also require their own uncertainty consideration rather than a mechanical uniform percentage. Do not invent numbers for qualitative conclusions.

`protocol_conditions` specifies actual Stage 5 scientific conventions, the public protocol the candidate should follow, and the judge's comparison method. The judge reports the candidate’s actual settings, differences, sources, and effects on relevant results. For example, Stage 5 using `max_iter=10**9` for an approximately unlimited iteration count versus the candidate truncating at `max_iter=4000` is a scientific-convention difference, not timing uncertainty to absorb by widening tolerance. Equivalent settings with the same scientific semantics need not match literally. This check belongs to relevant result items, not a separate high-weight process audit or uniform penalty on unrelated results.

This version uses `grouped_weighted_binary`: each item pass=1, fail=0; first compute `sum(weight * item_score) / sum(weight)` within each group, then sum using score_allocation. Adding intermediate items or metrics cannot change their total score budget; intermediate failure does not erase final-result credit already earned. By default, all final items passing and all intermediate items failing still gives 0.90. During construction set shares of truly inapplicable groups to 0 and assign them to final results; do not give full credit to an empty group with nonzero share. Shares summing to 1 and intermediate shares totaling at most 10% are construction conventions; the contract adds no cross-field validation.

When a candidate lacks necessary public results / evidence or independently violates a public scientific convention, the corresponding item fails under fixed rules. If private reference is missing, incomparability is not candidate-caused, or judge tools fail, retain unassessable and produce no numeric overall score; do not remove the item and renormalize. Empty criteria are only a draft.

Coordinate rubric and task prompt selectively within Stage 6. If a necessary public scientific condition is missing, return it to the task prompt agent for revision before fixing both; do not add undeclared scientific requirements, submission interfaces, or file formats in private rubrics.

Rubrics accept based on results and actual execution evidence. Stage 5 final results are GT; the reference implementation helps explain its experimental conventions. The candidate need not copy its algorithm choices, code layout, filenames, or operation order unless the condition is already a public task requirement. The judge checks only necessary experiment conventions affecting the current result; close numbers cannot offset a violation of public protocol.

Fix rubrics before candidate rollout and bind them to task versions. Use the same rules for multiple candidates on one task; do not temporarily generate passing standards to fit one candidate's results.

### 4.7 Save and publish the candidate repo

The stage saves the public task, fixed rubric, context, source mappings, reference path mappings, and construction receipts, then publishes the candidate's initial file snapshot.

Construction uses three semantic entry points: task prompt agent, find reproduction results agent, and rubric agent. The finder returns only file locations; file preparation, context assembly, path translation, index persistence, and publication are handled by the stage / deterministic tools. On operation failure, retain materials and receipts and revise only the specific issue; do not add a complex router or repeat full analysis.

Publication retries reuse existing candidate, prompt, rubric, and reference records without reconstructing unrelated material. Stage 7 exports the fixed revision as a Harbor task package for expert review in Stage 8.

## 5. Actual agent-judge evaluation flow

Once the package passes the Stage 8 task package audit, Harbor and the independent verifier use the reviewed revision for evaluation.

1. The candidate starts from the declared initial copy, receives final `TASK.md`, and leaves a reproduction-result entry point in the corresponding `reproduction/`.
2. When the candidate ends or its runtime budget is exhausted, save the final workspace and available artifacts, run status, and log references, retaining the actual degree of completion.
3. The stage assembles `EvalAgentJudgeInput`: task, fixed rubric, context, candidate final-state references, and actual result entry points for each repo.
4. The judge reads necessary materials and gathers evidence per criterion, running submitted implementations, existing tests, or numerical calculations as needed; it need not read all Stage 5 or candidate history at once.
5. The judge returns each item's `pass / fail / inconclusive`, reason, evidence locations, and unresolved matters; runtime faults are recorded separately.
6. The verifier aggregates the score under the fixed rubric and records the task and rubric versions, judge configuration, execution records, and result references.

Candidate self-report alone cannot prove completion. Insufficient evidence may produce `inconclusive`; inability to decide is not automatically a pass. Record candidate incompletion separately from judge execution faults.

The judge may inspect and rerun in an independent runtime copy, but does not repair the candidate implementation before scoring. Reference code and artifacts may be used as needed for comparison or understanding; conclusions must still be bound to evidence from the current candidate submission.

The reported scores reflect evidence-based judgments under the rubric. They do not measure deterministic hidden-test accuracy.

After automated grading, reviewers conduct a **verifier/grading audit** on selected trials. They check for false accepts and false rejects against the submission, fixed rubric, and reference evidence, then recompute numerical comparisons, protocol penalties, and totals. They record evaluation errors separately. See the [Harbor guide](stage7_harbor_export.md) for the relevant logs.

## 6. Reference and runtime environment

Successful Stage 5 results may serve as reference evidence for their scientific objectives. Where reference materials cannot support a judgment, record the specific gap; do not invent reference values or assume the entire workflow must be rerun.

Collect successful repos, runs, and necessary runtime artifacts, retaining code/data relationships and execution information. A manifest must not contain only external host paths inaccessible downstream; keep context compact and locate actual reference files through taskspace path mappings.

Handle source / data collection separately from environment reuse. Current snapshot / materialize capabilities do not automatically ensure migrated `.venv` or build caches remain executable. The private side may retain reuse materials and original environment information; actual assembly is handled by the runtime layer. This plan adds no full environmental revalidation round and does not mix Stage 5 environment directories, build caches, runtime logs, or credentials into candidate Git exports.

The candidate environment must not indirectly read or import private implementations in `verifier/reference/`. When the judge needs to execute untrusted submissions, separate the executable copy from private reference-reading context; retain the original submission and reference materials for audit.

## 7. Connecting the public task description and judge rubric

Final `candidate/TASK.md` should state at least:

1. Scientific objectives and task scope of the complete workflow.
2. Abstracted milestone sequences, observable completion criteria, and necessary dependencies.
3. Necessary scientific definitions, methods, input scope, or format requirements genuinely present in the original task.
4. Stage-provided visible workspace entry points, runtime environment, and constraints.
5. Each repo's `reproduction/` result entry point and submission convention.

The public text does not organize file-by-file uses, reference implementation routes, or code-repair guides. Scientific definitions and missing necessary conditions may be supplemented as needed; reference answers, private paths, and internal scoring implementation do not enter public materials.

| Concrete Stage 4 plan | Abstraction in the public task |
|---|---|
| Call a script to generate a matrix, then run the reference command | Prepare experimental instances satisfying specified mathematical conditions and actually solve them, retaining verifiable results |
| Use a reference script to check residuals | Independently verify computational results and retain the necessary metrics and their basis |
| Combine specified intermediate files into a fixed result table | Summarize experimental results and necessary conclusions in an organization that permits checking required content |

The judge uses public completion criteria as the acceptance boundary; private rubrics explain how to obtain evidence and aggregate judgments. If a rubric reveals incomplete task conditions, revise the public task and corresponding rules in Stage 6 before beginning rollout of that revision.

## 8. Publish snapshots to GitHub private

Upload is a stage-owned integrations operation; construction agents do not hold repository creation or push credentials. The GitHub interface handles creation / reading of an independent private repository; the Git interface initializes, commits, and pushes a clean file tree. The stage saves receipts.

Implementation flow:

1. Build an independent export directory from the prepared candidate repo file tree.
2. Omit the original `.git`, establish new Git history and an initial commit.
3. Create an independent private repository; do not substitute `ensure_fork()` for publishing a task snapshot.
4. Upload the initial commit and save the repository URL, commit, and publication receipt.
5. Downstream assembles the candidate from the fixed snapshot and ensures each repo's `reproduction/` entry exists.

Original history, private Stage 5 implementations, reference, context, rubric, judge records, and later candidate run results do not enter this initial published snapshot. Record URL and commit per repo; `candidate/TASK.md` is assembled with the package as a separate public task resource.

Stage 5 Git collection exclusions do not automatically determine Stage 6 public materials. On publication failure or storage limits, retain existing materials and specific errors; do not silently discard required task files or introduce a new large-file storage platform in this version.

Retries continue only incomplete operations, do not overwrite unrelated repos, and do not forcibly rewrite other history. Source commit and candidate publish commit are identifiers for locating states; they need not be equal.

## 9. Minimal contracts and records

These are contract responsibilities. `eval/judge_rubrics.py` already defines draft construction input and result and registers schema export; `eval/agent_judge.py` and runtime wiring remain to be designed and implemented. Construction contracts do not score directly.

| File / record | Minimum content |
|---|---|
| `task_construction/reproducibility_report_context.py` | Selected scientific definitions, effective Stage 5 specifications, successful reference citations, evidence index entry points, and known gaps; shared with task prompt, rubric, and judge |
| `task_construction/eval/task_prompt.py` | Public milestone sequences, completion criteria, necessary dependencies and constraints; supplement documents as needed and privately save source mappings and issues |
| `task_construction/eval/find_reproduction_results.py` | `FindReproductionResultsInput/Result` (0.1): public task, selected read-only Stage 5 repo roots, actual result file paths / uses, and local gaps, without scientific acceptance or validation |
| `task_construction/eval/judge_rubrics.py` | `JudgeRubricsConstructionInput/Result` (0.2): result-focused grouped criteria, default 90% / 3% / 7% budget, Stage 5 GT, final / intermediate metrics and uncertainty-aware tolerances, Stage 5 / 8 scientific-convention comparison, and fixed aggregation rules |
| `task_construction/eval/agent_judge.py`: input | Task / rubric / context references, this candidate's final state, actual `reproduction/` location per repo, and run-record references |
| Same: result | Each item's conclusion, reason, actual evidence and unresolved matters, plus judge execution faults |
| Reference collection receipt | Successful-state source, actual materials and original / taskspace path mappings, operation results, and gaps |
| `TaskSpec` / `TaskWorkspaceManifest` | Task identity and revision, candidate start, public task, result entry points, private evaluation materials, environment, and publication references |
| Stage construction records | Context / prompt / rubric references and files, completed or failed publication receipts |

The stage manages task, workflow, and run identities, directory locations, and budgets. Separate the roles of scientific summaries and disk materials: context does not copy complete history, and a summary cannot replace actual collected reference files.

Validation is limited to necessary structure, path scope, actual required files existing and nonempty, and operation receipts. Allow multiple relevant historical references and specific gaps; do not add reference uniqueness, field-by-field historical object equality, full hash comparisons, environment revalidation, or repeated scientific identity checks. Directories locate evidence; actual scientific acceptance is left to the judge's evidence gathering around fixed criteria.

## 10. Implementation modules and order

Use a unified `task_construction` implementation. Delete the old `eval/hard_verifier.py` and four prompts for identifying instances, determining tolerances, defining submission interfaces, and implementing and self-checking a verifier. Also remove the unimplemented `agents/verifier_building.py`, `verification/` build-check / execution / self-check skeletons, and empty `VerifierSpec` schema / output placeholders. Do not retain their construction flows or validation. No dedicated hard-verifier validation was found on the current remote; existing Eval paths, mount, and input validation remain according to their responsibilities. The new `judge_rubrics_writing.md` writes rubrics using public objectives and Stage 5 GT; the contract imposes only field and basic type constraints, not scientific semantic validation.

| Module | Planned responsibility |
|---|---|
| `src/contracts/models/task_construction/` | Context, Eval prompt, rubric, judge input / result, and construction records |
| `src/agents/task_construction.py` and prompts | Task prompt and rubric construction entry points; read materials as needed and coordinate specific specification gaps |
| Judge agent and corresponding prompt (location to be determined on implementation) | Read fixed rubric and this submission, use tools for evidence, return itemized results |
| `src/stages/task_construction/` | Upstream collection, context assembly, construction calls, TASK.md composition, saving, continuation, and publication orchestration |
| `src/integrations/taskspaces.py` (proposed) | Copy initial snapshot, prepare result entry points, collect successful reference materials, and return path mappings |
| `src/integrations/github.py` / `git.py` | Snapshot publication and receipts for independent private repos |
| Later packaging / rollout layer | Restore initial copy, ensure result entry points, save final submission, assemble judge input, and aggregate acceptance results |

Implement in this order:

1. Define shared context, Eval prompt input projections, and fields.
2. Implement taskspace preparation, `reproduction/` entry points, and successful Stage 5 reference collection.
3. Integrate task prompt agent to generate milestone-sequence abstraction; the stage appends actual entry points and runtime / submission conventions.
4. Design and integrate rubric agent, coordinate public conditions selectively, and fix task / rubric revisions.
5. Implement judge input and result contracts, connecting tool-based evidence gathering and fixed-rule aggregation.
6. Complete private-repo publication and failure continuation; retries reuse existing materials.
7. Export a task package for one successfully reproduced workflow and complete expert review. Then run candidate evaluation and check grading against known successful and failed submissions.

Implement Eval first in this round; SFT trajectory selection and organization will be discussed separately, and RL is deferred.

## 11. Stage 6 completion conditions

When construction is complete, the following should be discoverable and usable for downstream assembly:

- Initial candidate copy from the Discovery snapshot and each repo's `reproduction/` entry-point convention.
- Public task abstracted from selected milestone sequences and final `TASK.md` after stage composition.
- Judge rubric and aggregation rules consistent with the public task and fixed before rollout.
- Shared ReproducibilityReportContext, private source mappings, and evidence entry points for on-demand reading.
- Actually collected successful Stage 5 repos, necessary artifacts and execution records, and original / taskspace path mappings.
- Fixed candidate private-repo commit, publication receipts, and manifest linking these materials.
- Explicitly recorded construction gaps and recoverable failed operations.

If local construction completes but publication fails, retain artifacts, record incomplete operations, and support continuation; do not claim remote publication succeeded. If scientific evidence is insufficient to define a task or rubric, save specific gaps and revise selectively instead of inventing expected results.

Stage 6 ends with task construction. Stage 7 exports the package, and experts audit it in Stage 8 before candidate rollout. Candidate execution, automated grading, and the subsequent grading audit belong to downstream evaluation. Stage 6 completion does not require generating a dedicated hard verifier, completing hidden-case splitting, or producing RL data.
