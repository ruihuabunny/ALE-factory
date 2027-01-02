"""P03: resume references are saved evidence, not predecessor-equality gates."""
import unittest

from workflow_workspace_fixtures import WorkflowFixture
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


class ResumeReferenceTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)

    def test_recapture_without_git_changes_needs_no_preparation_log(self):
        for has_attempt in (False, True):
            with self.subTest(has_attempt=has_attempt):
                if has_attempt:
                    self.f.retain()
                previous = (self.f.history["latest"]["output_state_ref"] if has_attempt else self.f.initial)
                recaptured = self.f.state("recaptured-" + str(has_attempt))
                self.assertNotEqual(recaptured, previous)
                self.f.history["resume"] = self.f.resume(recaptured)
                self.assertIsNone(self.f.history["resume"]["preparation_log_ref"])
                self.f.gate(documents=True)
                self.f.check(self.f.attempt("t"), seq="t", materials=True)

    def test_resume_can_use_historical_environment_and_new_observations_without_log(self):
        self.f.retain()
        resume = self.f.history["resume"]
        row = resume["repository_resumes"][1]
        row["environment"]["manifest_ref"] = self.f.save({"repo_id": "b", "packages": {"fixture": "old"}})
        row["environment"]["environment_id"] = "historical-b"
        row["environment"]["runtimes"][0].update(version="3.11", working_directory="repos/b/experiment")
        self.assertIsNone(row["preparation_log_ref"])
        self.assertIsNone(resume["preparation_log_ref"])
        self.f.gate(documents=True)

    def test_resume_checkpoint_must_be_readable_and_nonblank(self):
        for content in (None, b"", b" \n", b"{}", b"[]"):
            with self.subTest(content=content):
                state = self.f.state("bad-resume")
                self.f.history["resume"] = self.f.resume(state)
                if content is None:
                    del self.f.documents[state["manifest_ref"]]
                else:
                    self.f.documents[state["manifest_ref"]] = content
                if content is None or not content.strip():
                    with self.assertRaises(KeyError if content is None else ValueError):
                        self.f.gate(documents=True)
                else:
                    self.f.gate(documents=True)

    def test_declared_environment_manifests_and_optional_logs_must_exist_and_be_nonblank(self):
        for field in ("environment", "whole_log", "repo_log"):
            for content in (None, b"", b" \t\n"):
                with self.subTest(field=field, content=content):
                    self.f.history["resume"] = self.f.resume(self.f.initial)
                    resume = self.f.history["resume"]
                    ref = self.f.save(b"saved record" if content is None else content)
                    if content is None:
                        del self.f.documents[ref["ref"]]
                    if field == "environment":
                        resume["repository_resumes"][1]["environment"]["manifest_ref"] = ref
                    elif field == "whole_log":
                        resume["preparation_log_ref"] = ref
                    else:
                        resume["repository_resumes"][1]["preparation_log_ref"] = ref
                    with self.assertRaises(KeyError if content is None else ValueError):
                        self.f.gate(documents=True)

    def test_null_capture_with_gaps_allows_worker_input(self):
        self.f.retain()
        resume = self.f.history["resume"]
        resume.update(state_ref=None, pending_checks=["Post-operation capture failed."])
        for row in resume["repository_resumes"]:
            row.update(state_ref=None, pending_checks=["Capture unavailable; inspect actual files."])
        self.f.gate(documents=True)
        validation.prepare_worker_call("reproduce_sequence", *self.f.inputs(), self.f.request(), None,
                                       read_document=self.f.reader)

    def test_foreign_workspace_and_repo_selector_still_rejected(self):
        for owner in ("workspace", "repo"):
            with self.subTest(owner=owner):
                self.f.history["resume"] = self.f.resume(self.f.initial)
                if owner == "workspace":
                    self.f.history["resume"]["state_ref"]["workspace_id"] = "foreign"
                else:
                    self.f.history["resume"]["repository_resumes"][0]["state_ref"]["repo_id"] = "b"
                with self.assertRaises(ValueError):
                    self.f.gate(documents=True)


if __name__ == "__main__":
    unittest.main()
