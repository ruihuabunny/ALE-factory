"""Repository-catalog and state-continuation regressions for baseline calls."""
from copy import deepcopy
import unittest

from baseline_multi_repo_fixtures import MultiRepoFixture
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


class BaselineMultiRepoValidationTests(unittest.TestCase):
    def setUp(self):
        self.f = MultiRepoFixture(self)

    def test_workflow_saved_documents_and_attempt_are_accepted(self):
        self.f.gate(documents=True)
        self.f.check(self.f.attempt())

    def test_workflow_accepts_partial_resume_and_result_observations(self):
        result = self.f.attempt()
        result["repository_states"].pop()
        self.f.check(result)
        self.f.history["resume"]["repository_resumes"].pop()
        self.f.gate(documents=True)

    def test_copied_version_is_metadata_but_state_must_select_its_own_repo(self):
        result = self.f.attempt()
        result["repository_states"][1]["repository"]["commit_sha"] = "c" * 40
        self.f.check(result, materials=True)
        self.assertEqual(self.f.repositories[1]["commit_sha"], "b" * 40)
        result = self.f.attempt()
        result["repository_states"][1]["output_state_ref"] = self.f.selector(self.f.repositories[0], self.f.initial)
        with self.assertRaisesRegex(ValueError, "another repo|repo_id"):
            self.f.check(result)

    def test_new_attempt_can_reference_earlier_repo_inputs(self):
        current = self.f.state("prepared")
        self.f.history["resume"] = self.f.resume(current)
        self.f.history["resume"]["preparation_log_ref"] = self.f.save({"prepared": True})
        self.f.gate()
        result = self.f.attempt()
        self.f.check(result)
        result["repository_states"][1]["input_state_ref"] = self.f.selector(self.f.repositories[1], self.f.state("stale"))
        self.f.check(result, materials=True)

    def test_preparation_sources_allow_same_repo_migration_not_another_repo(self):
        row = self.f.history["resume"]["repository_resumes"][1]
        previous = self.f.state("previous-capture")
        row.update(source_state_refs=[self.f.selector(self.f.repositories[1], previous)],
            preparation_log_ref=self.f.save({"operation": "restore same repo"}))
        self.f.history["resume"]["source_state_refs"].append(previous)
        self.f.gate()
        self.f.check(self.f.attempt())
        row["source_state_refs"] = [self.f.selector(self.f.repositories[0], previous)]
        with self.assertRaisesRegex(ValueError, "source selects another repo"):
            self.f.gate()

    def test_material_signature_changes_do_not_replace_reference_validation(self):
        changed = self.f.base.state("changed", git_changes={"b": dict(head_commit_sha="d" * 40)})
        result = self.f.base.attempt("t", after=changed)
        self.f.check(result, seq="t", materials=True)

    def test_milestone_cannot_use_unrelated_sequence_repository(self):
        result = self.f.attempt("t")
        result["milestone_executions"][0]["repository_ids"] = ["b"]
        with self.assertRaisesRegex(ValueError, "sequence's requirements"):
            self.f.check(result, seq="t")
        result = self.f.attempt("s")
        result["milestone_executions"][0]["input_state_ref"] = self.f.initial
        result["milestone_executions"][0]["output_state_ref"] = self.f.initial
        self.f.check(result)

    def test_legacy_environment_path_does_not_rebind_current_repo_runtime(self):
        result = self.f.attempt()
        result["repository_states"][1]["environment"]["environment_ref"] = "repos/a/.venv"
        self.f.check(result, materials=True)
        self.assertEqual(self.f.history["resume"]["repository_resumes"][1]["environment"]["environment_ref"],
                         "repos/b/.venv")
        result = self.f.attempt()
        result["repository_states"][0]["output_state_ref"] = self.f.selector(self.f.repositories[0], self.f.state("another"))
        self.f.check(result, materials=True)

    def test_unselected_repo_can_reference_old_input_but_not_claim_unscoped_change(self):
        result = self.f.attempt("t")
        result["repository_states"][1]["input_state_ref"] = self.f.selector(self.f.repositories[1], self.f.state("another"))
        self.f.check(result, seq="t", materials=True)
        result = self.f.attempt("t")
        result["changes"] = [dict(change_id="change", kind="configuration", execution_id=None,
            workspace_id="ws", repo_id="b", description="Outside the selected sequence", affected_paths=["repos/b/config"],
            patch_ref=None, method_impact="unknown", impact_reason="Not checked",
            evidence=[dict(evidence_id="ev", location="repo/config", summary="Changed", basis="observed")])]
        with self.assertRaisesRegex(ValueError, "unselected repo"):
            self.f.check(result, seq="t")

    def test_artifact_transfer_keeps_origin_without_binding_destination_state(self):
        result = self.f.attempt()
        origin = self.f.state("source-capture")
        artifact = dict(instance_id="artifact", artifact_id=None, content_kind="file",
            content_ref=self.f.save(b"source artifact"), captured_state_ref=origin, repository_ids=["a"],
            source_record_ref=None, description="Origin repo artifact")
        result["artifacts"] = [artifact]
        record = self.f.base.retain(result)
        record["repository_states"] = deepcopy(result["repository_states"])
        self.f.history["history_index_ref"] = self.f.save([record])
        destination = self.f.state("destination-capture")
        self.f.history["resume"] = self.f.resume(destination)
        self.f.history["resume"]["preparation_log_ref"] = self.f.save({"operation": "place artifact"})
        self.f.history["artifact_bindings"] = [dict(binding_id="binding", source_record_ref=dict(
            document_ref=record["result_ref"], pointer="/artifacts/0"), artifact=deepcopy(artifact),
            availability="present", repository_ids=["b"], workspace_paths=["repos/b/input.bin"], checked_state_ref=destination,
            evidence=[dict(evidence_id="placed", location="repo/input.bin", summary="Bytes checked", basis="observed")],
            usage_note="Explicit cross-repo transfer")]
        self.f.gate(documents=True)
        self.assertEqual(self.f.history["artifact_bindings"][0]["artifact"]["captured_state_ref"], origin)
        self.f.history["artifact_bindings"][0]["checked_state_ref"] = origin
        self.f.gate()  # Artifact placement metadata does not bind a checkpoint.

    def test_finalisation_rejects_foreign_initial_states_before_dispatch(self):
        attempt = self.f.attempt()
        request = {key: deepcopy(attempt[key]) for key in ("workspace", "input_state_ref", "output_state_ref",
            "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain terminal facts"])
        validation.prepare_finalisation_call(*self.f.inputs(), request, [], {})
        for workspace_id in ("foreign-workspace", "unknown-workspace"):
            with self.subTest(workspace_id=workspace_id):
                wrong = deepcopy(request)
                state = dict(self.f.initial, workspace_id=workspace_id)
                wrong["input_state_ref"] = state
                for row in wrong["repository_states"]:
                    row["input_state_ref"] = self.f.selector(row["repository"], state)
                with self.assertRaisesRegex(ValueError, "workspace|initial state"):
                    validation.prepare_finalisation_call(*self.f.inputs(), wrong, [], {})

    def test_saved_atomic_build_requires_nonblank_bytes_without_copy_equality(self):
        ref = self.f.build["builds"][1]["build_ref"]
        self.f.documents[ref["ref"]] = b"{}"
        self.f.gate(documents=True)
        self.f.documents[ref["ref"]] = b" \n"
        with self.assertRaisesRegex(ValueError, "empty"):
            self.f.gate(documents=True)


if __name__ == "__main__":
    unittest.main()
