"""History references do not recursively require unused environment materials."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import validate_environment_history
from src.stages.env_building_and_baseline_reproduction.sandbox_execution import WorkflowSandbox
from src.stages.env_building_and_baseline_reproduction.stage_records import write_json


class HistoryReferenceRetentionTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)

    def test_partial_repo_attempt_does_not_reopen_inactive_history_bundles(self):
        previous = self.f.state("previous")
        manifest = json.loads(self.f.documents[previous["manifest_ref"]])
        self.f.documents.pop(manifest["repositories"][1]["git"]["history"]["bundle_ref"]["ref"])
        result = self.f.attempt("t")
        result["input_state_ref"] = previous
        self.f.check(result, seq="t", materials=True)
        # The actual checkpoint document, unlike its unused bundle, must exist.
        self.f.documents.pop(previous["manifest_ref"])
        with self.assertRaises(KeyError):
            self.f.check(result, seq="t", materials=True)

    def sandbox(self):
        sandbox = object.__new__(WorkflowSandbox)
        sandbox.workspace = WorkspaceRef.model_validate(self.f.ws)
        sandbox.directory = self.f.root / "sandbox"
        (sandbox.directory / "outputs").mkdir(parents=True)
        sandbox.input_copies, sandbox.output_copies = {}, {}
        sandbox.controller = SimpleNamespace(paths=SimpleNamespace(
            guest_path=lambda path: Path("/guest") / path.relative_to(self.f.workspace)))
        return sandbox

    def test_sandbox_preserves_history_document_without_old_recipe_dependencies(self):
        missing = dict(ref=str(self.f.workspace / "repos/b/old-recipe.json"), sha256="0" * 64)
        history = write_json(self.f.workspace / "repos/b/history.json",
            dict(packages={"fixture": "1"}, old_recipe=missing), record_root=self.f.workspace)
        sandbox = self.sandbox()
        for direct in (False, True):
            with self.subTest(direct_document=direct):
                run_dir = self.f.root / ("worker-" + str(direct))
                run_dir.mkdir()
                value = self.f.attempt("t")
                legacy = value["repository_states"][1]["environment"]
                legacy.update(manifest_ref=history.model_dump(mode="json"), rebuild_recipe_ref=missing)
                if direct:
                    value["repository_states"][1]["environment"] = history.model_dump(mode="json")
                result = sandbox._preserve_result(model("baseline_reproduction_attempt_result", value), run_dir, ["a"])
                environment = result.repository_states[1].environment
                saved = environment if direct else environment.manifest_ref
                self.assertTrue(Path(saved.ref).is_file())
                self.assertEqual(json.loads(Path(saved.ref).read_bytes())["old_recipe"], missing)
                validate_environment_history(environment, read_document=lambda ref: Path(ref.ref).read_bytes())
                if not direct:
                    self.assertEqual(environment.rebuild_recipe_ref.model_dump(mode="json"), missing)
                self.assertNotIn((missing["ref"], missing["sha256"]), sandbox.output_copies)

    def test_current_build_materials_still_preserve_actual_recipe(self):
        value = deepcopy(self.f.build["builds"][0]["result"])
        recipe = write_json(self.f.workspace / "repos/a/recipe.json",
            dict(command="python -m pip install ."), record_root=self.f.workspace)
        value["environment"]["rebuild_recipe_ref"] = recipe.model_dump(mode="json")
        run_dir = self.f.root / "builder"
        run_dir.mkdir()
        sandbox = self.sandbox()
        result = sandbox._preserve_result(model("env_build_result", value), run_dir, ["a"])
        stored = result.environment.rebuild_recipe_ref
        self.assertEqual(json.loads(Path(stored.ref).read_bytes()), {"command": "python -m pip install ."})
        self.assertIn((recipe.ref, recipe.sha256), sandbox.output_copies)


if __name__ == "__main__":
    unittest.main()
