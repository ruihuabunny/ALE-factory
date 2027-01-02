"""Offline entry integration: real contracts, locks, registry and finalisation.

Model calls and Git observations are fixtures, never live remote changes.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from threading import Event, Thread
import unittest
from unittest.mock import Mock, patch

from workflow_workspace_fixtures import WorkflowFixture

from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope, EnvRepositoryRef
from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import WorkflowEnvInspectionResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionResumeContext
from src.contracts.models.env_building_and_baseline_reproduction.router import BaselineReproductionRoutingDecision
from src.contracts.models.env_building_and_baseline_reproduction.env_build import EnvBuildResult, WorkflowEnvBuildResult
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import WorkspaceRef, WorkspaceStateRef
from src.runtime.codex_runner import CodexRunError
from src.integrations.github import GitHubClient
from src.integrations.papers import PaperClient
from src.stages.env_building_and_baseline_reproduction import baseline_reproduction as stage, registry
from src.stages.env_building_and_baseline_reproduction import create_workspace as creation
from src.stages.env_building_and_baseline_reproduction.baseline_collection import PreparedBaselineReproductionInput, select_repository_input
from src.stages.env_building_and_baseline_reproduction.build_repo_env import EnvironmentAgentOptions, WorkflowEnvironmentRun
from src.stages.env_building_and_baseline_reproduction.create_workspace import CreatedWorkspace, WorkspaceCreationRequest, WorkspaceCreationRun
from src.stages.env_building_and_baseline_reproduction.stage_records import repository_access, workspace_exclusive, workspace_session, write_json


def ref(value):
    return DocumentRef.model_validate(value)


def options(**changes):
    agent = stage.BaselineAgentOptions(timeout_s=10)
    return replace(stage.BaselineRunOptions(total_timeout_s=60, finalise_reserve_s=5,
        attempt_limit=2, router_call_limit=4, max_finalise_calls=0,
        inspection=EnvironmentAgentOptions(timeout_s=10), build=EnvironmentAgentOptions(timeout_s=10),
        router=agent, workers={name: agent for name in stage.WORKER_ACTIONS}, finalise=agent), **changes)


class StageLoopTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=3)
        stage.RUNS_ROOT.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="baseline-stage-test-", dir=stage.RUNS_ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("events", "states", "materials", "calls", "attempts"):
            (self.root / name).mkdir()
        fixed = {key: deepcopy(value) for key, value in self.f.fixed.items()
                 if key not in {"context_ref", "env_build_ref"}}
        self.prepared = PreparedBaselineReproductionInput(self.f.report,
            ReproductionContext.model_validate(self.f.context), fixed,
            EnvInspectionScope.model_validate(self.f.build["builds"][0]["result"]["scope"]),
            Path(self.f.repos[0]["snapshot_ref"]),
            dict(source_access=dict(local_path=self.f.repos[0]["snapshot_ref"]),
                 repository_access=[dict(repository=repo, local_path=repo["snapshot_ref"]) for repo in self.f.repos]), ())
        self.stage_run = stage._BaselineRun(self.prepared, run_dir=self.root, options=options(),
            runtime_context={}, read_document=self.f.reader, run_control=None)
        self.stage_run.workspace = WorkspaceRef.model_validate(self.f.ws)
        self.session_context = workspace_session(self.stage_run.workspace, run_id=str(self.root))
        self.session = self.session_context.__enter__()
        self.stage_run.session = self.session
        self.addCleanup(self.session_context.__exit__, None, None, None)
        self.stage_run.fixed = deepcopy(self.f.fixed)
        self.stage_run.fixed_ref = ref(self.f.history["stage_input_ref"])
        self.stage_run.context_ref = ref(self.f.fixed["context_ref"])
        self.stage_run.constraints_ref = ref(self.f.history["budget"]["constraints_ref"])
        self.stage_run.build = WorkflowEnvBuildResult.model_validate(self.f.build)
        self.stage_run.resume = ReproductionResumeContext.model_validate(self.f.history["resume"])
        self.stage_run.head = registry.initialize_registry(self.root / "registry", stage_input_ref=self.stage_run.fixed_ref,
            workspace=self.stage_run.workspace, constraints_ref=self.stage_run.constraints_ref, read_document=self.stage_run.read)
        initial = WorkspaceStateRef.model_validate(self.f.initial)
        self.stage_run.states[(initial.workspace_id, initial.state_id)] = initial
        self.stage_run.last_capture = initial
        self.stage_run.boundary_environments = {row.repository.repo_id: row.environment
            for row in self.stage_run.resume.repository_resumes}
        self.stage_run.status = "completed"
        self.seen = []
        self.captured = []
        self.raw = []
        self.enterContext(patch.object(stage.workspace_state, "capture_workspace_state", side_effect=self.capture))
        self.enterContext(patch.object(stage.WorkflowSandbox, "probe", side_effect=AssertionError("stage must not probe environments")))
        self.enterContext(patch.object(stage.agents, "route_baseline_reproduction", side_effect=self.route))
        self.enterContext(patch.object(stage.agents, "reproduce_sequence", side_effect=self.worker))

    def capture(self, workspace, access, **kwargs):
        self.assertTrue(access.exclusive_workspace)
        self.captured.append(kwargs)
        return WorkspaceStateRef.model_validate(self.f.state(kwargs["state_id"]))

    def final_result(self) -> BaselineReproductionResult:
        final = self.stage_run.finalisation
        assert final is not None
        assert final.result is not None, (
            "No validation record" if final.validation_ref is None else self.stage_run.read(final.validation_ref).decode())
        return final.result

    def route(self, **kw):
        self.seen.append(kw)
        request, fixed = kw["request"], kw["stage_input"]
        self.assertEqual(kw["runtime_context"]["stage_workspace_access"]["write_repo_ids"], [])
        return BaselineReproductionRoutingDecision.model_validate(dict(
            stage_input_id=fixed["stage_input_id"], reproduction_id=fixed["reproduction_id"],
            request_id=request["request_id"], context_ref=fixed["context_ref"],
            history_context_ref=request["history_context_ref"], action="reproduce_sequence", sequence_ids=["t"],
            milestone_refs=[], work_ids=[], instructions=["Run the fixed preparation milestone."],
            expected_progress="Observe a fixed milestone outcome.", reason="Fixture dispatch", stop_reason=None))

    def candidate(self, kw):
        value = self.f.attempt("t")
        task, fixed, resume = kw["request"], kw["stage_input"], kw["history_context"].resume
        for name in ("input_id", "attempt_id", "attempt_index"):
            value[name] = task[name]
        for name in ("stage_input_id", "reproduction_id", "context_ref", "env_build_ref"):
            value[name] = deepcopy(fixed[name])
        value["input_state_ref"] = resume.state_ref.model_dump(mode="json") if resume.state_ref else None
        value["output_state_ref"] = None
        for row, prior in zip(value["repository_states"], resume.repository_resumes):
            row.update(input_state_ref=prior.state_ref.model_dump(mode="json") if prior.state_ref else None,
                output_state_ref=None, environment=prior.environment.model_dump(mode="json") if prior.environment else None,
                capture_gaps=["Stage captures the actual terminal endpoint after worker exit."])
        return value

    def runtime_output(self, kw, value, *, usage=None):
        directory = kw["run_dir"] / "codex-fixture"
        directory.mkdir()
        raw = json.dumps(value, ensure_ascii=False, indent=3).encode()
        (directory / "result.json").write_bytes(raw)
        (directory / "run.json").write_text(json.dumps(dict(process_started_at="fixture", usage=usage or
            dict(input_tokens=3, output_tokens=2, cached_input_tokens=1))))
        self.raw.append(raw)
        return directory

    def worker(self, **kw):
        self.assertEqual(kw["runtime_context"]["stage_workspace_access"],
            dict(read_repo_ids=["a", "b", "helper"], write_repo_ids=["a"], whole_workspace_capture_allowed=False))
        value = self.candidate(kw)
        self.runtime_output(kw, value)
        return BaselineReproductionAttemptResult.model_validate(value)

    def test_unused_history_recipe_does_not_reject_completed_attempts(self):
        missing = dict(ref=str(self.f.workspace / "repos/b/old-recipe.json"), sha256="0" * 64)
        manifest = write_json(self.f.workspace / "repos/b/history.json",
            dict(packages={"fixture": "1"}, old_recipe=missing), record_root=self.f.workspace)
        manifest_bytes = Path(manifest.ref).read_bytes()

        def worker(**kw):
            value = self.candidate(kw)
            value["repository_states"][1]["environment"].update(
                manifest_ref=manifest.model_dump(mode="json"), rebuild_recipe_ref=missing)
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        stage.agents.reproduce_sequence.side_effect = worker
        self.stage_run.loop()
        self.assertEqual([row.contract_status for row in self.stage_run.records], ["valid", "valid"])
        self.assertTrue(all(not row.diagnostics for row in self.stage_run.records))
        Path(manifest.ref).unlink()
        self.assertEqual(self.stage_run.read(manifest), manifest_bytes)
        self.assertNotIn((missing["ref"], missing["sha256"]), self.stage_run.copies)

    def test_two_attempts_complete_index_raw_binding_and_unknown_final(self):
        self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 2)
        self.assertEqual([row.contract_status for row in self.stage_run.records], ["valid", "valid"])
        self.assertEqual([row.attempt_index for row in self.stage_run.records], [1, 2])
        self.assertEqual(self.seen[1]["history_context"].latest.attempt_id, self.stage_run.records[0].attempt_id)
        for record, raw in zip(self.stage_run.records, self.raw):
            assert record.raw_output_ref is not None and record.result_ref is not None
            self.assertEqual(self.stage_run.read(record.raw_output_ref), raw)
            result = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            self.assertIsNotNone(result.output_state_ref)
            self.assertIsNone(result.milestone_executions[0].output_state_ref)
        self.stage_run.finish()
        final = self.stage_run.finalisation
        assert final is not None and final.result is not None
        self.assertEqual(len(final.result.repository_states), 3)
        self.assertEqual([row.sequence_id for row in final.result.sequences], ["s", "t"])
        self.assertTrue(all(row.reproduction.status == "unknown" for row in final.result.sequences))
        self.assertEqual(final.result.output_state_ref, self.stage_run.records[-1].output_state_ref)
        self.assertEqual(len(registry.read_attempt_history(final.registry_ref, read_document=self.stage_run.read)[1]), 2)

    def test_partial_worker_report_preserves_stage_observations_and_next_history(self):
        def partial(**kw):
            value = self.candidate(kw)
            # Omit the selected writer as well as an unselected repository.
            value["repository_states"] = value["repository_states"][1:2]
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=partial):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        for record in self.stage_run.records:
            result = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            self.assertEqual([row.repository.repo_id for row in result.repository_states], ["b"])
            self.assertEqual([row.repository.repo_id for row in record.repository_states], ["a", "b", "helper"])
            self.assertTrue(all(row.environment is not None for row in record.repository_states))
        self.assertEqual(len(self.seen[1]["history_context"].resume.repository_resumes), 3)
        self.stage_run.finish()
        self.assertEqual(len(self.final_result().repository_states), 3)

    def test_worker_retains_old_repo_selector_through_capture_history_and_finalise(self):
        def existing_selector(**kw):
            value = self.candidate(kw)
            value["repository_states"][0]["output_state_ref"] = (
                kw["history_context"].resume.repository_resumes[0].state_ref.model_dump(mode="json"))
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=existing_selector):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        for record, raw in zip(self.stage_run.records, self.raw):
            result = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            original = BaselineReproductionAttemptResult.model_validate_json(raw)
            self.assertEqual(result.repository_states[0].output_state_ref, original.repository_states[0].output_state_ref)
            self.assertNotEqual(result.repository_states[0].output_state_ref.workspace_state_ref, result.output_state_ref)
            self.assertEqual(record.repository_states[0].output_state_ref.workspace_state_ref, record.output_state_ref)
        self.stage_run.finish()
        self.final_result()

    def test_worker_earlier_inputs_survive_capture_history_and_finalise(self):
        def earlier_inputs(**kw):
            value = self.candidate(kw)
            value["input_state_ref"] = deepcopy(self.f.initial)
            for row in value["repository_states"]:
                row["input_state_ref"] = self.f.selector(row["repository"], self.f.initial)
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=earlier_inputs):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        for record, raw in zip(self.stage_run.records, self.raw):
            result = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            original = BaselineReproductionAttemptResult.model_validate_json(raw)
            self.assertEqual(result.input_state_ref, original.input_state_ref)
            self.assertEqual([row.input_state_ref for row in result.repository_states],
                             [row.input_state_ref for row in original.repository_states])
        self.assertNotEqual(self.stage_run.records[-1].input_state_ref, result.input_state_ref)
        self.stage_run.finish()
        self.final_result()

    def test_empty_worker_report_and_resume_keep_runtime_catalog_and_observed_environments(self):
        self.stage_run.resume.repository_resumes = []
        def empty(**kw):
            self.assertEqual(len(kw["runtime_context"]["repository_runtime"]), 3)
            value = self.candidate(kw)
            value["repository_states"] = []
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=empty):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        self.assertTrue(all(len(record.repository_states) == 3 for record in self.stage_run.records))
        self.assertTrue(all(row.environment is not None for row in self.stage_run.resume.repository_resumes))
        self.stage_run.finish()
        self.assertEqual(len(self.final_result().repository_states), 3)

    def test_readable_inputs_outside_state_map_survive_history_and_finalise(self):
        earlier = self.f.state("external-history-input")
        key = (earlier["workspace_id"], earlier["state_id"])
        self.assertNotIn(key, self.stage_run.states)
        def earlier_inputs(**kw):
            value = self.candidate(kw)
            value["input_state_ref"] = deepcopy(earlier)
            for row in value["repository_states"]:
                row["input_state_ref"] = self.f.selector(row["repository"], earlier)
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=earlier_inputs):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        self.assertNotIn(key, self.stage_run.states)
        for record in self.stage_run.records:
            result = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            self.assertEqual(result.input_state_ref.model_dump(mode="json"), earlier)
            self.assertNotEqual(result.input_state_ref, record.input_state_ref)
        self.stage_run.finish()
        self.final_result()

    def test_unselected_runtime_metadata_survive_history_and_finalise(self):
        def refreshed_runtime(**kw):
            value = self.candidate(kw)
            row = value["repository_states"][1]
            row["environment"]["runtimes"][0].update(version="3.11" if value["attempt_index"] == 1 else "3.10",
                working_directory="repos/b/experiment",
                argv_prefix=[str(self.f.workspace / "repos/b/.venv/bin/python"), "-u"])
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=refreshed_runtime):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        for record, raw in zip(self.stage_run.records, self.raw):
            saved = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            original = BaselineReproductionAttemptResult.model_validate_json(raw)
            self.assertEqual(saved.repository_states[1].environment, original.repository_states[1].environment)
            self.assertEqual(saved.repository_states[1].environment.manifest_ref,
                             ref(self.f.environments["b"]["manifest_ref"]))
            self.assertEqual(saved.repository_states[1].environment.runtimes[0].version,
                             "3.11" if record.attempt_index == 1 else "3.10")
        self.stage_run.finish()
        self.final_result()

    def test_environment_document_history_survives_two_rounds_without_becoming_probe_input(self):
        initial = ref(self.f.build["inspection_ref"])
        for row in self.stage_run.resume.repository_resumes:
            row.environment = initial
        live = deepcopy(self.stage_run.boundary_environments)

        def historical_output(**kw):
            value = self.candidate(kw)
            reference = (self.f.fixed["env_build_ref"] if value["attempt_index"] == 1 else
                         self.stage_run.records[-1].result_ref.model_dump(mode="json"))
            for row in value["repository_states"]:
                row["environment"] = deepcopy(reference)
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        with patch.object(stage.agents, "reproduce_sequence", side_effect=historical_output):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        self.assertEqual(self.stage_run.boundary_environments, live)
        for record, raw in zip(self.stage_run.records, self.raw):
            saved = BaselineReproductionAttemptResult.model_validate_json(self.stage_run.read(record.result_ref))
            original = BaselineReproductionAttemptResult.model_validate_json(raw)
            self.assertEqual([row.environment for row in saved.repository_states],
                             [row.environment for row in original.repository_states])
        self.stage_run.finish()
        self.final_result()

    def test_stale_environment_paths_are_history_and_never_probed(self):
        live = deepcopy(self.stage_run.boundary_environments)
        historical = deepcopy(self.f.environments["a"])
        historical.update(workspace_id="old-workspace", repo_id="old-repo",
            environment_ref="/historical/venv", manifest_ref=self.f.save({"old": "environment"}))

        def historical_output(**kw):
            value = self.candidate(kw)
            for row in value["repository_states"]:
                row["environment"] = deepcopy(historical)
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)

        with patch.object(stage.agents, "reproduce_sequence", side_effect=historical_output):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        self.assertEqual(self.stage_run.boundary_environments, live)
        self.stage_run.finish()
        self.final_result()

    def test_missing_live_environment_is_saved_as_history_for_the_next_attempt(self):
        self.stage_run.boundary_environments = {repo_id: None for repo_id in self.stage_run.boundary_environments}
        for row in self.stage_run.resume.repository_resumes:
            row.environment = None
        self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
                         [record.diagnostics for record in self.stage_run.records])
        for record in self.stage_run.records:
            for row in record.repository_states:
                self.assertIsInstance(row.environment, DocumentRef)
                saved = json.loads(self.stage_run.read(row.environment))
                self.assertIsNone(saved["environment"])
                self.assertTrue(saved["capture_gaps"])
        self.assertTrue(all(environment is None for environment in self.stage_run.boundary_environments.values()))
        self.stage_run.finish()
        self.final_result()

    def test_sandbox_route_worker_finalise_and_capture_order(self):
        from contextlib import contextmanager
        from test_stage5_sandbox_wiring import FixtureSession
        from src.config.sandbox_options import BaselineSandboxOptions
        from src.stages.env_building_and_baseline_reproduction import sandbox_execution as sx
        manager = sx.WorkflowSandbox(self.stage_run.workspace, directory=self.root / "sandbox",
            snapshots={repo["repo_id"]: Path(repo["snapshot_ref"]) for repo in self.f.repos},
            options=BaselineSandboxOptions(sbx_bin="sbx"), read_document=self.stage_run.read)
        self.stage_run.sandbox = manager
        self.addCleanup(manager.close)
        sessions = []
        @contextmanager
        def session(spec, *, state_dir, options=None, reuse=False):
            execution = FixtureSession(spec, state_dir, options)
            sessions.append(execution)
            try:
                yield execution
            finally:
                execution.stop()
        def worker(**kw):
            execution = kw["execution"]
            self.assertEqual({m.host_path for m in execution.spec.mounts if m.mode == "rw"},
                {self.f.workspace / repo["repo_path"] for repo in self.f.repos})
            execution.stopped = False
            return self.worker(**kw)
        def capture(workspace, access, **kw):
            self.assertTrue(all(execution.quiescent for execution in sessions))
            return self.capture(workspace, access, **kw)
        with patch.object(sx, "sandbox_session", session), \
                patch.object(stage.agents, "reproduce_sequence", side_effect=worker), \
                patch.object(stage.workspace_state, "capture_workspace_state", side_effect=capture):
            self.stage_run.loop()
            self.assertEqual(len(self.stage_run.records), 2)
            self.assertTrue(all("execution" in call for call in self.seen))
            self.assertTrue(all(call["execution"] is sessions[0] for call in self.seen))
            self.assertEqual(len(sessions), 1)
            self.assertEqual(len(self.captured), 2)  # Only the two writable worker endpoints.
            self.assertFalse(sessions[0].stopped)
            # Deterministic finalisation does not start a needless model VM.
            before = len(sessions)
            self.stage_run.finish()
            self.assertEqual(len(sessions), before)
        self.assertTrue(all(execution.quiescent for execution in sessions))
        manager.close()
        self.assertEqual(sessions[0].stop_count, 1)

    def test_sandbox_uncertain_worker_never_captures_or_advances_state(self):
        from src.sandbox.runner import SandboxCleanupError
        error = SandboxCleanupError("uncertain fixture", name="fixture", state_dir=self.root)
        before_resume = self.stage_run.resume.model_copy(deep=True)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=error):
            with self.assertRaises(SandboxCleanupError):
                self.stage_run.loop()
        self.assertEqual(len(self.captured), 0)  # No read is safe until writer cleanup is confirmed.
        self.assertEqual(self.stage_run.resume, before_resume)
        self.assertEqual(self.stage_run.records, [])
        self.assertFalse((self.root / "attempts/0001/agent/state_capture.json").exists())

    def test_failed_agent_is_captured_once_and_does_not_count_as_extra_attempt(self):
        self.stage_run.options = options(attempt_limit=1)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=ValueError("invalid agent JSON")):
            self.stage_run.loop()
        self.assertEqual(len(self.captured), 1)  # The failed worker still has one terminal endpoint.
        self.assertEqual(len(self.stage_run.records), 1)
        boundary = json.loads((self.root / "attempts/0001/agent/state_capture.json").read_text())
        self.assertEqual(boundary["role"], "reproduce_sequence")
        self.assertEqual(boundary["agent_status"], "failed")
        self.assertEqual(boundary["status"], "captured")
        self.assertIsNotNone(boundary["output_state_ref"])

    def test_finaliser_never_captures_or_changes_resume_before_publication(self):
        self.stage_run.options = options(attempt_limit=1, max_finalise_calls=1)
        self.stage_run.loop()
        before_head = self.stage_run.head
        before_resume = self.stage_run.resume.model_copy(deep=True)
        before_capture = self.stage_run.last_capture

        def finalise(**kw):
            self.assertEqual(self.stage_run.head, before_head)
            self.assertEqual(self.stage_run.resume, before_resume)
            raise ValueError("bad final JSON")

        with patch.object(registry, "register_workspace_state") as register, \
                patch.object(stage.agents, "finalise_baseline_reproduction", side_effect=finalise) as model:
            self.stage_run.finish()
        model.assert_called_once()
        register.assert_not_called()
        self.assertEqual(len(self.captured), 1)
        self.assertEqual(self.stage_run.resume, before_resume)
        self.assertEqual(self.stage_run.last_capture, before_capture)
        self.assertEqual(list((self.root / "finalise").rglob("state_capture.json")), [])
        self.final_result()

    def test_router_success_invalid_and_stop_do_not_capture_or_change_resume(self):
        before_head = self.stage_run.head
        before_resume = self.stage_run.resume.model_copy(deep=True)
        before_capture = self.stage_run.last_capture
        history, history_ref = self.stage_run.history()

        def stop(**kw):
            value = self.route(**kw).model_dump(mode="json")
            value.update(action="stop", sequence_ids=[], instructions=[], expected_progress=None,
                         stop_reason="reconcile", reason="Return control for reconciliation.")
            return BaselineReproductionRoutingDecision.model_validate(value)

        for outcome in (self.route, ValueError("bad router JSON"), stop):
            with self.subTest(outcome=str(outcome)), \
                    patch.object(stage.agents, "route_baseline_reproduction", side_effect=outcome), \
                    patch.object(stage.workspace_state, "capture_workspace_state") as capture, \
                    patch.object(registry, "register_workspace_state") as register:
                decision = self.stage_run.route(history, history_ref)
                capture.assert_not_called()
                register.assert_not_called()
                self.assertEqual(self.stage_run.head, before_head)
                self.assertEqual(self.stage_run.resume, before_resume)
                self.assertEqual(self.stage_run.last_capture, before_capture)
                if isinstance(outcome, Exception):
                    self.assertIsNone(decision)
                else:
                    self.assertEqual(decision.action, "stop" if outcome is stop else "reproduce_sequence")
        self.assertEqual(list((self.root / "calls").rglob("state_capture.json")), [])

    def test_failed_worker_capture_ends_attempt_after_router_dispatch(self):
        with patch.object(stage.workspace_state, "capture_workspace_state", side_effect=OSError("capture failed")):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertIsNone(self.stage_run.records[0].output_state_ref)
        self.assertEqual(self.stage_run.routers, 1)
        self.assertEqual(self.stage_run.status, "blocked")
        self.assertEqual(list((self.root / "calls").rglob("state_capture.json")), [])

    def test_worker_admission_failure_never_checkpoints_unconfirmed_changes(self):
        self.stage_run.checkpoints = Mock(heads={})
        self.stage_run.checkpoints.read.return_value = None
        self.stage_run.checkpoints.binding.return_value = None
        self.stage_run.checkpoints.ensure_current.side_effect = [None, ValueError("unexpected dirty worktree")]
        with patch.object(stage.agents, "reproduce_sequence") as worker:
            self.stage_run.loop()
        worker.assert_not_called()
        self.stage_run.checkpoints.capture.assert_not_called()
        self.assertEqual(self.captured, [])
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertIsNone(self.stage_run.records[0].output_state_ref)
        self.assertIsNone(self.stage_run.resume.state_ref)
        self.assertEqual(self.stage_run.status, "blocked")
        self.assertIn("unexpected dirty worktree", str(self.stage_run.records[0].diagnostics))
        boundary = json.loads((self.root / "attempts/0001/agent/state_capture.json").read_text())
        self.assertEqual(boundary["status"], "failed")
        self.assertIsNone(boundary["output_state_ref"])

    def test_worker_output_is_saved_before_single_terminal_capture(self):
        self.stage_run.options = options(attempt_limit=1)

        def capture(workspace, access, **kw):
            self.assertEqual((self.root / "attempts/0001/output/raw_output.json").read_bytes(), self.raw[0])
            return self.capture(workspace, access, **kw)

        with patch.object(stage.workspace_state, "capture_workspace_state", side_effect=capture):
            self.stage_run.loop()
        self.assertEqual(len(self.captured), 1)
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertEqual(self.stage_run.resume.state_ref, self.stage_run.records[0].output_state_ref)
        boundary = json.loads((self.root / "attempts/0001/agent/state_capture.json").read_text())
        capture_result = json.loads(self.stage_run.read(ref(boundary["capture_ref"])))
        self.assertEqual(capture_result["status"], "captured")
        self.assertEqual(capture_result["state_ref"], boundary["output_state_ref"])

    def test_router_worker_authorization_matches_selected_sequence_dispatch(self):
        self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 2)
        for call in self.seen:
            self.assertEqual(call["runtime_context"]["stage_workspace_access"]["write_repo_ids"], [])
            auth = call["request"]["authorizations"]
            self.assertEqual(auth["scope"], "stage_dispatched_workers")
            self.assertEqual(auth["workspace_id"], self.f.ws["workspace_id"])
            self.assertEqual(auth["workspace_ref"], self.f.ws["workspace_ref"])
            self.assertEqual(auth["sequence_ids"], self.f.fixed["sequence_ids"])
            self.assertEqual(auth["sandbox"], "workspace-write")
            self.assertEqual(auth["shared_writable_paths"], [])
            self.assertEqual(auth["repo_catalog"], self.f.repos)
            binding = next(row for row in auth["sequence_repository_bindings"] if row["sequence_id"] == "t")
            advertised_writers = sorted(repo["repo_id"] for repo in binding["repositories"])
            for record in self.stage_run.records:
                saved = json.loads(self.stage_run.read(record.input_ref))
                self.assertEqual(saved["worker_request"]["sequence_ids"], ["t"])
                self.assertEqual(saved["access"]["write_repo_ids"], advertised_writers)

    def test_rejected_parseable_output_reaches_next_history_without_becoming_valid(self):
        worker_views = []

        def rejected(**kw):
            worker_views.append(kw["agent_context"])
            value = self.candidate(kw)
            value["summary"] = "Prepared inputs, execution selection still needs repair."
            value["sequences"][0]["selected_execution_ids"] = ["missing-execution"]
            directory = self.runtime_output(kw, value)
            raise CodexRunError("invalid_output", "Semantic validation rejected candidate", directory)
        with patch.object(stage.agents, "reproduce_sequence", side_effect=rejected):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 2)
        self.assertTrue(all(row.contract_status == "needs_revision" for row in self.stage_run.records))
        history = self.seen[1]["history_context"]
        self.assertEqual(history.latest_result.sequences[0].selected_execution_ids, ["missing-execution"])
        router = self.seen[1]["agent_context"]
        self.assertEqual(router.latest, worker_views[1].latest)
        self.assertEqual(router.latest.summary, history.latest_result.summary)
        self.assertEqual(router.latest.contract_status, "needs_revision")
        self.assertEqual(router.latest.diagnostics, history.latest.diagnostics)
        self.assertTrue(all(r.dependencies is None for r in router.environment.repositories))
        selected, = worker_views[1].environment.repositories
        self.assertEqual(selected.scope.repo_id, "a")
        self.assertIsNotNone(selected.dependencies)
        self.assertTrue(history.latest.diagnostics)
        self.assertTrue(history.repair_targets)
        self.assertEqual(self.stage_run.read(history.latest.raw_output_ref), self.raw[0])
        self.stage_run.finish()
        self.final_result()
        self.assertTrue(self.final_result().issues)

    def test_router_failures_consume_only_router_budget(self):
        with patch.object(stage.agents, "route_baseline_reproduction", side_effect=ValueError("Bad router output")):
            self.stage_run.loop()
        self.assertEqual(self.stage_run.routers, 4)
        self.assertEqual(self.stage_run.records, [])
        self.assertEqual(self.stage_run.status, "blocked")
        self.assertEqual(self.captured, [])
        self.stage_run.finish()
        self.final_result()
        self.assertEqual(len(self.final_result().repository_states), 3)

    def test_cancelled_worker_ends_registered_attempt_and_captures_before_finalise(self):
        def cancelled(**kw):
            kw["run_control"].cancel()
            kw["run_control"].raise_if_cancelled()
        with patch.object(stage.agents, "reproduce_sequence", side_effect=cancelled):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertEqual(self.stage_run.records[0].execution_status, "cancelled")
        self.assertIsNotNone(self.stage_run.records[0].output_state_ref)
        self.assertEqual(self.stage_run.status, "cancelled")
        self.stage_run.finish()
        self.final_result()

    def test_material_copies_keep_original_identity_after_overwrite(self):
        path = self.f.workspace / "repos/a/log.json"
        raw = b'{"old": true}\n'
        path.write_bytes(raw)
        original = DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest())
        self.stage_run.archive(dict(execution_log_ref=original.model_dump(mode="json")))
        catalog = self.stage_run.save_materials()
        path.write_bytes(b'{"new": true}')
        reader = stage.baseline_document_reader(self.root, materials_ref=catalog, read_document=self.f.reader)
        self.assertEqual(reader(original), raw)
        self.assertEqual(self.stage_run.read(original), raw)

    def test_generated_file_versions_survive_later_worker_overwrite(self):
        path = self.f.workspace / "repos/a/observation.txt"
        def generated(**kw):
            value = self.candidate(kw)
            raw = f"version {kw['request']['attempt_index']}\n".encode()
            path.write_bytes(raw)
            value["artifacts"] = [dict(instance_id="observation", artifact_id=None, content_kind="file",
                content_ref=dict(ref=str(path), sha256=sha256(raw).hexdigest()), repository_ids=["a"],
                captured_state_ref=None, source_record_ref=None, description="Observed fixture version")]
            self.runtime_output(kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        def capture(workspace, access, **kw):
            self.assertTrue(access.exclusive_workspace)
            return WorkspaceStateRef.model_validate(self.f.state(kw["state_id"],
                extras={"repos/a/observation.txt": path.read_bytes()} if path.exists() else {}))
        with patch.object(stage.agents, "reproduce_sequence", side_effect=generated), \
                patch.object(stage.workspace_state, "capture_workspace_state", side_effect=capture):
            self.stage_run.loop()
        self.assertEqual([record.contract_status for record in self.stage_run.records], ["valid", "valid"],
            [record.diagnostics for record in self.stage_run.records])
        assert self.stage_run.materials_ref is not None
        reader = stage.baseline_document_reader(self.root, materials_ref=self.stage_run.materials_ref, read_document=self.f.reader)
        for number, record in enumerate(self.stage_run.records, 1):
            assert record.result_ref is not None
            result = BaselineReproductionAttemptResult.model_validate_json(reader(record.result_ref))
            original = result.artifacts[0].content_ref
            self.assertTrue(Path(original.ref).is_relative_to(self.root / "attempts"))
            raw = json.loads(reader(record.raw_output_ref))
            self.assertEqual(raw["artifacts"][0]["content_ref"]["ref"], str(path))
            self.assertEqual(reader(original), f"version {number}\n".encode())
        self.assertEqual(path.read_bytes(), b"version 2\n")

    def test_no_progress_ignores_new_attempt_ids(self):
        self.stage_run.options = options(attempt_limit=8, no_progress_limit=2)
        self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 2)
        self.assertEqual(self.stage_run.no_progress, 2)
        self.assertIn("No-progress", self.stage_run.stop_reason)

    def test_failed_capture_does_not_reuse_path_or_launch_another_worker(self):
        def failed(workspace, access, **kw):
            raise OSError("Capture failed")
        with patch.object(stage.workspace_state, "capture_workspace_state", side_effect=failed):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertIsNone(self.stage_run.records[0].output_state_ref)
        self.assertEqual(self.stage_run.status, "blocked")
        with workspace_exclusive(self.session) as access:
            self.stage_run.capture(access, {row.repo_id: None for row in self.stage_run.context.repositories}, None)
        self.assertEqual(self.captured[-1]["state_dir"].name, "00002")
        self.stage_run.finish()
        self.final_result()

    def test_router_token_usage_prevents_new_attempt_reservation(self):
        self.stage_run.options = options(max_total_tokens=5)
        def metered_router(**kw):
            value = self.route(**kw)
            self.runtime_output(kw, value.model_dump(mode="json"))
            return value
        with patch.object(stage.agents, "route_baseline_reproduction", side_effect=metered_router):
            self.stage_run.loop()
        self.assertEqual(self.stage_run.records, [])
        assert self.stage_run.head is not None
        self.assertEqual(len(registry.read_attempt_history(self.stage_run.head, read_document=self.stage_run.read)[1]), 0)
        self.assertEqual(self.stage_run.status, "blocked")
        self.stage_run.finish()
        self.final_result()

    def test_shared_deadline_includes_waiting_for_codex_slot(self):
        self.stage_run.worker_deadline = time.monotonic() + 0.15
        entered = Event()
        errors = []
        def queued_router(**kw):
            entered.set()
            with kw["run_control"].slot():
                self.fail("Expired queued model call was launched")
        def loop():
            try:
                self.stage_run.loop()
            except Exception as exc:
                errors.append(exc)
        with patch.object(stage.agents, "route_baseline_reproduction", side_effect=queued_router):
            with self.stage_run.control.slot():
                thread = Thread(target=loop)
                thread.start()
                self.assertTrue(entered.wait(2))
                thread.join(2)
                self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.stage_run.status, "timed_out")
        self.assertEqual(self.stage_run.records, [])
        self.stage_run.finish()
        self.final_result()

    def test_changed_material_signatures_do_not_block_dispatch(self):
        def changed(workspace, access, **kw):
            self.assertTrue(access.exclusive_workspace)
            return WorkspaceStateRef.model_validate(self.f.state(kw["state_id"],
                git_changes={"b": dict(head_commit_sha="d" * 40)}))
        with patch.object(stage.workspace_state, "capture_workspace_state", side_effect=changed):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 2)
        self.assertTrue(all(row.contract_status == "valid" for row in self.stage_run.records))
        boundary = json.loads((self.root / "attempts/0001/agent/state_capture.json").read_text())
        self.assertEqual(boundary["status"], "captured")
        self.assertEqual(boundary["agent_result"]["attempt_id"], self.stage_run.records[0].attempt_id)
        self.assertEqual(list((self.root / "calls").rglob("state_capture.json")), [])

    def test_registry_failure_preserves_observed_state_and_worker_result(self):
        with patch.object(registry, "register_workspace_state", side_effect=ValueError("registry failed")):
            self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertIsNone(self.stage_run.records[0].output_state_ref)
        boundary = json.loads((self.root / "attempts/0001/agent/state_capture.json").read_text())
        self.assertIsNone(boundary["output_state_ref"])
        self.assertIsNotNone(boundary["observed_state_ref"])
        self.assertEqual(boundary["agent_result"]["attempt_id"], self.stage_run.records[0].attempt_id)
        self.assertEqual(boundary["diagnostics"][0]["step"], "registry")
        self.assertEqual(self.stage_run.read(self.stage_run.records[0].raw_output_ref), self.raw[0])
        self.assertEqual(self.stage_run.status, "blocked")

    def test_checkpoint_failure_retains_completed_worker_and_router_decision(self):
        self.stage_run.checkpoints = Mock(heads={})
        self.stage_run.checkpoints.read.return_value = None
        self.stage_run.checkpoints.binding.return_value = None
        self.stage_run.checkpoints.capture.side_effect = ValueError("patch verification failed")
        self.stage_run.loop()
        self.assertEqual(len(self.stage_run.records), 1)
        self.assertIsNone(self.stage_run.records[0].output_state_ref)
        boundary = json.loads((self.root / "attempts/0001/agent/state_capture.json").read_text())
        self.assertEqual(boundary["agent_status"], "completed")
        self.assertEqual(boundary["agent_result"]["attempt_id"], self.stage_run.records[0].attempt_id)
        self.assertEqual(boundary["diagnostics"][0]["step"], "checkpoint")
        self.assertEqual(self.stage_run.read(self.stage_run.records[0].raw_output_ref), self.raw[0])
        routed = json.loads((self.root / "calls/route-0001/raw_output.json").read_text())
        self.assertEqual(routed["action"], "reproduce_sequence")
        self.assertEqual(self.stage_run.status, "blocked")

    def test_repo_read_write_sets_coordinate_threads_without_global_serialisation(self):
        entered, release = Event(), Event()
        def writer():
            with repository_access(self.session, write_repo_ids=["a"]):
                entered.set()
                release.wait(5)
        thread = Thread(target=writer)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(release.set)
        self.assertTrue(entered.wait(5))
        with repository_access(self.session, read_repo_ids=["b"], write_repo_ids=["helper"]):
            pass
        with self.assertRaises(TimeoutError):
            with repository_access(self.session, read_repo_ids=["a"]):
                self.fail("Another task read a repo while it was being written")
        release.set()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        with repository_access(self.session, read_repo_ids=["a"]):
            done = Event()
            def reader():
                with repository_access(self.session, read_repo_ids=["a"]):
                    done.set()
            other = Thread(target=reader)
            other.start()
            other.join(5)
            self.assertTrue(done.is_set())


class PublicEntryTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, workspace_name="ws")
        for repo in self.f.repos:
            (self.f.workspace / repo["repo_path"]).rmdir()
        (self.f.workspace / "repos").rmdir()
        self.f.workspace.rmdir()
        stage.RUNS_ROOT.mkdir(exist_ok=True)
        temporary = TemporaryDirectory(prefix="baseline-entry-test-", dir=stage.RUNS_ROOT)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "stage"
        fixed = {key: deepcopy(value) for key, value in self.f.fixed.items()
                 if key not in {"context_ref", "env_build_ref"}}
        self.prepared = PreparedBaselineReproductionInput(self.f.report,
            ReproductionContext.model_validate(self.f.context), fixed,
            EnvInspectionScope.model_validate(self.f.build["builds"][0]["result"]["scope"]),
            Path(self.f.repos[0]["snapshot_ref"]),
            dict(source_access=dict(local_path=self.f.repos[0]["snapshot_ref"]),
                 repository_access=[dict(repository=repo, local_path=repo["snapshot_ref"]) for repo in self.f.repos]), ())
        self.requests = [WorkspaceCreationRequest(prepared=select_repository_input(self.prepared, repo["repo_id"]),
            owner="fixture", repo=repo["repo_id"], workspace_id="ws", branch="reproduce") for repo in self.f.repos]
        self.order = []

    def create(self, requests, **kw):
        self.order.append("create")
        workspace = WorkspaceRef.model_validate(self.f.ws)
        self.assertEqual(kw["workspace_root"], self.f.workspace)
        self.assertIsNotNone(kw["session"])
        self.f.workspace.mkdir()
        logs = kw["run_dir"]
        logs.mkdir()
        workspace_ref = write_json(logs / "workspace.json", workspace, record_root=logs)
        record = write_json(logs / "run.json", dict(fixture=True), record_root=logs)
        created = []
        for repo in workspace.repositories:
            path = self.f.workspace / repo.repo_path
            path.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "--allow-empty", "-qm", "source"], cwd=path, check=True, capture_output=True)
            created.append(CreatedWorkspace(workspace, EnvRepositoryRef.model_validate(repo.model_dump(mode="json")),
                path, "reproduce", "fixture:fork", "fixture:source",
                workspace_ref, record, record, ()))
        return WorkspaceCreationRun(tuple(created), (), record, workspace, workspace_ref)

    def environments(self, requests, **kw):
        self.assertEqual(self.order, ["create"])
        self.order.append("environment")
        logs = kw["run_dir"]
        logs.mkdir()
        value = deepcopy(self.f.build)
        value["input_state_ref"] = kw["input_state_ref"].model_dump(mode="json")
        for number, row in enumerate(value["builds"], 1):
            child = logs / f"repo-{number:04d}"
            child.mkdir()
            for name in ("input_state_ref", "output_state_ref"):
                row["result"][name]["workspace_state_ref"] = deepcopy(value["input_state_ref"])
            row["build_ref"] = write_json(child / "env_build_result.json", row["result"], record_root=logs).model_dump(mode="json")
            with workspace_exclusive(kw["session"]) as access:
                kw["after_agent_call"](stage.AgentCallOutcome(role="build_environment", run_dir=child / "build_agent",
                    access=access, write_repo_ids=(row["result"]["scope"]["repo_id"],),
                    result=EnvBuildResult.model_validate(row["result"]), error=None))
        with workspace_exclusive(kw["session"]) as access:
            after = kw["capture_output_state"](kw["workspace"], access)
        value["output_state_ref"] = None if after is None else after.model_dump(mode="json")
        build = WorkflowEnvBuildResult.model_validate(value)
        build_ref = write_json(logs / "build.json", build, record_root=logs)
        record = write_json(logs / "run.json", dict(fixture=True), record_root=logs)
        return WorkflowEnvironmentRun("completed", WorkflowEnvInspectionResult.model_validate(self.f.inspection),
            ref(self.f.build["inspection_ref"]), build, build_ref, (), (), record, logs)

    def stop(self, **kw):
        self.assertEqual(self.order, ["create", "environment"])
        fixed, request = kw["stage_input"], kw["request"]
        return BaselineReproductionRoutingDecision.model_validate(dict(
            stage_input_id=fixed["stage_input_id"], reproduction_id=fixed["reproduction_id"],
            request_id=request["request_id"], context_ref=fixed["context_ref"],
            history_context_ref=request["history_context_ref"], action="stop", sequence_ids=[],
            milestone_refs=[], work_ids=[], instructions=[], expected_progress=None,
            reason="Fixture environment remains blocked", stop_reason="blocked"))

    def call(self, *, allocation=None):
        return stage.run_baseline_reproduction(self.prepared, workspace_requests=self.requests,
            github=Mock(spec=GitHubClient), run_dir=self.root, options=options() if allocation is None else allocation,
            verification_requirements={repo["repo_id"]: [] for repo in self.f.repos},
            runtime_context={}, read_document=self.f.reader, workspaces_dir=self.f.root)

    def test_serial_preparation_handoff_and_no_attempt_final_result(self):
        with patch.object(stage, "create_workspaces", side_effect=self.create), \
                patch.object(stage, "build_workflow_env", side_effect=self.environments), \
                patch.object(stage.workspace_state, "capture_workspace_state", side_effect=lambda workspace, access, **kw:
                    WorkspaceStateRef.model_validate(self.f.state(kw["state_id"]))), \
                patch.object(stage.agents, "route_baseline_reproduction", side_effect=self.stop):
            run = self.call()
        self.assertEqual(run.status, "blocked", run.stop_reason)
        self.assertIsNotNone(run.result, run.stop_reason)
        assert run.result is not None and run.result_ref is not None and run.registry_ref is not None
        self.assertEqual(len(run.result.repository_states), 3)
        self.assertTrue(all(row.reproduction.status == "unknown" for row in run.result.sequences))
        reader = stage.baseline_document_reader(run.run_dir, materials_ref=run.materials_ref, read_document=self.f.reader)
        self.assertEqual(json.loads(reader(run.record_ref))["result_ref"], run.result_ref.model_dump(mode="json"))
        self.assertEqual(registry.read_attempt_history(run.registry_ref, read_document=reader)[1], [])

    def test_preparation_exception_is_saved_without_fabricated_final_result(self):
        with patch.object(stage, "create_workspaces", side_effect=RuntimeError("Creation fixture failed")):
            run = self.call()
        self.assertEqual(run.status, "failed")
        self.assertIsNone(run.result)
        self.assertIsNone(run.registry_ref)
        self.assertTrue(Path(run.record_ref.ref).is_file())
        self.assertIn("Creation fixture failed", Path(run.record_ref.ref).read_text())

    def test_in_place_resume_appends_attempts_runtime_and_preserves_old_records(self):
        from contextlib import contextmanager
        from test_stage5_sandbox_wiring import FixtureSession
        from src.config.sandbox_options import BaselineSandboxOptions
        from src.stages.env_building_and_baseline_reproduction import sandbox_execution as sx
        from src.sandbox import workspace as files
        from src.stages.env_building_and_baseline_reproduction.resume import load_resume_source, resume_baseline_reproduction
        from src.stages.env_building_and_baseline_reproduction.batch import BaselineBatchJob, run_baseline_reproduction_batch

        @contextmanager
        def session(spec, *, state_dir, options=None, reuse=False):
            execution = FixtureSession(spec, state_dir, options)
            try:
                yield execution
            finally:
                execution.stop()

        self.raw, self.seen = [], []
        def worker(**kw):
            value = StageLoopTests.candidate(self, kw)
            StageLoopTests.runtime_output(self, kw, value)
            return BaselineReproductionAttemptResult.model_validate(value)
        def capture(workspace, access, **kw):
            return WorkspaceStateRef.model_validate(self.f.state(kw["state_id"]))

        allocation = options(attempt_limit=1, max_total_tokens=6)
        with patch.object(stage, "create_workspaces", side_effect=self.create) as create, \
                patch.object(stage, "build_workflow_env", side_effect=self.environments) as build, \
                patch.object(stage.workspace_state, "capture_workspace_state", side_effect=capture), \
                patch.object(stage.agents, "route_baseline_reproduction", side_effect=lambda **kw: StageLoopTests.route(self, **kw)), \
                patch.object(stage.agents, "reproduce_sequence", side_effect=worker), \
                patch.object(sx, "sandbox_session", session), patch.object(files, "sandbox_session", session):
            first = self.call(allocation=allocation)
            self.assertIsNotNone(first.result_ref, first.stop_reason)
            # A prior timeout may have written input files without reserving a
            # worker. Keep those logs without blocking the next logical attempt.
            orphan = self.root / "attempts" / "0002"
            orphan.mkdir()
            (orphan / "input.json").write_text('{"unregistered": true}')
            # run.json is a current index; every other published record stays immutable.
            old = {file: file.read_bytes() for file in self.root.rglob("*") if file.is_file()}
            second = resume_baseline_reproduction(self.root, run_dir=self.root, options=allocation,
                runtime_context={}, read_document=self.f.reader)
            self.assertIsNotNone(second.result_ref, second.stop_reason)
            third = resume_baseline_reproduction(self.root / "run.json", run_dir=self.root, options=allocation,
                runtime_context={}, read_document=self.f.reader)
            self.assertIsNotNone(third.result_ref, third.stop_reason)
            source = load_resume_source(self.root, read_document=self.f.reader)
            batch = run_baseline_reproduction_batch([BaselineBatchJob(prepared=source.prepared,
                workspace_requests=[], verification_requirements={}, read_document=self.f.reader,
                resume_from=self.root, resume_in_place=True)], run_dir=self.root.parent / "batch",
                options=replace(allocation, sandbox=BaselineSandboxOptions(sbx_bin="sbx")),
                github_factory=Mock(side_effect=AssertionError("no GitHub")))
            self.assertEqual(batch.items[0]["run_dir"], str(self.root))
            self.assertIsNotNone(batch.items[0]["result_ref"], batch.items[0]["stop_reason"])
        self.assertEqual(create.call_count, 1)
        self.assertEqual(build.call_count, 1)
        self.assertNotIn("explicit_resume", self.seen[0]["runtime_context"])
        for inherited_count, call in enumerate(self.seen[1:], start=1):
            context = call["runtime_context"]["explicit_resume"]
            self.assertEqual(context["requested_by"], "caller")
            self.assertEqual(context["mode"], "explicit_continuation")
            self.assertEqual(context["inherited_attempt_count"], inherited_count)
            self.assertEqual(context["additional_attempt_limit"], 1)
            self.assertEqual(context["first_new_attempt_index"], inherited_count + 1)
            history = call["history_context"]
            self.assertEqual(context["constraints_ref"], history.budget.constraints_ref.model_dump(mode="json"))
            self.assertEqual(history.budget.dispatch_status, "available")
            self.assertEqual(history.loop.decision, "continue")
            self.assertTrue(Path(context["continuation_ref"]["ref"]).is_file())
        for file, raw in old.items():
            if file != self.root / "run.json":
                self.assertEqual(file.read_bytes(), raw, str(file))
        attempt_names = [file.name for file in sorted((self.root / "attempts").iterdir())]
        self.assertEqual([name for name in attempt_names if "-" not in name], ["0001", "0002", "0003", "0004"])
        self.assertEqual(len([name for name in attempt_names if name.startswith("0002-")]), 1)
        self.assertEqual([file.name for file in sorted((self.root / "calls").iterdir())],
            ["route-0001", "route-0002", "route-0003", "route-0004"])
        self.assertEqual(len(list(self.root.glob("attempts/*/agent/codex-*/run.json"))), 4)
        latest = json.loads((self.root / "run.json").read_bytes())
        self.assertEqual(latest["registry_ref"], batch.items[0]["registry_ref"])
        _, records = registry.read_attempt_history(ref(latest["registry_ref"]), read_document=load_resume_source(
            self.root, read_document=self.f.reader).read_document)
        self.assertEqual([row.attempt_index for row in records], [1, 2, 3, 4])
        self.assertFalse((self.root / "continuation_target.json").exists())

    def test_missing_build_manifest_reaches_router_without_an_extra_capture(self):
        for row in self.f.build["readiness"]:
            row["status"] = "not_ready"
        for build in self.f.build["builds"]:
            for row in build["result"]["readiness"]:
                row["status"] = "not_ready"
        captures = []
        routed = []

        def capture(workspace, access, **kw):
            captures.append(kw["state_id"])
            if len(captures) > 1:
                raise OSError("build endpoint manifest unavailable")
            return WorkspaceStateRef.model_validate(self.f.state(kw["state_id"]))

        def route(**kw):
            routed.append(kw["history_context"].resume)
            self.assertTrue(kw["runtime_context"]["capture_recovery_feedback"]["git_state_confirmed"])
            return self.stop(**kw)

        with patch.object(stage, "create_workspaces", side_effect=self.create), \
                patch.object(stage, "build_workflow_env", side_effect=self.environments), \
                patch.object(stage.workspace_state, "capture_workspace_state", side_effect=capture), \
                patch.object(stage.agents, "route_baseline_reproduction", side_effect=route):
            result = self.call()
        self.assertEqual(len(captures), 1 + len(self.requests))
        self.assertEqual(len(routed), 1, result.stop_reason)
        self.assertIsNone(routed[0].state_ref)
        self.assertTrue(all(row.environment is not None for row in routed[0].repository_resumes))
        self.assertTrue(all(row.pending_checks for row in routed[0].repository_resumes))

    def test_workflow_owner_closes_sandbox_once_when_preparation_raises(self):
        from src.config.sandbox_options import BaselineSandboxOptions
        with patch.object(stage, "WorkflowSandbox") as sandbox, \
                patch.object(stage, "create_workspaces", side_effect=RuntimeError("creation failed")):
            run = self.call(allocation=options(sandbox=BaselineSandboxOptions(sbx_bin="sbx")))
        self.assertEqual(run.status, "failed")
        sandbox.return_value.close.assert_called_once_with()

    def test_invalid_allocation_fails_before_workspace_or_records_creation(self):
        with self.assertRaisesRegex(ValueError, "allocation"):
            self.call(allocation=options(finalise_reserve_s=60))
        self.assertFalse(self.root.exists())
        self.assertFalse(self.f.workspace.exists())

    def test_creation_stops_remote_operations_at_shared_deadline_and_keeps_all_failures(self):
        clock = [100.0]
        github = Mock()
        def response(*args):
            clock[0] = 102.0
            return {}
        github.get_repository.side_effect = response
        with patch.object(creation.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(creation, "_validate_request"), patch.object(creation, "validate_github_source"):
            result = creation.create_workspaces(self.requests, github=github,
                run_dir=self.root / "native-creation", workspaces_dir=self.f.root,
                paper_client=Mock(spec=PaperClient), deadline=101.0)
        self.assertEqual(github.get_repository.call_count, 1)
        github.resolve_commit.assert_not_called()
        github.ensure_fork.assert_not_called()
        self.assertEqual(result.created, ())
        self.assertEqual(len(result.failures), 3)
        self.assertTrue(all(row.error_type == "TimeoutError" for row in result.failures))


if __name__ == "__main__":
    unittest.main()
