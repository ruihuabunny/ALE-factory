"""R03: criterion selection and saved definitions may evolve across attempts."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, evidence, model
from src.contracts.models.reproducibility_analysis.acceptance import AcceptanceCriterion
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.finalisation import validate_finalisation_catalog


class BaselineEvolvingCriteriaTests(unittest.TestCase):
    def setUp(self):
        self.fixture = WorkflowFixture(self, count=1)
        f = self.fixture
        originals = [self.spec(key) for key in ("old1", "old2", "other")]
        f.report.analysis.plan.acceptance_criteria = [AcceptanceCriterion.model_validate(item) for item in originals]
        f.context["acceptance_criteria"] = originals
        f.context["source"]["report_ref"] = f.save(f.report.model_dump(mode="json"))
        f.fixed["reference_criteria_refs"]["s"] = ["old1", "old2"]
        f.fixed["context_ref"] = f.save(f.context)
        f.history["context_ref"] = f.fixed["context_ref"]
        f.history["stage_input_ref"] = f.save(f.fixed)

    def spec(self, identifier, description="Original expected property"):
        return AcceptanceCriterion.model_validate(dict(
            criterion_id=identifier, role="precondition", observable="Observed property",
            expected=dict(description=description, determination="specified"),
            comparison=dict(kind="property", rule="Inspect property"),
            verification_method="Read the saved observation")).model_dump(mode="json")

    def evaluation(self, identifier, *, specification=None, passed=False):
        return dict(evaluation_id="eval-" + identifier, criterion_id=identifier,
            effective_spec_ref=None if specification is None else self.fixture.save(specification),
            specification_reason=None if specification is None else "Corrected the earlier criterion",
            artifact_instance_ids=[], repository_ids=["a"], checked_state_ref=None, execution_ids=[],
            observation=(dict(description="Observed property", scalar_value=True, unit=None, data_ref=None) if passed else None),
            result=dict(status="pass" if passed else "unknown", scope="fixture", reason="Actual assessment",
                evidence=[evidence("check")] if passed else [], pending_checks=[] if passed else ["Inspect"]),
            execution_log_ref=None, reused_from=None)

    def revised_result(self, identifier="new", *, passed=False):
        result = self.fixture.attempt()
        result["criterion_evaluations"] = [self.evaluation(identifier, specification=self.spec(identifier), passed=passed)]
        summary = result["sequences"][0]
        summary.update(reference_criteria_refs=[identifier], evaluation_ids=["eval-" + identifier])
        if passed:
            summary["reproduction"].update(status="pass", reason="Checked this version",
                                          evidence=[evidence("reproduction")], pending_checks=[])
        return result

    def check(self, result):
        self.fixture.check(result, materials=True)

    def target(self, reference, identifier):
        return dict(work_id="recheck", action="verify", status="open", sources=[reference],
            milestone_refs=[], artifact_binding_ids=[], requested_work="Check the revised criterion",
            recheck_criteria_refs=[identifier], completion_requirement="Record the observation")

    def test_order_addition_removal_and_replacement(self):
        for selection in (["old2", "old1"], ["old1"], ["old1", "old2", "other"], ["other"], []):
            with self.subTest(selection=selection):
                result = self.fixture.attempt()
                result["sequences"][0]["reference_criteria_refs"] = selection
                self.check(result)

    def test_new_criterion_with_saved_definition(self):
        self.check(self.revised_result())

    def test_revised_definition_can_keep_original_id(self):
        result = self.revised_result("old1")
        result["criterion_evaluations"][0]["effective_spec_ref"] = self.fixture.save(
            self.spec("old1", "Corrected expected property"))
        self.check(result)

    def test_new_criterion_can_pass_with_its_own_evaluation(self):
        self.check(self.revised_result(passed=True))

    def test_unknown_criterion_without_definition_fails(self):
        result = self.fixture.attempt()
        result["sequences"][0]["reference_criteria_refs"] = ["missing"]
        with self.assertRaisesRegex(ValueError, "unknown references"):
            self.check(result)

    def test_new_evaluation_without_specification_fails(self):
        result = self.revised_result()
        result["criterion_evaluations"][0].update(effective_spec_ref=None, specification_reason=None)
        with self.assertRaisesRegex(ValueError, "criterion_id: unknown references"):
            self.check(result)

    def test_missing_definition_document_fails(self):
        result = self.revised_result()
        reference = result["criterion_evaluations"][0]["effective_spec_ref"]
        del self.fixture.documents[reference["ref"]]
        with self.assertRaises(KeyError):
            self.check(result)

    def test_blank_or_empty_definition_fails(self):
        for definition in (b" \n", {}):
            with self.subTest(definition=definition):
                result = self.revised_result()
                result["criterion_evaluations"][0]["effective_spec_ref"] = self.fixture.save(definition)
                with self.assertRaises(ValueError):
                    self.check(result)

    def test_definition_id_must_resolve_the_evaluation(self):
        result = self.revised_result()
        result["criterion_evaluations"][0]["effective_spec_ref"] = self.fixture.save(self.spec("different"))
        with self.assertRaisesRegex(ValueError, "does not match the evaluation"):
            self.check(result)

    def test_pending_definition_does_not_pass(self):
        result = self.revised_result(passed=True)
        definition = self.spec("new")
        definition["expected"]["determination"] = "pending"
        result["criterion_evaluations"][0]["effective_spec_ref"] = self.fixture.save(definition)
        with self.assertRaisesRegex(ValueError, "still-pending effective specification"):
            self.check(result)

    def test_old_pass_does_not_satisfy_replacement_criterion(self):
        result = self.revised_result()
        result["criterion_evaluations"].append(self.evaluation("old1", passed=True))
        summary = result["sequences"][0]
        summary["evaluation_ids"] = ["eval-old1"]
        summary["reproduction"].update(status="pass", evidence=[evidence("old-pass")], pending_checks=[])
        with self.assertRaisesRegex(ValueError, "criterion 'new' is absent"):
            self.check(result)

    def test_checker_can_reference_new_criterion(self):
        result = self.revised_result()
        result["artifacts"] = [dict(instance_id="checker", artifact_id=None, content_kind="file",
            content_ref=self.fixture.save(b"checker"), repository_ids=["a"], captured_state_ref=None,
            source_record_ref=None, description="Checker for revised criterion")]
        result["checkers"] = [dict(checker_artifact_instance_id="checker", sequence_ids=["s"],
                                  criterion_ids=["new"], checks=[])]
        self.check(result)

    def test_two_attempt_versions_reload_without_rewriting_history(self):
        f = self.fixture
        first = f.retain(self.revised_result("version-one"))
        original = f.documents[first["result_ref"]["ref"]]
        f.retain(self.revised_result("version-two"))
        f.gate(documents=True)
        self.assertEqual(f.documents[first["result_ref"]["ref"]], original)

    def test_repair_target_resolves_spec_from_saved_attempt_without_inline_copy(self):
        f = self.fixture
        record = f.retain(self.revised_result())
        source = dict(document_ref=record["result_ref"], pointer="/criterion_evaluations/0")
        f.history["latest_result"] = None
        f.history["repair_targets"] = [self.target(source, "new")]
        f.gate(documents=True)

    def test_repair_target_resolves_resume_spec_source(self):
        f = self.fixture
        reference = dict(document_ref=f.save(self.evaluation("new", specification=self.spec("new"))), pointer="")
        f.history["resume"]["effective_spec_sources"] = [reference]
        f.history["repair_targets"] = [self.target(reference, "new")]
        f.gate(documents=True)

    def test_repair_target_without_definition_fails(self):
        f = self.fixture
        reference = dict(document_ref=f.save({"note": "A task without a definition"}), pointer="")
        f.history["repair_targets"] = [self.target(reference, "missing")]
        with self.assertRaisesRegex(ValueError, "recheck_criteria_refs: unknown references"):
            f.gate(documents=True)

    def test_repair_target_can_reference_definition_directly(self):
        f = self.fixture
        reference = dict(document_ref=f.save({"criterion": self.spec("new")}), pointer="/criterion")
        f.history["repair_targets"] = [self.target(reference, "new")]
        f.gate(documents=True)

    def test_history_rejects_missing_spec_document(self):
        f = self.fixture
        result = self.revised_result()
        f.retain(result)
        del f.documents[result["criterion_evaluations"][0]["effective_spec_ref"]["ref"]]
        with self.assertRaises(KeyError):
            f.gate(documents=True)

    def test_finalisation_can_adopt_replacement_criterion(self):
        f = self.fixture
        attempt = self.revised_result()
        record = f.retain(attempt)
        result = deepcopy(attempt)
        for key in ("stage_input_id", "attempt_id", "attempt_index", "plan_progress"):
            result.pop(key)
        result.update(input_id="stage-input", attempt_index_ref=f.history["history_index_ref"],
                      source_attempt_refs=[record["result_ref"]], plan_completion=None, provenance=[])
        for summary in result["sequences"]:
            for key in ("reproduction", "completion"):
                summary[key]["unmet_requirements"] = summary[key].pop("pending_checks")
        for field in ("milestone_executions", "criterion_evaluations", "sequences"):
            for index in range(len(result[field])):
                pointer = f"/{field}/{index}"
                result["provenance"].append(dict(result_pointer=pointer,
                    sources=[dict(document_ref=record["result_ref"], pointer=pointer)], transformation="Adopt revised result"))
        _, context, build, _ = f.inputs()
        check = validation.make_finalisation_output_check(context, sequence_ids=["s"],
            reference_criteria_refs=f.fixed["reference_criteria_refs"], attempt_records=[record],
            env_build_result=build, read_document=f.reader, workspaces={"ws": model("workspace_ref", f.ws)},
            output_check=lambda value: validate_finalisation_catalog(value,
                record_catalog={"directory_artifact_ids": []}, read_document=f.reader))
        check(model("baseline_reproduction_result", result))


if __name__ == "__main__":
    unittest.main()
