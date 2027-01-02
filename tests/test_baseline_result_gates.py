"""Validate candidates through the extracted API, without the stage runner."""
from copy import deepcopy
import unittest

from workflow_workspace_fixtures import WorkflowFixture

from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.baseline_results import make_baseline_attempt_validator


class BaselineAttemptGateTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)
        self.fixed, self.context, self.build, self.history = self.f.inputs()
        self.workspace = WorkspaceRef.model_validate(self.f.ws)
        self.expected = {key: self.fixed[key] for key in (
            "stage_input_id", "reproduction_id", "context_ref", "env_build_ref")}
        self.expected.update({key: self.f.request()[key] for key in ("input_id", "attempt_id", "attempt_index")})
        self.expected.update(workspace=self.f.ws, input_state_ref=self.f.initial)

    def gate(self, **extra):
        extra.setdefault("read_document", self.f.reader)
        return make_baseline_attempt_validator(self.expected, reproduction_context=self.context,
            sequence_ids=extra.pop("sequence_ids", ["s"]), reference_criteria_refs=self.fixed["reference_criteria_refs"],
            history=self.history, env_build_result=self.build, **extra)

    def raw(self, seq="s"):
        value = self.f.attempt(seq)
        value["output_state_ref"] = None
        for row in value["repository_states"]:
            row["output_state_ref"] = None
            row["capture_gaps"] = ["Stage will capture the terminal endpoint."]
        return BaselineReproductionAttemptResult.model_validate(value)

    def test_raw_terminal_gaps_are_valid_and_validation_does_not_bind_or_rewrite(self):
        candidate = self.raw()
        before = candidate.model_dump_json()
        result = self.gate()(before)
        self.assertEqual(result, candidate)
        self.assertIsNone(result.output_state_ref)
        self.assertIsNone(result.milestone_executions[0].output_state_ref)
        self.assertEqual(candidate.model_dump_json(), before)

    def test_sequence_can_retain_multiple_executions_of_one_milestone_and_repeat_references(self):
        candidate = self.raw()
        earlier = candidate.milestone_executions[0]
        earlier.execution_status = "completed"
        earlier.attempt_index = 1
        earlier.input_state_ref = WorkspaceStateRef.model_validate(self.f.state("earlier-execution"))
        later = earlier.model_copy(deep=True)
        later.execution_id = "later-execution"
        later.attempt_index = 2
        later.input_state_ref = WorkspaceStateRef.model_validate(self.f.initial)
        candidate.milestone_executions.append(later)
        for selection in (["execution", "later-execution"], ["execution", "later-execution", "execution"]):
            with self.subTest(selection=selection):
                candidate.sequences[0].selected_execution_ids = selection
                before = candidate.model_dump_json()
                self.assertEqual(self.gate()(before), candidate)
                self.assertEqual(candidate.model_dump_json(), before)

    def test_semantic_error_is_rejected_without_repairing_the_candidate(self):
        candidate = self.raw()
        candidate.sequences[0].selected_execution_ids = ["missing-execution"]
        before = candidate.model_dump_json()
        with self.assertRaises(ValueError):
            self.gate()(before)
        self.assertEqual(candidate.model_dump_json(), before)

    def test_unprovided_checkpoint_is_accepted_when_its_document_exists(self):
        after = self.f.state("not-supplied")
        candidate = BaselineReproductionAttemptResult.model_validate(self.f.attempt(after=after))
        self.assertEqual(self.history.history, [])
        self.assertNotIn(WorkspaceStateRef.model_validate(after), self.history.resume.source_state_refs)
        for extra in ({}, {"observed_repository_states": candidate.repository_states,
                           "workspaces": {self.workspace.workspace_id: self.workspace}}):
            with self.subTest(materials=bool(extra)):
                self.assertEqual(self.gate(**extra)(candidate.model_dump_json()), candidate)

    def test_raw_gate_resolves_all_declared_checkpoint_locations(self):
        for location in ("whole_input", "repo_input", "execution_input"):
            with self.subTest(location=location):
                earlier = self.f.state("unprovided-" + location)
                candidate = self.raw()
                state = WorkspaceStateRef.model_validate(earlier)
                if location == "whole_input":
                    candidate.input_state_ref = state
                elif location == "repo_input":
                    candidate.repository_states[0].input_state_ref.workspace_state_ref = state
                else:
                    candidate.milestone_executions[0].input_state_ref = state
                self.assertEqual(self.gate()(candidate.model_dump_json()), candidate)
                del self.f.documents[state.manifest_ref]
                with self.assertRaises(KeyError):
                    self.gate()(candidate.model_dump_json())

    def test_raw_gate_checks_checkpoint_bytes_without_interpreting_json_values(self):
        for raw in (b"", b" \n", b"{}", b"[]", b"null", b'""'):
            with self.subTest(raw=raw):
                candidate = self.raw()
                reference = self.f.save(raw)
                candidate.input_state_ref = WorkspaceStateRef(
                    workspace_id=self.workspace.workspace_id, state_id="empty",
                    manifest_ref=reference["ref"], manifest_sha256=reference["sha256"])
                if not raw.strip():
                    with self.assertRaises(ValueError):
                        self.gate()(candidate.model_dump_json())
                else:
                    self.assertEqual(self.gate()(candidate.model_dump_json()), candidate)

    def test_raw_availability_gate_does_not_require_full_manifest_dependencies(self):
        candidate = self.raw()
        reference = self.f.save({"observation": "Saved historical checkpoint"})
        candidate.input_state_ref = WorkspaceStateRef(
            workspace_id=self.workspace.workspace_id, state_id="historical",
            manifest_ref=reference["ref"], manifest_sha256=reference["sha256"])
        self.assertEqual(self.gate()(candidate.model_dump_json()), candidate)

    def test_availability_gate_requires_a_reader(self):
        with self.assertRaisesRegex(TypeError, "authorized document reader"):
            self.gate(read_document=None)

    def test_unselected_environment_metadata_need_not_equal_resume(self):
        for field, value in (("environment_id", "historical-env-b"), ("managers", ["venv"]),
                             ("version", "3.11"), ("working_directory", "repos/b/experiment"),
                             ("argv_prefix", [str(self.f.workspace / "repos/b/.venv/bin/python"), "-u"])):
            for materials in (False, True):
                with self.subTest(field=field, materials=materials):
                    candidate = self.raw("t")
                    environment = candidate.repository_states[1].environment
                    if field in ("environment_id", "managers"):
                        setattr(environment, field, value)
                    else:
                        setattr(environment.runtimes[0], field, value)
                    self.assertEqual(environment.manifest_ref,
                                     self.history.resume.repository_resumes[1].environment.manifest_ref)
                    extra = {"workspaces": {self.workspace.workspace_id: self.workspace}} if materials else {}
                    original = candidate.model_dump_json()
                    self.assertEqual(self.gate(sequence_ids=["t"], **extra)(original), candidate)
                    self.assertEqual(candidate.model_dump_json(), original)

    def test_unselected_environment_can_cite_a_saved_manifest_outside_resume(self):
        # This historical environment is not in either the build or resume.
        reference = self.f.save({"repo_id": "b", "packages": {"fixture": "older"}})
        historical = self.f.state("historical-environment", repo_changes={
            "b": {"environment_manifest_ref": reference}})
        candidate = self.raw("t")
        row = candidate.repository_states[1]
        row.environment.manifest_ref = DocumentRef.model_validate(reference)
        row.output_state_ref = RepositoryStateRef.model_validate(self.f.selector(self.f.repos[1], historical))
        self.assertNotEqual(row.environment.manifest_ref,
                            self.history.resume.repository_resumes[1].environment.manifest_ref)
        for materials in (False, True):
            with self.subTest(materials=materials):
                extra = {"workspaces": {self.workspace.workspace_id: self.workspace}} if materials else {}
                self.assertEqual(self.gate(sequence_ids=["t"], **extra)(candidate.model_dump_json()), candidate)

    def test_environment_manifest_must_exist_and_be_nonblank_before_capture(self):
        for seq in ("s", "t"):
            for content in (None, b"", b" \t\n"):
                for materials in (False, True):
                    with self.subTest(seq=seq, content=content, materials=materials):
                        candidate = self.raw(seq)
                        reference = self.f.save(b"saved environment" if content is None else content)
                        if content is None:
                            del self.f.documents[reference["ref"]]
                        candidate.repository_states[1].environment.manifest_ref = DocumentRef.model_validate(reference)
                        extra = {"workspaces": {self.workspace.workspace_id: self.workspace}} if materials else {}
                        with self.assertRaises(KeyError if content is None else ValueError):
                            self.gate(sequence_ids=[seq], **extra)(candidate.model_dump_json())

    def test_unavailable_unselected_environment_with_explicit_gap_is_allowed(self):
        candidate = self.raw("t")
        candidate.repository_states[1].environment = None
        candidate.repository_states[1].capture_gaps = ["Environment was not observed."]
        self.assertEqual(self.gate(sequence_ids=["t"])(candidate.model_dump_json()), candidate)

    def test_full_gate_resolves_materials_without_equating_observation_copies(self):
        candidate = BaselineReproductionAttemptResult.model_validate(self.f.attempt())
        observations = [row.model_copy(deep=True) for row in candidate.repository_states]
        validate = self.gate(observed_repository_states=observations,
            read_document=self.f.reader, workspaces={self.workspace.workspace_id: self.workspace})
        self.assertEqual(validate(candidate.model_dump_json()), candidate)
        altered = deepcopy(observations[0].model_dump(mode="json"))
        altered.update(environment=None, capture_gaps=["Observed environment unavailable."])
        observations[0] = RepositoryExecutionState.model_validate(altered)
        validate = self.gate(observed_repository_states=observations,
            read_document=self.f.reader, workspaces={self.workspace.workspace_id: self.workspace})
        self.assertEqual(validate(candidate.model_dump_json()), candidate)
