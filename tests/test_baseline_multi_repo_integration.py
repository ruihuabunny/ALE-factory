"""Offline workflow environment -> history -> public baseline agent handoff."""
from typing import Any
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from baseline_multi_repo_fixtures import MultiRepoFixture
from src.agents import env_building_and_baseline_reproduction as agents
from src.contracts.models.env_building_and_baseline_reproduction.env_build import WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionScope
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    ReproductionBudgetSnapshot, ReproductionLoopState,
)
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.stages.env_building_and_baseline_reproduction import (
    connect_baseline_environment, connect_reproduction_history_context,
    make_reproduction_runtime_context,
)
from src.stages.env_building_and_baseline_reproduction.baseline_collection import PreparedBaselineReproductionInput


class BaselineMultiRepoIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.f = MultiRepoFixture(self)

    def handoff(self) -> tuple[dict[str, Any], dict[str, Any]]:
        f = self.f
        _, context, build, _ = f.inputs()
        report = ReproducibilityReport.model_validate_json(f.reader(context.source.report_ref))
        parameters = {key: value for key, value in f.fixed.items() if key not in {"context_ref", "env_build_ref"}}
        prepared = PreparedBaselineReproductionInput(report, context, parameters,
            EnvInspectionScope.model_validate(f.units[0]["scope"]), f.snapshot, {}, ())
        handoff = connect_baseline_environment(prepared,
            context_ref=DocumentRef.model_validate(f.fixed["context_ref"]), env_build_result=build,
            env_build_ref=DocumentRef.model_validate(f.fixed["env_build_ref"]), read_document=f.reader)
        history = connect_reproduction_history_context(stage_input=handoff.stage_input,
            stage_input_ref=DocumentRef.model_validate(f.save(handoff.stage_input)), reproduction_context=context,
            env_build_result=handoff.env_build_result,
            history_index_ref=DocumentRef.model_validate(f.history["history_index_ref"]), read_document=f.reader,
            resume=handoff.resume, budget=ReproductionBudgetSnapshot.model_validate(f.history["budget"]),
            loop=ReproductionLoopState.model_validate(f.history["loop"]))
        runtime = make_reproduction_runtime_context(handoff.env_build_result, history.resume,
                                                    reproduction_context=context)
        return dict(stage_input=handoff.stage_input, reproduction_context=context,
                    env_build_result=handoff.env_build_result, history_context=history), runtime

    def test_saved_workflow_handoff_keeps_both_repo_states(self):
        arguments, runtime = self.handoff()
        self.assertIsInstance(arguments["env_build_result"], WorkflowEnvBuildResult)
        self.assertEqual(arguments["stage_input"]["env_build_ref"], self.f.fixed["env_build_ref"])
        resume = arguments["history_context"].resume
        self.assertEqual([row.repository.repo_id for row in resume.repository_resumes], ["a", "b"])
        self.assertEqual(resume.workspace.workspace_id, "ws")
        self.assertEqual(len(runtime["repository_runtime"]), 2)

    def test_all_worker_adapters_use_workflow_and_selected_write_roots(self):
        arguments, runtime = self.handoff()
        calls, callbacks = [], []
        for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
            for sequence in ("s", "t"):
                def run(**kwargs):
                    calls.append(kwargs)
                    kwargs["output_validator"](json.dumps(self.f.attempt(sequence)))
                    return self.f.root / "unused.json"
                with self.subTest(action=action, sequence=sequence), patch.object(agents, "run_codex", side_effect=run):
                    result = getattr(agents, action)(**arguments, request=self.f.request(sequence, action=action),
                        runtime_context=runtime, workspace=self.f.workspace,
                        run_dir=self.f.root / f"logs-{action}-{sequence}", timeout_s=1,
                        read_document=self.f.reader, output_check=callbacks.append)
                    self.assertEqual(len(result.repository_states), 2)
                    self.assertEqual(calls[-1]["sandbox"], "workspace-write")
                    access = json.loads(calls[-1]["prompt"].split("### adapter_execution_context\n\n```json\n", 1)[1].split("\n```", 1)[0])
                    selected = self.f.repositories if sequence == "s" else self.f.repositories[:1]
                    expected = [str(self.f.workspace / repo["repo_path"]) for repo in selected]
                    self.assertEqual(access["writable_roots"], expected)
                    self.assertIn("source-b", calls[-1]["prompt"])
        self.assertEqual(len(callbacks), 8)

    def test_missing_secondary_build_is_retained_and_repair_can_run(self):
        f = self.f
        f.build["builds"] = f.build["builds"][:1]
        f.build["readiness"][0].update(repository_build_ids=[f.units[0]["build_id"]],
                                      missing_repositories=[f.repositories[1]])
        f.fixed["env_build_ref"] = f.save(f.build)
        f.history["env_build_ref"] = f.fixed["env_build_ref"]
        arguments, runtime = self.handoff()
        row = arguments["history_context"].resume.repository_resumes[1]
        self.assertIsNone(row.state_ref)
        self.assertIsNone(row.environment)
        self.assertTrue(row.pending_checks)
        self.assertEqual(runtime["repository_runtime"][1]["workspace_root"], str(f.workspace))
        output = f.attempt()
        output["repository_states"][1].update(environment=None, input_state_ref=None, output_state_ref=None,
            capture_gaps=list(row.pending_checks))
        def run(**kwargs):
            self.assertFalse(kwargs.get("writable_roots"))
            kwargs["output_validator"](json.dumps(output))
            return f.root / "unused.json"
        with patch.object(agents, "run_codex", side_effect=run):
            agents.repair_sequence(**arguments, request=f.request(action="repair_sequence"),
                runtime_context=runtime, workspace=f.workspace, run_dir=f.root / "repair-logs",
                timeout_s=1, read_document=f.reader)

    def test_router_receives_complete_workflow_read_only(self):
        arguments, runtime = self.handoff()
        reference = self.f.save(arguments["history_context"].model_dump(mode="json"))
        decision = dict(schema_version="0.3", stage_input_id=self.f.fixed["stage_input_id"],
            reproduction_id=self.f.fixed["reproduction_id"], request_id="routing",
            context_ref=self.f.fixed["context_ref"], history_context_ref=reference,
            action="stop", sequence_ids=[], milestone_refs=[], work_ids=[], instructions=[],
            expected_progress=None, reason="Fixture runtime needs reconciliation", stop_reason="reconcile")
        def run(**kwargs):
            self.assertEqual(kwargs["sandbox"], "read-only")
            self.assertFalse(kwargs.get("writable_roots"))
            kwargs["output_validator"](json.dumps(decision))
            return self.f.root / "unused.json"
        with patch.object(agents, "run_codex", side_effect=run):
            result = agents.route_baseline_reproduction(**arguments,
                request=dict(request_id="routing", history_context_ref=reference, allowed_actions=["stop"]),
                runtime_context=runtime, workspace=self.f.workspace, run_dir=self.f.root / "router-logs",
                timeout_s=1, read_document=self.f.reader)
        self.assertEqual(result.action, "stop")

    def final_result(self):
        f = self.f
        first = f.attempt()
        result = {key: deepcopy(first[key]) for key in ("reproduction_id", "context_ref", "env_build_ref",
            "workspace", "input_state_ref", "output_state_ref", "repository_states",
            "execution_status", "stop_reason", "execution_log_ref", "artifacts", "criterion_evaluations",
            "checkers", "changes", "issues", "summary")}
        result.update(schema_version="0.3", input_id=f.fixed["stage_input_id"],
            attempt_index_ref=f.history["history_index_ref"], source_attempt_refs=[], milestone_executions=[],
            sequences=[], provenance=[], plan_completion=None)
        for i, seq in enumerate(("s", "t")):
            candidate = f.attempt(seq)
            execution = candidate["milestone_executions"][0]
            execution["execution_id"] = "execution-" + seq
            sequence = candidate["sequences"][0]
            sequence["selected_execution_ids"] = [execution["execution_id"]]
            for assessment in ("reproduction", "completion"):
                sequence[assessment]["unmet_requirements"] = sequence[assessment].pop("pending_checks")
            result["milestone_executions"].append(execution)
            result["sequences"].append(sequence)
            for field in ("milestone_executions", "sequences"):
                result["provenance"].append(dict(result_pointer=f"/{field}/{i}", sources=[dict(
                    document_ref=f.fixed["context_ref"], pointer=f"/sequences/{i}")],
                    transformation="Explicit not-run record from the fixed scope"))
        return result

    def test_finaliser_keeps_complete_repo_terminal_facts_read_only(self):
        arguments, runtime = self.handoff()
        output = self.final_result()
        request = {key: deepcopy(output[key]) for key in ("attempt_index_ref", "workspace", "input_state_ref",
            "output_state_ref", "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request["instructions"] = ["Retain all required repositories and uncompleted scopes."]
        request["record_catalog_ref"] = self.f.save({})
        request["history_context_ref"] = self.f.save(self.f.history)
        def run(**kwargs):
            self.assertEqual(kwargs["sandbox"], "read-only")
            self.assertFalse(kwargs.get("writable_roots"))
            kwargs["output_validator"](json.dumps(output))
            return self.f.root / "unused.json"
        with patch.object(agents, "run_codex", side_effect=run):
            result = agents.finalise_baseline_reproduction(**arguments, attempt_records=[], record_catalog={},
                request=request, runtime_context=runtime, workspace=self.f.workspace,
                run_dir=self.f.root / "finaliser-logs", timeout_s=1, read_document=self.f.reader)
        self.assertEqual(len(result.repository_states), 2)
        self.assertTrue(all(row.reproduction.status == "unknown" for row in result.sequences))


if __name__ == "__main__":
    unittest.main()
