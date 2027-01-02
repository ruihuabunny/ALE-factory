"""R01 regressions: results may report a subset of planned milestones."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, evidence


class BaselinePartialMilestoneTests(unittest.TestCase):
    def setUp(self):
        self.fixture = WorkflowFixture(self, count=1)

    def add_milestone(self, identifier):
        sequence = self.fixture.context["sequences"][0]
        milestone = deepcopy(sequence["milestones"][0])
        milestone["milestone_id"] = identifier
        sequence["milestones"].append(milestone)
        return milestone

    def completed_result(self):
        result = self.fixture.attempt()
        result["milestone_executions"][0].update(
            execution_status="completed", attempt_index=1, summary="Executed")
        result["sequences"][0]["completion"] = dict(
            status="pass", scope="fixture", reason="Completed with evidence",
            evidence=[evidence("completion")], pending_checks=[])
        return result

    def consumer_result(self, *, include_producer=False, same_version=True):
        producer = self.add_milestone("producer")
        producer["expected_output_refs"] = ["data"]
        consumer = self.fixture.context["sequences"][0]["milestones"][0]
        consumer["depends_on"] = ["producer"]
        consumer["inputs"] = [dict(artifact_ref="data", producer_milestone_id="producer",
                                  description="Consume saved data", required_criteria_refs=[])]
        self.fixture.context["artifacts"] = [dict(
            artifact_id="data", kind="dataset", origin="milestone_output",
            description="Data", content_spec="Saved data bytes", format=None, source=None,
            intended_exposure="undecided", component_refs=[], evidence_refs=[])]
        result = self.completed_result()
        artifact = dict(instance_id="data-v1", artifact_id="data", content_kind="file",
                        content_ref=self.fixture.save(b"data-v1"), repository_ids=[],
                        captured_state_ref=None, source_record_ref=None, description="Saved input")
        result["artifacts"] = [artifact]
        result["milestone_executions"][0]["input_artifact_instance_ids"] = ["data-v1"]
        if include_producer:
            execution = deepcopy(result["milestone_executions"][0])
            execution.update(execution_id="producer-execution",
                             milestone_ref=dict(sequence_id="s", milestone_id="producer"),
                             input_artifact_instance_ids=[],
                             output_artifact_instance_ids=["data-v1" if same_version else "data-v2"])
            result["milestone_executions"].append(execution)
            result["sequences"][0]["selected_execution_ids"].append("producer-execution")
            if not same_version:
                other = deepcopy(artifact)
                other.update(instance_id="data-v2", content_ref=self.fixture.save(b"data-v2"))
                result["artifacts"].append(other)
        return result

    def test_partial_attempt_needs_no_placeholder(self):
        self.add_milestone("later")
        self.fixture.check(self.fixture.attempt())

    def test_empty_blocked_attempt_needs_no_placeholder(self):
        result = self.fixture.attempt()
        result["milestone_executions"] = []
        result["sequences"][0]["selected_execution_ids"] = []
        self.fixture.check(result)

    def test_partial_history_can_be_loaded_with_documents(self):
        result = self.fixture.attempt()
        result["milestone_executions"] = []
        result["sequences"][0]["selected_execution_ids"] = []
        self.fixture.retain(result)
        self.fixture.gate(documents=True)

    def test_completion_does_not_index_omitted_milestone(self):
        self.add_milestone("later")
        self.fixture.check(self.completed_result())

    def test_consumer_can_report_saved_input_without_producer_execution(self):
        self.fixture.check(self.consumer_result())

    def test_reported_producer_matching_version_still_passes(self):
        self.fixture.check(self.consumer_result(include_producer=True))

    def test_consumer_can_use_a_saved_version_distinct_from_new_production(self):
        result = self.consumer_result(include_producer=True, same_version=False)
        self.fixture.check(result, materials=True)
        self.assertEqual(result["milestone_executions"][0]["input_artifact_instance_ids"], ["data-v1"])
        self.assertEqual(result["milestone_executions"][1]["output_artifact_instance_ids"], ["data-v2"])
        self.fixture.documents[result["artifacts"][0]["content_ref"]["ref"]] = b""
        with self.assertRaisesRegex(ValueError, "empty"):
            self.fixture.check(result, materials=True)

    def test_partial_consumer_report_does_not_synthesize_input_bindings(self):
        result = self.consumer_result()
        result["milestone_executions"][0]["input_artifact_instance_ids"] = []
        self.fixture.check(result, materials=True)
        self.assertEqual(result["milestone_executions"][0]["input_artifact_instance_ids"], [])

    def test_unknown_milestone_still_fails(self):
        result = self.fixture.attempt()
        result["milestone_executions"][0]["milestone_ref"]["milestone_id"] = "unknown"
        with self.assertRaisesRegex(ValueError, "outside selected original milestones"):
            self.fixture.check(result)

    def test_full_coverage_still_passes(self):
        self.fixture.check(self.completed_result())


if __name__ == "__main__":
    unittest.main()
