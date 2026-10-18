"""Only content availability gates artifacts; current paths may evolve each round."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_baseline_artifact_retention as retention
import test_baseline_result_gates as gates
import test_baseline_finalise as final_fixture
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionArtifact, ReproductionRecordRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionArtifactBinding
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.validation.env_building_and_baseline_reproduction.run import validate_manifest_references
from src.stages.env_building_and_baseline_reproduction import artifacts, registry, finalise
from src.stages.env_building_and_baseline_reproduction.stage_records import workspace_exclusive, write_bytes


class CurrentArtifactTests(unittest.TestCase):
    setUp = retention.ArtifactRetentionTests.setUp
    capture = retention.ArtifactRetentionTests.capture
    route = retention.ArtifactRetentionTests.route
    candidate = retention.ArtifactRetentionTests.candidate
    runtime_output = retention.ArtifactRetentionTests.runtime_output
    worker = retention.ArtifactRetentionTests.worker
    artifact = retention.ArtifactRetentionTests.artifact
    reports = retention.ArtifactRetentionTests.reports
    run_worker = retention.ArtifactRetentionTests.run_worker
    sandbox = retention.ArtifactRetentionTests.sandbox

    def test_two_rounds_same_path_id_and_stale_hash_use_current_bytes(self):
        def generated(**kw):
            value = self.candidate(kw)
            artifact = self.artifact("changing.txt", f"round {kw['request']['attempt_index']}".encode())
            artifact["content_ref"]["sha256"] = "0" * 64
            value["artifacts"] = [artifact]
            self.runtime_output(kw, value)
            return retention.BaselineReproductionAttemptResult.model_validate(value)
        self.run_worker(generated, attempts=2)
        self.assertEqual([r.contract_status for r in self.stage_run.records], ["valid", "valid"])
        for n, record in enumerate(self.stage_run.records, 1):
            candidate = json.loads(self.stage_run.read(record.result_ref))
            raw = json.loads(self.stage_run.read(record.raw_output_ref))
            saved = DocumentRef.model_validate(candidate["artifacts"][0]["content_ref"])
            self.assertEqual(self.stage_run.read(saved), f"round {n}".encode())
            self.assertEqual(saved.sha256, sha256(f"round {n}".encode()).hexdigest())
            self.assertEqual(raw["artifacts"][0]["content_ref"]["sha256"], "0" * 64)
            self.assertNotEqual(saved.ref, raw["artifacts"][0]["content_ref"]["ref"])

    def test_sandbox_ignores_stale_copies_for_live_host_and_guest_paths(self):
        manager = self.sandbox()
        artifact = self.artifact("mutable.txt", b"new bytes")
        current = DocumentRef.model_validate(artifact["content_ref"]).model_copy(update={"sha256": "0" * 64})
        old = write_bytes(manager.directory / "outputs" / "old-copy", b"old bytes", record_root=manager.directory)
        for path in (current.ref, str(manager.controller.paths.guest_path(Path(current.ref)))):
            ref = current.model_copy(update={"ref": path})
            manager.output_copies[(path, ref.sha256)] = old
            manager.input_copies[(path, ref.sha256)] = old
            with workspace_exclusive(self.session) as access:
                self.assertEqual(manager.read_artifact(ref, access=access), b"new bytes")
            Path(current.ref).unlink()
            with workspace_exclusive(self.session) as access:
                with self.assertRaises((ValueError, OSError)):
                    manager.read_artifact(ref, access=access)
            Path(current.ref).write_bytes(b"new bytes")
            locations = manager._documents({"artifacts": [{**artifact, "content_ref": ref.model_dump(mode="json")} ]})
            self.assertEqual(Path(locations[0]["host_path"]).read_bytes(), b"new bytes")

    def test_content_location_alone_is_enough_to_preserve_a_rejected_artifact(self):
        def generated(**kw):
            value = self.candidate(kw)
            artifact = self.artifact("minimal.txt")
            value["artifacts"] = [{"content_ref": {"ref": artifact["content_ref"]["ref"]}}]
            directory = self.runtime_output(kw, value)
            raise retention.CodexRunError("invalid_output", "Metadata incomplete", directory)
        self.run_worker(generated)
        row = self.reports()[0]["items"][0]
        self.assertEqual(row["registration_status"], "registered", row["error"])
        self.assertEqual(Path(row["stored_ref"]["ref"]).read_bytes(), b"actual experiment output\n")
        self.assertEqual(self.stage_run.records[0].contract_status, "needs_revision")

    def test_empty_item_does_not_hide_later_nonempty_item(self):
        def generated(**kw):
            value = self.candidate(kw)
            value["artifacts"] = [self.artifact("empty.txt", b" \n"), self.artifact("valid.txt")]
            self.runtime_output(kw, value)
            return retention.BaselineReproductionAttemptResult.model_validate(value)
        self.run_worker(generated)
        first, second = self.reports()[0]["items"]
        self.assertEqual(first["registration_status"], "failed")
        self.assertEqual(second["registration_status"], "registered")


class ArtifactGateTests(unittest.TestCase):
    setUp = gates.BaselineAttemptGateTests.setUp
    gate = gates.BaselineAttemptGateTests.gate
    raw = gates.BaselineAttemptGateTests.raw

    def artifact(self, raw=b"not a directory-manifest schema"):
        reference = self.f.save(raw)
        reference["sha256"] = "0" * 64
        return ReproductionArtifact.model_validate(dict(instance_id="same-id", artifact_id="new-unplanned-output",
            content_kind="manifest", content_ref=reference, repository_ids=["other-repo", "other-repo"],
            captured_state_ref=dict(workspace_id="old-workspace", state_id="old", manifest_ref="missing:state", manifest_sha256="0" * 64),
            source_record_ref=dict(document_ref=dict(ref="missing:source", sha256="0" * 64), pointer="not-a-pointer"),
            description="Descriptive metadata does not gate an available artifact."))

    def test_metadata_duplicates_and_missing_membership_do_not_gate_content(self):
        candidate = self.raw()
        candidate.artifacts = [self.artifact(), self.artifact()]
        candidate.milestone_executions[0].output_artifact_instance_ids = ["not-in-array"]
        candidate.sequences[0].reference_artifact_instance_ids = ["not-in-array"]
        for extra in ({}, {"workspaces": {self.workspace.workspace_id: self.workspace}}):
            self.assertEqual(self.gate(**extra)(candidate.model_dump_json()), candidate)
        validate_manifest_references(candidate.artifacts[0], read_document=self.f.reader,
            workspaces={}, directory_artifact_ids=["different-id"])

    def test_only_missing_or_empty_content_fails_the_artifact_gate(self):
        for raw in (b"", b" \n", None):
            for full in (False, True):
                with self.subTest(raw=raw, full=full):
                    candidate = self.raw()
                    artifact = self.artifact(b"exists" if raw is None else raw)
                    if raw is None:
                        del self.f.documents[artifact.content_ref.ref]
                    candidate.artifacts = [artifact]
                    with self.assertRaises((KeyError, ValueError)):
                        self.gate(**({"workspaces": {self.workspace.workspace_id: self.workspace}} if full else {}))(candidate.model_dump_json())

    def test_reuse_accepts_generic_manifest_and_stale_source_hash(self):
        artifact = self.artifact()
        document = self.f.save(dict(artifact=artifact.model_dump(mode="json")))
        document["sha256"] = "0" * 64
        source = ReproductionRecordRef(document_ref=DocumentRef.model_validate(document), pointer="/artifact")
        for directory in (False, True):
            reused = artifacts.reuse_artifact(source, instance_id="same-id", is_directory_manifest=directory, read_document=self.f.reader)
            self.assertEqual(reused.content_ref, artifact.content_ref)

    def test_unavailable_history_binding_does_not_demand_old_state_or_source(self):
        artifact = self.artifact()
        binding = ReproductionArtifactBinding(binding_id="b", source_record_ref=artifact.source_record_ref,
            artifact=artifact, availability="stored", repository_ids=["unknown"], workspace_paths=[],
            checked_state_ref=artifact.captured_state_ref, evidence=[], usage_note="debug")
        validate_manifest_references(binding, read_document=self.f.reader, workspaces={})
        del self.f.documents[artifact.content_ref.ref]
        binding.availability = "unavailable"
        validate_manifest_references(binding, read_document=self.f.reader, workspaces={})


class ArtifactFinalisationTests(unittest.TestCase):
    setUp = final_fixture.FinaliseTests.setUp
    reader = final_fixture.FinaliseTests.reader
    retain = final_fixture.FinaliseTests.retain
    arguments = final_fixture.FinaliseTests.arguments
    report = final_fixture.FinaliseTests.report

    def artifact(self):
        return dict(instance_id="debug", artifact_id=None, content_kind="file", content_ref=self.f.save(b"debug output"),
            repository_ids=[], captured_state_ref=None, source_record_ref=None, description="Retain for debugging")

    def test_rejected_attempt_still_contributes_available_artifacts(self):
        attempt = self.f.attempt()
        attempt["artifacts"] = [self.artifact()]
        self.retain(attempt, status="needs_revision")
        outcome = finalise.finalise_baseline(**self.arguments())
        self.assertIsNotNone(outcome.result)
        self.assertEqual(len(outcome.result.artifacts), 1)
        self.assertEqual(self.reader(outcome.result.artifacts[0].content_ref), b"debug output")
        self.assertTrue(all(s.completion.status == "unknown" for s in outcome.result.sequences))

    def test_missing_artifact_does_not_hide_other_artifacts_in_rejected_report(self):
        attempt = self.f.attempt()
        missing, present = self.artifact(), self.artifact()
        attempt["artifacts"] = [missing, present]
        self.retain(attempt, status="needs_revision")
        args = self.arguments()
        original_reader = args["read_document"]
        def missing_reader(reference):
            if reference.ref == missing["content_ref"]["ref"]:
                raise KeyError(reference.ref)
            return original_reader(reference)
        args["read_document"] = missing_reader
        outcome = finalise.finalise_baseline(**args)
        self.assertIsNotNone(outcome.result)
        self.assertEqual(len(outcome.result.artifacts), 1)
        self.assertEqual(outcome.result.artifacts[0].content_ref.ref, present["content_ref"]["ref"])

    def test_registry_capture_without_parseable_attempt_is_included(self):
        source = DocumentRef.model_validate(self.f.save(dict(artifact=self.artifact())))
        self.head = registry.register_artifact(self.registry_dir,
            source_record_ref=ReproductionRecordRef(document_ref=source, pointer="/artifact"),
            is_directory_manifest=False, expected_registry_ref=self.head, read_document=self.reader)
        outcome = finalise.finalise_baseline(**self.arguments())
        self.assertIsNotNone(outcome.result)
        self.assertEqual(len(outcome.result.artifacts), 1)

    def test_final_artifact_does_not_need_provenance_mapping(self):
        attempt = self.f.attempt()
        attempt["artifacts"] = [self.artifact()]
        self.retain(attempt)
        def report(**kw):
            result = self.report(kw)
            result.provenance = [p for p in result.provenance if not p.result_pointer.startswith("/artifacts/")]
            return result
        with patch.object(finalise.agents, "finalise_baseline_reproduction", side_effect=report):
            outcome = finalise.finalise_baseline(**self.arguments(calls=1))
        self.assertEqual(outcome.result_origin, "agent", outcome)
        self.assertEqual(len(outcome.result.artifacts), 1)
