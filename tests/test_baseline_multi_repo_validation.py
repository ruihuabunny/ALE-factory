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

    def test_workflow_requires_complete_resume_and_result_catalogs(self):
        result = self.f.attempt()
        result["repository_states"].pop()
        with self.assertRaisesRegex(ValueError, "complete fixed repository catalog"):
            self.f.check(result)
        self.f.history["resume"]["repository_resumes"] = []
        with self.assertRaisesRegex(ValueError, "explicit per-repo"):
            self.f.gate()

    def test_foreign_repository_version_and_swapped_workspace_are_rejected(self):
        result = self.f.attempt()
        result["repository_states"][1]["repository"]["commit_sha"] = "c" * 40
        with self.assertRaisesRegex(ValueError, "workspace source"):
            self.f.check(result)
        result = self.f.attempt()
        result["repository_states"][1]["output_state_ref"] = self.f.state("workspace")
        with self.assertRaisesRegex(ValueError, "state belongs to another repo"):
            self.f.check(result)

    def test_new_attempt_uses_each_actual_resume_state(self):
        row = self.f.history["resume"]["repository_resumes"][1]
        row.update(state_ref=self.f.state("secondary"), preparation_log_ref=self.f.save({"prepared": True}))
        self.f.gate()
        result = self.f.attempt()
        self.f.check(result)
        result["repository_states"][1]["input_state_ref"] = self.f.state("secondary", "stale")
        with self.assertRaisesRegex(ValueError, "actual per-repo resume"):
            self.f.check(result)

    def test_preparation_sources_allow_same_repo_migration_not_another_repo(self):
        row = self.f.history["resume"]["repository_resumes"][1]
        previous = self.f.state("secondary", "previous-capture")
        migrated = deepcopy(row["workspace"])
        migrated.update(workspace_id="secondary-migrated",
            workspace_ref=str(self.f.root / "secondary-migrated"), parent_state_ref=previous)
        row.update(workspace=migrated, state_ref=self.f.state("secondary-migrated", "current-capture"),
            source_state_refs=[previous], preparation_log_ref=self.f.save({"operation": "restore same repo"}))
        self.f.gate()
        self.f.check(self.f.attempt())
        row["source_state_refs"] = [self.f.state("workspace", "foreign-capture")]
        with self.assertRaisesRegex(ValueError, "preparation source belongs to another repository"):
            self.f.gate()

    def test_unselected_repository_cannot_change(self):
        result = self.f.attempt("t")
        result["repository_states"][1]["output_state_ref"] = self.f.state("secondary")
        with self.assertRaisesRegex(ValueError, "unselected repositories"):
            self.f.check(result, seq="t")

    def test_milestone_cannot_use_unrelated_sequence_repository(self):
        result = self.f.attempt("t")
        result["milestone_executions"][0]["input_state_ref"] = self.f.state("secondary")
        with self.assertRaisesRegex(ValueError, "sequence's required repositories"):
            self.f.check(result, seq="t")
        result = self.f.attempt("s")
        result["milestone_executions"][0]["input_state_ref"] = self.f.state("workspace")
        result["milestone_executions"][0]["output_state_ref"] = self.f.state("secondary")
        self.f.check(result)

    def test_cross_repo_venv_and_anchor_projection_are_rejected(self):
        result = self.f.attempt()
        result["repository_states"][1]["environment"] = dict(environment_id="env-secondary",
            environment_ref=str(self.f.workspace / "repo" / ".venv"), managers=["venv"], platform="linux",
            runtimes=[], manifest_ref=self.f.save({}), rebuild_recipe_ref=None)
        with self.assertRaisesRegex(ValueError, "venv belongs to another workspace"):
            self.f.check(result)
        result = self.f.attempt()
        result["repository_states"][0]["output_state_ref"] = self.f.state("workspace")
        with self.assertRaisesRegex(ValueError, "anchor|projection"):
            self.f.check(result)

    def test_unselected_repo_cannot_receive_a_new_capture_or_unscoped_change(self):
        result = self.f.attempt("t")
        result["repository_states"][1]["input_state_ref"] = self.f.state("secondary")
        with self.assertRaisesRegex(ValueError, "unselected repositories"):
            self.f.check(result, seq="t")
        result = self.f.attempt("t")
        result["changes"] = [dict(change_id="change", kind="configuration", execution_id=None,
            workspace_id="secondary", description="Outside the selected sequence", affected_paths=["repo/config"],
            patch_ref=None, method_impact="unknown", impact_reason="Not checked",
            evidence=[dict(evidence_id="ev", location="repo/config", summary="Changed", basis="observed")])]
        with self.assertRaisesRegex(ValueError, "unselected repository"):
            self.f.check(result, seq="t")

    def test_artifact_transfer_preserves_origin_and_checks_destination_resume(self):
        result = self.f.attempt()
        origin = self.f.state("workspace", "source-capture")
        artifact = dict(instance_id="artifact", artifact_id=None, content_kind="file",
            content_ref=self.f.save(b"source artifact"), captured_state_ref=origin,
            source_record_ref=None, description="Origin repo artifact")
        result["artifacts"] = [artifact]
        record = self.f.base.retain(result)
        record["repository_states"] = deepcopy(result["repository_states"])
        self.f.history["history_index_ref"] = self.f.save([record])
        destination = self.f.state("secondary", "destination-capture")
        self.f.history["resume"]["repository_resumes"][1]["state_ref"] = destination
        self.f.history["artifact_bindings"] = [dict(binding_id="binding", source_record_ref=dict(
            document_ref=record["result_ref"], pointer="/artifacts/0"), artifact=deepcopy(artifact),
            availability="present", workspace_paths=["repo/input.bin"], checked_state_ref=destination,
            evidence=[dict(evidence_id="placed", location="repo/input.bin", summary="Bytes checked", basis="observed")],
            usage_note="Explicit cross-repo transfer")]
        self.f.gate(documents=True)
        self.assertEqual(self.f.history["artifact_bindings"][0]["artifact"]["captured_state_ref"], origin)
        self.f.history["artifact_bindings"][0]["checked_state_ref"] = origin
        with self.assertRaisesRegex(ValueError, "destination repo resume state"):
            self.f.gate()

    def test_finalisation_rejects_foreign_initial_states_before_dispatch(self):
        attempt = self.f.attempt()
        request = {key: deepcopy(attempt[key]) for key in ("workspace", "input_state_ref", "output_state_ref",
            "environment", "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Retain terminal facts"])
        for workspace_id in ("secondary", "unknown-workspace"):
            with self.subTest(workspace_id=workspace_id):
                wrong = deepcopy(request)
                state = self.f.state(workspace_id)
                wrong["input_state_ref"] = state
                wrong["repository_states"][0]["input_state_ref"] = state
                with self.assertRaisesRegex(ValueError, "initial state must belong"):
                    validation.prepare_finalisation_call(*self.f.inputs(), wrong, [], {})
        previous = self.f.state("workspace", "original-input")
        migrated = deepcopy(self.f.ws)
        migrated.update(workspace_id="anchor-migrated", workspace_ref=str(self.f.root / "anchor-migrated"),
                        parent_state_ref=previous)
        current = self.f.state("anchor-migrated", "terminal-output")
        request.update(workspace=migrated, input_state_ref=previous, output_state_ref=current)
        request["repository_states"][0].update(workspace=migrated, input_state_ref=previous, output_state_ref=current)
        validation.prepare_finalisation_call(*self.f.inputs(), request, [], {})

    def test_saved_atomic_build_cannot_be_replaced_by_inline_copy(self):
        ref = self.f.build["builds"][1]["build_ref"]
        self.f.documents[ref["ref"]] = b"{}"
        with self.assertRaisesRegex(ValueError, "document.hash"):
            self.f.gate(documents=True)


if __name__ == "__main__":
    unittest.main()
