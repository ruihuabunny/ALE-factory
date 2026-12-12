# Repo discovery contracts and five schemas

This directory defines Pydantic contracts for Stage 1 `repo_discovery`. It exports five JSON Schemas covering one input configuration, two agent outputs, and two stage artifacts. Search and analysis are substeps of the same stage.

Python models are authoritative for fields and constraints. This package's [run.py](run.py) maintains its own `SCHEMA_MODELS` registry and `export_schemas(...)` logic, writing by default to `schemas/repo_discovery/` at the repository root. It uses only models in this package and independently exports the five stage schemas.

The parent [cli.py](../cli.py) calls stage export functions through `STAGE_EXPORTERS`, offering one command for all registered schemas. Each stage owns its model mapping and export logic; this package does not depend on the parent CLI.

## Purpose of the five schemas

Filenames below are relative to `schemas/repo_discovery/`; versions are their respective `schema_version`.

| Schema file | Model and version | Producer → consumer | Purpose |
|---|---|---|---|
| `discovery_spec.schema.json` | `DiscoverySpec`, 0.2 | Configuration provider, validated by loader → search, analysis, and stage | Defines target repositories, paper scope, and candidate limit |
| `repo_discovery_search.schema.json` | `RepoDiscoverySearchResult`, 0.1 | Search agent → caller and subsequent analysis | Records multiple repository candidates and preliminary clues from one search |
| `repo_discovery_analysis.schema.json` | `RepoDiscoveryAnalysis`, 0.2 | Analysis agent → discovery stage | Records paper, dataset, and workflow analysis for one fixed repository snapshot |
| `repo_manifest.schema.json` | `RepoManifest`, 0.2 | Discovery stage → evaluation logic and later production stages | Collects fixed-version repository identity, snapshot, collection records, analysis, and inputs |
| `repo_assessment.schema.json` | `RepoAssessment`, 0.2 | Discovery stage → later scheduling and review | Records whether repository and workflows continue under a fixed manifest and versioned policy |

The table describes contract responsibilities. Models, schema export, configuration loading, and search/analysis JSON structure validation are implemented; the stage connects both agents, fixed-snapshot collection, and `RepoManifest` assembly. `RepoAssessment` policy judgment is not yet wired; see the [stage README](../../../stages/repo_discovery/README.md).

### 1. DiscoverySpec: discovery input scope

Defined in [common.py](common.py); the example configuration is [configs/osqp/repo_discovery.yaml](../../../../configs/osqp/repo_discovery.yaml) at the repository root.

- `venues` specifies target journals or conferences and must be nonempty. `publication_years` and `subjects` limit publication years and research topics; an empty list means no restriction for that dimension.
- `keywords` broadens search; `seed_repositories` supplies starting repositories; `max_candidates` limits deduplicated repositories handed to analysis, including retained seeds.
- Search and analysis both use this scope; the stage saves it as `RepoManifest.discovery_config` for traceability.

### 2. RepoDiscoverySearchResult: search candidate clues

Defined in [repo_discovery_search.py](repo_discovery_search.py), with [search prompt](../../../agents/prompts/repo_discovery/repo_discovery_search.md). One result corresponds to one search call; `candidates` may contain zero or more repositories.

- Each candidate records `repo_url`, README summary and read status, license claims, paper clues, topic match, evidence, and pending checks. Top-level `search_scope` describes the search actually performed.
- Repository reading is limited to README and license files. Paper metadata pages may be used for identity, venue, and year. Deep source, full-paper, dataset, and workflow analysis is deferred.
- Search results are preliminary and do not contain fixed repository identity, final admission `decision`, or commercial licensing conclusions. The caller verifies identity, deduplicates, and prepares a fixed snapshot.

Search independently uses version 0.1; input `DiscoverySpec` and analysis use 0.2 for different models and do not need unified versions.

### 3. RepoDiscoveryAnalysis: fixed-snapshot semantic analysis

Defined in [repo_discovery_analysis.py](repo_discovery_analysis.py), with [analysis prompt](../../../agents/prompts/repo_discovery/repo_discovery_analysis.md). One result corresponds to one caller-provided fixed repository snapshot.

- `repo_summary` and `repo_probe` describe repository purpose and dimensional checks. `paper_hints`, `dataset_hints`, and `candidate_workflows` contain papers, datasets, candidate experiments, and relationships.
- Top-level and object evidence, `scan_scope`, and `pending_checks` record bases, actual reading scope, and unknowns. Search clues must be reverified against the current snapshot; conclusions from another commit cannot be directly inherited.
- The agent outputs analysis, not `RepoManifest` or `RepoAssessment`, and does not fill repository- or workflow-level admission `decision`. Static analysis does not prove successful experiment execution.

### 4. RepoManifest: complete fixed-version repository record

Also defined in [repo_discovery_analysis.py](repo_discovery_analysis.py), assembled by the stage from deterministic collection and agent analysis.

- `repo_identity`, `commit_sha`, and `snapshot_ref` identify the subject. README, dependency, and license file lists plus `collection_scope`, `collection_status`, and `collection_pending_checks` record collection scope and gaps.
- `analysis` embeds the complete `RepoDiscoveryAnalysis`; `discovery_config` saves this run's input and discovery-policy and stage-run references may also be recorded.
- Later license admission, quality screening, and reproducibility analysis read sources and evidence from this record. The manifest itself makes no admission decision; `collection_status=complete` means only that the declared collection scope is complete.

### 5. RepoAssessment: policy-bound preliminary discovery assessment

Defined in [repo_discovery_analysis.py](repo_discovery_analysis.py). It references an existing manifest and records treatment of the candidate under a versioned policy.

- `manifest_ref`, `source_id`, and `commit_sha` bind the evaluated version; `assessment_policy_ref` identifies checks, required conditions, and aggregation rules actually used.
- `repo_probe` copies repository checks from the manifest. `workflow_assessments` references existing workflows and retains corresponding checks and individual workflow decisions. Detailed papers, datasets, and workflows remain in the manifest.
- `decision` is `proceed`, `reject`, or `needs_review`, with `decision_reason` and `blocking_check_ids`. The stage computes these under policy; blockers are policy check names, not evidence IDs.

`proceed` means required repository checks are met and at least one workflow can continue; `reject` means a confirmed blocker or adequate verification that no workflow can continue; insufficient or conflicting evidence gives `needs_review`. This assessment is for discovery only. `repo_code_license_precheck` is optional screening and does not replace Stage 2 formal license admission or later task-publication acceptance.

## Data flow and responsibility boundaries

The diagram shows contract relationships. Search, collection, analysis, and manifest are connected; assessment policy integration remains pending.

```mermaid
flowchart TD
    S["DiscoverySpec"] -->|Search agent| R["RepoDiscoverySearchResult"]
    R -->|Caller verifies identity, deduplicates, pins version| C["Repository identity, snapshot, collection"]
    C -->|Analysis agent| A["RepoDiscoveryAnalysis"]
    S -->|Analysis scope| A
    A -->|Stage assembly| M["RepoManifest"]
    C --> M
    S -->|Configuration snapshot| M
    M -.->|Versioned assessment policy pending| E["RepoAssessment"]
```

`RepoManifest` records fixed-version sources, analysis, and evidence; `RepoAssessment` records policy decisions based on that record. The assessment references the manifest via `manifest_ref` rather than copying full analysis.

## Handoff to later stages

Currently `license_gate` assembles `LicenseInfo` from `RepoManifest` and explicitly selected `workflow_ids`, retaining original `source_id`, `commit_sha`, paper/dataset IDs, and manifest file summaries. Because `RepoAssessment` policy generation is not wired, it cannot be treated as an existing pre-license pipeline result.

`proceed/reject/needs_review` are discovery terms and do not automatically map to later `LicenseGateDecision` or `TriageReport` `allow/review/reject`. Each later stage applies its own admission rules; discovery's preliminary `pass`, README license claims, or completed collection do not replace those decisions.

After quality and suitability analysis produces `TriageReport`, overall `allow/review` may proceed to reproducibility analysis; overall `reject` stops. Reproducibility analysis retains the fixed source and scope and original unresolved items and designs verification/repair plans; the handoff does not retroactively rewrite discovery checks.

## Generation and validation

From the repository root, regenerate the five registered schemas, overwriting same-named files:

```bash
.venv/bin/python -m src.contracts.models.repo_discovery.run
```

A different export root can be specified; files still go under its `repo_discovery/` subdirectory:

```bash
.venv/bin/python -m src.contracts.models.repo_discovery.run export --output-dir /tmp/ale-schemas
```

Python can call this package's `export_schemas(output_dir=None)`, returning a list of absolute `Path` objects. Outside the current repository layout, explicitly specify the export root:

```python
from src.contracts.models.repo_discovery.run import export_schemas

paths = export_schemas("/tmp/ale-schemas")
```

The parent CLI exports only stages registered in `STAGE_EXPORTERS`; currently only `repo_discovery` is registered, yielding the five files above. `license_gate`, `quality_suitability_triage`, and `reproducibility_analysis` each have their own `run.py` exporter but are not yet in that global registry:

```bash
.venv/bin/python -m src.contracts.models.cli
.venv/bin/python -m src.contracts.models.cli --output-dir /tmp/ale-schemas
```

[run.py](run.py) currently provides structural validation commands for both agent outputs; replace paths with actual JSON files:

```bash
.venv/bin/python -m src.contracts.models.repo_discovery.run validate-search /path/to/search.json
.venv/bin/python -m src.contracts.models.repo_discovery.run validate-analysis /path/to/analysis.json
```

These commands call the corresponding model's `model_validate_json()` to check fields, types, and basic constraints and exit nonzero on failure; they do not start agents or verify external facts. `DiscoverySpec` can be validated by the configuration loader; manifest and assessment can use their models' `model_validate()`/`model_validate_json()`; there are no dedicated CLI subcommands currently.

Cross-object references, repository deduplication, candidate-count/input consistency, evidence authenticity, commit existence, and correct admission policy execution still require semantic validation by the caller or [contracts/validation/](../../validation/). Passing structural validation cannot replace these checks.
