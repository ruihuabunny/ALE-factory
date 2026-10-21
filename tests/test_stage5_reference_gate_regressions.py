"""Reference-only build/attempt handoffs through the actual composed gates."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model

from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.baseline_results import (
    make_baseline_attempt_validator, validate_attempt_observations,
)
from src.contracts.validation.env_building_and_baseline_reproduction.run import (
    make_output_validator, prepare_build_call,
)


class ReferenceGateRegressionTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.fixed, self.context, self.build, self.history = self.f.inputs()
        self.workspace = WorkspaceRef.model_validate(self.f.ws)
        self.candidate = BaselineReproductionAttemptResult.model_validate(self.f.attempt())
        self.observed = [row.model_copy(deep=True) for row in self.candidate.repository_states]

    def attempt_gate(self):
        expected = {key: self.fixed[key] for key in (
            "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}
        expected.update({key: self.f.request()[key] for key in (
            "input_id", "attempt_id", "attempt_index")})
        expected.update(workspace=self.f.ws, input_state_ref=self.f.initial)
        return make_baseline_attempt_validator(expected, reproduction_context=self.context,
            sequence_ids=["s"], reference_criteria_refs=self.fixed["reference_criteria_refs"],
            history=self.history, env_build_result=self.build, read_document=self.f.reader,
            observed_repository_states=self.observed,
            workspaces={self.workspace.workspace_id: self.workspace})

    def build_request(self):
        build = self.build.builds[0].result
        return dict(input_id=build.input_id, build_id=build.build_id,
            inspection_ref=build.inspection_ref, workspace=self.workspace,
            input_state_ref=build.input_state_ref, id_namespace="build")

    def test_accepted_inspection_metadata_is_usable_by_build_without_rebinding_paths(self):
        inspection = model("env_inspection_result", self.f.inspection["inspections"][0]["result"])
        expected = dict(input_id=inspection.input_id, scope=inspection.scope.model_dump(mode="json"))
        inspection.scope.paper_ids.reverse()
        inspection.scope.commit_sha = "f" * 40
        inspection.scope.snapshot_ref += "-retained-copy"
        inspection.scope.repo_path = "repos/reported-copy"
        accepted = make_output_validator(type(inspection), expected)(inspection.model_dump_json())
        request, _, _ = prepare_build_call(accepted, self.build_request())
        self.assertEqual(request["workspace"]["repositories"], self.f.ws["repositories"])
        self.assertEqual(request["workspace"]["repositories"][0]["repo_path"], "repos/a")

    def test_build_input_still_rejects_unknown_or_empty_repository_reference(self):
        for repo_id in ("unknown", " "):
            with self.subTest(repo_id=repo_id):
                inspection = model("env_inspection_result", self.f.inspection["inspections"][0]["result"])
                inspection.scope.repo_id = repo_id
                with self.assertRaises(ValueError):
                    prepare_build_call(inspection, self.build_request())

    def test_assembled_attempt_accepts_updated_copied_metadata_without_mutation(self):
        repo = self.candidate.repository_states[0].repository
        repo.paper_ids.reverse()
        repo.commit_sha = "f" * 40
        repo.snapshot_ref += "-retained-copy"
        repo.repo_path = "repos/reported-copy"
        before = self.candidate.model_dump_json()
        observed_before = deepcopy([row.model_dump(mode="json") for row in self.observed])
        self.assertEqual(self.attempt_gate()(before), self.candidate)
        self.assertEqual(self.candidate.model_dump_json(), before)
        self.assertEqual([row.model_dump(mode="json") for row in self.observed], observed_before)

    def test_observation_gate_resolves_every_declared_repo_and_allows_omissions(self):
        partial = self.candidate.model_copy(deep=True)
        partial.repository_states = partial.repository_states[:1]
        validate_attempt_observations(partial, repository_states=self.observed)
        for repo_id in ("unknown", " "):
            with self.subTest(repo_id=repo_id):
                partial.repository_states[0].repository.repo_id = repo_id
                with self.assertRaises(ValueError):
                    validate_attempt_observations(partial, repository_states=self.observed)

    def test_execution_log_uses_available_nonempty_content_without_sha_binding(self):
        reference = self.f.save({"command": "run solver", "returncode": 0})
        reference["sha256"] = "0" * 64
        self.candidate.execution_log_ref = DocumentRef.model_validate(reference)
        self.assertEqual(self.attempt_gate()(self.candidate.model_dump_json()), self.candidate)
        for content in (b"", b" \n"):
            with self.subTest(content=content):
                self.f.documents[reference["ref"]] = content
                with self.assertRaises(ValueError):
                    self.attempt_gate()(self.candidate.model_dump_json())
        del self.f.documents[reference["ref"]]
        with self.assertRaises(KeyError):
            self.attempt_gate()(self.candidate.model_dump_json())


if __name__ == "__main__":
    unittest.main()
