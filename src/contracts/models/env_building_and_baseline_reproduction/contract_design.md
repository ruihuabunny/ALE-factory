# Workflow workspace contracts 0.3

One workflow execution instance uses one stable workspace. A workspace contains one or more repos, each with independent Git and its own `.venv`. Multiple papers can share a repo, and one paper can depend on multiple repos; paper count does not determine workspace or repo count.

The canonical layout is `workspaces/<workspace_id>/repos/<repo_id>/.venv`. `repo_path` is relative to the workspace root and canonically `repos/<repo_id>`; execution cwd, artifact paths, and environment locations are explicitly bound, independent of the factory process cwd. Git patch/inventory paths inside a repo remain relative to that repo and must not be confused with workspace-relative paths.

## Identity and fixed inputs

- `WorkflowRef` stores `workflow_id`, `definition_ref`, and all `paper_ids`. The pinned definition reference scopes local ID namespaces; identically named workflows do not automatically merge.
- `WorkspaceRef` stores the shared root, unique workflow, complete `repositories`, and creation-time `parent_state_ref`. Attempts reuse the workspace and do not rewrite creation lineage with the previous attempt's state.
- `WorkspaceRepositoryRef` stores `repo_id`, `repo_path`, and `paper_ids`, inheriting source `source_id/commit_sha/snapshot_ref` from `RepositorySourceRef`. A repaired HEAD does not rewrite source version. The same source version shares one repo entry; different commits/snapshots use different repo IDs and directories. Auxiliary repos may have empty paper_ids.
- `EnvRepositoryRef` reuses the shared repo type. Complete entries for the same repo_id must match across inspection/context/workspace/build; failed repos also remain in the fixed catalog.
- `ReproductionContext` explicitly freezes the workflow, complete repo catalog, and sequence→repo requirement bindings; sequences may share a repo or jointly use multiple repos. The single `source` triple traces the upstream report only; it is no longer the sole execution repo or a “primary repo.” Preserve original component_refs, source_checks, paper_id, and all plan acceptance rules. Merging plans from multiple independent upstream reports is not implemented; multiple papers do not necessarily require multiple reports.

Each workflow execution instance binds exactly one workspace. An explicitly derived copy is a new execution instance with a new workspace_id, with creation lineage and source verified per repo. Old materials may be restored within the current workspace, preserving actual operation logs and the new state. Identity registration, path isolation, and actual source verification are handled by runtime/registry/independent validation, not I/O in Pydantic models.

## Overall state and repo states

License admission directly admits `LicenseGateDecision` allow/review equally. All inspection, build, router, worker, and finalise calls append the shared [license admission policy](../../../agents/prompts/shared/license_admission.md). Old gates based solely on license review and its pending checks count as satisfied under current policy; outputs record the original decision, old criterion, and policy basis without rewriting historical reports or hashes. Other reviews, actual dependencies, budgets, permissions, and scientific acceptance remain independent; unrun experiments do not thereby become successful.

| Type/location | Meaning |
| --- | --- |
| `WorkspaceStateRef` | One immutable checkpoint of the whole workspace |
| `RepositoryStateRef` | `workspace_state_ref + repo_id`, selecting one repo entry from the overall state |
| `WorkspaceStateManifest.repositories[]` | `RepositoryStateManifest` for every registered repo, retaining failed / unprepared entries |
| `RepositoryStateManifest.git` | Current repo HEAD, historical objects, patch, and file classifications; may be null with a recorded gap when unavailable |
| `RepositoryStateManifest.environment_manifest_ref` | Actual environment manifest for the current repo; repos do not share a global environment |
| `WorkspaceStateManifest.files_manifest_ref` | Shared materials and necessary extra files from repos; DirectoryManifest root_path is `.` |
| `WorkspaceStateManifest.deleted_paths` | Confirmed deletion of extra materials, using full workspace-relative paths |

Git-tracked deletions are expressed through each repo's patch. Omission from a directory manifest does not automatically mean deletion. Old bytes, manifests, logs, and history-index versions must not be overwritten. Each repo retains its own HEAD, patch base, and Git objects; environments reuse existing records, and ignored files and rules are not collected.

An unchanged repo in a new checkpoint may reuse saved material after confirming it still matches. The capture boundary must coordinate all relevant writers; do not combine partial observations from different times as a “complete joint state.” Partial capture records gaps in repo entries and overall capture_gaps. null/[], a new state_id, matching HEAD, or schema pass does not establish recoverability, environment readiness, or scientific acceptance.

Locks are implemented by later runtime: workspace lifecycle/registry lock, repo write lock, and overall capture boundary are separate. Different repos may collaborate or run in parallel within authorization; conflicting writes to the same repo need mutual exclusion, and overall state publication requires consistent capture. Contracts do not interpret a workspace lock as exclusive ownership of all repos for the entire workflow, nor implement locks in data models.

## Build, attempt, and history

`EnvBuildResult` remains a single-repo build result, but workspace points to the shared root; input/output/check states use RepositoryStateRef. `BuiltEnvironment` explicitly carries workspace_id/repo_id, its environment directory is `<repo_path>/.venv`, and the runtime entry uses that repo's actual interpreter. Root workflow-build input/output states are overall workspace states. Earlier completed single-repo build records are handed off directly; the workflow does not revalidate their environments.

Resolve report WorkspaceRef by nonempty workspace_id to an existing registration, without comparing full copies or list order; actual execution and writes use the stage-registered workspace. Environment inspection/build scope descriptions need not match verbatim; sequence references must exist and be nonempty. Build reports only inspection issues involved this round; inspection_ref retains uninvolved issues without requiring every disposition to be copied.

Root workspace/state for attempts, final result, history records, and resume represents the entire workflow. Root `environment` and anchor compatibility projections were removed; environments appear only in repo rows of repository_states/repository_resumes. These arrays must be explicit but may be subsets of the fixed catalog or empty; an unreported row does not imply deletion, missing environment, or changed state. Actual gaps in reported rows retain null, capture_gaps, or pending_checks. The fixed catalog remains in context/workspace, and observations independently captured by the stage are not lost because the agent reports only part of it.

Do not determine repo-state identity by structural equality of state references, environments, or gaps among reports, runtime, history indexes, and finalise. Repo state records and change validation continue using Git commit, patch, and forward/reverse application checks; attempt identity comparison includes only invocation ID, ordinal, and execution/validation statuses. Repo-row state refs must resolve to existing nonempty records belonging to their workspace/repo, but need not equal enclosing input/output/resume overall checkpoints. When overall capture creates a new record, repos may retain old selectors; modifying only ignored items also does not require Git content to differ.

The stage directly copies saved Git checkpoint references to the assembled root final state and fills missing repo output references; existing repo refs may remain. Commit, patch, and reverse information comes from the original record, without re-expanding or verifying the entire Git inventory during assembly. Raw/assembled copies are not compared field-by-field; references are checked only for existence and nonemptiness. Root and per-repo attempt input refs may select an earlier existing checkpoint and need not equal current resume refs. Multiple restore/composition sources remain in root and per-repo source_state_refs lists; check each reference exists and is nonempty when reading, without requiring it to appear in cropped inline history. Record source references separately from actual merge results, retaining the stage's own observation at call start.

A repo row's `environment` is historical provenance: it may be a `DocumentRef` directly or a `BuiltEnvironment` `manifest_ref`. Check only that the reference exists and is nonempty; do not require it to belong to the current checkpoint/resume or use historical paths, environment IDs, or runtime entry points to validate the current environment. It may be null on the first attempt; declared environment references only need to exist and be nonempty under the same rule for first and later attempts. Stage capture passes existing environment records without reading installation contents, package lists, or historical dependencies.

Execution/evaluation/checker/artifacts add explicit `repository_ids` to support operations across multiple repos. An empty array means only shared/external operations unrelated to any repo, not all repos or unknown ownership. Artifacts retain their source repo and captured_state; history binding independently records target repo and full workspace path, allowing cross-repo handoff. `ReproductionChange` uses workspace_id and repo_id separately; record changes across repos separately, with shared files explicitly repo_id=null. Historical reuse still requires checking bytes, environment, specifications, dependencies, and recheck requirements; old passes do not automatically transfer.

## Versions and migration

This is a breaking contract change. Stage top-level documents advance to **0.3**; structurally unchanged DirectoryManifest remains **0.2**. Shared references use versions of protocols containing them and do not independently generate version numbers. Add independent schema exports for workflow_ref/workspace_ref/repository_state_ref for registry/state consumers. Old formats do not receive default empty arrays or anchor compatibility conversion.

| Old field / assumption | 0.3 equivalent |
| --- | --- |
| `workspace.source_*` | Fixed source of `workspace.repositories[i]` |
| Workflow-level bare `workflow_id` | `workflow: WorkflowRef` |
| One workspace per repo / `workspace_id → repo` | One workspace plus explicit repo_id / repo_path |
| `workspace/repo/.venv` | `workspace/repos/<repo_id>/.venv` |
| `WorkspaceStateManifest.git` | `repositories[i].git` |
| Root environment manifest | `repositories[i].environment_manifest_ref` |
| WorkspaceStateRef for a single-repo build | RepositoryStateRef |
| Root attempt/result/resume environment | Environment in each repo row |
| Optional/default=[] repo state rows | Array field required; subset or empty permitted. Validate only reported rows, keeping fixed catalog independently |

Preserve old records' original bytes and versions; migrate separately according to actual provenance/state without rewriting old materials. Maintain contracts, schemas, validation, agents, prompts, and stages in sync. Runtime paths and write permissions use stage registration; environment report copies do not trigger environment reacceptance.

Structural checks and schema export:

```bash
python -m unittest scripts.manual_checks.check_workflow_workspace_contracts -v
python -m src.contracts.models.env_building_and_baseline_reproduction.run export
```

## Git request context across rounds

Retain worker `git_operation_requests` separately from stage execution receipts. Runtime `git_checkpoints.operation_feedback` inlines complete requests/results for the latest batch; `operation_history` preserves older batches' attempts, operations, repo/target, execution/handling statuses, and original references; `pending_operations` retains complete text and next actions for all unresolved items. Earlier handled items inline summaries only; original files are not cropped.

Optional `git_operation_followups` identify original attempt_id/request_index, with pending/resolved/withdrawn status, note, and evidence_refs. resolved requires existing nonempty evidence; reference checks do not establish scientific success or turn original failed/not_executed/unconfirmed into completed. Only accepted and completed worker feedback takes effect; retain invalid feedback as separate diagnostics without closing the original pending item. No feedback, a new attempt with no Git requests, a new batch, or empty resume.pending_checks does not implicitly close pending items. Retries still require explicit new requests; confirmed handling awaits actual results. Pending items do not add a dispatch hard gate.

## Env build handoff and capture (current rules)

EnvBuildResult/WorkflowEnvBuildResult report acceptance uses structural parsing and existing nonempty references only. Do not add report_validation or recheck environment location/identity, venv, package lists, or readiness coverage matrices, and do not compare reference SHA or report copies. Build reports go directly to router/worker; subsequent actual execution handles specific runtime errors.

Each build captures only the currently authorized repo; reuse records for other repos. Git supplies a non-ignored file inventory and records tracked deletions. Do not scan, record, or compare ignored files, rules, or sources; do not read historical directory-manifest payloads or perform extra historical-deletion comparisons. Git history uses existing pinned checkpoint refs. Legacy ignored fields are accepted only for reading, without validation or serialization.

Only env-build installation content and oversized generated data/results/cache may be ignored. Reproduction source, scripts, configuration, checker, and tests must never be ignored; referenceable reports, logs, and result summaries also go in non-ignored paths. S02/S04 control logic stays unchanged; do not add the previous report-rescue module or partial-checkpoint recovery system.
