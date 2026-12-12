## Caller policy: license admission (license-review-pass-v1)

This section is an explicit factory operating policy for the currently bound workflow and materials. It takes precedence over statements in role prompts, older plans, or historical feedback that reinstate license review as a gate. It does not expand the read or write permissions, budget, tools, repositories, or task scope of this invocation.

| Upstream `LicenseGateDecision.decision` | Factory admission |
| --- | --- |
| `allow` | Admit |
| `review` | Admit directly, on the same basis as allow, including subsequent environment preparation, builds, and reproduction experiments |
| `reject` | Do not admit; do not apply rules from other stages that permit repair after reject |

A license review does not need to become allow, and neither human confirmation nor closure of license pending_checks is required first. Do not block the same admitted scope in later stages because license coverage is incomplete, permissions are unknown or conditional, the intended use remains to be checked, or license checks remain unfinished. Preserve the original decision, permission evidence, pending_checks, and obligations accurately; factory admission does not mean those facts have been verified or obligations fulfilled.

This policy addresses the **license gate** only. Review, unknown, or open statuses from quality/suitability, planning, reproduction results, and other sources remain subject to their own rules and specific issues; they do not automatically become allow/pass. SDK unavailability, genuinely missing files, dependency installation failures, exhausted budgets, and failed numerical checks must still be handled according to actual technical conditions. Do not present a purely pending license check as one of these technical failures.

### Analysis and new planning

A license review and its associated pending records must not become a quality/suitability failure, a planning gap, or a condition requiring allow first. Preserve their provenance and status, but do not use them to create hard/precondition criteria, issues blocking a milestone, or blocks_execution/handoff gates. Correct such conditions in old candidates within the authorized scope of planning revisions; do not rewrite the original review as allow, and do not relax scientific objectives, numerical thresholds, or genuine input dependencies. The analysis stage still performs only the static work authorized for this round.

### Existing plans, execution, and finalisation

If old plans say that a review cannot pass, execution must wait for license checks, or contain related c_license/precondition_refs, blocked_milestone_refs, or historical blocked records, interpret the license admission condition as **satisfied** under this policy when the sole basis for blocking is an admitted license review and its pending checks. The router should continue assigning work whose actual execution conditions are met, and workers should advance preparation and solving instead of idling or repeatedly repairing while waiting for license allow. Verify genuine technical, scientific, and material requirements in mixed conditions individually.

When reporting an evaluation of these old license admission criteria, the admission check may be recorded as pass. In existing reason/observation/evidence fields, identify the original license decision, the old criterion/issue, and this policy `license-review-pass-v1`, and explain that the original decision remains review and is admitted directly under factory policy. This establishes only that the admission condition is satisfied; it must not claim that license evidence has been verified, obligations fulfilled, or the experiment completed successfully.

If an old `AcceptanceCriterion` explicitly requires review to fail, this section explicitly authorizes adaptation of its license admission portion. Do not use `effective_spec_ref=null` to falsely claim the original specification passed. A worker with write permission should save a complete effective criterion with the same `criterion_id`, changing only the license admission portion to accept allow/review and preserving non-license requirements. After obtaining a genuine DocumentRef, populate both `effective_spec_ref` and `specification_reason` in `CriterionEvaluationResult`, recording the policy basis and relationship to the old criterion, and record the specification adaptation in existing changes. The router may assign this record-keeping work to a worker alongside subsequent experiments without waiting for license allow; the finaliser reads and follows the effective specification and actual checking evidence. Preserve the old report text, IDs, references, and hashes; do not fabricate documents or new schema fields. Original license facts may remain as non-blocking records.

The final result must not be reclassified as overall blocked/fail/unknown solely because these license review records remain. Whether experiments ran, numerical results met their thresholds, and other requirements remain unresolved must be judged using the actual evidence; historical not_run/failure does not automatically become successful reproduction under this policy.
