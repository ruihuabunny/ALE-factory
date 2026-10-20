"""Conservative workflow handoff when only repo checkpoint references survive."""
from copy import deepcopy
import json
import unittest

from workflow_workspace_fixtures import WorkflowFixture, evidence, model
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation
from src.contracts.validation.env_building_and_baseline_reproduction.repo_environment_semantics import aggregate_workflow_readiness
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import validate_resume_documents
from src.stages.env_building_and_baseline_reproduction.connect_reproduction_history_context import initial_reproduction_resume


class WorkflowEnvironmentFallbackTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        value = deepcopy(self.f.build)
        for record in value["builds"]:
            unit = record["result"]
            repo = next(row for row in self.f.repos if row["repo_id"] == unit["scope"]["repo_id"])
            unit["output_state_ref"] = self.f.selector(repo, self.f.state("build-" + repo["repo_id"]))
            unit.update(execution_status="completed", execution_log_ref=self.f.save({"returncode": 0}))
            unit["checks"] = [dict(check_id="runtime", kind="runtime", sequence_id=None,
                requirement_ids=[], required_for_readiness=True, checked_state_ref=deepcopy(unit["output_state_ref"]),
                result=dict(status="pass", scope="Runtime", reason="Recorded execution",
                            evidence=[evidence("runtime")], pending_checks=[]))]
            for row in unit["readiness"]:
                row.update(status="ready", check_ids=["runtime"], reason="Recorded runtime check passed")
            record["build_ref"] = self.f.save(unit)
        value.update(execution_status="completed", output_state_ref=self.f.state("workflow-final"))
        self.build = model("workflow_env_build_result", value)
        self.workspace = WorkspaceRef.model_validate(self.f.ws)

    def aggregate(self, *, missing_checkpoint=True):
        if missing_checkpoint:
            self.build.output_state_ref = None
        self.build.readiness = aggregate_workflow_readiness(self.build.builds,
            self.build.sequence_repository_bindings, output_state_ref=self.build.output_state_ref)
        return self.build

    def validate(self):
        validation.validate_workflow_environment_documents(self.build, read_document=self.f.reader)
        validation.make_manifest_output_check(read_document=self.f.reader,
            workspaces={self.workspace.workspace_id: self.workspace})(self.build)

    def test_ready_repo_refs_survive_without_claiming_a_whole_checkpoint(self):
        refs = [record.result.output_state_ref for record in self.build.builds]
        self.aggregate()
        self.validate()
        self.assertEqual([row.status for row in self.build.readiness], ["unknown", "unknown"])
        self.assertTrue(all(row.status == "ready" for record in self.build.builds for row in record.result.readiness))
        self.assertTrue(all("No final whole-workspace checkpoint" in row.reason for row in self.build.readiness))
        resume = initial_reproduction_resume(self.build,
            reproduction_context=ReproductionContext.model_validate(self.f.context))
        self.assertIsNone(resume.state_ref)
        self.assertEqual([row.state_ref for row in resume.repository_resumes], refs)
        self.assertEqual([row.source_state_refs for row in resume.repository_resumes], [[ref] for ref in refs])
        validate_resume_documents(resume, read_document=self.f.reader)
        self.f.history["resume"] = resume.model_dump(mode="json")
        self.f.build = self.build.model_dump(mode="json")
        # The real next-call gate accepts the conservative handoff.
        self.f.gate(documents=True)

    def test_final_checkpoint_keeps_ready_aggregation(self):
        self.aggregate(missing_checkpoint=False)
        self.validate()
        self.assertEqual([row.status for row in self.build.readiness], ["ready", "ready"])

    def test_missing_checkpoint_cannot_claim_workflow_ready(self):
        self.aggregate()
        self.build.readiness[0].status = "ready"
        with self.assertRaisesRegex(ValueError, "final checkpoint availability"):
            self.validate()

    def test_known_failure_and_missing_repo_remain_visible(self):
        self.build.builds[1].result.readiness[0].status = "not_ready"
        self.aggregate()
        self.validate()
        self.assertEqual([row.status for row in self.build.readiness], ["not_ready", "unknown"])
        self.build.builds.pop()
        self.aggregate()
        self.validate()
        self.assertEqual([row.status for row in self.build.readiness], ["unknown", "unknown"])
        self.assertEqual([row.repo_id for row in self.build.readiness[0].missing_repositories], ["b"])

    def test_fallback_refs_do_not_require_hash_equality_or_nested_materials(self):
        self.aggregate()
        reference = self.build.builds[0].result.output_state_ref.workspace_state_ref
        manifest = json.loads(self.f.documents[reference.manifest_ref])
        bundle = manifest["repositories"][0]["git"]["history"]["bundle_ref"]
        self.f.documents.pop(bundle["ref"])
        self.validate()
        # A nonempty saved observation is enough; the original hash is not a gate.
        self.f.documents[reference.manifest_ref] = b'{"retained":"repo build checkpoint"}'
        self.validate()

    def test_fallback_repo_refs_must_exist_and_be_nonempty(self):
        self.aggregate()
        for record in self.build.builds:
            ref = record.result.output_state_ref.workspace_state_ref.manifest_ref
            original = self.f.documents.pop(ref)
            with self.subTest(repo=record.result.scope.repo_id, case="missing"), self.assertRaises(KeyError):
                self.validate()
            for empty in (b" \n", b"{}", b"null"):
                self.f.documents[ref] = empty
                with self.subTest(repo=record.result.scope.repo_id, case=empty), self.assertRaises(ValueError):
                    self.validate()
            self.f.documents[ref] = original


if __name__ == "__main__":
    unittest.main()
