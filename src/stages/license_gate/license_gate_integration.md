# License gate: rules evaluator and stage integration

**The evaluator uses Python rules; license analysis continues to use the existing LLM agent.** No additional LLM is needed to decide final `allow / review / reject`.

This reference implementation follows the current `LicenseInfo`, `LicenseGatePolicy`, `LicenseGateDecision`, semantic validator, and `analyze_license()` interfaces. The code was not committed to GitHub.

## 1. Responsibilities of the three layers

| Component | Input and responsibility | Output |
| --- | --- | --- |
| `agents/license_gate.py` | Read licenses, determine material scope, analyze permissions for scenarios and actions, and record evidence and uncertainty | `LicenseInfo` |
| `stages/license_gate/evaluator.py` | Validate analysis, compare against policy, and check coverage, required permissions, and obligation handling | `LicenseGateDecision` |
| `stages/license_gate/license_gate.py` | Read configuration and manifest, call the agent, verification interface, and evaluator, and save results | Decision and run files |

`codex_runner.py` is still called by the existing `analyze_license()`. The evaluator does not import the runner, assemble prompts, read license texts, or access the network.

This lets admission policy changes rerun the evaluator using existing structured analysis; identical inputs and verification records produce the same decision. Reproducible rules do not guarantee upstream analysis is correct; analysis and verification remain responsible for factual evidence.

## 2. Evaluator rules

Check the policy-required material type × scenario × action combinations rather than iterating only permissions already returned by the agent, which could miss absent items or treat an empty list as passing.

| Case | Treatment |
| --- | --- |
| Incorrect manifest, commit, or material identity binding, or structural/semantic inconsistency | Raise an exception; the stage records failure |
| Missing material assessment, required permission, or required scope | Apply `on_incomplete` to get `review` or `reject` |
| Required permission is `prohibited` | `reject` |
| Required permission is `unknown` | Apply `on_unknown` |
| Required permission is `allowed` | Pass that permission and continue checking |
| Permission is `conditional`, with `on_conditional: review` | `review` |
| Permission is `conditional`, with `on_conditional: allow_with_plan` | Check each obligation is accepted, has specific handling records, and has corresponding verification |
| All required items and verification satisfy requirements | `allow` |

Final priority is `reject > review > allow`. Collect all reasons before deciding; do not return at the first `review`, since later uses may be explicitly prohibited. Prohibited actions unrelated to policy do not directly trigger rejection.

`accepted_obligations` only says an obligation type can be accepted, not that a particular obligation was fulfilled. `planned` also requires specific measures and a basis for deadlines. This example retains `other` obligations without specialized rules as `review`.

## 3. Function entry point and imports

Main entry point:

```python
def evaluate_license_gate(
    info: LicenseInfo,
    policy: LicenseGatePolicy,
    *,
    expected_input: LicenseInfo,
    obligation_handling: Sequence[ObligationHandling] = (),
    checks: EvaluationChecks | None = None,
) -> LicenseGateDecision:
    ...
```

`expected_input` is the initial input collected from a trusted manifest, preventing the agent from changing the analysis target. `info` is the agent's enriched result. `policy` contains admission rules; license names remain in assessments within `info`.

Project dependencies:

```python
from ...contracts.models.license_gate.common import (
    EvidenceRef,
    LicenseAssessment,
    LicenseGateDecision,
    LicenseGatePolicy,
    LicenseInfo,
    ObligationHandling,
)
from ...contracts.validation.license_gate.license_gate import (
    validate_license_info_semantics,
)
```

The remainder uses standard-library `hashlib`, `json`, `dataclasses`, and `Sequence`. The evaluator has four parts: validate inputs, collect issues, iterate required permissions, and aggregate a decision. The full implementation has comments.

## 4. Why EvaluationChecks exists

**This is an internal interface added by this reference implementation, not a field of the existing JSON contract or another LLM agent.**

Existing semantic validation checks field relationships, identity bindings, and reference consistency, but does not automatically prove material inventory completeness, applicability of license expressions and selected branches, or fulfillment of specific obligations. This example conservatively retains pending items until such checks are complete.

`EvaluationChecks` records evidence for three actual checks:

- `coverage_evidence`: selected workflows' materials, versions, scopes, and actual uses have been checked. An empty inventory also needs supporting evidence.
- `license_path_evidence`: keyed by `assessment_id`, verification evidence for license expression, selected branch, and applicable scope.
- `handling_evidence`: keyed by `obligation_id`, verification evidence for specific fulfillment measures or plans and deadlines.

These should come from implemented specialized checkers or grounded human verification. Do not copy the agent's `complete` claim as independent verification; a nonempty evidence object does not prove the evidence is valid. This interface integrates actual check results; it does not verify source evidence itself.

`input_digest` binds records to this `LicenseInfo`, policy, and obligation-handling records; content changes require rechecking. It prevents reuse of stale records, not proof of factual truth.

**This reference implementation does not yet implement the above fact checkers.** Without `checks`, the evaluator can produce `review / reject` but does not automatically `allow`. The command-line entry point currently uses this default. The verified `allow` path was checked with offline tests; actual use requires real verification.

The stage offers an optional `verification_provider` callback:

```python
# Callback receives semantically validated copies of analysis and policy.
# It returns actual obligation-handling records and verification evidence.
Callable[
    [LicenseInfo, LicenseGatePolicy],
    tuple[Sequence[ObligationHandling], EvaluationChecks],
]
```

Workspace or external evidence access needed by the callback can be supplied via closures or object dependencies. Without an implemented checker, retain the default review behavior; fabricated evidence in tests is only for testing rules.

## 5. Project locations

The archive organizes files at the target paths below. The example configuration is a new file and does not replace existing policy.

| Delivered file | Project destination |
| --- | --- |
| `evaluator.py` | `src/stages/license_gate/evaluator.py` |
| `license_gate_stage.py` | `src/stages/license_gate/license_gate.py` |
| `collection.py` | `src/stages/license_gate/collection.py` |
| `config_loader.py` | `src/config/config_loader.py` |
| `license_gate.yaml` | `configs/_shared/license_gate.yaml` |
| `test_license_gate_integration.py` | `tests/test_license_gate_integration.py` |

The agent, prompt, runner, connector, contracts, and schemas reuse existing project files.

Only two associated interface changes are needed:

1. `load_license_gate_config()` extracts `runtime`, validates the rest as `LicenseGatePolicy`, and returns `(policy, runtime_config)`.
2. `collect()` calls the connector with `workflow_ids=workflow_ids` and returns `(policy, runtime_config, expected_input, repo_manifest)`.

Existing code unpacking the old return must be updated. The delivered stage uses all four return values.

## 6. Stage wiring

The stage executes in order:

1. `collect()` reads policy, runtime, and the target manifest.
2. Obtain the already-materialized local snapshot from `manifest.snapshot_ref` and create a separate output directory.
3. Pass copies of initial input, manifest, and policy to `analyze_license()`.
4. Semantically validate the returned `LicenseInfo`, then execute the optional verification callback.
5. Call the pure-Python evaluator and save analysis, verification records, and decision.

The evaluator also calls the same semantic validator so standalone use checks input bindings. Validation rules are not duplicated.

Runtime continues to use only `output_root`, `timeout_s`, `model`, and `reasoning_effort`. Overrides prioritize call or CLI arguments, then YAML, then defaults. All relative paths are project-root-relative; the output directory should be outside the analyzed snapshot.

Run from the project root, replacing manifest path and workflow ID:

```bash
python -m src.stages.license_gate.license_gate \
  --config configs/_shared/license_gate.yaml \
  --manifest /path/to/repo_manifest.json \
  --workflow-id workflow_1
```

`--workflow-id` can be repeated. Example YAML illustrates the format; select `required_uses` based on actual use. Uses not separately expressed by the current action enum require an explicit modeling approach first.

Python invocation:

```python
from src.stages.license_gate.license_gate import run_license_gate

decision = run_license_gate(
    "configs/_shared/license_gate.yaml",
    "/path/to/repo_manifest.json",
    workflow_ids=["workflow_1"],
)

if decision.decision in {"allow", "review"}:
    # Call the downstream stage here.
    pass
```

The function itself does not start downstream stages. Program errors raise exceptions and must not be disguised as business `reject`.

## 7. Run results and verification scope

Each run creates a unique directory under `output_root`, saving:

- `run.json`: status, target bindings, runtime, result paths or errors.
- `policy.json`, `expected_input.json`: policy and initial input used.
- `analysis/`: existing agent/runner artifacts.
- `license_info.raw.json`: agent result before stage semantic validation.
- `obligation_handling.json`, `evaluation_checks.json`: verification inputs for the evaluator.
- `license_info.json`, `license_gate_decision.json`: artifacts after successful rule evaluation.

CLI exit codes: `allow/review = 0`, program error `= 1`, `reject = 3`. Factory admission treats allow/review equally; output JSON retains original review and pending checks. Reject is a completed evaluation's rejection, not a runtime exception.

Thirty-one standard-library `unittest` tests passed, covering rejection priority, empty assessments, missing permissions, conditional obligations, stale verification records, input binding, configuration priority, and stage persistence. Tests use actual contracts and connector and mock the analysis agent; they do not call Codex or verify actual license terms.

After placing the test file in the project, run:

```bash
python -m unittest discover -s tests -p test_license_gate_integration.py -v
```
