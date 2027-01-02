"""P07/P08: incremental inspection use and reference-based scope bindings."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, EnvBuildIssue, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, EnvInspectionIssue
from src.contracts.models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import validate_build_context


class EnvironmentReferenceBindingTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.inspection = model("env_inspection_result", self.f.inspection["inspections"][0]["result"])
        self.build = model("env_build_result", self.f.build["builds"][0]["result"])

    def test_build_can_omit_untouched_inspection_issues(self):
        self.inspection.issues = [EnvInspectionIssue(issue_id=key, kind="missing_declaration", description="Dependency unresolved",
            impact="Not tested", source_ids=[], requirement_ids=[], required_follow_up="Check dependency", evidence=[])
            for key in ("i1", "i2")]
        before = self.inspection.model_dump_json()
        check = validation.make_build_output_check(self.inspection, read_document=self.f.reader)
        check(self.build)
        self.build.issues = [EnvBuildIssue(issue_id="build-i1", inspection_issue_ids=["i1"], status="deferred",
            description="Dependency remains unresolved", check_ids=[], disposition="Retry installation",
            next_stage="baseline", evidence=[])]
        check(self.build)
        self.assertEqual(self.inspection.model_dump_json(), before)
        self.build.issues[0].inspection_issue_ids = ["missing"]
        with self.assertRaisesRegex(ValueError, "unknown references"):
            check(self.build)

    def test_inspection_echo_allows_reworded_partial_or_reordered_scope(self):
        gate = validation.make_output_validator(EnvInspectionResult,
            {"input_id": self.inspection.input_id, "scope": self.inspection.scope.model_dump(mode="json")})
        for sequences in (["t", "s"], ["s"], []):
            with self.subTest(sequences=sequences):
                candidate = self.inspection.model_copy(deep=True)
                candidate.scope.inspection_scope = "Only the relevant dependency declarations"
                candidate.scope.sequence_ids = sequences
                self.assertEqual(gate(candidate.model_dump_json()).scope.sequence_ids, sequences)

    def test_build_echo_and_context_allow_reworded_subset_scope(self):
        expected = {"scope": self.inspection.scope.model_dump(mode="json"),
                    "workspace": self.build.workspace.model_dump(mode="json"),
                    "inspection_ref": self.build.inspection_ref.model_dump(mode="json")}
        self.build.scope.inspection_scope = "Runtime dependencies for s"
        self.build.scope.sequence_ids = ["s"]
        self.build.readiness = self.build.readiness[:1]
        self.build.workspace.repositories.reverse()
        self.build.inspection_ref = DocumentRef.model_validate(self.f.save({"inspection_status": "partial"}))
        gate = validation.make_output_validator(EnvBuildResult, expected,
            output_check=validation.make_build_output_check(self.inspection, read_document=self.f.reader))
        gate(self.build.model_dump_json())
        for identifier in ("missing", " "):
            self.build.scope.sequence_ids = [identifier]
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                gate(self.build.model_dump_json())

    def test_scope_still_resolves_the_declared_repo(self):
        self.build.scope.source_id = "other-source"
        validate_build_context(self.build, self.inspection)
        self.build.scope.repo_id = "unknown"
        with self.assertRaisesRegex(ValueError, "unknown repository reference"):
            validate_build_context(self.build, self.inspection)

    def test_scope_reference_can_resolve_a_context_sequence_outside_the_copied_scope(self):
        self.inspection.scope.sequence_ids = ["s"]
        request = dict(input_id="inspect", id_namespace="inspect", scope=self.inspection.scope,
                       reproduction_context=self.f.context)
        saved, bindings = validation.prepare_inspection_call(request)
        prompt, expected = validation.prepare_inspection_call(saved, for_prompt=True)
        self.assertEqual(expected, bindings)
        self.assertEqual(saved["reproduction_context"], self.f.context)
        self.assertNotIn("source", prompt["reproduction_context"])
        inspected = self.inspection.model_copy(deep=True)
        inspected.input_id = "inspect"
        inspected.scope.sequence_ids = ["t"]
        validation.make_output_validator(EnvInspectionResult, expected)(inspected.model_dump_json())
        request = dict(input_id=self.build.input_id, build_id=self.build.build_id,
            inspection_ref=self.build.inspection_ref, workspace=self.build.workspace,
            input_state_ref=self.build.input_state_ref, id_namespace="build", reproduction_context=self.f.context)
        saved, _, bindings = validation.prepare_build_call(self.inspection, request)
        prompt, _, expected = validation.prepare_build_call(self.inspection, saved, for_prompt=True)
        self.assertEqual(expected, bindings)
        self.assertEqual(saved["reproduction_context"], self.f.context)
        self.assertNotIn("source", prompt["reproduction_context"])
        self.build.scope.sequence_ids = ["t"]
        self.build.readiness = self.build.readiness[1:]
        gate = validation.make_output_validator(EnvBuildResult, expected,
            output_check=validation.make_build_output_check(self.inspection,
                sequence_ids=expected["scope"]["sequence_ids"], read_document=self.f.reader))
        gate(self.build.model_dump_json())

    def test_preparation_issues_follow_scoped_milestone_links(self):
        context = deepcopy(self.f.context)
        context["sequences"][1]["milestones"][0]["kind"] = "verify"
        issue = dict(source_checks=[], category="evidence_gap", action="verify",
                     handling_reason="Verify before running", owner_stage="baseline",
                     disposition="open", analysis_check=None, affected_target_refs=[],
                     resolving_milestone_refs=[], blocked_milestone_refs=[], closure_criteria_refs=[],
                     required_evidence=[], evidence_refs=[])
        prepare = dict(sequence_id="s", milestone_id="m")
        verify = dict(sequence_id="t", milestone_id="m")
        context["issues"] = [
            dict(issue, issue_id="abi", finding="Check ABI", resolving_milestone_refs=[prepare]),
            dict(issue, issue_id="sdk", finding="Missing SDK", blocked_milestone_refs=[prepare]),
            dict(issue, issue_id="other", finding="Verify results", resolving_milestone_refs=[verify]),
            dict(issue, issue_id="skip", finding="Excluded", disposition="out_of_scope",
                 resolving_milestone_refs=[prepare]),
        ]
        task, _ = validation.prepare_inspection_call(dict(input_id="inspect", id_namespace="inspect",
            scope=self.inspection.scope, reproduction_context=context), for_prompt=True)
        self.assertEqual(task["reproduction_context"]["preparation_issues"], [
            dict(issue_id="abi", finding="Check ABI"), dict(issue_id="sdk", finding="Missing SDK")])

    def test_workflow_selection_order_and_inspection_location_may_differ(self):
        inspection = model("workflow_env_inspection_result", self.f.inspection)
        build = model("workflow_env_build_result", self.f.build)
        expected = {field: deepcopy(self.f.build[field]) for field in
                    ("workflow", "sequence_ids", "repositories", "sequence_repository_bindings", "inspection_ref")}
        build.sequence_ids.reverse()
        build.repositories.reverse()
        build.sequence_repository_bindings.reverse()
        for row in build.sequence_repository_bindings:
            row.repositories.reverse()
        build.inspection_ref = DocumentRef.model_validate(self.f.save({"inspection_status": "blocked"}))
        build.builds[0].result.inspection_ref = DocumentRef.model_validate(self.f.save({"inspection_status": "partial"}))
        gate = validation.make_output_validator(WorkflowEnvBuildResult, expected,
            output_check=validation.make_workflow_build_output_check(inspection,
                inspection_ref=DocumentRef.model_validate(self.f.build["inspection_ref"]), read_document=self.f.reader))
        gate(build.model_dump_json())
        validation.validate_workflow_environment_documents(build, read_document=self.f.reader)

    def test_saved_report_refs_only_require_existing_nonempty_bytes(self):
        for kind, data in (("workflow_env_inspection_result", self.f.inspection),
                           ("workflow_env_build_result", self.f.build)):
            result = model(kind, data)
            refs = ([row.inspection_ref for row in result.inspections] if kind == "workflow_env_inspection_result"
                    else [result.inspection_ref, *[row.build_ref for row in result.builds],
                          *[row.result.inspection_ref for row in result.builds]])
            for reference in refs:
                self.f.documents[reference.ref] = b'{"retained":"inspection/build observation"}'
            validation.validate_workflow_environment_documents(result, read_document=self.f.reader)
            for reference in refs:
                content = self.f.documents[reference.ref]
                self.f.documents[reference.ref] = b" \n\t"
                with self.subTest(kind=kind, ref=reference.ref), self.assertRaisesRegex(ValueError, "document.empty"):
                    validation.validate_workflow_environment_documents(result, read_document=self.f.reader)
                self.f.documents[reference.ref] = content

    def test_build_output_requires_its_inspection_reference_to_resolve(self):
        check = validation.make_build_output_check(self.inspection, read_document=self.f.reader)
        reference = self.build.inspection_ref
        self.f.documents.pop(reference.ref)
        with self.assertRaises(KeyError):
            check(self.build)
        self.f.documents[reference.ref] = b"\n"
        with self.assertRaisesRegex(ValueError, "document.empty"):
            check(self.build)

    def test_worker_and_router_selection_order_is_not_a_binding(self):
        task = self.f.request()
        task.update(sequence_ids=["t", "s"], routing_request_id="route",
                    history_context_ref=self.f.save(self.f.history))
        decision = BaselineReproductionRoutingDecision.model_validate(dict(
            stage_input_id=self.f.fixed["stage_input_id"], reproduction_id=self.f.fixed["reproduction_id"],
            request_id="route", context_ref=self.f.fixed["context_ref"], history_context_ref=task["history_context_ref"],
            action="reproduce_sequence", sequence_ids=["s", "t"], milestone_refs=[], work_ids=[],
            instructions=["Inspect the retained sequences"], expected_progress="Record observations",
            reason="Existing sequences", stop_reason=None))
        validation.prepare_worker_call("reproduce_sequence", *self.f.inputs(), task, decision)
        decision.sequence_ids = ["missing"]
        with self.assertRaisesRegex(ValueError, "sequence reference"):
            validation.prepare_worker_call("reproduce_sequence", *self.f.inputs(), task, decision)


if __name__ == "__main__":
    unittest.main()
