"""R06: historical input references and multiple preparation sources."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from workflow_workspace_fixtures import WorkflowFixture, model
from src.agents import env_building_and_baseline_reproduction as agent
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.semantics import validate_output_bindings


class CheckpointInputTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=3)
        self.old = self.f.state("earlier-input")
        self.other = self.f.state("another-earlier-input")

    def with_old_inputs(self):
        result = self.f.attempt()
        result["input_state_ref"] = deepcopy(self.old)
        for row in result["repository_states"]:
            row["input_state_ref"] = self.f.selector(row["repository"], self.old)
        return result

    def multiple_sources(self):
        resume = self.f.history["resume"]
        resume["source_state_refs"] = [deepcopy(self.old), deepcopy(self.other)]
        resume["preparation_log_ref"] = self.f.save({"operation": "combine prior recorded changes"})
        for row in resume["repository_resumes"]:
            row["source_state_refs"] = [self.f.selector(row["repository"], state)
                                        for state in (self.old, self.other)]

    def test_whole_input_can_reference_earlier_checkpoint(self):
        result = self.f.attempt()
        result["input_state_ref"] = self.old
        self.f.check(result, materials=True)

    def test_each_repo_can_select_a_different_earlier_input(self):
        result = self.with_old_inputs()
        result["repository_states"][1]["input_state_ref"] = self.f.selector(self.f.repos[1], self.other)
        self.f.check(result, materials=True)

    def test_earlier_input_does_not_require_inline_history_or_source_membership(self):
        result = self.with_old_inputs()
        result["repository_states"] = []
        self.assertEqual(self.f.history["history"], [])
        self.assertNotIn(self.old, self.f.history["resume"]["source_state_refs"])
        self.f.check(result, materials=True)

    def test_multiple_whole_and_repo_sources_are_readable(self):
        self.multiple_sources()
        self.f.gate(documents=True)
        self.f.check(self.with_old_inputs(), materials=True)

    def test_shared_source_is_checked_without_repo_rows(self):
        self.multiple_sources()
        self.f.history["resume"]["repository_resumes"] = []
        self.f.gate(documents=True)
        del self.f.documents[self.other["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.gate(documents=True)

    def test_each_source_among_multiple_sources_requires_nonblank_bytes(self):
        for raw in (b"", b" \n", b"{}", b"[]"):
            with self.subTest(raw=raw):
                self.multiple_sources()
                ref = self.f.save(raw)
                source = dict(self.other, manifest_ref=ref["ref"], manifest_sha256=ref["sha256"])
                self.f.history["resume"]["source_state_refs"][1] = source
                for row in self.f.history["resume"]["repository_resumes"]:
                    row["source_state_refs"][1] = self.f.selector(row["repository"], source)
                if not raw.strip():
                    with self.assertRaises(ValueError):
                        self.f.gate(documents=True)
                else:
                    self.f.gate(documents=True)

    def test_missing_input_still_fails(self):
        result = self.with_old_inputs()
        del self.f.documents[self.old["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.check(result, materials=True)

    def test_whole_input_requires_nonblank_bytes_without_repo_rows(self):
        for raw in (b"", b" \n", b"{}"):
            with self.subTest(raw=raw):
                result = self.with_old_inputs()
                result["repository_states"] = []
                ref = self.f.save(raw)
                result["input_state_ref"].update(manifest_ref=ref["ref"], manifest_sha256=ref["sha256"])
                if not raw.strip():
                    with self.assertRaises(ValueError):
                        self.f.check(result, materials=True)
                else:
                    self.f.check(result, materials=True)

    def test_worker_echo_bindings_do_not_reintroduce_resume_equality(self):
        *_, expected = validation.prepare_worker_call("reproduce_sequence", *self.f.inputs(),
            self.f.request(), None, read_document=self.f.reader)
        self.assertNotIn("input_state_ref", expected)
        self.assertNotIn("workspace", expected)
        result = model("baseline_reproduction_attempt_result", self.with_old_inputs())
        validate_output_bindings(result, expected)
        self.f.check(result, materials=True)
        result.attempt_id = "wrong-call"
        with self.assertRaises(ValueError):
            validate_output_bindings(result, expected)

    def test_accepted_history_keeps_input_distinct_from_runtime_observation(self):
        result = self.with_old_inputs()
        record = self.f.retain(result, runtime_result=self.f.attempt())
        self.assertNotEqual(record["input_state_ref"], result["input_state_ref"])
        self.f.gate(documents=True)

    def test_real_agent_adapter_accepts_earlier_input_refs(self):
        baseline = dict(zip(("stage_input", "reproduction_context", "env_build_result", "history_context"),
                            self.f.inputs()))
        value = self.with_old_inputs()
        def run(**kwargs):
            kwargs["output_validator"](json.dumps(value))
            return self.f.root / "unused-output.json"
        with patch.object(agent, "run_codex", side_effect=run):
            result = agent.reproduce_sequence(**baseline, request=self.f.request(),
                runtime_context=self.f.runtime(), workspace=self.f.workspace,
                run_dir=self.f.root / "agent-logs", timeout_s=1, read_document=self.f.reader,
                workspaces={"ws": model("workspace_ref", self.f.ws)})
        self.assertEqual(result.input_state_ref.model_dump(mode="json"), self.old)

    def test_accepted_history_input_is_resolved_even_without_repo_rows(self):
        result = self.with_old_inputs()
        result["repository_states"] = []
        self.f.retain(result, runtime_result=self.f.attempt())
        del self.f.documents[self.old["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.gate(documents=True)

    def test_rejected_history_can_keep_missing_input_for_repair(self):
        result = self.with_old_inputs()
        self.f.retain(result, status="needs_revision", runtime_result=self.f.attempt())
        del self.f.documents[self.old["manifest_ref"]]
        self.f.gate(documents=True)

    def test_missing_capture_can_stay_null_with_gaps(self):
        result = self.f.attempt()
        result["input_state_ref"] = None
        for row in result["repository_states"]:
            row.update(input_state_ref=None, capture_gaps=["Input capture unavailable"])
        self.f.check(result, materials=True)

    def test_foreign_input_and_wrong_repo_are_rejected(self):
        result = self.with_old_inputs()
        result["input_state_ref"]["workspace_id"] = "foreign"
        with self.assertRaisesRegex(ValueError, "workspace"):
            self.f.check(result, materials=True)
        result = self.with_old_inputs()
        result["repository_states"][0]["input_state_ref"]["repo_id"] = "b"
        with self.assertRaisesRegex(ValueError, "another repo"):
            self.f.check(result, materials=True)


if __name__ == "__main__":
    unittest.main()
