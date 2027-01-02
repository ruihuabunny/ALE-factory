"""Git requests resolve saved identities without restoring strict state equality."""
from copy import deepcopy
import json
import unittest

from pydantic import ValidationError

from workflow_workspace_fixtures import WorkflowFixture, model
from src.contracts.models.env_building_and_baseline_reproduction.git_operations import (
    GitOperationRequestDocument, GitMergeRequest,
)
from src.contracts.models.workspace import RepositoryStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import (
    validate_checkpoint_documents,
)
from src.contracts.validation.env_building_and_baseline_reproduction.git_operations import (
    resolve_git_state, validate_git_operation_request,
)
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


class GitOperationValidationTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)
        self.before = self.saved_identity("older", commit="d" * 40)
        self.other = self.saved_identity("other", commit="e" * 40)

    def saved_identity(self, name, *, commit="a" * 40, git=None):
        # Deliberately not a complete workspace/environment capture: Git source
        # availability must not depend on unrelated historical material files.
        document = self.f.save({"repositories": [{"repo_id": "a", "git":
            {"head_commit_sha": commit, "tree_sha": None} if git is None else git}]})
        whole = dict(workspace_id="ws", state_id=name, manifest_ref=document["ref"],
                     manifest_sha256=document["sha256"])
        return self.f.selector(self.f.repos[0], whole)

    def attempt(self, request):
        result = self.f.attempt()
        result["git_operation_requests"] = [request]
        return result

    def request(self, operation="commit", **extra):
        if operation == "merge":
            return dict(operation=operation, repo_id="a", **extra)
        return dict(operation=operation, before_state_ref=deepcopy(self.before), **extra)

    def test_discriminated_requests_require_operation_arguments(self):
        for value in (self.request("reset"), self.request("merge", source_state_refs=[])):
            with self.subTest(operation=value["operation"]), self.assertRaises(ValidationError):
                GitOperationRequestDocument.model_validate(value)

    def test_old_commit_source_does_not_require_latest_or_full_materials(self):
        result = self.attempt(self.request())
        self.assertNotEqual(self.before["workspace_state_ref"], self.f.initial)
        self.assertEqual(self.f.history["history"], [])
        self.f.check(result, materials=True)

    def test_reset_target_can_be_another_old_saved_identity(self):
        self.f.check(self.attempt(self.request("reset", target_state_ref=self.other)), materials=True)

    def test_request_aliases_do_not_enter_result_state_equality_checks(self):
        request = self.request("reset", target_state_ref=deepcopy(self.other))
        request["before_state_ref"]["workspace_state_ref"]["state_id"] = "initial"
        request["target_state_ref"]["workspace_state_ref"]["state_id"] = "initial"
        result = self.attempt(request)
        self.f.check(result, materials=True)
        parsed = model("baseline_reproduction_attempt_result", result)
        validate_checkpoint_documents(parsed, read_document=self.f.reader)

    def test_independent_endpoint_with_same_state_id_requires_available_file(self):
        result = self.attempt(self.request())
        result["output_state_ref"] = deepcopy(self.before["workspace_state_ref"])
        result["output_state_ref"]["state_id"] = "initial"
        self.f.check(result, materials=True)
        result["output_state_ref"]["manifest_ref"] = self.f.save(b" \n")["ref"]
        with self.assertRaisesRegex(ValueError, "empty"):
            self.f.check(result, materials=True)

    def test_merge_accepts_several_sources_including_repeated_identity(self):
        request = self.request("merge", source_state_refs=[self.other, self.before, self.other])
        self.f.check(self.attempt(request), materials=True)
        parsed = GitOperationRequestDocument.model_validate(request).root
        self.assertIsInstance(parsed, GitMergeRequest)
        self.assertEqual(len(parsed.source_state_refs), 3)

    def test_merge_resolves_only_historical_sources_without_current_state_ref(self):
        request = GitMergeRequest(operation="merge", repo_id="a", source_state_refs=[self.other])
        read_refs = []
        def read(reference):
            read_refs.append(reference.ref)
            return self.f.reader(reference)
        # No current or before checkpoint is supplied or looked up by the gate.
        del self.f.documents[self.before["workspace_state_ref"]["manifest_ref"]]
        del self.f.documents[self.f.initial["manifest_ref"]]
        validate_git_operation_request(request, read_document=read)
        self.assertEqual(read_refs, [self.other["workspace_state_ref"]["manifest_ref"]])
        self.assertNotIn("before_state_ref", request.model_dump())
        self.assertEqual(request.repo_id, "a")

    def test_old_capture_without_tree_sha_resolves_commit(self):
        result = resolve_git_state(RepositoryStateRef.model_validate(self.before), read_document=self.f.reader)
        self.assertEqual(result.head_commit_sha, "d" * 40)
        self.assertIsNone(result.tree_sha)

    def test_missing_source_document_is_rejected(self):
        del self.f.documents[self.other["workspace_state_ref"]["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.check(self.attempt(self.request("merge", source_state_refs=[self.other])), materials=True)

    def test_empty_document_repo_git_or_commit_is_rejected(self):
        invalid = [b"", b" \n", {}, {"repositories": []},
            {"repositories": [{"repo_id": "a", "git": None}]},
            {"repositories": [{"repo_id": "a", "git": {}}]},
            {"repositories": [{"repo_id": "a", "git": {"head_commit_sha": " "}}]}]
        for document in invalid:
            with self.subTest(document=document):
                self.f.documents[self.before["workspace_state_ref"]["manifest_ref"]] = (
                    document if isinstance(document, bytes) else json.dumps(document).encode())
                with self.assertRaises(ValueError):
                    self.f.check(self.attempt(self.request()), materials=True)

    def test_ref_must_select_an_existing_repo_entry(self):
        request = self.request()
        request["before_state_ref"]["repo_id"] = "missing"
        with self.assertRaisesRegex(ValueError, "referenced repo is missing"):
            self.f.check(self.attempt(request), materials=True)

    def test_request_and_result_refs_resolve_without_a_supplied_checkpoint_map(self):
        result = model("baseline_reproduction_attempt_result", self.attempt(self.request()))
        validate_checkpoint_documents(result, read_document=self.f.reader)
        result.input_state_ref = RepositoryStateRef.model_validate(self.before).workspace_state_ref
        validate_checkpoint_documents(result, read_document=self.f.reader)
        del self.f.documents[self.before["workspace_state_ref"]["manifest_ref"]]
        with self.assertRaises(KeyError):
            validate_checkpoint_documents(result, read_document=self.f.reader)

    def test_reader_without_registry_checks_git_request_only(self):
        _, context, build, history = self.f.inputs()
        check = validation.make_reproduction_output_check(context, sequence_ids=["s"],
            reference_criteria_refs=self.f.fixed["reference_criteria_refs"], env_build_result=build,
            history=history, read_document=self.f.reader)
        # Historical result materials are not enabled just by supplying a reader.
        del self.f.documents[self.f.initial["manifest_ref"]]
        check(model("baseline_reproduction_attempt_result", self.attempt(self.request())))
        del self.f.documents[self.before["workspace_state_ref"]["manifest_ref"]]
        with self.assertRaises(KeyError):
            check(model("baseline_reproduction_attempt_result", self.attempt(self.request())))

    def test_valid_saved_history_checks_request_git_identity(self):
        self.f.retain(self.attempt(self.request("reset", target_state_ref=self.other)))
        self.f.gate(documents=True)
        del self.f.documents[self.other["workspace_state_ref"]["manifest_ref"]]
        with self.assertRaises(KeyError):
            self.f.gate(documents=True)

    def test_failed_validation_can_retain_request_for_repair(self):
        self.f.retain(self.attempt(self.request()), status="needs_revision")
        del self.f.documents[self.before["workspace_state_ref"]["manifest_ref"]]
        self.f.gate(documents=True)

    def test_identity_availability_does_not_decide_execution_repo_authority(self):
        other_repo = deepcopy(self.other)
        other_repo["repo_id"] = "b"
        document = self.f.save({"repositories": [{"repo_id": "b", "git": {"head_commit_sha": "b" * 40}}]})
        other_repo["workspace_state_ref"].update(manifest_ref=document["ref"], manifest_sha256=document["sha256"])
        request = GitOperationRequestDocument.model_validate(self.request("merge", source_state_refs=[other_repo])).root
        validate_git_operation_request(request, read_document=self.f.reader)


if __name__ == "__main__":
    unittest.main()
