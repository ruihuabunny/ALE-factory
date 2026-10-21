"""P06: resolve workspace identities across output, history and material gates."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionAttemptRecord
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.result_semantics import validate_attempt_runtime_binding
from src.contracts.validation.env_building_and_baseline_reproduction.semantics import validate_output_bindings


class WorkspaceReferenceBindingTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=3)
        self.workspace = model("workspace_ref", self.f.ws)

    def test_report_workspace_copy_can_reorder_repositories(self):
        result = self.f.attempt()
        result["workspace"]["repositories"].reverse()
        self.f.check(result, materials=True)
        validate_output_bindings(model("baseline_reproduction_attempt_result", result), {"workspace": self.f.ws})

    def test_history_workspace_copy_can_reorder_repositories(self):
        result = self.f.attempt()
        result["workspace"]["repositories"].reverse()
        record = self.f.retain(result)
        validate_attempt_runtime_binding(model("baseline_reproduction_attempt_result", result),
            ReproductionAttemptRecord.model_validate(record), workspace=self.workspace)
        self.f.gate(documents=True)

    def test_unknown_or_blank_workspace_reference_still_fails(self):
        result = model("baseline_reproduction_attempt_result", self.f.attempt())
        for identifier in ("unknown", " "):
            result.workspace.workspace_id = identifier
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                validation.validate_manifest_references(result, read_document=self.f.reader,
                                                        workspaces={"ws": self.workspace})

    def test_workflow_build_copies_can_use_different_catalog_order(self):
        build = deepcopy(self.f.build)
        build["workspace"]["repositories"].reverse()
        result = model("workflow_env_build_result", build)
        validation.validate_manifest_references(result, read_document=self.f.reader,
                                                workspaces={"ws": self.workspace})
        validation.validate_workflow_environment_documents(result, read_document=self.f.reader)


if __name__ == "__main__":
    unittest.main()
