"""R05: repo selectors resolve saved records independently of whole checkpoints."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


class IndependentRepoStateTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=3)
        self.old = self.f.state("earlier-repo-observation")

    def with_old_output(self):
        result = self.f.attempt()
        result["repository_states"][0]["output_state_ref"] = self.f.selector(self.f.repos[0], self.old)
        return result

    def test_output_selector_can_retain_an_earlier_checkpoint(self):
        self.f.check(self.with_old_output(), materials=True)

    def test_each_repo_can_reference_a_different_saved_checkpoint(self):
        result = self.with_old_output()
        other = self.f.state("another-repo-observation")
        result["repository_states"][1]["output_state_ref"] = self.f.selector(self.f.repos[1], other)
        self.f.check(result, materials=True)

    def test_ignored_only_observation_can_retain_previous_repo_selectors(self):
        inventory = dict(status="complete", untracked_paths=[], ignored_paths=["cache.tmp"],
            deleted_tracked_paths=[], ignore_sources=[], evidence_ref=self.f.save({"ignored": "cache.tmp"}), capture_gaps=[])
        after = self.f.state("ignored-only-observation", extras={"repos/a/cache.tmp": b"cache"},
                             git_changes={"a": {"file_inventory": inventory}})
        result = self.f.attempt(after=after)
        for row in result["repository_states"]:
            row["output_state_ref"] = self.f.selector(row["repository"], self.f.initial)
        self.f.check(result, materials=True)

    def test_equal_input_and_output_refs_are_allowed(self):
        result = self.f.attempt()
        self.assertEqual(result["input_state_ref"], result["output_state_ref"])
        self.f.check(result, materials=True)

    def test_repo_output_can_exist_without_a_whole_output_observation(self):
        result = self.with_old_output()
        result["output_state_ref"] = None
        self.f.check(result, materials=True)

    def test_resume_and_next_input_can_keep_old_repo_selector(self):
        resume_row = self.f.history["resume"]["repository_resumes"][0]
        resume_row["state_ref"] = self.f.selector(self.f.repos[0], self.old)
        self.f.gate(documents=True)
        result = self.f.attempt()
        result["repository_states"][0]["input_state_ref"] = deepcopy(resume_row["state_ref"])
        self.f.check(result, materials=True)

    def test_partial_history_record_can_keep_old_repo_selector(self):
        result = self.with_old_output()
        result["repository_states"] = result["repository_states"][:1]
        self.f.retain(result)
        self.f.gate(documents=True)

    def test_finalise_accepts_existing_independent_repo_selectors(self):
        value = self.with_old_output()
        value["repository_states"][0]["input_state_ref"] = self.f.selector(self.f.repos[0], self.old)
        request = {key: deepcopy(value[key]) for key in ("workspace", "input_state_ref", "output_state_ref",
            "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain references"])
        validation.prepare_finalisation_call(*self.f.inputs(), request, [], {}, read_document=self.f.reader)
        for key in ("stage_input_id", "attempt_id", "attempt_index", "plan_progress"):
            value.pop(key)
        value.update(input_id="stage-input", attempt_index_ref=self.f.history["history_index_ref"],
            source_attempt_refs=[], plan_completion=None, provenance=[], milestone_executions=[], sequences=[])
        _, context, build, _ = self.f.inputs()
        validation.make_finalisation_output_check(context, sequence_ids=["s", "t"],
            reference_criteria_refs=self.f.fixed["reference_criteria_refs"], attempt_records=[],
            env_build_result=build, read_document=self.f.reader,
            workspaces={"ws": model("workspace_ref", self.f.ws)})(model("baseline_reproduction_result", value))

    def test_missing_referenced_state_still_fails(self):
        result = self.with_old_output()
        del self.f.documents[self.old["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.check(result, materials=True)

    def test_blank_or_empty_state_record_still_fails(self):
        for content in (b"", b" \n", {}):
            with self.subTest(content=content):
                result = self.with_old_output()
                ref = self.f.save(content)
                state = result["repository_states"][0]["output_state_ref"]["workspace_state_ref"]
                state.update(manifest_ref=ref["ref"], manifest_sha256=ref["sha256"])
                with self.assertRaises(ValueError):
                    self.f.check(result, materials=True)

    def test_resume_missing_or_empty_reference_fails_at_input_gate(self):
        for content in (None, b"", b" \n", {}):
            with self.subTest(content=content):
                ref = self.f.save({"saved": True} if content is None else content)
                state = dict(self.old, manifest_ref=ref["ref"], manifest_sha256=ref["sha256"])
                self.f.history["resume"]["repository_resumes"][0]["state_ref"] = self.f.selector(self.f.repos[0], state)
                if content is None:
                    del self.f.documents[ref["ref"]]
                with self.assertRaises((KeyError, ValueError)):
                    self.f.gate(documents=True)

    def test_history_record_missing_reference_fails_at_input_gate(self):
        self.f.retain(self.with_old_output())
        del self.f.documents[self.old["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.gate(documents=True)

    def test_rejected_candidate_reference_does_not_block_repair(self):
        result = self.with_old_output()
        self.f.retain(result, status="needs_revision", runtime_result=self.f.attempt())
        del self.f.documents[self.old["manifest_ref"]]
        self.f.gate(documents=True)

    def test_finalise_request_missing_reference_fails_before_dispatch(self):
        value = self.with_old_output()
        request = {key: value[key] for key in ("workspace", "input_state_ref", "output_state_ref",
            "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain references"])
        del self.f.documents[self.old["manifest_ref"]]
        with self.assertRaises(KeyError):
            validation.prepare_finalisation_call(*self.f.inputs(), request, [], {}, read_document=self.f.reader)

    def test_foreign_repo_or_workspace_still_fails(self):
        result = self.with_old_output()
        result["repository_states"][0]["output_state_ref"]["repo_id"] = "b"
        with self.assertRaisesRegex(ValueError, "another repo"):
            self.f.check(result, materials=True)
        result = self.with_old_output()
        result["repository_states"][0]["output_state_ref"]["workspace_state_ref"]["workspace_id"] = "foreign"
        with self.assertRaisesRegex(ValueError, "bound workflow workspace"):
            self.f.check(result, materials=True)

    def test_null_repo_selector_with_recorded_gap_stays_allowed(self):
        result = self.f.attempt()
        result["repository_states"][0].update(output_state_ref=None, capture_gaps=["Not observed"])
        self.f.check(result, materials=True)


if __name__ == "__main__":
    unittest.main()
