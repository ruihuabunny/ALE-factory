"""Availability policy across saved refs, copied metadata and router venv reuse."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from workflow_workspace_fixtures import WorkflowFixture
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.validation.env_building_and_baseline_reproduction.common import validate_call_files
from src.contracts.validation.env_building_and_baseline_reproduction.agent_context import prepare_agent_context
from src.contracts.validation.env_building_and_baseline_reproduction.reference_checks import read_nonempty_reference
from src.stages.env_building_and_baseline_reproduction.sandbox_execution import WorkflowSandbox
from src.stages.env_building_and_baseline_reproduction import sandbox_execution


class AvailableReferencesTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)

    def test_report_metadata_is_not_an_exact_copy_requirement(self):
        result = self.f.attempt()
        result["workspace"]["workflow"]["paper_ids"].reverse()
        repository = result["repository_states"][0]["repository"]
        repository["paper_ids"].reverse()
        repository["commit_sha"] = "e" * 40
        repository["snapshot_ref"] += "-saved-copy"
        self.f.check(result, materials=True)

    def test_unknown_repo_reference_still_fails(self):
        result = self.f.attempt()
        result["repository_states"][0]["repository"]["repo_id"] = "unknown"
        with self.assertRaises(ValueError):
            self.f.check(result, materials=True)

    def test_resume_refs_can_have_independent_addresses_and_metadata(self):
        self.f.retain()
        old = deepcopy(self.f.history["resume"]["state_ref"])
        saved = self.f.save({"retained": "checkpoint observation at another address"})
        alias = dict(old, manifest_ref=saved["ref"], manifest_sha256="0" * 64)
        resume = self.f.history["resume"]
        resume["source_state_refs"] = []
        resume["repository_resumes"][0]["source_state_refs"] = [self.f.selector(self.f.repos[0], alias)]
        self.f.gate(documents=True)
        self.f.documents[saved["ref"]] = b"{}"
        self.f.gate(documents=True)
        self.f.documents[saved["ref"]] = b" \n"
        with self.assertRaisesRegex(ValueError, "empty"):
            self.f.gate(documents=True)
        del self.f.documents[saved["ref"]]
        with self.assertRaises(KeyError):
            self.f.gate(documents=True)

    def call_files(self, *, writable=False, selected=None, runtime=None):
        root = Path(__file__).resolve().parents[1]
        return validate_call_files(runtime_context=runtime or self.f.runtime(),
            workspace_binding=self.f.ws, writable=writable, workspace=self.f.workspace,
            run_dir=self.f.root / "router-records", project_root=root,
            prompt_path=root / "src/agents/prompts/env_building_and_baseline_reproduction/router.md",
            schema_path=root / "schemas/env_building_and_baseline_reproduction/baseline_reproduction_routing_decision.schema.json",
            output_model=CONTRACT_MODELS["baseline_reproduction_routing_decision"],
            repository_bindings=[dict(repository=repo) for repo in self.f.repos], selected_repositories=selected)

    def test_router_and_unselected_repo_do_not_require_live_venv(self):
        (self.f.workspace / "repos/b/.venv").symlink_to(self.f.workspace / "repos/b/retained-env")
        self.assertEqual(self.call_files()[2]["writable_roots"], [])
        access = self.call_files(writable=True, selected=[self.f.repos[0]])[2]
        self.assertEqual(access["writable_roots"], [str(self.f.workspace / "repos/a")])
        with self.assertRaisesRegex(ValueError, "venv"):
            self.call_files(writable=True, selected=[self.f.repos[1]])

    def test_copied_repo_metadata_does_not_change_authorized_paths(self):
        runtime = self.f.runtime()
        runtime["repository_runtime"][0]["repository"]["repo_path"] = "repos/other-copy"
        selected = deepcopy(self.f.repos[0])
        selected["paper_ids"].reverse()
        selected["repo_path"] = "repos/another-copy"
        access = self.call_files(writable=True, selected=[selected], runtime=runtime)[2]
        self.assertEqual(access["writable_roots"], [str(self.f.workspace / "repos/a")])
        self.assertEqual(access["repository_runtime"][0]["repository_path"], str(self.f.workspace / "repos/a"))

    def sandbox(self):
        sandbox = object.__new__(WorkflowSandbox)
        sandbox.workspace = WorkspaceRef.model_validate(self.f.ws)
        sandbox.directory = self.f.root / "sandbox"
        (sandbox.directory / "inputs").mkdir(parents=True)
        sandbox.input_copies, sandbox.output_copies = {}, {}
        sandbox.read_document = self.f.reader
        return sandbox

    def test_sandbox_available_bytes_ignore_declared_and_cached_hashes(self):
        sandbox = self.sandbox()
        reference = self.f.save({"observation": "available environment"})
        reference["sha256"] = "0" * 64
        expected = read_nonempty_reference(DocumentRef.model_validate(reference), self.f.reader)
        locations = sandbox._documents({"environment": reference})
        self.assertEqual(len(locations), 1)
        self.assertEqual(Path(locations[0]["host_path"]).read_bytes(), expected)
        self.assertEqual(sandbox.document_diagnostics, [])
        Path(locations[0]["host_path"]).write_bytes(b'{"observation":"retained copy"}')
        locations = sandbox._documents(reference)
        self.assertEqual(Path(locations[0]["host_path"]).read_bytes(), b'{"observation":"retained copy"}')
        self.assertEqual(sandbox.document_diagnostics, [])
        # A separate readable source keeps its own bytes even if a filename
        # from a previous materialization is already occupied by another copy.
        other = self.f.save(expected)
        locations = sandbox._documents(other)
        self.assertEqual(Path(locations[0]["host_path"]).read_bytes(), expected)

    def test_saved_directory_index_does_not_expand_old_payloads(self):
        sandbox = self.sandbox()
        missing = dict(ref="fixture://old-ignored-payload", sha256="0" * 64)
        index = self.f.save(dict(root_path=".", entries=[dict(path="repos/a/cache/output", content_ref=missing)]))
        locations = sandbox._documents({"files_manifest_ref": index, "ignored_paths": [missing]})
        self.assertEqual([row["ref"] for row in locations], [index["ref"]])
        self.assertEqual(sandbox.document_diagnostics, [])

    def test_failed_worker_output_and_logs_precede_recursive_checkpoint_expansion(self):
        sandbox = self.sandbox()
        record = self.f.retain(status="needs_revision")
        checkpoint = self.f.save(b"c" * 800)
        record["result_ref"] = self.f.save(dict(checkpoint=checkpoint))
        record["raw_output_ref"] = self.f.save(b"worker output")
        record["execution_log_ref"] = self.f.save(b"command log")
        events = self.f.save(b"runner events")
        runtime = self.f.save(dict(runtime_logs={"events.jsonl": events}))
        artifact = self.f.save(b"saved output")
        report = self.f.save(dict(items=[dict(stored_ref=artifact)]))
        record["validation_ref"] = self.f.save(dict(runtime_ref=runtime, artifact_report_ref=report))
        _, _, build, history = self.f.inputs()
        view = prepare_agent_context(build, history, worker_repo_ids=["a"], read_document=self.f.reader)
        required = [record["result_ref"], record["raw_output_ref"], record["execution_log_ref"],
                    record["validation_ref"], runtime, report, events, artifact]
        limit = sum(len(self.f.documents[ref["ref"]]) for ref in required)
        with patch.object(sandbox_execution, "_INPUT_BYTE_LIMIT", limit):
            locations = sandbox._documents({"agent_context": view})
        self.assertEqual({row["ref"] for row in locations}, {ref["ref"] for ref in required})
        self.assertEqual([row["ref"] for row in sandbox.document_diagnostics], [checkpoint["ref"]])

    def test_oversized_document_does_not_use_space_reserved_for_smaller_files(self):
        sandbox = self.sandbox()
        large, small = self.f.save(b"oversized"), self.f.save(b"ok")
        with patch.object(sandbox_execution, "_INPUT_BYTE_LIMIT", 2):
            locations = sandbox._documents([large, small])
        self.assertEqual([row["ref"] for row in locations], [small["ref"]])
        self.assertEqual([row["ref"] for row in sandbox.document_diagnostics], [large["ref"]])

    def test_sandbox_records_missing_and_empty_materials(self):
        sandbox = self.sandbox()
        empty = self.f.save(b" \n")
        missing = dict(ref="fixture://missing", sha256="0" * 64)
        self.assertEqual(sandbox._documents([empty, missing]), [])
        self.assertEqual({row["ref"] for row in sandbox.document_diagnostics}, {empty["ref"], missing["ref"]})


if __name__ == "__main__":
    unittest.main()
