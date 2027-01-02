"""Independent capture publication and unsafe-collector lifecycle regressions."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.contracts.models.env_building_and_baseline_reproduction.git_capture import (
    GitCaptureRequest, GitCaptureResult,
)
from src.contracts.models.workspace import WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.git_capture import validate_git_capture_result
from src.sandbox.runner import SandboxCleanupError
from src.stages.env_building_and_baseline_reproduction import baseline_reproduction as stage
from src.stages.env_building_and_baseline_reproduction.git_capture import collect_git_state
from src.stages.env_building_and_baseline_reproduction.stage_records import write_json
import test_baseline_reproduction_stage as stage_fixture


class GitCapturePublicationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="git-capture-stage-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.before = self.saved_state("older")
        self.after = self.saved_state("observed")
        self.request = GitCaptureRequest(capture_id="attempt:1:post-operations",
            phase="post_operations", workspace_id="ws", input_state_ref=self.before)
        self.output = self.root / "attempts" / "0001" / "git_operations"
        self.registered = self.root / "registered.json"

    def saved_state(self, name):
        reference = write_json(self.root / (name + ".json"), {"saved_state": name}, record_root=self.root)
        return WorkspaceStateRef(workspace_id="ws", state_id=name,
            manifest_ref=reference.ref, manifest_sha256=reference.sha256)

    def read(self, reference):
        return Path(reference.ref).read_bytes()

    def publish(self, state):
        write_json(self.registered, state, record_root=self.root)

    def collect(self, **changes):
        arguments = dict(output_dir=self.output, record_root=self.root,
            capture_state=lambda: self.after, read_document=self.read, register=self.publish)
        arguments.update(changes)
        return collect_git_state(self.request, **arguments)

    def receipt(self, run):
        return validate_git_capture_result(self.read(run.result_ref), read_document=self.read)

    def test_success_creates_output_directory_and_publishes_typed_observation(self):
        self.assertFalse(self.output.exists())
        run = self.collect()
        self.assertEqual(self.receipt(run).state_ref, self.after)
        self.assertEqual(WorkspaceStateRef.model_validate_json(self.registered.read_bytes()), self.after)
        self.assertEqual(run.observed_state_ref, self.after)
        self.assertIsNone(run.error)
        self.assertIsNone(run.failed_step)
        self.assertNotEqual(run.result.state_ref, run.result.request.input_state_ref)

    def test_capture_failure_retains_automatic_checkpoint_receipt(self):
        def unavailable():
            raise OSError("state manifest could not be saved")
        checkpoint = {"number": 1, "output_commits": {"a": "c" * 40}}
        run = self.collect(checkpoint=lambda: checkpoint, capture_state=unavailable)
        saved = self.receipt(run)
        self.assertEqual(saved.status, "failed")
        self.assertIsNone(saved.state_ref)
        self.assertIsNone(run.observed_state_ref)
        self.assertIsNotNone(saved.git_checkpoint_ref)
        self.assertIn(b'"output_commits"', self.read(saved.git_checkpoint_ref))
        self.assertEqual(saved.diagnostics[0].error, "state manifest could not be saved")
        self.assertEqual(run.failed_step, "capture")
        self.assertFalse(self.registered.exists())

    def test_blank_observation_is_not_published_as_registered_state(self):
        Path(self.after.manifest_ref).write_bytes(b" \n")
        run = self.collect()
        self.assertEqual(self.receipt(run).status, "failed")
        self.assertIsNone(run.result.state_ref)
        self.assertEqual(run.observed_state_ref, self.after)
        self.assertEqual(run.failed_step, "validation")
        self.assertFalse(self.registered.exists())

    def test_registry_failure_retains_observation_without_claiming_current_state(self):
        # Immutable publication refuses to overwrite the existing registry entry.
        write_json(self.registered, self.before, record_root=self.root)
        run = self.collect()
        self.assertIsNone(self.receipt(run).state_ref)
        self.assertEqual(run.observed_state_ref, self.after)
        self.assertEqual(run.failed_step, "registry")
        self.assertIsInstance(run.error, FileExistsError)
        self.assertEqual(WorkspaceStateRef.model_validate_json(self.registered.read_bytes()), self.before)

    def test_receipt_publication_failure_propagates_without_success_return(self):
        self.output.mkdir(parents=True)
        existing = write_json(self.output / "git_capture.json", {"preserved": "existing receipt"}, record_root=self.root)
        original = self.read(existing)
        with self.assertRaises(FileExistsError):
            self.collect()
        self.assertEqual(self.read(existing), original)
        # Even if state registration completed, no returned run can misrepresent
        # an unpublished receipt as a successful collector outcome.
        self.assertEqual(WorkspaceStateRef.model_validate_json(self.registered.read_bytes()), self.after)


class GitCaptureCleanupTests(unittest.TestCase):
    def test_collector_cleanup_uncertainty_preserves_raw_result_then_stops_workspace_reads(self):
        case = stage_fixture.StageLoopTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        run = case.stage_run
        run.options = stage_fixture.options(attempt_limit=1)
        error = SandboxCleanupError("collector writers could not be joined", name="fixture", state_dir=case.root)
        with patch.object(stage.workspace_state, "capture_workspace_state", side_effect=error), \
                patch.object(run, "preserve_artifacts", wraps=run.preserve_artifacts) as preserve_artifacts:
            with self.assertRaises(SandboxCleanupError) as caught:
                run.loop()
        self.assertIs(caught.exception, error)
        # Output and artifacts are saved after worker cleanup, before the
        # independent collector starts. Its failure stops all subsequent work.
        preserve_artifacts.assert_called_once()
        self.assertTrue((case.root / "attempts/0001/artifacts/index.json").is_file())
        self.assertEqual(run.records, [])
        self.assertIsNone(run.finalisation)
        self.assertEqual((case.root / "attempts/0001/output/raw_output.json").read_bytes(), case.raw[0])
        result = GitCaptureResult.model_validate_json(
            (case.root / "attempts/0001/agent/git_capture.json").read_bytes())
        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.state_ref)
        self.assertEqual(result.diagnostics[0].step, "capture")
        self.assertEqual(result.diagnostics[0].error_type, "SandboxCleanupError")
        self.assertEqual(run.routers, 1)


if __name__ == "__main__":
    unittest.main()
