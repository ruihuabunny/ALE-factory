"""Focused, offline checks for the two baseline context connectors.

Run from the repository root:
    python -m scripts.manual_checks.manual_check_baseline_context_connectors

Fixtures are synthetic contract records, not claimed experiment observations.
Only the temporary report-path test touches disk; no agent or workspace runs.
"""
from __future__ import annotations

from typing import Any
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import (
    BaselineReproductionAttemptResult,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    ReproductionArtifactBinding, ReproductionAttemptRecord,
    ReproductionBudgetSnapshot, ReproductionLoopState,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef, WorkflowRef, RepositoryStateRef
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvRepositoryRef, SequenceRepositoryBinding
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    validate_reproduction_context_projection,
)
from src.contracts.validation.env_building_and_baseline_reproduction.semantics import validate_context
from src.stages.env_building_and_baseline_reproduction import (
    connect_reproduction_context, project_reproduction_context,
    connect_reproduction_history_context, initial_reproduction_resume,
)


class Documents:
    def __init__(self):
        self.data = {}

    def put(self, name, value):
        if hasattr(value, "model_dump"):
            value = value.model_dump(mode="json")
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        ref = "test://" + name
        if ref in self.data:
            raise ValueError("Test fixture document names must be immutable.")
        self.data[ref] = raw
        return DocumentRef(ref=ref, sha256=sha256(raw).hexdigest())

    def read(self, reference):
        return self.data[reference.ref]


def report_fixture(docs):
    ref = docs.put("upstream-placeholder", {})
    evidence = {"evidence_id": "source", "location": "paper p. 3", "summary": "Declared method", "basis": "declared"}

    def artifact(key, origin="provided") -> dict[str, Any]:
        return dict(artifact_id=key, kind="numerical_result", origin=origin,
                    description=key, content_spec="A scalar with the original units.")

    def criterion(key, artifact_id) -> dict[str, Any]:
        return dict(criterion_id=key, role="artifact_correctness", target_artifact_refs=[artifact_id],
                    observable="Measured scalar", expected={"description": "Author's reference", "determination": "pending"},
                    comparison={"kind": "numeric", "rule": "Original normalization and tolerance."},
                    verification_method="Compare the saved measurement.")

    def issue(key, criterion_id) -> dict[str, Any]:
        return dict(issue_id=key, category="evidence_gap", finding="Threshold still needs confirmation.",
                    action="verify", handling_reason="Only if this optional comparison is requested.",
                    owner_stage="verifier_building", disposition="open", closure_criteria_refs=[criterion_id])

    def milestone(key, kind, outputs) -> dict[str, Any]:
        return dict(milestone_id=key, objective=key, kind=kind, purpose="reference_preparation",
                    rationale="Required method step.", operation="Preserve x = 1e-9; do not round to zero.",
                    expected_output_refs=outputs, evidence=[evidence])

    first = milestone("prepare", "prepare", ["output"])
    second = milestone("check", "verify", [])
    second.update(depends_on=["prepare"], inputs=[{"artifact_ref": "output", "producer_milestone_id": "prepare",
                                                  "description": "Use precisely that produced version.", "required_criteria_refs": ["local"]}],
                  acceptance_criteria_refs=["local"])
    local = criterion("local", "output")
    local.update(oracle_refs=["oracle"])
    local["expected"]["reference_artifact_ref"] = "reference"
    outside = issue("outside", "outside_check")
    outside.update(affected_target_refs=["unselected_target"],
                   blocked_milestone_refs=[{"sequence_id": "s2", "milestone_id": "other"}])
    nested = issue("assumption", "assumption_check")
    nested["disposition"] = "resolved_by_analysis"
    oracle_issue = issue("oracle_issue", "assumption_check")
    oracle_issue["disposition"] = "out_of_scope"
    plan = dict(
        plan_id="plan", objective="A fixed two-alternative plan.",
        targets=[{"target_id": "target", "objective": "Reproduce a bounded claim.", "target_kind": "paper_result",
                  "scope": "One stated experiment.", "scope_change_reason": None, "protocol_refs": ["protocol"],
                  "acceptance_criteria_refs": ["local"], "evidence": [evidence]},
                 {"target_id": "unselected_target", "objective": "Other target", "target_kind": "workflow_behavior",
                  "scope": "Another alternative", "scope_change_reason": None}],
        protocols=[{"protocol_id": "protocol", "description": "Use the stated method.",
                    "input_artifact_refs": ["input"], "evaluation_method": "Original metric",
                    "procedure": ["Retain the full formula and all conditions."],
                    "assumptions": [{"statement": "Condition A", "justification": "Method prerequisite",
                                     "pending_issue_refs": ["assumption"]}], "evidence": [evidence]}],
        artifacts=[artifact("input"), artifact("output", "milestone_output"), artifact("reference"),
                   artifact("oracle_data"), artifact("assumption_data"), artifact("outside_data"),
                   artifact("global_data"), artifact("unused")],
        oracles=[{"oracle_id": "oracle", "kind": "reference_implementation", "description": "Author reference",
                  "artifact_refs": ["oracle_data"], "independence": "shared_source",
                  "independence_reason": "Same author's implementation.", "pending_issue_refs": ["oracle_issue"]}],
        acceptance_criteria=[local, criterion("assumption_check", "assumption_data"),
                             criterion("outside_check", "outside_data"), criterion("global", "global_data")],
        sequences=[{"sequence_id": "s1", "objective": "Selected alternative", "rationale": "First alternative",
                    "target_refs": ["target"], "milestones": [first, second], "final_output_refs": ["output"],
                    "completion_criteria_refs": ["local"], "evidence": [evidence]},
                   {"sequence_id": "s2", "objective": "Unselected alternative", "rationale": "Second alternative",
                    "target_refs": ["unselected_target"], "milestones": [milestone("other", "prepare", [])]}],
        sequence_groups=[{"group_id": "alternatives", "sequence_ids": ["s1", "s2"], "completion_mode": "any",
                          "reason": "At least one complete alternative is required."}],
        completion_criteria_refs=["global"], issue_resolutions=[outside, nested, oracle_issue],
    )
    return ReproducibilityReport.model_validate(dict(
        report_id="report", created_at="2026-10-08T10:00:00Z",
        input={"input_id": "stage4-input", "upstream_triage": {**ref.model_dump(), "report_id": "triage", "decision": "allow"},
               "source_id": "source", "commit_sha": "a" * 40, "snapshot_ref": "/source/snapshot",
               "scope": {"scope_id": "scope", "workflow_id": "workflow", "paper_ids": ["paper"], "dataset_ids": [],
                         "description": "One experiment."}, "selected_source_sequence_ids": [],
               "execution_constraints": {}, "budget_profile": ref.model_dump()},
        status="stopped", stop_reason="no_progress",
        analysis={"input_id": "stage4-input", "plan": plan, "plan_changes": [],
                  "coverage": {"status": "unknown", "scope": "Plan coverage", "reason": "More evidence needed.",
                               "pending_checks": ["Confirm the missing thresholds."]}, "summary": "Last accepted plan."},
        context_ref=ref, materials_ref=ref, feedback_ref=ref, pending_result_refs=[],
        deferred_items=[{"item_id": "pending", "source_kind": "planning", "source_id": "stage4-input", "source_ref": ref,
                         "source_pointer": "", "owner_stage": "reproducibility_analysis", "reason": "Planning still incomplete.",
                         "required_action": "Finish the plan", "closure_condition": "Validated plan", "blocks_execution": True}],
        open_issue_refs=["outside"], error=None,
    ))


class ConnectorChecks(unittest.TestCase):
    def setUp(self):
        self.docs = Documents()
        self.report = report_fixture(self.docs)
        self.report_ref = self.docs.put("report", self.report)
        self.scopes: dict[tuple[str, ...], dict[str, Any]] = {}
        scope = self.projection_scope(self.report)
        self.repository = scope["repositories"][0]
        self.context = project_reproduction_context(self.report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(self.report))
        self.context_ref = self.docs.put("context", self.context)
        self.workspace = WorkspaceRef.model_validate(dict(workspace_id="workspace", workspace_ref="/test/workspace", workflow=scope["workflow"],
                                      repositories=[repo.model_dump(mode="json") for repo in scope["repositories"]], parent_state_ref=None))
        state_manifest = self.docs.put("state", {"fixture": "state0"})
        self.state = WorkspaceStateRef(workspace_id="workspace", state_id="state0",
                                       manifest_ref=state_manifest.ref, manifest_sha256=state_manifest.sha256)
        repo_state = RepositoryStateRef(repo_id="repo", workspace_state_ref=self.state)
        self.build = EnvBuildResult.model_validate(dict(
            input_id="build-input", build_id="build", inspection_ref=self.docs.put("inspection", {}),
            scope={**self.repository.model_dump(mode="json"), "workflow": scope["workflow"],
                   "sequence_ids": ["s1"], "inspection_scope": "Selected sequence"},
            workspace=self.workspace, input_state_ref=repo_state, output_state_ref=repo_state,
            execution_status="blocked", execution_log_ref=None, selected_recipe_ids=[], environment=None,
            checks=[], readiness=[{"sequence_id": "s1", "status": "unknown", "check_ids": [], "reason": "Environment not inspected."}],
            changes=[], issues=[], summary="Fixture with an unknown environment.",
        ))
        self.build_ref = self.docs.put("build", self.build)
        self.fixed: dict[str, Any] = dict(stage_input_id="stage5-input", reproduction_id="reproduction",
                          context_ref=self.context_ref.model_dump(), env_build_ref=self.build_ref.model_dump(),
                          sequence_ids=["s1"], reference_criteria_refs={"s1": ["local"]})
        self.fixed_ref = self.docs.put("fixed", self.fixed)
        self.resume = initial_reproduction_resume(self.build)

    def projection_scope(self, report) -> dict[str, Any]:
        papers = tuple(report.input.scope.paper_ids)
        if papers not in self.scopes:
            repo = EnvRepositoryRef(repo_id="repo", repo_path="repos/repo", paper_ids=list(papers),
                source_id="source", commit_sha="a" * 40, snapshot_ref="/source/snapshot")
            bindings = [SequenceRepositoryBinding(sequence_id="s1", repositories=[repo])]
            definition = dict(workflow_id="workflow", paper_ids=list(papers),
                repositories=[repo.model_dump(mode="json")],
                sequence_repository_bindings=[row.model_dump(mode="json") for row in bindings])
            workflow = WorkflowRef(workflow_id="workflow", paper_ids=list(papers),
                definition_ref=self.docs.put("workflow-" + str(len(self.scopes)), definition))
            self.scopes[papers] = dict(workflow=workflow, repositories=[repo], sequence_repository_bindings=bindings)
        return self.scopes[papers]

    def history(self, records=(), **overrides):
        number = len(records)
        index_ref = self.docs.put(f"index-{len(self.docs.data)}", [r.model_dump(mode="json") for r in records])
        budget = ReproductionBudgetSnapshot.model_validate(dict(
            constraints_ref=self.docs.put(f"constraints-{len(self.docs.data)}", {"attempt_limit": 5}),
            ledger_ref=self.docs.put(f"ledger-{len(self.docs.data)}", {"attempts_started": number}),
            snapshot_at="2026-10-08T10:01:00Z", attempt_limit=5, attempts_started=number,
            attempts_remaining=max(0, 5-number), resources=[], dispatch_status="available", reason="Fixture budget.",
        ))
        loop = ReproductionLoopState(consecutive_no_progress=0, no_progress_limit=3,
                                     consecutive_repeated_attempts=0, repeated_attempt_limit=3,
                                     decision="continue", reason="Fixture loop.",
                                     decision_ref=self.docs.put(f"loop-{len(self.docs.data)}", {"decision": "continue"}))
        args: dict[str, Any] = dict(stage_input=self.fixed, stage_input_ref=self.fixed_ref, reproduction_context=self.context,
                    env_build_result=self.build, history_index_ref=index_ref, read_document=self.docs.read,
                    resume=self.resume, budget=budget, loop=loop)
        args.update(overrides)
        return connect_reproduction_history_context(**args)

    def attempt(self, number, *, status="valid", output=True, wrong_identity=False):
        request = dict(input_id=f"input-{number}", attempt_id=f"attempt-{number}", attempt_index=number, sequence_ids=["s1"])
        input_ref = self.docs.put(f"request-{number}", {"request": request})
        execution_status = "blocked" if output else "timed_out"
        body = None
        if output:
            assessment = dict(status="open", scope="Selected sequence", reason="Not run yet.", evidence=[], pending_checks=["Run the steps."])
            executions = [dict(execution_id=m.milestone_id, milestone_ref={"sequence_id": "s1", "milestone_id": m.milestone_id},
                               attempt_index=None, execution_status="not_run", repository_ids=["repo"], input_state_ref=None, output_state_ref=None,
                               input_artifact_instance_ids=[], output_artifact_instance_ids=[], evaluation_ids=[],
                               execution_log_ref=None, reused_from=[], summary="Not run.") for m in self.context.sequences[0].milestones]
            body = BaselineReproductionAttemptResult.model_validate(dict(
                stage_input_id="stage5-input", reproduction_id="reproduction", input_id=request["input_id"],
                attempt_id="wrong" if wrong_identity else request["attempt_id"], attempt_index=number,
                context_ref=self.context_ref, env_build_ref=self.build_ref, workspace=self.workspace,
                input_state_ref=self.state, output_state_ref=self.state,
                repository_states=[dict(repository=self.repository, input_state_ref=self.build.input_state_ref,
                    output_state_ref=self.build.output_state_ref, environment=None, capture_gaps=["Environment not inspected"])],
                execution_status=execution_status, stop_reason="Fixture blocked call.", execution_log_ref=None,
                artifacts=[dict(instance_id="instance", artifact_id="output", content_kind="file",
                                content_ref=self.docs.put(f"artifact-{number}", {"value": number}), captured_state_ref=self.state, repository_ids=["repo"],
                                source_record_ref=None, description="Synthetic input for binding checks.")],
                milestone_executions=executions, criterion_evaluations=[],
                sequences=[dict(sequence_id="s1", selected_execution_ids=[m["execution_id"] for m in executions],
                                reference_artifact_instance_ids=[], reference_criteria_refs=["local"], evaluation_ids=[],
                                reproduction=assessment, completion=assessment)],
                checkers=[], changes=[], issues=[], plan_progress=None, summary="Synthetic candidate.",
            ))
        result_ref = None if body is None else self.docs.put(f"result-{number}", body)
        validation_ref = (None if not output else self.docs.put(f"validation-{number}", {"contract_status": status}))
        record = ReproductionAttemptRecord.model_validate(dict(
            attempt_index=number, reproduction_id="reproduction", stage_input_id="stage5-input",
            attempt_id=request["attempt_id"], input_id=request["input_id"], input_ref=input_ref,
            result_ref=result_ref, raw_output_ref=self.docs.put(f"raw-{number}", "partial output"),
            validation_ref=validation_ref, contract_status=status if output else "unavailable", diagnostics=[],
            execution_status=execution_status, input_state_ref=self.state, output_state_ref=self.state,
            repository_states=[dict(repository=self.repository, input_state_ref=self.build.input_state_ref,
                output_state_ref=self.build.output_state_ref, environment=None, capture_gaps=["Environment not inspected"])],
            execution_log_ref=None, summary="Synthetic ended call.",
        ))
        return record, body

    def test_projection_keeps_transitive_definitions_without_expanding_sequences(self):
        self.assertEqual([s.sequence_id for s in self.context.sequences], ["s1"])
        self.assertEqual({i.issue_id for i in self.context.issues}, {"outside", "oracle_issue"})
        self.assertEqual(self.context.resolved_issue_refs, ["assumption"])
        self.assertEqual({a.artifact_id for a in self.context.artifacts},
                         {"input", "output", "reference", "oracle_data", "assumption_data", "outside_data", "global_data"})
        self.assertEqual([t.target_id for t in self.context.targets], ["target"])
        self.assertEqual(self.context.sequence_groups[0].sequence_ids, ["s1", "s2"])
        self.assertEqual(self.context.sequence_groups[0].completion_mode, "any")

    def test_projection_preserves_pending_values_and_complete_milestones(self):
        assert self.report.analysis is not None
        original = self.report.analysis.plan
        self.assertEqual(self.context.acceptance_criteria, original.acceptance_criteria)
        self.assertIsNone(self.context.acceptance_criteria[0].comparison.absolute_tolerance)
        self.assertEqual(self.context.acceptance_criteria[0].expected.determination, "pending")
        self.assertEqual([m.milestone_id for m in self.context.sequences[0].milestones], ["prepare", "check"])
        self.assertEqual(self.context.sequences[0].milestones[1].inputs, original.sequences[0].milestones[1].inputs)
        self.assertEqual(self.context.source.report_status, "stopped")
        self.assertEqual(self.context.deferred_items, self.report.deferred_items)
        self.assertEqual(self.context.planning_pending_checks, self.report.analysis.coverage.pending_checks)

    def test_projection_does_not_mutate_or_alias_report(self):
        before = self.report.model_dump(mode="json")
        self.context.sequence_groups[0].sequence_ids.append("new")
        self.context.protocols[0].procedure.append("new")
        self.assertEqual(self.report.model_dump(mode="json"), before)

    def test_selection_and_missing_definitions_raise(self):
        for selection in [[], ["s1", "s1"], ["source-triage-id"]]:
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                project_reproduction_context(self.report, report_ref=self.report_ref, sequence_ids=selection, **self.projection_scope(self.report))
        assert self.report.analysis is not None
        self.report.analysis.plan.oracles.clear()
        with self.assertRaisesRegex(ValueError, "Missing referenced oracles"):
            project_reproduction_context(self.report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(self.report))

    def test_absent_analysis_is_an_input_gap(self):
        self.report.analysis = None
        with self.assertRaisesRegex(ValueError, "no accepted analysis"):
            project_reproduction_context(self.report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(self.report))

    def test_duplicate_evidence_is_deduplicated_but_conflict_is_rejected(self):
        self.assertEqual(len(self.context.reference_evidence), 1)
        assert self.report.analysis is not None
        self.report.analysis.plan.protocols[0].evidence[0].summary = "Conflicting evidence with the same ID."
        with self.assertRaisesRegex(ValueError, "conflicting content"):
            project_reproduction_context(self.report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(self.report))

    def test_local_report_hash_and_path_are_bound(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            raw = self.docs.read(self.report_ref)
            path.write_bytes(raw)
            reference = DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())
            context = connect_reproduction_context(path, sequence_ids=["s1"], expected_ref=reference, **self.projection_scope(self.report))
            self.assertEqual(context.source.report_ref, reference)
            other = Path(directory) / "other.json"
            other.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "path"):
                connect_reproduction_context(other, sequence_ids=["s1"], expected_ref=reference, **self.projection_scope(self.report))
            path.write_bytes(raw + b" ")
            with self.assertRaisesRegex(ValueError, "sha256"):
                connect_reproduction_context(path, sequence_ids=["s1"], expected_ref=reference, **self.projection_scope(self.report))

    def test_initial_history_uses_empty_index_and_build_handoff(self):
        history = self.history()
        self.assertIsNone(history.latest)
        self.assertIsNone(history.latest_result)
        self.assertEqual(history.history, [])
        self.assertEqual(history.next_attempt_index, 1)
        self.assertEqual(history.resume.state_ref, self.state)
        self.assertIsNone(history.resume.repository_resumes[0].environment)
        self.assertTrue(history.resume.pending_checks)

    def test_latest_rejected_candidate_is_preserved_without_accepting_its_identity(self):
        record, candidate = self.attempt(1, status="needs_revision", wrong_identity=True)
        history = self.history([record])
        assert history.latest is not None
        self.assertEqual(history.latest.attempt_id, "attempt-1")
        self.assertEqual(history.latest_result, candidate)
        assert history.latest_result is not None
        self.assertEqual(history.latest_result.attempt_id, "wrong")
        self.assertEqual(history.latest.contract_status, "needs_revision")

    def test_valid_candidate_must_match_runtime_identity(self):
        record, _ = self.attempt(1, wrong_identity=True)
        with self.assertRaisesRegex(ValueError, "runtime record"):
            self.history([record])

    def test_timeout_remains_latest_and_counts_toward_budget(self):
        first, _ = self.attempt(1)
        latest, _ = self.attempt(2, output=False)
        history = self.history([first, latest], history_attempt_ids=())
        assert history.latest is not None
        self.assertEqual(history.latest.attempt_id, "attempt-2")
        self.assertIsNone(history.latest_result)
        self.assertEqual(history.history, [])
        self.assertEqual(history.next_attempt_index, 3)
        self.assertEqual(history.budget.attempts_remaining, 3)
        self.assertEqual(len(json.loads(self.docs.read(history.history_index_ref))), 2)

    def test_selected_older_body_and_actual_resume_are_preserved(self):
        first, body = self.attempt(1)
        second, _ = self.attempt(2)
        restored = self.resume.model_copy(deep=True)
        restored.state_ref = None
        restored.repository_resumes[0].state_ref = None
        restored.repository_resumes[0].environment = None
        restored.preparation_log_ref = self.docs.put("preparation", {"state_capture": "missing"})
        restored.pending_checks.append("Capture the current state before execution.")
        history = self.history([first, second], inline_history_attempt_ids=["attempt-1"], resume=restored)
        self.assertEqual(history.history_results, {"attempt-1": body})
        self.assertIsNone(history.resume.state_ref)
        assert history.latest is not None
        self.assertEqual(history.latest.output_state_ref, self.state)
        restored.pending_checks.append("Later mutation")
        self.assertNotIn("Later mutation", history.resume.pending_checks)

    def test_original_worker_request_is_checked_when_pointer_is_given(self):
        record, _ = self.attempt(1)
        history = self.history([record], attempt_request_pointers={"attempt-1": "/request"})
        assert history.latest is not None
        self.assertEqual(history.latest.attempt_id, "attempt-1")
        record.input_ref = self.docs.put("wrong-request", {"request": {"input_id": "input-1", "attempt_id": "attempt-1",
                                                                      "attempt_index": 1, "sequence_ids": ["s2"]}})
        with self.assertRaisesRegex(ValueError, "fixed context"):
            self.history([record], attempt_request_pointers={"attempt-1": "/request"})

    def test_index_order_and_full_budget_are_checked_after_prompt_selection(self):
        first, _ = self.attempt(1)
        second, _ = self.attempt(2)
        with self.assertRaises(ValueError):
            self.history([second, first], history_attempt_ids=())
        first.stage_input_id = "another-stage"
        with self.assertRaisesRegex(ValueError, "index identity/order"):
            self.history([first, second], history_attempt_ids=())

    def test_artifact_binding_must_match_original_result_entry(self):
        record, body = self.attempt(1)
        assert body is not None
        binding = ReproductionArtifactBinding.model_validate(dict(binding_id="binding", source_record_ref={"document_ref": record.result_ref,
                                              "pointer": "/artifacts/0"}, artifact=body.artifacts[0],
                                              availability="unverified", repository_ids=[], workspace_paths=[], checked_state_ref=None,
                                              evidence=[], usage_note="A candidate, not a passed result."))
        self.history([record], artifact_bindings=[binding])
        binding.artifact.description = "Tampered copy"
        with self.assertRaisesRegex(ValueError, "original source record"):
            self.history([record], artifact_bindings=[binding])

    def test_tampered_document_raises_instead_of_becoming_missing_history(self):
        record, _ = self.attempt(1)
        assert record.result_ref is not None
        self.docs.data[record.result_ref.ref] += b" "
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.history([record])

    def test_fixed_context_body_is_verified_against_saved_bytes(self):
        self.context.objective = "A different objective."
        with self.assertRaisesRegex(ValueError, "inline body differs"):
            self.history()

    def multipaper_report(self):
        """One workflow and one selected DAG with two papers and shared material."""
        data = self.report.model_dump(mode="json")
        data["input"]["scope"]["paper_ids"] = ["paper_1", "paper_2"]
        plan = data["analysis"]["plan"]
        component = {"paper_id": "paper_1", "component_kind": "experiment", "component_id": "exp_1", "step_id": None}
        other_component = {**component, "paper_id": "paper_2"}
        first = plan["targets"][0]
        first["component_refs"] = [component]
        first["evidence"] = [{"evidence_id": "paper1-evidence", "location": "paper_1.pdf p. 3",
                              "summary": "First paper's result.", "basis": "declared"}]
        second = json.loads(json.dumps(first))
        second["target_id"] = "second-paper-target"
        second["component_refs"] = [other_component]
        second["evidence"] = [{"evidence_id": "paper2-evidence", "location": "paper_2.pdf p. 3",
                               "summary": "Second paper's result.", "basis": "declared"}]
        plan["targets"].append(second)
        sequence = plan["sequences"][0]
        sequence["target_refs"].append(second["target_id"])
        sequence["source_sequence_refs"] = [{"report_id": "triage", "sequence_id": "seq_1"}]
        for step, ref in zip(sequence["milestones"], [component, other_component]):
            step["component_refs"] = [ref]
            step["source_milestone_refs"] = [{"report_id": "triage", "sequence_id": "seq_1", "milestone_id": step["milestone_id"]}]
        plan["artifacts"][1]["component_refs"] = [component, other_component]
        plan["issue_resolutions"][0]["source_checks"] = [
            {"report_id": "triage", "result_pointer": f"/quality_analyses/{i}/analysis/experiments/0",
             "paper_id": paper, "object_ids": ["exp_1"], "original_status": "unknown"}
            for i, paper in enumerate(["paper_1", "paper_2"])
        ]
        report = ReproducibilityReport.model_validate(data)
        reference = self.docs.put("multipaper-report", report)
        return report, reference

    def test_multi_paper_component_ids_do_not_collapse_or_split_shared_dag(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        self.assertEqual(context.source.scope.paper_ids, ["paper_1", "paper_2"])
        self.assertEqual([s.sequence_id for s in context.sequences], ["s1"])
        targets = {t.target_id: t for t in context.targets}
        self.assertEqual(targets["target"].component_refs[0].paper_id, "paper_1")
        self.assertEqual(targets["second-paper-target"].component_refs[0].paper_id, "paper_2")
        output = next(a for a in context.artifacts if a.artifact_id == "output")
        self.assertEqual([(r.paper_id, r.component_id) for r in output.component_refs],
                         [("paper_1", "exp_1"), ("paper_2", "exp_1")])
        steps = context.sequences[0].milestones
        self.assertEqual([m.component_refs[0].paper_id for m in steps], ["paper_1", "paper_2"])
        self.assertEqual(steps[1].depends_on, ["prepare"])
        self.assertEqual(steps[1].inputs[0].producer_milestone_id, "prepare")
        assert report.analysis is not None
        self.assertEqual(steps[1].source_milestone_refs, report.analysis.plan.sequences[0].milestones[1].source_milestone_refs)
        self.assertEqual(context.issues[0].source_checks, report.analysis.plan.issue_resolutions[0].source_checks)

    def test_multi_paper_object_evidence_ownership_is_retained(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        targets = {t.target_id: t for t in context.targets}
        self.assertEqual(targets["target"].evidence_refs, ["paper1-evidence"])
        self.assertEqual(targets["second-paper-target"].evidence_refs, ["paper2-evidence"])
        evidence = {e.evidence_id: e for e in context.reference_evidence}
        self.assertEqual(evidence[targets["target"].evidence_refs[0]].location, "paper_1.pdf p. 3")
        self.assertEqual(evidence[targets["second-paper-target"].evidence_refs[0]].location, "paper_2.pdf p. 3")

    def test_swapped_in_scope_papers_fail_source_projection_validation(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        context.targets[0].component_refs[0].paper_id = "paper_2"
        validate_context(context)  # Both IDs exist; only source comparison catches the swap.
        with self.assertRaisesRegex(ValueError, "component_refs"):
            validate_reproduction_context_projection(context, report=report, report_ref=reference, sequence_ids=["s1"])

    def test_dropped_paper_binding_fails_source_projection_validation(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        context.targets[0].component_refs = []
        with self.assertRaisesRegex(ValueError, "component_refs"):
            validate_reproduction_context_projection(context, report=report, report_ref=reference, sequence_ids=["s1"])

    def test_out_of_scope_paper_fails_context_validation(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        context.targets[0].component_refs[0].paper_id = "paper_3"
        with self.assertRaisesRegex(ValueError, "paper is outside"):
            validate_context(context)

    def test_wrong_object_evidence_link_fails_source_projection_validation(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        context.targets[0].evidence_refs = ["paper2-evidence"]
        validate_context(context)
        with self.assertRaisesRegex(ValueError, "evidence_refs"):
            validate_reproduction_context_projection(context, report=report, report_ref=reference, sequence_ids=["s1"])

    def test_old_context_version_is_not_silently_promoted_to_paper_aware(self):
        from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
        data = self.context.model_dump(mode="json")
        data["schema_version"] = "0.1"
        with self.assertRaises(ValueError):
            ReproductionContext.model_validate(data)

    def test_resolved_issue_body_does_not_expand_its_old_closure(self):
        report = self.report.model_copy(deep=True)
        assert report.analysis is not None
        resolved = next(i for i in report.analysis.plan.issue_resolutions if i.issue_id == "assumption")
        resolved.closure_criteria_refs = ["resolved-only-check"]
        criterion = report.analysis.plan.acceptance_criteria[0].model_copy(deep=True)
        criterion.criterion_id = "resolved-only-check"
        report.analysis.plan.acceptance_criteria.append(criterion)
        context = project_reproduction_context(report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(report))
        self.assertEqual(context.resolved_issue_refs, ["assumption"])
        self.assertNotIn("assumption", [i.issue_id for i in context.issues])
        self.assertNotIn("resolved-only-check", [c.criterion_id for c in context.acceptance_criteria])
        context.resolved_issue_refs.clear()
        with self.assertRaisesRegex(ValueError, "pending_issue_refs"):
            validate_context(context)

    def test_open_issue_index_cannot_silently_drop_work(self):
        self.report.open_issue_refs.clear()
        with self.assertRaisesRegex(ValueError, "open_issue_refs"):
            project_reproduction_context(self.report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(self.report))

    def test_deferred_check_keeps_its_issue_and_full_plan_milestone_links(self):
        report = self.report.model_copy(deep=True)
        assert report.analysis is not None
        issue = report.analysis.plan.issue_resolutions[0]
        issue_data = issue.model_dump(mode="json")
        issue_data.update(source_checks=[dict(report_id="triage", result_pointer="/deferred_checks/1",
                                             check_path="execution.dependencies", paper_id=None,
                                             object_ids=["workflow"], original_status="unknown")],
                          resolving_milestone_refs=[dict(sequence_id="s1", milestone_id="prepare")],
                          blocked_milestone_refs=[dict(sequence_id="s2", milestone_id="prepare")])
        report.analysis.plan.issue_resolutions[0] = type(issue).model_validate(issue_data)
        report.analysis.plan.sequences[1].milestones[0].milestone_id = "prepare"
        context = project_reproduction_context(report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(report))
        retained = context.issues[0]
        self.assertEqual(retained.source_checks, report.analysis.plan.issue_resolutions[0].source_checks)
        self.assertEqual(retained.resolving_milestone_refs[0].sequence_id, "s1")
        self.assertEqual(retained.blocked_milestone_refs[0].sequence_id, "s2")
        self.assertEqual(retained.closure_criteria_refs, ["outside_check"])
        self.assertEqual([s.sequence_id for s in context.sequences], ["s1"])
        self.assertEqual(context.source.upstream_triage, report.input.upstream_triage)
        self.assertEqual(context.source.triage_context_ref, report.context_ref)
        retained.blocked_milestone_refs[0].sequence_id = "s1"
        with self.assertRaisesRegex(ValueError, "blocked_milestone_refs"):
            validate_reproduction_context_projection(context, report=report, report_ref=self.report_ref, sequence_ids=["s1"])

    def test_source_check_cannot_bind_another_triage_report(self):
        report, reference = self.multipaper_report()
        context = project_reproduction_context(report, report_ref=reference, sequence_ids=["s1"], **self.projection_scope(report))
        context.issues[0].source_checks[0].report_id = "another-repo-triage"
        with self.assertRaisesRegex(ValueError, "upstream triage report"):
            validate_context(context)

    def test_same_local_ids_do_not_allow_repository_or_version_swaps(self):
        for field, value in [("source_id", "github:another-repository"), ("commit_sha", "b" * 40),
                             ("snapshot_ref", "/another/snapshot"), ("plan_id", "another-plan")]:
            with self.subTest(field=field):
                context = self.context.model_copy(deep=True)
                setattr(context.source, field, value)
                with self.assertRaisesRegex(ValueError, "projection.source." + field):
                    validate_reproduction_context_projection(context, report=self.report,
                                                             report_ref=self.report_ref, sequence_ids=["s1"])

    def test_equal_ids_in_different_definition_collections_stay_distinct(self):
        report = self.report.model_copy(deep=True)
        assert report.analysis is not None
        report.analysis.plan.targets[0].target_id = "output"
        report.analysis.plan.sequences[0].target_refs = ["output"]
        context = project_reproduction_context(report, report_ref=self.report_ref, sequence_ids=["s1"], **self.projection_scope(report))
        self.assertEqual(context.targets[0].target_id, "output")
        self.assertIn("output", [a.artifact_id for a in context.artifacts])
        self.assertEqual(context.targets[0].objective, report.analysis.plan.targets[0].objective)

    def test_saved_context_is_rechecked_against_immutable_stage4_report(self):
        self.context.sequences[0].milestones[0].operation = "A different method with valid IDs."
        self.context_ref = self.docs.put("tampered-but-saved-context", self.context)
        self.fixed["context_ref"] = self.context_ref.model_dump(mode="json")
        self.fixed_ref = self.docs.put("tampered-fixed", self.fixed)
        with self.assertRaisesRegex(ValueError, "operation"):
            self.history()


if __name__ == "__main__":
    unittest.main(verbosity=2)