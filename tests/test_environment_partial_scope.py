"""Environment scopes reference retained sequences without requiring full coverage."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope
from src.contracts.validation.env_building_and_baseline_reproduction.environment_preparation import validate_environment_scope
from src.contracts.validation.env_building_and_baseline_reproduction.repo_environment_semantics import (
    validate_workflow_build_result, validate_workflow_inspection_result,
)


class EnvironmentPartialScopeTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.context = model("reproduction_context", self.f.context)

    def test_scope_accepts_partial_reordered_and_empty_selection(self):
        original = self.f.inspection["inspections"][0]["result"]["scope"]
        for sequence_ids in (["s"], ["t", "s"], []):
            with self.subTest(sequence_ids=sequence_ids):
                scope = EnvInspectionScope.model_validate(dict(original, sequence_ids=sequence_ids))
                validate_environment_scope(scope, self.context, {"sequence_ids": ["s", "t"]})

    def test_scope_only_requires_existing_sequence_references(self):
        # Repo b is assigned s; a retained context sequence t is still a valid ref.
        scope = EnvInspectionScope.model_validate(dict(
            self.f.inspection["inspections"][1]["result"]["scope"], sequence_ids=["t"]))
        validate_environment_scope(scope, self.context, {"sequence_ids": ["s"]})
        inspection = deepcopy(self.f.inspection)
        inspection["inspections"][1]["result"]["scope"] = scope.model_dump(mode="json")
        validate_workflow_inspection_result(model("workflow_env_inspection_result", inspection))

    def test_scope_rejects_unknown_and_blank_references(self):
        original = EnvInspectionScope.model_validate(self.f.inspection["inspections"][0]["result"]["scope"])
        for sequence_id in ("missing", "", "   "):
            with self.subTest(sequence_id=sequence_id), self.assertRaisesRegex(ValueError, "sequence_ids"):
                validate_environment_scope(original.model_copy(update={"sequence_ids": [sequence_id]}),
                                           self.context, {"sequence_ids": ["s", "t"]})

    def test_partial_scope_does_not_relax_repo_identity(self):
        scope = EnvInspectionScope.model_validate(self.f.inspection["inspections"][0]["result"]["scope"])
        scope.sequence_ids = ["s"]
        scope.source_id = "another-source"
        validate_environment_scope(scope, self.context, {"sequence_ids": ["s", "t"]})
        scope.repo_id = "unknown"
        with self.assertRaisesRegex(ValueError, "unknown repository reference"):
            validate_environment_scope(scope, self.context, {"sequence_ids": ["s", "t"]})

    def test_workflow_inspection_keeps_uncovered_sequences_partial(self):
        inspection = deepcopy(self.f.inspection)
        for row in inspection["inspections"]:
            row["result"]["inspection_status"] = "complete"
        validate_workflow_inspection_result(model("workflow_env_inspection_result",
                                                 dict(inspection, inspection_status="complete")))
        inspection["inspections"][0]["result"]["scope"]["sequence_ids"] = ["s"]
        inspection["inspection_status"] = "partial"
        validate_workflow_inspection_result(model("workflow_env_inspection_result", inspection))
        inspection["inspection_status"] = "complete"
        with self.assertRaisesRegex(ValueError, "inspection_status"):
            validate_workflow_inspection_result(model("workflow_env_inspection_result", inspection))

    def partial_build(self, sequence_ids):
        build = deepcopy(self.f.build)
        unit = build["builds"][0]["result"]
        unit["scope"]["sequence_ids"] = sequence_ids
        unit["readiness"] = [dict(sequence_id=seq, status="not_ready", check_ids=[], reason="Not prepared")
                             for seq in sequence_ids or [None]]
        build["readiness"][0]["status"] = "not_ready" if "s" in sequence_ids else "unknown"
        return build

    def test_workflow_build_defaults_omitted_sequence_to_unknown(self):
        for sequence_ids in (["s"], []):
            with self.subTest(sequence_ids=sequence_ids):
                build = self.partial_build(sequence_ids)
                validate_workflow_build_result(model("workflow_env_build_result", build))
                self.assertEqual(build["readiness"][1]["repository_build_ids"], ["build-a"])
                self.assertEqual(build["readiness"][1]["missing_repositories"], [])
                for status in ("ready", "not_ready"):
                    build["readiness"][1]["status"] = status
                    validate_workflow_build_result(model("workflow_env_build_result", build))

    def test_workflow_reports_reject_unknown_or_blank_sequence_references(self):
        for sequence_id in ("missing", "   "):
            inspection = deepcopy(self.f.inspection)
            inspection["inspections"][0]["result"]["scope"]["sequence_ids"] = [sequence_id]
            with self.subTest(kind="inspection", sequence_id=sequence_id), self.assertRaisesRegex(ValueError, "sequence_ids"):
                validate_workflow_inspection_result(model("workflow_env_inspection_result", inspection))
            build = self.partial_build([sequence_id])
            with self.subTest(kind="build", sequence_id=sequence_id), self.assertRaisesRegex(ValueError, "sequence_ids"):
                validate_workflow_build_result(model("workflow_env_build_result", build))

    def test_workflow_without_selected_sequences_retains_null_readiness(self):
        build = deepcopy(self.f.build)
        build["sequence_ids"] = []
        build["sequence_repository_bindings"] = [dict(sequence_id=None, repositories=deepcopy(self.f.repos))]
        for row in build["builds"]:
            row["result"]["scope"]["sequence_ids"] = []
            row["result"]["readiness"] = [dict(sequence_id=None, status="unknown", check_ids=[], reason="Not run")]
        build["readiness"] = [dict(sequence_id=None, status="unknown", repository_build_ids=["build-a", "build-b"],
                                  missing_repositories=[], reason="Not run")]
        validate_workflow_build_result(model("workflow_env_build_result", build))


if __name__ == "__main__":
    unittest.main()
