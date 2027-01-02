"""R04: partial observations are not a replacement for the fixed repo catalog."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionAttemptRecord
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.baseline_results import validate_attempt_observations
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import (
    validate_attempt_output_state_binding, validate_attempt_runtime_binding, validate_result_semantics,
)
from src.contracts.validation.env_building_and_baseline_reproduction.semantics import validate_output_bindings


class PartialRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=3)

    def attempt_model(self, result):
        return model("baseline_reproduction_attempt_result", result)

    def final_result(self):
        value = self.f.attempt()
        for key in ("stage_input_id", "attempt_id", "attempt_index", "plan_progress"):
            value.pop(key)
        value.update(input_id="stage-input", attempt_index_ref=self.f.history["history_index_ref"],
            source_attempt_refs=[], plan_completion=None, provenance=[], milestone_executions=[], sequences=[])
        return value

    def check_final(self, result, records=()):
        _, context, build, _ = self.f.inputs()
        validation.make_finalisation_output_check(context, sequence_ids=["s", "t"],
            reference_criteria_refs=self.f.fixed["reference_criteria_refs"], attempt_records=records,
            env_build_result=build, read_document=self.f.reader,
            workspaces={"ws": model("workspace_ref", self.f.ws)})(model("baseline_reproduction_result", result))

    def test_partial_attempt_can_reference_unreported_repo(self):
        result = self.f.attempt()
        result["repository_states"] = result["repository_states"][1:2]
        self.f.check(result, materials=True)

    def test_empty_attempt_observations(self):
        result = self.f.attempt()
        result["repository_states"] = []
        self.f.check(result, materials=True)

    def test_empty_observations_without_workspace(self):
        result = self.f.attempt()
        result.update(repository_states=[], workspace=None, input_state_ref=None, output_state_ref=None)
        validate_result_semantics(self.attempt_model(result))

    def test_partial_and_empty_resume_allow_next_full_attempt(self):
        for count in (1, 0):
            with self.subTest(count=count):
                self.f.history["resume"]["repository_resumes"] = self.f.resume(self.f.initial)["repository_resumes"][:count]
                self.f.gate(documents=True)
                self.f.check(self.f.attempt(), materials=True)

    def test_partial_predecessor_does_not_imply_environment_change(self):
        result = self.f.attempt()
        result["repository_states"] = result["repository_states"][:1]
        self.f.retain(result)
        self.f.gate(documents=True)  # Full resume, no preparation log.

    def test_partial_result_and_full_runtime_record(self):
        actual = self.f.attempt()
        result = deepcopy(actual)
        result["repository_states"] = []
        self.f.retain(result, runtime_result=actual)
        self.f.gate(documents=True)

    def test_full_result_and_partial_runtime_record(self):
        result = self.f.attempt()
        actual = deepcopy(result)
        actual["repository_states"] = actual["repository_states"][:1]
        self.f.retain(result, runtime_result=actual)
        self.f.gate(documents=True)

    def test_compact_history_can_omit_index_observations(self):
        self.f.retain()
        self.f.history["latest"]["repository_states"] = []
        self.f.gate(documents=True)

    def test_compact_history_still_rejects_call_identity_conflict(self):
        self.f.retain()
        self.f.history["latest"].update(repository_states=[], execution_status="failed")
        with self.assertRaises(ValueError):
            self.f.gate(documents=True)

    def test_duplicate_repo_still_fails(self):
        result = self.f.attempt()
        result["repository_states"] = [result["repository_states"][0]] * 2
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.f.check(result)

    def test_unknown_repo_still_fails(self):
        result = self.f.attempt()
        result["repository_states"] = result["repository_states"][:1]
        result["repository_states"][0]["repository"]["repo_id"] = "unknown"
        with self.assertRaisesRegex(ValueError, "unknown repository"):
            self.f.check(result)

    def test_unreported_repo_does_not_allow_unknown_execution_reference(self):
        result = self.f.attempt()
        result["repository_states"] = []
        result["milestone_executions"][0]["repository_ids"] = ["unknown"]
        with self.assertRaisesRegex(ValueError, "unknown repository"):
            self.f.check(result)

    def test_copied_commit_is_allowed_but_a_swapped_repo_selector_is_rejected(self):
        result = self.f.attempt()
        result["repository_states"] = result["repository_states"][:1]
        result["repository_states"][0]["repository"]["commit_sha"] = "d" * 40
        self.f.check(result)
        result = self.f.attempt()
        result["repository_states"] = result["repository_states"][:1]
        result["repository_states"][0]["output_state_ref"]["repo_id"] = "b"
        with self.assertRaises(ValueError):
            self.f.check(result)

    def test_initial_null_environment_needs_no_gap_but_missing_state_does(self):
        result = self.f.attempt()
        result["repository_states"] = result["repository_states"][:1]
        result["repository_states"][0]["environment"] = None
        self.f.check(result)
        result["repository_states"][0]["input_state_ref"] = None
        with self.assertRaisesRegex(ValueError, "explicit preparation/capture gaps"):
            self.f.check(result)

    def test_observation_binding_ignores_state_environment_and_gap_copies(self):
        original = self.attempt_model(self.f.attempt())
        partial = original.model_copy(deep=True)
        partial.repository_states = partial.repository_states[:1]
        validate_attempt_observations(partial, repository_states=original.repository_states)
        partial.repository_states[0].environment.environment_id = "invented"
        partial.repository_states[0].input_state_ref = None
        partial.repository_states[0].output_state_ref = None
        partial.repository_states[0].capture_gaps = ["Observation recorded separately"]
        validate_attempt_observations(partial, repository_states=original.repository_states)
        partial.repository_states[0].repository.commit_sha = "d" * 40
        validate_attempt_observations(partial, repository_states=original.repository_states)
        partial.repository_states[0].repository.repo_id = "missing"
        with self.assertRaisesRegex(ValueError, "unknown repository"):
            validate_attempt_observations(partial, repository_states=original.repository_states)

    def test_runtime_binding_ignores_state_copies_but_keeps_call_identity(self):
        record = ReproductionAttemptRecord.model_validate(self.f.retain())
        result = self.attempt_model(self.f.history["latest_result"])
        result.repository_states = result.repository_states[:1]
        workspace = model("workspace_ref", self.f.ws)
        validate_attempt_runtime_binding(result, record, workspace=workspace)
        result.repository_states[0].environment.environment_id = "invented"
        result.input_state_ref = None
        result.output_state_ref = None
        result.repository_states[0].input_state_ref = None
        result.repository_states[0].output_state_ref = None
        result.repository_states[0].capture_gaps = ["Observation recorded separately"]
        validate_attempt_runtime_binding(result, record, workspace=workspace)
        result.attempt_id = "another-call"
        with self.assertRaisesRegex(ValueError, "runtime_binding.attempt_id"):
            validate_attempt_runtime_binding(result, record, workspace=workspace)

    def test_output_binding_allows_additional_stage_observations(self):
        for count in (0, 1):
            with self.subTest(count=count):
                result = self.f.attempt()
                result["repository_states"] = result["repository_states"][:count]
                assembled = self.attempt_model(result)
                result["output_state_ref"] = None
                for row in result["repository_states"]:
                    row["output_state_ref"] = None
                original = self.attempt_model(result)
                validate_attempt_output_state_binding(original, assembled)
                enriched = assembled.model_copy(deep=True)
                enriched.repository_states = self.attempt_model(self.f.attempt()).repository_states
                validate_attempt_output_state_binding(original, enriched)

    def test_partial_and_empty_final_result(self):
        for count in (1, 0):
            with self.subTest(count=count):
                result = self.final_result()
                full_rows = deepcopy(result["repository_states"])
                result["repository_states"] = result["repository_states"][:count]
                self.check_final(result)
                validate_output_bindings(model("baseline_reproduction_result", result), {"repository_states": full_rows})

    def test_finalisation_request_accepts_partial_and_empty_observations(self):
        for count in (1, 0):
            with self.subTest(count=count):
                value = self.f.attempt()
                request = {key: value[key] for key in ("workspace", "input_state_ref", "output_state_ref",
                    "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
                request["repository_states"] = request["repository_states"][:count]
                request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain observations"])
                validation.prepare_finalisation_call(*self.f.inputs(), request, [], {}, read_document=self.f.reader)

    def test_finalisation_can_report_repo_absent_from_first_attempt(self):
        result = self.f.attempt()
        result["repository_states"] = []
        record = ReproductionAttemptRecord.model_validate(self.f.retain(result))
        self.check_final(self.final_result(), records=[record])

    def test_finalisation_full_terminal_with_empty_resume_observations(self):
        value = self.f.attempt()
        self.f.history["resume"]["repository_resumes"] = []
        request = {key: value[key] for key in ("workspace", "input_state_ref", "output_state_ref",
            "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain observations"])
        validation.prepare_finalisation_call(*self.f.inputs(), request, [], {}, read_document=self.f.reader)

    def test_history_gate_accepts_different_saved_report_and_runtime_observations(self):
        actual = self.f.attempt()
        reported_input = self.f.state("report-input")
        reported_output = self.f.state("report-output")
        reported = self.f.attempt(after=reported_output)
        reported["input_state_ref"] = reported_input
        for row in reported["repository_states"]:
            row["input_state_ref"] = self.f.selector(row["repository"], reported_input)
            row["environment"]["environment_id"] += "-report"
            row["capture_gaps"] = ["Additional report observation"]
        self.f.retain(reported, runtime_result=actual)
        self.f.gate(documents=True)

    def test_history_index_binding_ignores_copied_state_fields(self):
        self.f.retain()
        copied_input = self.f.state("copied-input")
        record = self.f.history["latest"]
        record["input_state_ref"] = copied_input
        for row in record["repository_states"]:
            row["input_state_ref"] = self.f.selector(row["repository"], copied_input)
            row["capture_gaps"] = ["Additional observation"]
        self.f.gate(documents=True)

    def test_finalisation_does_not_compare_copied_state_and_environment_fields(self):
        result = self.final_result()
        expected = {key: deepcopy(result[key]) for key in ("input_state_ref", "output_state_ref", "repository_states")}
        result["input_state_ref"] = self.f.state("reported-start")
        result["output_state_ref"] = self.f.state("reported-end")
        for row in result["repository_states"]:
            row["input_state_ref"] = self.f.selector(row["repository"], result["input_state_ref"])
            row["output_state_ref"] = self.f.selector(row["repository"], result["output_state_ref"])
            row["environment"]["environment_id"] += "-report"
            row["capture_gaps"] = ["Additional terminal observation"]
        validate_output_bindings(model("baseline_reproduction_result", result), expected)
        self.check_final(result)
        request = {key: result[key] for key in ("workspace", "input_state_ref", "output_state_ref",
            "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain observations"])
        validation.prepare_finalisation_call(*self.f.inputs(), request, [], {}, read_document=self.f.reader)


if __name__ == "__main__":
    unittest.main()
