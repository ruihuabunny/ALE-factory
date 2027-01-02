"""Finalisation integration: real registry/documents and mocked model calls."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch

from workflow_workspace_fixtures import WorkflowFixture

from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    ReproductionAttemptRecord, ReproductionBudgetSnapshot, ReproductionLoopState, ReproductionResumeContext,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.runtime.codex_runner import CodexRunControl, CodexRunError
from src.stages.env_building_and_baseline_reproduction import finalise as fz, registry
from src.stages.env_building_and_baseline_reproduction.attempt_history import prepare_attempt_history
from src.stages.env_building_and_baseline_reproduction.connect_reproduction_history_context import initial_reproduction_resume
from src.contracts.models.env_building_and_baseline_reproduction.env_build import WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader


def ref(value: Any) -> DocumentRef:
    return DocumentRef.model_validate(value)


class FinaliseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.f = WorkflowFixture(self, count=3)
        fz.RUNS_ROOT.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="finalise-test-", dir=fz.RUNS_ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.registry_dir = self.root / "registry"
        self.head = registry.initialize_registry(self.registry_dir,
            stage_input_ref=ref(self.f.history["stage_input_ref"]), workspace=WorkspaceRef.model_validate(self.f.ws),
            constraints_ref=ref(self.f.history["budget"]["constraints_ref"]), read_document=self.f.reader)
        self.counter = 0

    def reader(self, reference: DocumentRef) -> bytes:
        return self.f.reader(reference) if reference.ref.startswith("fixture:") else local_reader(self.root)(reference)

    def retain(self, value: dict[str, Any] | None = None, status: str = "valid") -> None:
        record = self.f.retain(value, status=status)
        self.head = registry.register_attempt_start(self.registry_dir, input_ref=ref(record["input_ref"]),
            request_pointer="/worker_request", expected_registry_ref=self.head, read_document=self.reader)
        self.head = registry.register_attempt_end(self.registry_dir, record=ReproductionAttemptRecord.model_validate(record),
            expected_registry_ref=self.head, read_document=self.reader)

    def arguments(self, calls: int = 0) -> dict[str, Any]:
        self.counter += 1
        loop = deepcopy(self.f.history["loop"])
        loop.update(decision="stop", reason="Fixture reproduction ended")
        history = prepare_attempt_history(self.head,
            resume=ReproductionResumeContext.model_validate(self.f.history["resume"]),
            budget=ReproductionBudgetSnapshot.model_validate(self.f.history["budget"]),
            loop=ReproductionLoopState.model_validate(loop), read_document=self.reader)
        _, records = registry.read_attempt_history(self.head, read_document=self.reader)
        initial = (records[0].input_state_ref if records else
                   None if self.f.build["output_state_ref"] is None else ref_state(self.f.build["output_state_ref"]))
        first = {row.repository.repo_id: row for row in records[0].repository_states} if records else {}
        rows = [dict(repository=row.repository.model_dump(mode="json"),
            input_state_ref=first[row.repository.repo_id].input_state_ref if first else row.state_ref,
            output_state_ref=row.state_ref, environment=row.environment, capture_gaps=[])
            for row in history.resume.repository_resumes]
        from src.contracts.validation.env_building_and_baseline_reproduction.common import json_value
        terminal = dict(workspace=history.resume.workspace, input_state_ref=initial, output_state_ref=history.resume.state_ref,
            repository_states=rows, execution_status="completed", stop_reason="Fixture stopped at its fixed limit", execution_log_ref=None)
        return dict(registry_dir=self.registry_dir, expected_registry_ref=self.head,
            history_context_ref=ref(self.f.save(history.model_dump(mode="json"))),
            terminal_ref=ref(self.f.save(json_value(terminal))), run_dir=self.root / f"finalise-{self.counter}",
            read_document=self.reader, runtime_workspace=self.f.workspace, runtime_context=self.f.runtime(),
            max_finalise_calls=calls, timeout_s=10, remaining_time_s=30)

    def report(self, kwargs: dict[str, Any]) -> BaselineReproductionResult:
        """Schema fixture for an independent finaliser that adopts catalog facts."""
        catalog = kwargs["record_catalog"]
        task = kwargs["request"]
        fixed = kwargs["stage_input"]
        result: dict[str, Any] = {key: deepcopy(task[key]) for key in (
            "attempt_index_ref", "workspace", "input_state_ref", "output_state_ref", "repository_states",
            "execution_status", "stop_reason", "execution_log_ref")}
        result.update(input_id=fixed["stage_input_id"], reproduction_id=fixed["reproduction_id"],
            context_ref=fixed["context_ref"], env_build_ref=fixed["env_build_ref"],
            source_attempt_refs=[], sequences=[], issues=[], provenance=[], plan_completion=None, summary="Model fixture")
        used: set[tuple[str, str]] = set()
        for field, entries in catalog["records"].items():
            result[field] = [deepcopy(entry["record"]) for entry in entries]
            for number, entry in enumerate(entries):
                result["provenance"].append(dict(result_pointer=f"/{field}/{number}", sources=entry["sources"], transformation="Source copy"))
                for source in entry["sources"]:
                    used.add((source["document_ref"]["ref"], source["document_ref"]["sha256"]))
        for number, identifier in enumerate(fixed["sequence_ids"]):
            by_milestone = {row["milestone_ref"]["milestone_id"]: row["execution_id"]
                for row in result["milestone_executions"] if row["milestone_ref"]["sequence_id"] == identifier}
            assessment = dict(status="unknown", scope=identifier, reason="Evidence incomplete", evidence=[], unmet_requirements=["Evidence incomplete"])
            result["sequences"].append(dict(sequence_id=identifier, selected_execution_ids=list(by_milestone.values()),
                reference_artifact_instance_ids=[], reference_criteria_refs=fixed["reference_criteria_refs"][identifier],
                evaluation_ids=[], reproduction=assessment, completion=deepcopy(assessment)))
            result["provenance"].append(dict(result_pointer=f"/sequences/{number}",
                sources=[catalog["sequence_sources"][identifier]], transformation="Fixed scope"))
        for number, item in enumerate(catalog["issue_sources"]):
            result["issues"].append(dict(issue_id=f"final-issue-{number}", sources=[item["source"]], status="unknown",
                description=item["description"], evaluation_ids=[], disposition="Unclosed", evidence=[]))
            result["provenance"].append(dict(result_pointer=f"/issues/{number}", sources=[item["source"]], transformation="Retained obligation"))
            source = item["source"]["document_ref"]
            used.add((source["ref"], source["sha256"]))
        result["source_attempt_refs"] = [row.result_ref for row in kwargs["attempt_records"]
            if row.result_ref is not None and (row.result_ref.ref, row.result_ref.sha256) in used]
        return BaselineReproductionResult.model_validate(result)

    def test_available_source_aliases_reach_final_registration(self) -> None:
        self.retain()
        accepted = []

        def agent(**kwargs):
            result = self.report(kwargs)
            self.assertTrue(result.source_attempt_refs)
            result.source_attempt_refs = [ref(dict(self.f.save(self.reader(item)), sha256="0" * 64))
                                          for item in result.source_attempt_refs]
            kwargs["output_check"](result)
            accepted.append(result.source_attempt_refs)
            return result

        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        self.assertEqual(outcome.result_origin, "agent")
        self.assertEqual(outcome.result.source_attempt_refs, accepted[0])
        snapshot = registry.read_registry(outcome.registry_ref, read_document=self.reader)
        self.assertIsNotNone(snapshot["final_result"])

    def test_final_sources_must_still_be_available_and_nonempty(self) -> None:
        from src.contracts.validation.env_building_and_baseline_reproduction.finalisation import validate_final_attempt_references
        from types import SimpleNamespace
        for content in (b"", b" \n"):
            with self.subTest(content=content), self.assertRaisesRegex(ValueError, "empty"):
                validate_final_attempt_references(SimpleNamespace(source_attempt_refs=[ref(self.f.save(content))]),
                    read_document=self.reader)
        with self.assertRaises(KeyError):
            validate_final_attempt_references(SimpleNamespace(source_attempt_refs=[
                DocumentRef(ref="fixture://missing", sha256="0" * 64)]), read_document=self.reader)

    def test_no_attempt_fallback_keeps_all_sequences_and_repositories(self) -> None:
        outcome = fz.finalise_baseline(**self.arguments())
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.result_origin, "fallback")
        assert outcome.result is not None
        self.assertEqual([row.sequence_id for row in outcome.result.sequences], ["s", "t"])
        self.assertEqual(len(outcome.result.repository_states), 3)
        self.assertTrue(all(row.execution_status == "not_run" for row in outcome.result.milestone_executions))
        self.assertTrue(all(row.completion.status == "unknown" for row in outcome.result.sequences))
        self.assertEqual(outcome.result.input_state_ref, ref_state(self.f.initial))
        snapshot = registry.read_registry(outcome.registry_ref, read_document=self.reader)
        self.assertEqual(snapshot["final_result"]["result_ref"], outcome.result_ref.model_dump(mode="json") if outcome.result_ref else None)
        self.assertEqual(len(registry.read_attempt_history(outcome.registry_ref, read_document=self.reader)[1]), 0)

    def test_model_result_is_validated_and_registered(self) -> None:
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=lambda **kw: self.report(kw)) as agent:
            outcome = fz.finalise_baseline(**self.arguments(calls=2))
        self.assertEqual(agent.call_count, 1)
        self.assertEqual(outcome.result_origin, "agent")
        self.assertEqual(outcome.status, "completed")

    def test_workspace_creation_failure_still_produces_honest_terminal_result(self) -> None:
        build = deepcopy(self.f.build)
        build.update(workspace=None, input_state_ref=None, output_state_ref=None)
        for row in build["builds"]:
            row["result"].update(workspace=None, input_state_ref=None, output_state_ref=None, environment=None)
            row["build_ref"] = self.f.save(row["result"])
        self.f.build = build
        self.f.fixed["env_build_ref"] = self.f.save(build)
        self.f.history["env_build_ref"] = self.f.fixed["env_build_ref"]
        self.f.history["stage_input_ref"] = self.f.save(self.f.fixed)
        self.f.history["resume"] = initial_reproduction_resume(WorkflowEnvBuildResult.model_validate(build),
            reproduction_context=ReproductionContext.model_validate(self.f.context)).model_dump(mode="json")
        self.registry_dir = self.root / "no-workspace-registry"
        self.head = registry.initialize_registry(self.registry_dir,
            stage_input_ref=ref(self.f.history["stage_input_ref"]), workspace=None,
            constraints_ref=ref(self.f.history["budget"]["constraints_ref"]), read_document=self.reader)
        args = self.arguments()
        terminal = json.loads(self.reader(args["terminal_ref"]))
        terminal.update(execution_status="blocked", stop_reason="Workspace creation did not complete")
        for row in terminal["repository_states"]:
            row["capture_gaps"] = ["Workspace and repository environment are unavailable."]
        args["terminal_ref"] = ref(self.f.save(terminal))
        outcome = fz.finalise_baseline(**args)
        assert outcome.result is not None
        self.assertIsNone(outcome.result.workspace)
        self.assertIsNone(outcome.result.output_state_ref)
        self.assertEqual(len(outcome.result.repository_states), 3)
        self.assertTrue(all(row.environment is None and row.capture_gaps for row in outcome.result.repository_states))

    def test_reordered_workspace_reference_reaches_final_registration(self) -> None:
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            result = self.report(kwargs)
            result.workspace.repositories.reverse()
            return result
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        self.assertEqual(outcome.result_origin, "agent")
        self.assertIsNotNone(registry.read_registry(outcome.registry_ref, read_document=self.reader)["final_result"])

    def test_real_agent_adapter_accepts_frozen_inputs_and_rejects_bad_output(self) -> None:
        def runner(**kwargs: Any) -> Path:
            kwargs["output_validator"]("{}")
            raise AssertionError("Invalid output unexpectedly passed")
        with patch.object(fz.agents, "run_codex", side_effect=runner) as runtime:
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        runtime.assert_called_once()
        self.assertEqual(runtime.call_args.kwargs["sandbox"], "read-only")
        self.assertEqual(outcome.result_origin, "fallback")

    def test_semantic_error_is_given_to_next_finaliser_without_new_worker(self) -> None:
        seen: list[dict[str, Any]] = []
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            seen.append(kwargs)
            if len(seen) == 1:
                path = kwargs["run_dir"] / "codex-fixture"
                path.mkdir()
                (path / "result.json").write_text('{"bad_candidate": true}')
                try:
                    raise ValueError("provenance: original source pointer was missing")
                except ValueError as cause:
                    raise CodexRunError("invalid_output", "validation failed", path) from cause
            return self.report(kwargs)
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=2))
        self.assertEqual(len(seen), 2)
        correction = seen[1]["request"]["report_correction"]
        self.assertNotIn("candidate", correction)
        self.assertNotIn("raw_output_text", correction)
        self.assertEqual(json.loads(self.reader(ref(correction["raw_output_ref"]))), {"bad_candidate": True})
        self.assertIn("original source pointer", json.dumps(correction["diagnostics"]))
        self.assertEqual(outcome.result_origin, "agent")
        self.assertEqual(registry.read_attempt_history(outcome.registry_ref, read_document=self.reader)[1], [])

    def test_prompt_keeps_all_attempts_as_references_and_catalog_out_of_line(self) -> None:
        markers = ["OLD_ATTEMPT_BODY_" * 1000, "LATEST_ATTEMPT_BODY_" * 1000]
        for marker in markers:
            attempt = self.f.attempt()
            attempt["milestone_executions"][0]["summary"] = marker
            self.retain(attempt)
        with patch.object(fz.agents, "run_codex", side_effect=ValueError("Inspect prompt without a model")) as runner:
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        runner.assert_called_once()
        prompt = runner.call_args.kwargs["prompt"]
        for marker in markers:
            self.assertNotIn(marker, prompt)
        self.assertNotIn('"latest_result":', prompt)
        self.assertNotIn('"history_results":', prompt)
        self.assertNotIn("### stage_normalised_record_catalog", prompt)
        def section(title: str) -> Any:
            return json.JSONDecoder().raw_decode(prompt.split(f"### {title}\n\n```json\n", 1)[1])[0]
        index = section("attempt_reference_index")
        self.assertEqual([row["attempt_index"] for row in index], [1, 2])
        for row in index:
            self.assertIsNotNone(row["result_ref"])
            self.assertNotIn("repository_states", row)
        catalog_ref = ref(section("record_catalog_reference")["document_ref"])
        catalog = json.loads(self.reader(catalog_ref))
        self.assertEqual([row["record"]["summary"] for row in catalog["records"]["milestone_executions"][:2]], markers)
        self.assertEqual(outcome.result_origin, "fallback")

    def test_saved_catalog_and_attempt_results_are_materialized_for_sandbox(self) -> None:
        from src.stages.env_building_and_baseline_reproduction.sandbox_execution import WorkflowSandbox
        self.retain()
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            sandbox = object.__new__(WorkflowSandbox)
            sandbox.directory = self.root / "sandbox-documents"
            (sandbox.directory / "inputs").mkdir(parents=True)
            sandbox.input_copies, sandbox.output_copies = {}, {}
            sandbox.read_document = kwargs["read_document"]
            locations = sandbox._documents({"request": kwargs["request"]})
            paths = {(row["ref"], row["sha256"]): Path(row["host_path"]) for row in locations}
            catalog_ref = ref(kwargs["request"]["record_catalog_ref"])
            self.assertEqual(json.loads(paths[(catalog_ref.ref, catalog_ref.sha256)].read_bytes()), kwargs["record_catalog"])
            for record in kwargs["attempt_records"]:
                assert record.result_ref is not None
                saved = record.result_ref
                self.assertEqual(paths[(saved.ref, saved.sha256)].read_bytes(), kwargs["read_document"](saved))
            return self.report(kwargs)
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        self.assertEqual(outcome.result_origin, "agent")

    def test_fact_with_unresolvable_provenance_is_rejected_then_fallback_is_used(self) -> None:
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            result = self.report(kwargs)
            source = next(row for row in result.provenance if row.result_pointer == "/milestone_executions/0")
            source.sources[0].pointer = "/missing-observation"
            return result
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        self.assertEqual(outcome.result_origin, "fallback")
        assert outcome.result is not None
        self.assertNotIn("/missing-observation", outcome.result.model_dump_json())
        log = json.loads(Path(outcome.record_ref.ref).read_bytes())
        self.assertEqual(len(log["errors"]), 1)

    def test_final_report_can_summarise_without_copying_every_catalog_issue(self) -> None:
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            result = self.report(kwargs)
            result.issues = []
            result.provenance = [row for row in result.provenance if not row.result_pointer.startswith("/issues/")]
            return result
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        self.assertEqual(outcome.result_origin, "agent")
        assert outcome.result is not None
        self.assertEqual(outcome.result.issues, [])
        self.assertTrue(all(row.completion.status == "unknown" for row in outcome.result.sequences))

    def test_two_attempts_with_same_local_ids_keep_distinct_facts(self) -> None:
        originals: list[bytes] = []
        for value in (b"first", b"second"):
            attempt = self.f.attempt()
            artifact = dict(instance_id="artifact_1", artifact_id=None, content_kind="file", content_ref=self.f.save(value),
                repository_ids=[repo["repo_id"] for repo in self.f.repos], captured_state_ref=None, source_record_ref=None, description="Observed output")
            attempt["artifacts"] = [artifact]
            attempt["milestone_executions"][0].update(execution_status="completed", attempt_index=1,
                output_artifact_instance_ids=["artifact_1"], summary="Recorded execution")
            self.retain(attempt)
            originals.append(self.f.documents[self.f.history["latest"]["result_ref"]["ref"]])
        outcome = fz.finalise_baseline(**self.arguments())
        assert outcome.result is not None
        self.assertEqual(len(outcome.result.artifacts), 2)
        self.assertEqual(len({row.content_ref.ref for row in outcome.result.artifacts}), 2)
        self.assertEqual({row.instance_id for row in outcome.result.artifacts}, {"artifact_1"})
        self.assertEqual(len(outcome.result.source_attempt_refs), 2)
        self.assertEqual({row.output_artifact_instance_ids[0] for row in outcome.result.milestone_executions if row.output_artifact_instance_ids},
                         {row.instance_id for row in outcome.result.artifacts})
        for source, raw in zip(outcome.result.source_attempt_refs, originals):
            self.assertEqual(self.reader(source), raw)

    def test_rejected_worker_body_is_retained_and_not_treated_as_unexecuted(self) -> None:
        attempt = self.f.attempt()
        attempt["reproduction_id"] = "wrong-identity"
        actual = self.f.attempt()
        record = self.f.retain(attempt, status="needs_revision", runtime_result=actual)
        self.head = registry.register_attempt_start(self.registry_dir, input_ref=ref(record["input_ref"]),
            request_pointer="/worker_request", expected_registry_ref=self.head, read_document=self.reader)
        self.head = registry.register_attempt_end(self.registry_dir, record=ReproductionAttemptRecord.model_validate(record),
            expected_registry_ref=self.head, read_document=self.reader)
        original = self.reader(ref(record["result_ref"]))
        outcome = fz.finalise_baseline(**self.arguments())
        assert outcome.result is not None
        self.assertTrue(all(row.execution_status == "blocked" for row in outcome.result.milestone_executions))
        self.assertEqual(self.reader(ref(record["result_ref"])), original)
        self.assertEqual(registry.read_attempt_history(outcome.registry_ref, read_document=self.reader)[1][0].contract_status, "needs_revision")

    def test_directory_child_changes_do_not_hide_manifest(self) -> None:
        child = self.f.save(b"verified directory content")
        manifest = self.f.save(dict(schema_version="0.2", root_path="repos/a", entries=[dict(path="result.txt", kind="file",
            content_ref=child, mode=0o644, symlink_target=None)], omitted_paths={}, capture_gaps=[]))
        artifact = dict(instance_id="directory", artifact_id=None, content_kind="manifest", content_ref=manifest,
            repository_ids=["a"], captured_state_ref=None, source_record_ref=None, description="Directory output")
        capture = ref(self.f.save(dict(artifact=artifact)))
        self.head = registry.register_artifact(self.registry_dir,
            source_record_ref=ReproductionRecordRef(document_ref=capture, pointer="/artifact"),
            is_directory_manifest=True, expected_registry_ref=self.head, read_document=self.reader)
        attempt = self.f.attempt()
        attempt["artifacts"] = [artifact]
        self.retain(attempt)
        args = self.arguments()
        self.f.documents[child["ref"]] = b"tampered after registration"
        outcome = fz.finalise_baseline(**args)
        self.assertIsNotNone(outcome.result)
        self.assertIsNotNone(outcome.result_ref)
        self.assertEqual(outcome.status, "completed")
        self.assertEqual(outcome.result.artifacts[0].content_ref.ref, manifest["ref"])
        self.assertTrue((args["run_dir"] / "result.json").exists())

    def test_no_attempt_terminal_environment_can_be_null(self) -> None:
        args = self.arguments()
        terminal = json.loads(self.reader(args["terminal_ref"]))
        terminal["repository_states"][1]["environment"] = None
        args["terminal_ref"] = ref(self.f.save(terminal))
        outcome = fz.finalise_baseline(**args)
        self.assertEqual(outcome.status, "completed")
        self.assertIsNotNone(outcome.result)
        self.assertIsNone(outcome.result.repository_states[1].environment)

    def test_stale_history_does_not_publish_final_result(self) -> None:
        old = self.arguments()
        self.retain()
        current = self.arguments()
        current["history_context_ref"] = old["history_context_ref"]
        outcome = fz.finalise_baseline(**current)
        self.assertEqual(outcome.status, "blocked")
        self.assertIsNone(outcome.result_ref)
        self.assertIsNone(registry.read_registry(self.head, read_document=self.reader)["final_result"])

    def test_pending_worker_prevents_finalisation(self) -> None:
        kwargs = self.arguments()
        self.head = registry.register_attempt_start(self.registry_dir,
            input_ref=ref(self.f.save({"worker_request": self.f.request()})), request_pointer="/worker_request",
            expected_registry_ref=self.head, read_document=self.reader)
        kwargs["expected_registry_ref"] = self.head
        with self.assertRaises(registry.RegistryPendingAttemptError):
            fz.finalise_baseline(**kwargs)

    def test_deadline_cancels_call_and_fallback_preserves_stage_end_status(self) -> None:
        # Advance the deadline inside the dispatched call, independent of
        # registry I/O and host load during preflight.
        clock = self.enterContext(patch.object(fz, "time"))
        clock.monotonic.return_value = 0.0
        timer = self.enterContext(patch.object(fz, "Timer"))

        def agent(**kwargs: Any) -> BaselineReproductionResult:
            clock.monotonic.return_value = 1.0
            timer.call_args.args[1]()
            kwargs["run_control"].raise_if_cancelled()
            return self.report(kwargs)
        args = self.arguments(calls=3)
        args["remaining_time_s"] = 1.0
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent) as mocked:
            outcome = fz.finalise_baseline(**args)
        self.assertEqual(mocked.call_count, 1)
        timer.return_value.start.assert_called_once()
        self.assertEqual(outcome.result_origin, "fallback")
        assert outcome.result is not None
        self.assertEqual(outcome.result.execution_status, "completed")
        report = json.loads(Path(outcome.record_ref.ref).read_bytes())
        self.assertEqual(report["calls"][0]["status"], "timed_out")

    def test_cancelled_control_does_not_launch_agent(self) -> None:
        control = CodexRunControl(1)
        control.cancel()
        args = self.arguments(calls=2)
        args["run_control"] = control
        with patch.object(fz.agents, "finalise_baseline_reproduction") as agent:
            outcome = fz.finalise_baseline(**args)
        agent.assert_not_called()
        self.assertEqual(outcome.result_origin, "fallback")
        report = json.loads(Path(outcome.record_ref.ref).read_bytes())
        self.assertIn("cancelled", report["model_stop_reason"])

    def test_unreadable_runtime_receipt_does_not_hide_report_diagnostic(self) -> None:
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            path = kwargs["run_dir"] / "codex-fixture"
            path.mkdir()
            (path / "run.json").write_text("malformed runtime metadata")
            raise CodexRunError("process_failed", "Underlying process error", path)
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent):
            outcome = fz.finalise_baseline(**self.arguments(calls=1))
        report = json.loads(Path(outcome.record_ref.ref).read_bytes())
        self.assertEqual(outcome.result_origin, "fallback")
        self.assertIn("capture_error", report["calls"][0]["runtime_receipts"][0])
        self.assertIn("Underlying process error", Path(report["errors"][0]["ref"]).read_text())

    def test_registry_conflict_never_overwrites_new_revision(self) -> None:
        def agent(**kwargs: Any) -> BaselineReproductionResult:
            self.head = registry.register_workspace_state(self.registry_dir, state_ref=ref_state(self.f.initial),
                expected_registry_ref=self.head, read_document=self.reader)
            return self.report(kwargs)
        args = self.arguments(calls=1)
        with patch.object(fz.agents, "finalise_baseline_reproduction", side_effect=agent), self.assertRaises(registry.RegistryConflictError):
            fz.finalise_baseline(**args)
        self.assertIsNone(registry.read_registry(self.head, read_document=self.reader)["final_result"])
        self.assertTrue((args["run_dir"] / "publication_error.json").is_file())

    def test_storage_error_is_not_reported_as_success(self) -> None:
        writer = fz.write_json
        def write(path: Path, value: object, **kwargs: Any) -> DocumentRef:
            if path.name == "result.json":
                raise OSError("Injected full disk")
            return writer(path, value, **kwargs)
        with patch.object(fz, "write_json", side_effect=write), self.assertRaises(OSError):
            fz.finalise_baseline(**self.arguments())
        self.assertIsNone(registry.read_registry(self.head, read_document=self.reader)["final_result"])


def ref_state(value: Any) -> WorkspaceStateRef:
    return WorkspaceStateRef.model_validate(value)


if __name__ == "__main__":
    unittest.main()
