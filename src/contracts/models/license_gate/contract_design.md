# License gate contracts and handoff

This directory defines license facts, policy, and evaluator decisions for fixed repository versions and selected workflows. Fields and basic constraints are defined by [common.py](common.py); all models use `schema_version="0.2"`.

| Model | Producer and purpose | Schema |
| --- | --- | --- |
| `LicenseInfo` | Caller fixes manifest, commit, workflows, and material identities; agent adds license facts and evidence | `license_info.schema.json` |
| `LicenseGatePolicy` | Caller specifies material types, actual uses, actions, and obligation-handling requirements | `license_gate_policy.schema.json` |
| `LicenseGateDecision` | Evaluator saves decision, actual policy, full license facts, obligations, and pending checks | `license_gate_decision.schema.json` |

## Sources and judgment boundaries

`LicenseInfo.manifest_ref` and `manifest_sha256` bind the original `RepoManifest` file; `repo_identity`, `commit_sha`, `workflow_ids`, and paper/dataset IDs are inherited from that source. Coverage and permission statuses are separate: `coverage_status="complete"` means only that the declared inspection scope is complete, not that all uses are permitted.

`PermissionAssessment` records `allowed/conditional/prohibited/unknown` per material scope, use, and action. The evaluator forms `LicenseGateDecision` as `allow/review/reject` using the actual policy; these decisions do not replace one another. Obligations under `conditional` are retained even if fulfilled; handling plans are not fulfillment evidence.

## Current factory license admission

The `quality_suitability_triage` [connector](../../../stages/quality_suitability_triage/connect_license_gate.py) filters valid decisions as follows:

| `LicenseGateDecision.decision` | Treatment |
| --- | --- |
| `allow` | Admit subsequent analysis, environment preparation, and reproduction while retaining original scope and records |
| `review` | Admit directly on the same basis as allow; preserve pending checks, unknown permissions, coverage gaps, and obligations without reblocking |
| `reject` | Record the skip and original reason; do not enter triage analysis in this round |

This explicit factory admission policy for license review does not rewrite the original `review` as `allow` or fabricate verified license facts. Reviews from other stages, real technical constraints, and scientific acceptance follow their own rules. Handle added/replaced materials or expanded uses under their corresponding scopes; do not silently expand current bindings.

All Stage 3–5 agent invocations, including custom role prompts, append [license_admission.md](../../../agents/prompts/shared/license_admission.md). Old-plan `c_license`, hard/preconditions, or blocked issues based solely on license review are interpreted under that policy as admission satisfied; explain the original decision and policy basis in results. Keep historical reports, IDs, and hashes unchanged; experiments still require execution and validation.

`TriageInput` saves license decision references and hashes; the caller separately retains and supplies the complete decision. When carrying unresolved license issues into reproduction analysis, include specific sources, scope, status, and handling requirements rather than copying only a summary decision.

Entry filtering and input-binding validation are distinct responsibilities. `validate_triage_input_semantics()` retains checks of source, commit, workflow, duplicate IDs, and provided material identities; incomplete coverage, license pending_checks, and absent license assessments no longer form a second admission gate. Source mismatch remains an input error and cannot be concealed by review admission.

## Export and validation

Run from the project root:

```bash
python -m src.contracts.models.license_gate.run
python -m src.contracts.models.license_gate.run validate license_gate_decision /path/to/decision.json
```

Three schemas are written to `schemas/license_gate/`. `run.py` validates fields, types, and basic constraints; semantic consistency of license facts and policy aggregation are handled separately by validation, evaluator, and caller. Successful model or schema parsing does not prove license facts have been verified.
