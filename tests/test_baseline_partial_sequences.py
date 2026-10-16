"""R02: partial results and referenced cross-attempt sequence summaries."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, evidence, model
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.finalisation import validate_finalisation_catalog


class BaselinePartialSequenceTests(unittest.TestCase):
    def setUp(self):
        self.fixture = WorkflowFixture(self, count=2)

    def check_attempt(self, result, selected=("s",), *, materials=True):
        f = self.fixture
        _, context, build, history = f.inputs()
        check = validation.make_reproduction_output_check(
            context, sequence_ids=selected, reference_criteria_refs=f.fixed["reference_criteria_refs"],
            env_build_result=build, history=history,
            read_document=f.reader if materials else None,
            workspaces={"ws": model("workspace_ref", f.ws)} if materials else None)
        check(model("baseline_reproduction_attempt_result", result))

    def merged_attempt(self):
        f = self.fixture
        old = f.attempt("s")
        old["milestone_executions"][0].update(execution_status="completed", attempt_index=1)
        record = f.retain(old)
        result = f.attempt("t")
        execution = deepcopy(old["milestone_executions"][0])
        execution.update(execution_id="old-s", execution_status="reused", attempt_index=None,
                         reused_from=[dict(document_ref=record["result_ref"], pointer="/milestone_executions/0")],
                         summary="Summarized earlier work; wording need not match")
        summary = deepcopy(old["sequences"][0])
        summary["selected_execution_ids"] = ["old-s"]
        result["milestone_executions"].append(execution)
        result["sequences"].append(summary)
        return result, record

    def final_result(self, sequences=("s",)):
        f = self.fixture
        result = f.attempt()
        for key in ("stage_input_id", "attempt_id", "attempt_index", "plan_progress"):
            result.pop(key)
        result.update(input_id="stage-input", attempt_index_ref=f.save([]), source_attempt_refs=[],
                      plan_completion=None, provenance=[], milestone_executions=[], sequences=[])
        for seq in sequences:
            summary = deepcopy(f.attempt(seq)["sequences"][0])
            summary["selected_execution_ids"] = []
            for key in ("completion", "reproduction"):
                summary[key]["unmet_requirements"] = summary[key].pop("pending_checks")
            index = len(result["sequences"])
            result["sequences"].append(summary)
            result["provenance"].append(dict(result_pointer=f"/sequences/{index}",
                sources=[dict(document_ref=f.fixed["context_ref"], pointer=f"/sequences/{0 if seq == 's' else 1}")],
                transformation="Partial terminal summary"))
        return result

    def check_final(self, result, selected=("s", "t"), records=()):
        f = self.fixture
        _, context, build, _ = f.inputs()
        check = validation.make_finalisation_output_check(
            context, sequence_ids=selected, reference_criteria_refs=f.fixed["reference_criteria_refs"],
            attempt_records=records, env_build_result=build, read_document=f.reader,
            workspaces={"ws": model("workspace_ref", f.ws)},
            output_check=lambda value: validate_finalisation_catalog(value,
                record_catalog={"directory_artifact_ids": []}, read_document=f.reader))
        check(model("baseline_reproduction_result", result))

    def test_partial_attempt(self):
        self.check_attempt(self.fixture.attempt(), selected=("s", "t"))

    def test_empty_first_attempt_without_history_sources(self):
        result = self.fixture.attempt()
        result.update(sequences=[], milestone_executions=[])
        self.check_attempt(result)

    def test_empty_attempt_can_be_loaded_from_history(self):
        result = self.fixture.attempt()
        result.update(sequences=[], milestone_executions=[])
        self.fixture.retain(result)
        self.fixture.gate()
        self.fixture.gate(documents=True)

    def test_merge_other_sequence_with_nonidentical_summary(self):
        result, _ = self.merged_attempt()
        self.check_attempt(result, selected=("t",))

    def test_historical_change_in_other_sequence_repo(self):
        result, record = self.merged_attempt()
        change = dict(change_id="old-change", kind="implementation", execution_id="old-s",
            workspace_id="ws", repo_id="b", description="Earlier change", affected_paths=["repos/b/fix.py"],
            patch_ref=None, method_impact="unknown", impact_reason="Recorded earlier", evidence=[evidence("change")])
        result["changes"] = [change]
        self.check_attempt(result, selected=("t",))

    def test_new_change_in_unselected_repo_still_fails(self):
        result, _ = self.merged_attempt()
        result["changes"] = [dict(change_id="new-change", kind="implementation", execution_id=None,
            workspace_id="ws", repo_id="b", description="New change", affected_paths=["repos/b/fix.py"],
            patch_ref=None, method_impact="unknown", impact_reason="New work", evidence=[evidence("change")])]
        with self.assertRaisesRegex(ValueError, "change targets an unselected repo"):
            self.check_attempt(result, selected=("t",))

    def test_historical_checker_for_other_sequence(self):
        result, record = self.merged_attempt()
        result["artifacts"] = [dict(instance_id="checker", artifact_id=None, content_kind="file",
            content_ref=self.fixture.save(b"checker"), repository_ids=["b"], captured_state_ref=None,
            source_record_ref=dict(document_ref=record["result_ref"], pointer="/milestone_executions/0"),
            description="Earlier checker")]
        result["checkers"] = [dict(checker_artifact_instance_id="checker", sequence_ids=["s"], criterion_ids=[], checks=[])]
        self.check_attempt(result, selected=("t",))

    def test_independent_historical_evaluation_in_other_repo(self):
        result, record = self.merged_attempt()
        self.fixture.context["acceptance_criteria"] = [dict(
            criterion_id="old-check", role="precondition", observable="Saved check",
            expected=dict(description="Expected property", determination="specified"),
            comparison=dict(kind="property", rule="Inspect property"), verification_method="Inspect saved evidence")]
        result["criterion_evaluations"] = [dict(evaluation_id="old-evaluation", criterion_id="old-check",
            effective_spec_ref=None, specification_reason=None, artifact_instance_ids=[], repository_ids=["b"],
            checked_state_ref=None, execution_ids=[], observation=None,
            result=dict(status="unknown", scope="fixture", reason="Partial evidence", evidence=[], pending_checks=["Inspect"]),
            execution_log_ref=None, reused_from=dict(document_ref=record["result_ref"], pointer="/sequences/0"))]
        self.check_attempt(result, selected=("t",))

    def test_missing_history_document_fails(self):
        result, record = self.merged_attempt()
        del self.fixture.documents[record["result_ref"]["ref"]]
        with self.assertRaises(KeyError):
            self.check_attempt(result, selected=("t",))

    def test_blank_history_document_fails(self):
        result, _ = self.merged_attempt()
        result["milestone_executions"][1]["reused_from"][0]["document_ref"] = self.fixture.save(b"  \n")
        with self.assertRaisesRegex(ValueError, "document.empty"):
            self.check_attempt(result, selected=("t",))

    def test_missing_or_empty_history_pointer_fails(self):
        for body, pointer in (({"record": {}}, "/record"), ({"record": 1}, "/missing")):
            with self.subTest(pointer=pointer):
                f = WorkflowFixture(self, count=2)
                result = f.attempt("t")
                result["milestone_executions"][0].update(execution_status="reused",
                    reused_from=[dict(document_ref=f.save(body), pointer=pointer)])
                original = self.fixture
                self.fixture = f
                try:
                    with self.assertRaises(ValueError):
                        self.check_attempt(result, selected=("t",))
                finally:
                    self.fixture = original

    def test_unknown_sequence_is_a_validation_error(self):
        result = self.fixture.attempt()
        result["sequences"][0].update(sequence_id="missing", selected_execution_ids=[])
        result["milestone_executions"] = []
        with self.assertRaisesRegex(ValueError, "sequences.sequence_id: unknown references"):
            self.check_attempt(result)

    def test_frozen_reference_criteria_still_checked(self):
        result, _ = self.merged_attempt()
        result["sequences"][1]["reference_criteria_refs"] = ["changed"]
        with self.assertRaisesRegex(ValueError, "changed the frozen reference scope"):
            self.check_attempt(result, selected=("t",))

    def test_missing_fixed_mapping_is_a_validation_error(self):
        result, _ = self.merged_attempt()
        del self.fixture.fixed["reference_criteria_refs"]["s"]
        with self.assertRaisesRegex(ValueError, "fixed mapping is incomplete"):
            self.check_attempt(result, selected=("t",))

    def test_partial_finalisation(self):
        self.check_final(self.final_result())

    def test_finalisation_before_any_attempt(self):
        self.check_final(self.final_result(sequences=()))

    def test_finalisation_merges_two_attempt_sources(self):
        f = self.fixture
        records = [f.retain(f.attempt("s")), f.retain(f.attempt("t"))]
        result = self.final_result(sequences=("s", "t"))
        result["attempt_index_ref"] = f.history["history_index_ref"]
        result["source_attempt_refs"] = [record["result_ref"] for record in records]
        for index, mapping in enumerate(result["provenance"]):
            mapping["sources"] = [dict(document_ref=records[index]["result_ref"], pointer="/sequences/0")]
        self.check_final(result, selected=("t",), records=records)

    def test_finalisation_blank_source_fails(self):
        result = self.final_result()
        result["source_attempt_refs"] = [self.fixture.save(b"\n")]
        with self.assertRaisesRegex(ValueError, "document.empty"):
            self.check_final(result)

    def test_finalisation_can_report_material_from_other_sequence_repo(self):
        result = self.final_result()
        artifact = dict(instance_id="old-material", artifact_id=None, content_kind="file",
            content_ref=self.fixture.save(b"saved bytes"), repository_ids=["b"], captured_state_ref=None,
            source_record_ref=None, description="Material adopted from an earlier attempt")
        result["artifacts"] = [artifact]
        source = self.fixture.save({"artifacts": [artifact]})
        result["provenance"].append(dict(result_pointer="/artifacts/0",
            sources=[dict(document_ref=source, pointer="/artifacts/0")], transformation="Adopt earlier material"))
        self.check_final(result, selected=("t",))


if __name__ == "__main__":
    unittest.main()
