"""Offline environment identity/partial-build regression; no model or network calls."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import shutil
import unittest
from unittest.mock import patch
import venv

from workflow_workspace_fixtures import WorkflowFixture, evidence, model
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope, EnvRepositoryRef, EnvInspectionIssue
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef, WorkspaceStateRef
from src.contracts.validation.env_building_and_baseline_reproduction.run import make_build_output_check
from src.stages.env_building_and_baseline_reproduction import build_repo_env as stage
from src.stages.env_building_and_baseline_reproduction import baseline_collection
from src.stages.env_building_and_baseline_reproduction.baseline_collection import PreparedBaselineReproductionInput, select_repository_input
from src.stages.env_building_and_baseline_reproduction.connect_baseline_environment import connect_baseline_environment
from src.stages.env_building_and_baseline_reproduction.create_workspace import CreatedWorkspace
from src.stages.env_building_and_baseline_reproduction.stage_records import local_reader, write_json


class EnvironmentIdentityTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.workspace = WorkspaceRef.model_validate(self.f.ws)
        fixed = {key: deepcopy(value) for key, value in self.f.fixed.items()
                 if key not in {"context_ref", "env_build_ref"}}
        self.prepared = PreparedBaselineReproductionInput(self.f.report,
            ReproductionContext.model_validate(self.f.context), fixed,
            EnvInspectionScope.model_validate(self.f.build["builds"][0]["result"]["scope"]),
            Path(self.f.repos[0]["snapshot_ref"]),
            dict(source_access=dict(local_path=self.f.repos[0]["snapshot_ref"]),
                 repository_access=[dict(repository=repo, local_path=repo["snapshot_ref"]) for repo in self.f.repos]), ())
        self.project = self.f.root / "factory"
        self.project.mkdir()
        records = self.f.root / "creation"
        records.mkdir()
        workspace_ref = write_json(records / "workspace.json", self.workspace, record_root=records)
        self.requests = []
        for repo in self.workspace.repositories:
            path = self.f.workspace / repo.repo_path
            for args in (["init", "-q"], ["remote", "add", "origin", "fixture:fork"],
                         ["remote", "add", "upstream", "fixture:source"]):
                subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)
            (path / ".gitignore").write_text("/.venv/\n/.ale-papers/\n")
            venv.EnvBuilder(with_pip=False).create(path / ".venv")
            paper_ref = write_json(records / f"{repo.repo_id}-papers.json", [], record_root=records)
            record = dict(status="completed", workspace_ref=workspace_ref, checked_out_commit=repo.commit_sha,
                repository=repo, repository_path=str(path), fork_repository=dict(clone_url="fixture:fork"),
                source_repository=dict(clone_url="fixture:source"), paper_materials_ref=paper_ref,
                paper_directory=str(path / ".ale-papers"))
            record_ref = write_json(records / f"{repo.repo_id}-creation.json", record, record_root=records)
            created = CreatedWorkspace(self.workspace, EnvRepositoryRef.model_validate(repo.model_dump(mode="json")),
                path, "reproduce", "fixture:fork", "fixture:source", workspace_ref, record_ref, paper_ref, ())
            self.requests.append(stage.RepositoryEnvironmentRequest(
                prepared=select_repository_input(self.prepared, repo.repo_id), created=created,
                inspection_input_id="inspect-" + repo.repo_id, build_input_id="input-" + repo.repo_id,
                build_id="build-" + repo.repo_id, id_namespace="namespace-" + repo.repo_id,
                verification_requirements=[], runtime_context={},
                input_state_ref=RepositoryStateRef(workspace_state_ref=WorkspaceStateRef.model_validate(self.f.initial),
                                                  repo_id=repo.repo_id)))
        self.seen = []
        self.wrong_identity = False
        self.enterContext(patch.object(stage.agents, "inspect_environment", side_effect=self.inspect))
        self.enterContext(patch.object(stage.agents, "build_environment", side_effect=self.build))

    def read(self, reference):
        if reference.ref.startswith("fixture://"):
            return self.f.reader(reference)
        return local_reader(self.f.root)(reference)

    def inspect(self, **kw):
        value = deepcopy(next(row["result"] for row in self.f.inspection["inspections"]
                              if row["result"]["scope"]["repo_id"] == kw["request"]["scope"]["repo_id"]))
        value["input_id"] = kw["request"]["input_id"]
        return model("env_inspection_result", value)

    def build(self, **kw):
        repo_id = kw["inspection_result"].scope.repo_id
        runtime = kw["runtime_context"]
        self.seen.append((repo_id, runtime["environment_id"]))
        value = deepcopy(next(row["result"] for row in self.f.build["builds"]
                              if row["result"]["scope"]["repo_id"] == repo_id))
        value.update({key: deepcopy(kw["request"][key]) for key in
                      ("input_id", "build_id", "inspection_ref", "workspace", "input_state_ref")})
        value.update(execution_status="failed", output_state_ref=None,
                     summary="Dependency installation failed; retain the existing isolated interpreter.")
        value["environment"]["environment_id"] = "wrong-env" if self.wrong_identity else runtime["environment_id"]
        for item in value["readiness"]:
            item.update(status="not_ready", reason="Required dependencies remain unavailable.")
        result = model("env_build_result", value)
        # The real adapter runs this callback inside its output-validation loop.
        kw["output_check"](result)
        return result

    def run_workflow(self, name, requests=None, after_agent_call=None, capture_output_state=None):
        return stage.build_workflow_env(self.requests if requests is None else requests,
            run_dir=self.f.root / name, inspection_input_id="workflow-inspection-" + name,
            build_input_id="workflow-input-" + name, build_id="workflow-build-" + name,
            workflow=self.workspace.workflow, sequence_ids=["s", "t"], repositories=self.workspace.repositories,
            sequence_repository_bindings=self.prepared.reproduction_context.sequence_repository_bindings,
            inspection_options=stage.EnvironmentAgentOptions(timeout_s=10),
            build_options=stage.EnvironmentAgentOptions(timeout_s=10), read_document=self.read,
            input_state_ref=WorkspaceStateRef.model_validate(self.f.initial), project_root=self.project,
            after_agent_call=after_agent_call, capture_output_state=capture_output_state)

    def test_boundary_after_each_inspection_and_build_with_live_exclusive_access(self):
        calls = []
        def boundary(outcome):
            outcome.access.require(self.workspace, exclusive_workspace=True)
            calls.append((outcome.role, outcome.write_repo_ids, outcome.error))
            # The next repo must not start until the previous build callback ran.
            if outcome.role == "inspect_environment":
                self.assertEqual(len(self.seen), len(calls) // 2)
        self.run_workflow("boundaries", after_agent_call=boundary)
        self.assertEqual(calls, [
            ("inspect_environment", (), None), ("build_environment", ("a",), None),
            ("inspect_environment", (), None), ("build_environment", ("b",), None)])

    def test_inspection_and_build_share_one_frozen_selection_per_repository(self):
        with patch.object(baseline_collection, "environment_fixed_parameters",
                          wraps=baseline_collection.environment_fixed_parameters) as select:
            run = self.run_workflow("shared-selection")
        self.assertEqual(run.failures, ())
        self.assertEqual(select.call_count, len(self.requests))
        for item, inspected, built in zip(self.requests, stage.agents.inspect_environment.call_args_list,
                                          stage.agents.build_environment.call_args_list, strict=True):
            request = inspected.kwargs["request"]
            expected = baseline_collection.make_inspection_request(
                item.prepared, input_id=item.inspection_input_id, id_namespace=item.id_namespace + ":inspect")
            self.assertEqual(request, expected)
            for name in ("fixed_parameters", "reproduction_context", "source_materials", "preparation_gaps"):
                self.assertEqual(request[name], built.kwargs["request"][name])
            self.assertEqual(request["fixed_parameters"]["sequence_ids"], item.prepared.inspection_scope.sequence_ids)
            self.assertIsNot(request["fixed_parameters"], built.kwargs["request"]["fixed_parameters"])

    def test_repo_builds_without_input_states_accept_checkpointed_heads(self):
        requests = [replace(item, input_state_ref=None) for item in self.requests]
        boundaries = []

        def checkpoint():
            for repo in self.workspace.repositories:
                subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                    "commit", "--allow-empty", "-qm", "Stage checkpoint"],
                    cwd=self.f.workspace / repo.repo_path, check=True, capture_output=True)

        def boundary(outcome):
            boundaries.append(outcome.role)
            if outcome.write_repo_ids:
                checkpoint()

        checkpoint()
        endpoint = WorkspaceStateRef.model_validate(self.f.state("captured-final"))
        run = self.run_workflow("independent-checkpointed", requests, after_agent_call=boundary,
            capture_output_state=lambda workspace, access: endpoint)
        self.assertEqual(run.failures, ())
        self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
        self.assertEqual(self.seen, [("a", "ws:environment:a"), ("b", "ws:environment:b")])
        self.assertEqual(boundaries, ["inspect_environment", "build_environment"] * 2)
        self.assertTrue(all(row.result.input_state_ref is None for row in run.env_build_result.builds))
        self.assertEqual(run.env_build_result.output_state_ref, endpoint)

    def test_repo_output_does_not_override_next_repos_explicit_input(self):
        first_output = WorkspaceStateRef.model_validate(self.f.state("repo-a-output"))

        def build(**kw):
            result = self.build(**kw)
            if result.scope.repo_id == "a":
                result.output_state_ref = RepositoryStateRef(workspace_state_ref=first_output, repo_id="a")
                kw["output_check"](result)
            return result

        stage.agents.build_environment.side_effect = build
        run = self.run_workflow("independent-inputs")
        self.assertEqual(run.failures, ())
        self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
        self.assertEqual(run.env_build_result.builds[0].result.output_state_ref.workspace_state_ref, first_output)
        self.assertEqual(run.env_build_result.builds[1].result.input_state_ref, self.requests[1].input_state_ref)
        # The second build has no endpoint: the first repo's state is not a final capture.
        self.assertIsNone(run.env_build_result.output_state_ref)

    def test_retained_document_reader_precedes_overwritten_workspace_path(self):
        historical = b'{"log":"earlier build"}'
        path = self.f.workspace / "repos/a/build-log.json"
        path.write_bytes(b'{"log":"later overwrite"}')
        reference = DocumentRef(ref=str(path), sha256=sha256(historical).hexdigest())
        self.f.build["builds"][0]["result"]["execution_log_ref"] = reference.model_dump(mode="json")
        original_read = self.read
        seen = []
        def retained_read(ref):
            if ref == reference:
                seen.append(ref)
                return historical
            return original_read(ref)
        self.read = retained_read
        run = self.run_workflow("retained-log")
        self.assertTrue(seen)
        self.assertEqual(run.repository_runs[0].status, "completed")
        self.assertEqual(path.read_bytes(), b'{"log":"later overwrite"}')

    def test_invalid_agent_output_still_reaches_one_boundary(self):
        for unit in self.f.build["builds"]:
            unit["result"]["environment"]["manifest_ref"] = self.f.save(b" \n")
        calls = []
        self.run_workflow("failed-boundaries", after_agent_call=calls.append)
        self.assertEqual([call.role for call in calls], ["inspect_environment", "build_environment"] * 2)
        self.assertTrue(all(isinstance(call.error, ValueError) and call.result is None for call in calls[1::2]))

    def test_failed_boundary_stops_environment_dispatch_before_next_agent(self):
        from src.stages.env_building_and_baseline_reproduction.agent_boundary import AgentBoundaryCaptureError
        def boundary(outcome):
            raise AgentBoundaryCaptureError("capture failed")
        with self.assertRaisesRegex(AgentBoundaryCaptureError, "capture failed"):
            self.run_workflow("capture-failed", after_agent_call=boundary)
        self.assertEqual(stage.agents.inspect_environment.call_count, 1)
        self.assertEqual(self.seen, [])

    def test_failed_builds_keep_distinct_environments_and_handoff(self):
        run = self.run_workflow("partial")
        self.assertEqual(run.status, "failed", run.failures)
        self.assertEqual(self.seen, [("a", "ws:environment:a"), ("b", "ws:environment:b")])
        self.assertEqual(len(run.env_build_result.builds), 2)
        self.assertTrue(all(row.status == "completed" for row in run.repository_runs))
        self.assertTrue(all(row.status == "not_ready" for row in run.env_build_result.readiness))
        for row in run.env_build_result.builds:
            self.assertEqual(row.result.execution_status, "failed")
            self.assertIsNotNone(row.result.environment)
            self.assertIsNone(row.result.output_state_ref)
        handoff = connect_baseline_environment(self.prepared,
            context_ref=DocumentRef.model_validate(self.f.fixed["context_ref"]),
            env_build_result=run.env_build_result, env_build_ref=run.env_build_ref, read_document=self.read)
        self.assertTrue(all(row.environment is not None for row in handoff.resume.repository_resumes))
        saved = json.loads((run.run_dir / "repo-0001" / "build_input.json").read_text())
        self.assertEqual(saved["runtime_context"]["environment_id"], "ws:environment:a")

    def test_partial_sequence_scope_reaches_agents_aggregation_and_handoff(self):
        for row in self.f.inspection["inspections"]:
            row["result"]["inspection_status"] = "complete"
        self.f.inspection["inspections"][0]["result"]["scope"]["sequence_ids"] = ["s"]
        unit = self.f.build["builds"][0]["result"]
        unit["scope"]["sequence_ids"] = ["s"]
        unit["readiness"] = [row for row in unit["readiness"] if row["sequence_id"] == "s"]
        request = self.requests[0]
        scope = request.prepared.inspection_scope.model_copy(update={"sequence_ids": ["s"]})
        requests = [replace(request, prepared=replace(request.prepared, inspection_scope=scope)), self.requests[1]]
        run = self.run_workflow("partial-sequences", requests)
        self.assertEqual(run.failures, ())
        self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
        self.assertEqual(run.inspection_result.inspection_status, "partial")
        self.assertEqual({row.sequence_id: row.status for row in run.env_build_result.readiness},
                         {"s": "not_ready", "t": "unknown"})
        self.assertEqual(run.env_build_result.builds[0].result.scope.sequence_ids, ["s"])
        handoff = connect_baseline_environment(self.prepared,
            context_ref=DocumentRef.model_validate(self.f.fixed["context_ref"]),
            env_build_result=run.env_build_result, env_build_ref=run.env_build_ref, read_document=self.read)
        self.assertEqual([row.status for row in handoff.env_build_result.readiness], ["not_ready", "unknown"])

    def test_reworded_scope_and_untouched_inspection_issues_reach_build(self):
        def inspect(**kwargs):
            result = self.inspect(**kwargs)
            result.scope.inspection_scope = "Relevant dependency declarations only"
            result.scope.sequence_ids.reverse()
            result.issues = [EnvInspectionIssue(issue_id="pending-dependency", kind="missing_declaration",
                description="Optional dependency not resolved", impact="Unknown", source_ids=[], requirement_ids=[],
                required_follow_up="Inspect when needed", evidence=[])]
            return result
        stage.agents.inspect_environment.side_effect = inspect
        run = self.run_workflow("incremental-inspection")
        self.assertEqual(run.failures, ())
        self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
        self.assertEqual(run.inspection_result.inspections[0].result.scope.sequence_ids, ["t", "s"])
        self.assertEqual(len(run.inspection_result.inspections[0].result.issues), 1)
        self.assertEqual(run.env_build_result.builds[0].result.issues, [])

    def test_unknown_sequence_reference_is_rejected_before_dispatch(self):
        request = self.requests[0]
        scope = request.prepared.inspection_scope.model_copy(update={"sequence_ids": ["missing"]})
        requests = [replace(request, prepared=replace(request.prepared, inspection_scope=scope))]
        with self.assertRaisesRegex(ValueError, "sequence_ids.*unknown references"):
            self.run_workflow("unknown-sequence", requests)
        stage.agents.inspect_environment.assert_not_called()
        stage.agents.build_environment.assert_not_called()
        self.assertFalse((self.f.root / "unknown-sequence").exists())

    def test_new_build_attempts_keep_environment_identity(self):
        self.run_workflow("first")
        requests = [replace(item, build_id=item.build_id + "-retry", build_input_id=item.build_input_id + "-retry",
                            id_namespace=item.id_namespace + "-retry") for item in self.requests]
        self.run_workflow("retry", requests)
        self.assertEqual(len(self.seen), 4)
        self.assertEqual(self.seen[:2], self.seen[2:])

    def test_explicit_runtime_identity_is_forwarded(self):
        requests = [replace(item, environment_id="assigned-" + item.created.repository.repo_id) for item in self.requests]
        run = self.run_workflow("explicit", requests)
        self.assertEqual(self.seen, [("a", "assigned-a"), ("b", "assigned-b")])
        self.assertEqual(len(run.env_build_result.builds), 2)

    def test_reported_environment_label_does_not_override_assigned_runtime(self):
        self.wrong_identity = True
        run = self.run_workflow("mismatch")
        self.assertEqual(self.seen, [("a", "ws:environment:a"), ("b", "ws:environment:b")])
        self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
        self.assertEqual([row.result.environment.environment_id for row in run.env_build_result.builds],
                         ["wrong-env", "wrong-env"])

    def test_runtime_context_cannot_override_assigned_identity(self):
        requests = [replace(item, runtime_context={"environment_id": "another-env"}) for item in self.requests]
        run = self.run_workflow("override", requests)
        self.assertFalse(self.seen)
        self.assertEqual(len(run.failures), 2)
        self.assertTrue(all("runtime_context.environment_id" in row["error"] for row in run.failures))

    def test_build_result_does_not_trigger_a_second_environment_scan(self):
        for repo in self.workspace.repositories:
            shutil.rmtree(self.f.workspace / repo.repo_path / ".venv")
        run = self.run_workflow("no-probe")
        self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
        self.assertEqual(len(run.env_build_result.builds), 2)
        self.assertFalse(list(run.run_dir.rglob("live_environment_checks.json")))

    def test_nullable_boundary_endpoint_retains_builds_without_falling_back(self):
        calls = []

        def missing_endpoint(workspace, access):
            access.require(workspace, exclusive_workspace=True)
            calls.append(workspace.workspace_id)
            return None

        run = self.run_workflow("missing-endpoint", capture_output_state=missing_endpoint)
        self.assertEqual(calls, [self.workspace.workspace_id])
        self.assertIsNotNone(run.env_build_result.input_state_ref)
        self.assertIsNone(run.env_build_result.output_state_ref)
        self.assertEqual(len(run.env_build_result.builds), 2)
        self.assertFalse(run.failures)

    def test_ready_builds_survive_missing_or_failed_final_checkpoint(self):
        requests = [replace(item, verification_requirements=[dict(requirement_id="runtime",
            kind="runtime", sequence_id=None, requirement_ids=[], allow_not_applicable=False)])
            for item in self.requests]

        def ready_build(**kw):
            repo_id = kw["inspection_result"].scope.repo_id
            value = deepcopy(next(row["result"] for row in self.f.build["builds"]
                                  if row["result"]["scope"]["repo_id"] == repo_id))
            value.update({key: deepcopy(kw["request"][key]) for key in
                          ("input_id", "build_id", "inspection_ref", "workspace", "input_state_ref")})
            value.update(execution_status="completed", execution_log_ref=self.f.save({"returncode": 0}))
            value["environment"]["environment_id"] = kw["runtime_context"]["environment_id"]
            value["checks"] = [dict(check_id="runtime", kind="runtime", sequence_id=None,
                requirement_ids=[], required_for_readiness=True, checked_state_ref=deepcopy(value["output_state_ref"]),
                result=dict(status="pass", scope="Runtime", reason="Recorded execution",
                            evidence=[evidence("runtime")], pending_checks=[]))]
            for row in value["readiness"]:
                row.update(status="ready", check_ids=["runtime"], reason="Recorded runtime check passed")
            result = model("env_build_result", value)
            kw["output_check"](result)
            return result

        stage.agents.build_environment.side_effect = ready_build
        for fail in (False, True):
            with self.subTest(capture_raises=fail):
                def endpoint(workspace, access):
                    if fail:
                        raise OSError("Final manifest unavailable")
                    return None

                run = self.run_workflow("ready-missing-" + str(fail), requests,
                    capture_output_state=endpoint)
                self.assertEqual(run.status, "failed" if fail else "completed")
                self.assertIsNone(run.env_build_result.output_state_ref)
                # A capture failure changes the state handoff independently of
                # the recorded readiness assessments.
                self.assertEqual([row.status for row in run.env_build_result.readiness], ["ready", "ready"])
                self.assertTrue(all(row.status == "ready" for record in run.env_build_result.builds
                                    for row in record.result.readiness))
                self.assertTrue(Path(run.env_build_ref.ref).is_file())
                handoff = connect_baseline_environment(self.prepared,
                    context_ref=DocumentRef.model_validate(self.f.fixed["context_ref"]),
                    env_build_result=run.env_build_result, env_build_ref=run.env_build_ref, read_document=self.read)
                self.assertIsNone(handoff.resume.state_ref)
                self.assertEqual([row.state_ref for row in handoff.resume.repository_resumes],
                                 [row.result.output_state_ref for row in run.env_build_result.builds])

    def test_build_ready_does_not_require_captured_states_or_a_verification_matrix(self):
        for common_check in (False, True):
            with self.subTest(common_check=common_check):
                def build(**kw):
                    value = self.build(**kw).model_dump(mode="json")
                    value.update(execution_status="completed", output_state_ref=None,
                        execution_log_ref=self.f.save({"command": "python -m pip install .", "returncode": 0}),
                        summary="Standard installation completed; stage captures the endpoint after return.")
                    value["checks"] = ([dict(check_id="runtime", kind="runtime", sequence_id=None,
                        requirement_ids=[], required_for_readiness=True, checked_state_ref=None,
                        result=dict(status="pass", scope="Shared runtime", reason="Recorded command succeeded",
                                    evidence=[evidence("runtime")], pending_checks=[]))] if common_check else [])
                    for row in value["readiness"]:
                        row.update(status="ready", check_ids=["runtime"] if common_check else [],
                                   reason="Standard installation completed for this scope.")
                    result = model("env_build_result", value)
                    kw["output_check"](result)
                    return result

                stage.agents.build_environment.side_effect = build
                requests = [replace(item, input_state_ref=None, verification_requirements=(
                    [dict(requirement_id="runtime-" + seq, kind="runtime", sequence_id=seq,
                          requirement_ids=[], allow_not_applicable=False) for seq in item.prepared.inspection_scope.sequence_ids]
                    if common_check else [])) for item in self.requests]
                boundaries = []
                run = self.run_workflow("ready-without-matrix-" + str(common_check), requests,
                    after_agent_call=boundaries.append, capture_output_state=lambda workspace, access: None)
                self.assertEqual(run.status, "completed", run.failures)
                self.assertEqual([row.status for row in run.repository_runs], ["completed", "completed"])
                self.assertTrue(all(row.status == "ready" for record in run.env_build_result.builds
                                    for row in record.result.readiness))
                self.assertTrue(all(record.result.output_state_ref is None for record in run.env_build_result.builds))
                self.assertEqual([row.status for row in run.env_build_result.readiness], ["ready", "ready"])
                self.assertEqual([call.role for call in boundaries], ["inspect_environment", "build_environment"] * 2)

    def test_handoff_uses_reference_semantics_without_copy_equality(self):
        run = self.run_workflow("handoff-reworded")
        saved = run.env_build_result.model_copy(update={"summary": "A separately worded saved report."})
        saved_ref = write_json(run.run_dir / "reworded.json", saved, record_root=run.run_dir)
        handoff = connect_baseline_environment(self.prepared,
            context_ref=DocumentRef.model_validate(self.f.fixed["context_ref"]),
            env_build_result=run.env_build_result, env_build_ref=saved_ref, read_document=self.read)
        self.assertEqual(handoff.env_build_result, run.env_build_result)
        self.assertEqual(handoff.stage_input["env_build_ref"], saved_ref.model_dump(mode="json"))

    def test_no_environment_remains_valid_despite_allocated_id(self):
        inspection = model("env_inspection_result", self.f.inspection["inspections"][0]["result"])
        value = deepcopy(self.f.build["builds"][0]["result"])
        value["environment"] = None
        check = make_build_output_check(inspection, environment_id="assigned-but-not-created")
        check(model("env_build_result", value))


if __name__ == "__main__":
    unittest.main()
