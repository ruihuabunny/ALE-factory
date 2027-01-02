"""Capture contracts preserve missing-state diagnostics without equality gates."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from pydantic import ValidationError

from src.contracts.models.env_building_and_baseline_reproduction.git_capture import (
    GitCaptureRequest, GitCaptureResult,
)
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS, validate_json
from src.contracts.validation.env_building_and_baseline_reproduction.git_capture import validate_git_capture_result


class GitCaptureContractTests(unittest.TestCase):
    def setUp(self):
        self.documents = {}
        self.before = self.state("older-input")
        self.after = self.state("observed-output")
        self.checkpoint = self.save("checkpoint", b'{"commit":"saved"}')
        self.value = dict(
            request=dict(capture_id="capture-1", phase="attempt_end", workspace_id="ws",
                         input_state_ref=self.before),
            status="captured", state_ref=self.after, git_checkpoint_ref=self.checkpoint,
            diagnostics=[],
        )

    def save(self, name, raw):
        reference = dict(ref="fixture://" + name, sha256=sha256(raw).hexdigest())
        self.documents[reference["ref"]] = raw
        return reference

    def state(self, name):
        # Availability does not require a complete manifest or its dependencies.
        document = self.save(name, json.dumps({"saved": name}).encode())
        return dict(workspace_id="ws", state_id=name, manifest_ref=document["ref"],
                    manifest_sha256=document["sha256"])

    def read(self, reference):
        return self.documents[reference.ref]

    def failed(self):
        value = deepcopy(self.value)
        value.update(status="failed", state_ref=None, diagnostics=[dict(
            step="capture", error_type="OSError", error="manifest could not be saved")])
        return value

    def test_registered_contracts_round_trip_all_capture_phases(self):
        self.assertIs(CONTRACT_MODELS["git_capture_request"], GitCaptureRequest)
        self.assertIs(CONTRACT_MODELS["git_capture_result"], GitCaptureResult)
        for phase in ("attempt_end", "post_operations", "environment_build"):
            with self.subTest(phase=phase):
                value = deepcopy(self.value)
                value["request"]["phase"] = phase
                parsed = validate_json("git_capture_result", json.dumps(value))
                self.assertEqual(validate_git_capture_result(parsed, read_document=self.read), parsed)

    def test_historical_nonempty_refs_need_not_equal_each_other(self):
        result = validate_git_capture_result(self.value, read_document=self.read)
        self.assertNotEqual(result.request.input_state_ref, result.state_ref)
        self.assertEqual(result.state_ref.state_id, "observed-output")

    def test_same_state_ref_and_absent_input_are_allowed(self):
        for before in (self.after, None):
            with self.subTest(input=before):
                value = deepcopy(self.value)
                value["request"]["input_state_ref"] = before
                validate_git_capture_result(value, read_document=self.read)

    def test_cross_workspace_input_or_output_is_rejected(self):
        for location in ("input", "output"):
            with self.subTest(location=location):
                value = deepcopy(self.value)
                state = value["request"]["input_state_ref"] if location == "input" else value["state_ref"]
                state["workspace_id"] = "other-workspace"
                with self.assertRaisesRegex(ValueError, "another workspace"):
                    validate_git_capture_result(value)

    def test_captured_requires_a_state_but_allows_archival_diagnostics(self):
        value = deepcopy(self.value)
        value["state_ref"] = None
        with self.assertRaisesRegex(ValueError, "requires a saved state"):
            validate_git_capture_result(value)
        value["state_ref"] = self.after
        value["diagnostics"] = [dict(step="archive", error_type="OSError", error="optional copy missing")]
        validate_git_capture_result(value, read_document=self.read)

    def test_failed_capture_retains_checkpoint_receipt_and_missing_state(self):
        result = validate_git_capture_result(self.failed(), read_document=self.read)
        self.assertIsNone(result.state_ref)
        self.assertIsNotNone(result.git_checkpoint_ref)
        self.assertEqual(result.diagnostics[0].step, "capture")

    def test_failed_capture_requires_null_state_and_diagnostic(self):
        for update, message in ((dict(state_ref=self.before), "cannot claim a current state"),
                                (dict(diagnostics=[]), "requires a concrete diagnostic")):
            with self.subTest(update=update):
                value = self.failed()
                value.update(update)
                with self.assertRaisesRegex(ValueError, message):
                    validate_git_capture_result(value)

    def test_missing_or_blank_declared_references_are_rejected(self):
        refs = (self.before["manifest_ref"], self.after["manifest_ref"], self.checkpoint["ref"])
        for reference in refs:
            original = self.documents[reference]
            for raw in (None, b"", b" \n"):
                with self.subTest(reference=reference, raw=raw):
                    if raw is None:
                        del self.documents[reference]
                    else:
                        self.documents[reference] = raw
                    with self.assertRaises((KeyError, ValueError)):
                        validate_git_capture_result(self.value, read_document=self.read)
                    self.documents[reference] = original

    def test_checkpoint_file_is_opaque_even_when_json_value_is_empty(self):
        for raw in (b"{}", b"[]", b"null", b'""'):
            with self.subTest(raw=raw):
                self.documents[self.after["manifest_ref"]] = raw
                result = validate_git_capture_result(self.value, read_document=self.read)
                self.assertEqual(result.state_ref.manifest_ref, self.after["manifest_ref"])

    def test_without_reader_no_storage_access_is_claimed(self):
        self.documents.clear()
        result = validate_git_capture_result(json.dumps(self.value))
        self.assertEqual(result.status, "captured")

    def test_unknown_capture_phase_is_rejected(self):
        value = deepcopy(self.value)
        value["request"]["phase"] = "router"
        with self.assertRaises(ValidationError):
            validate_git_capture_result(value)


if __name__ == "__main__":
    unittest.main()
