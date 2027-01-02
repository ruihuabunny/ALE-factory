"""P04: row.environment cites saved history, not the current captured runtime."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionResumeContext
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.baseline_results import make_baseline_attempt_validator


class EnvironmentHistoryTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)
        self.workspace = WorkspaceRef.model_validate(self.f.ws)

    def check(self, value, *, materials):
        fixed, context, build, history = self.f.inputs()
        expected = {key: fixed[key] for key in ("stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}
        expected.update({key: self.f.request()[key] for key in ("input_id", "attempt_id", "attempt_index")})
        expected.update(workspace=self.f.ws, input_state_ref=self.f.initial)
        gate = make_baseline_attempt_validator(expected, reproduction_context=context,
            sequence_ids=["s"], reference_criteria_refs=fixed["reference_criteria_refs"],
            history=history, env_build_result=build, read_document=self.f.reader,
            **({"workspaces": {self.workspace.workspace_id: self.workspace}} if materials else {}))
        candidate = BaselineReproductionAttemptResult.model_validate(value)
        original = candidate.model_dump_json()
        result = gate(original)
        self.assertEqual(result.model_dump_json(), original)

    def initial_sources(self):
        return [None, self.f.fixed["env_build_ref"], self.f.build["builds"][0]["build_ref"],
                self.f.build["inspection_ref"], self.f.inspection["inspections"][0]["inspection_ref"]]

    def test_initial_attempt_and_resume_accept_build_inspection_or_null(self):
        for reference in self.initial_sources():
            for materials in (False, True):
                with self.subTest(reference=reference, materials=materials):
                    value = self.f.attempt()
                    for row in value["repository_states"]:
                        row.update(environment=deepcopy(reference), capture_gaps=[])
                    for row in self.f.history["resume"]["repository_resumes"]:
                        row.update(environment=deepcopy(reference), pending_checks=[])
                    self.check(value, materials=materials)
                    # Direct full material traversal must use the same history semantics.
                    validation.validate_manifest_references(
                        ReproductionResumeContext.model_validate(self.f.history["resume"]),
                        read_document=self.f.reader, workspaces={self.workspace.workspace_id: self.workspace})

    def test_initial_history_accepts_nonblank_references_without_a_document_kind_gate(self):
        references = [self.f.fixed["context_ref"], self.f.save(self.f.context),
            dict(ref=self.f.initial["manifest_ref"], sha256=self.f.initial["manifest_sha256"]),
            self.f.save(self.f.attempt())]
        for reference in references:
            for location in ("result", "resume"):
                for materials in (False, True):
                    with self.subTest(reference=reference, location=location, materials=materials):
                        self.f.history["resume"] = self.f.resume(self.f.initial)
                        value = self.f.attempt()
                        row = (value["repository_states"][0] if location == "result" else
                               self.f.history["resume"]["repository_resumes"][0])
                        row["environment"] = deepcopy(reference)
                        self.check(value, materials=materials)
                        self.assertEqual(row["environment"], reference)

    def test_initial_result_refs_do_not_require_full_contract_or_nested_dependencies(self):
        for saved in ({"build_id": "earlier-build", "inspection_ref": {"ref": "missing", "sha256": "0" * 64}},
                      {"inspection_status": "blocked", "input_id": "earlier-inspection"}):
            reference = self.f.save(saved)
            for row in self.f.history["resume"]["repository_resumes"]:
                row["environment"] = deepcopy(reference)
            value = self.f.attempt()
            for row in value["repository_states"]:
                row["environment"] = deepcopy(reference)
            for materials in (False, True):
                with self.subTest(saved=saved, materials=materials):
                    self.check(value, materials=materials)

    def test_later_attempt_accepts_previous_attempt_record_without_current_binding(self):
        reference = self.f.retain()["result_ref"]
        for row in self.f.history["resume"]["repository_resumes"]:
            row["environment"] = deepcopy(reference)
        value = self.f.attempt()
        for row in value["repository_states"]:
            row["environment"] = deepcopy(reference)
        for materials in (False, True):
            with self.subTest(materials=materials):
                self.check(value, materials=materials)

    def test_legacy_snapshot_only_needs_its_manifest_even_with_stale_runtime_metadata(self):
        self.f.retain()
        reference = self.f.save({"environment": "earlier saved observation"})
        stale = deepcopy(self.f.environments["a"])
        stale.update(workspace_id="old-workspace", repo_id="old-repo", environment_id="shared-history",
            environment_ref="/not/a/live/environment", manifest_ref=reference,
            rebuild_recipe_ref=dict(ref="fixture://no-longer-available-recipe", sha256="0" * 64))
        value = self.f.attempt()
        for row in value["repository_states"]:
            row["environment"] = deepcopy(stale)
        for row in self.f.history["resume"]["repository_resumes"]:
            row["environment"] = deepcopy(stale)
        for materials in (False, True):
            with self.subTest(materials=materials):
                self.check(value, materials=materials)

    def test_identical_manifest_bytes_at_a_different_ref_do_not_bind_to_capture(self):
        value = self.f.attempt()
        old = value["repository_states"][0]["environment"]["manifest_ref"]
        copied = self.f.save(self.f.documents[old["ref"]])
        self.assertEqual(old["sha256"], copied["sha256"])
        self.assertNotEqual(old["ref"], copied["ref"])
        value["repository_states"][0]["environment"]["manifest_ref"] = copied
        self.check(value, materials=True)

    def test_missing_and_blank_history_references_fail_at_both_gates(self):
        for later in (False, True):
            if later:
                self.f.retain()
            for legacy in (False, True):
                for location in ("result", "resume"):
                    for content in (None, b"", b" \t\r\n"):
                        for materials in (False, True):
                            with self.subTest(later=later, legacy=legacy, location=location,
                                              content=content, materials=materials):
                                self.f.history["resume"] = self.f.resume(self.f.initial)
                                value = self.f.attempt()
                                reference = self.f.save(b"saved" if content is None else content)
                                if content is None:
                                    del self.f.documents[reference["ref"]]
                                row = (value["repository_states"][0] if location == "result" else
                                       self.f.history["resume"]["repository_resumes"][0])
                                if legacy:
                                    row["environment"]["manifest_ref"] = reference
                                else:
                                    row["environment"] = reference
                                with self.assertRaises(KeyError if content is None else ValueError):
                                    self.check(value, materials=materials)

    def test_later_null_is_rejected_even_with_gaps_and_trimmed_history(self):
        self.f.retain()
        self.f.retain()
        # The absolute attempt ordinal, not the number of inlined older rows,
        # decides whether the initial null exception applies.
        self.f.history.update(history=[], history_results={})
        for location in ("result", "resume"):
            for materials in (False, True):
                with self.subTest(location=location, materials=materials):
                    self.f.history["resume"] = self.f.resume(self.f.initial)
                    value = self.f.attempt()
                    row = (value["repository_states"][0] if location == "result" else
                           self.f.history["resume"]["repository_resumes"][0])
                    row["environment"] = None
                    row["capture_gaps" if location == "result" else "pending_checks"] = ["Environment unavailable."]
                    with self.assertRaisesRegex(ValueError, "later attempts require"):
                        self.check(value, materials=materials)

    def test_build_manifest_only_needs_readable_nonblank_bytes(self):
        build = EnvBuildResult.model_validate(self.f.build["builds"][0]["result"])
        build.environment.manifest_ref = type(build.environment.manifest_ref).model_validate(
            self.f.save({"environment": "different saved environment"}))
        validation.validate_manifest_references(build, read_document=self.f.reader,
            workspaces={self.workspace.workspace_id: self.workspace})
        self.f.documents[build.environment.manifest_ref.ref] = b" \n"
        with self.assertRaisesRegex(ValueError, "empty"):
            validation.validate_manifest_references(build, read_document=self.f.reader,
                workspaces={self.workspace.workspace_id: self.workspace})


if __name__ == "__main__":
    unittest.main()
