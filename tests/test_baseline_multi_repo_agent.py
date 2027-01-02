"""Offline 0.3 adapter tests. Real validation, synthetic outputs, no model calls.

Run: python -m unittest discover -s tests -p test_baseline_multi_repo_agent.py -v
The subprocess test uses a local CLI stub, never Codex or external services.
"""
from typing import Any
from copy import deepcopy
import json
import re
import sys
import unittest
from unittest.mock import patch

from src.agents import env_building_and_baseline_reproduction as agent
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS
from src.runtime.codex_runner import run_codex
from workflow_workspace_fixtures import WorkflowFixture, model, evidence


def section(prompt, name):
    return json.loads(prompt.split(f"### {name}\n\n```json\n", 1)[1].split("\n```", 1)[0])


class MultiRepoAgentTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)
        self.readonly = self.f.root / "readonly"
        self.readonly.mkdir()

    def invoke(self, fn, output, **kwargs):
        calls = []
        def fake_run(**call):
            calls.append(call)
            call["output_validator"](json.dumps(output))
            return self.f.root / "not-created.json"  # No second read/check after callback.
        with patch.object(agent, "run_codex", side_effect=fake_run) as run:
            result = fn(**kwargs)
            run.assert_called_once()
        return result, calls[0]

    def common(self) -> dict[str, Any]:
        return dict(runtime_context=self.f.runtime(), workspace=self.f.workspace,
                    run_dir=self.f.root / "logs", timeout_s=7)

    def baseline(self) -> dict[str, Any]:
        fixed, context, build, history = self.f.inputs()
        return dict(stage_input=fixed, reproduction_context=context,
                    env_build_result=build, history_context=history, **self.common())

    def worker(self, action="reproduce_sequence", seq="s", **updates) -> dict[str, Any]:
        request = self.f.request(seq)
        request["action"] = action
        if action.endswith("milestone"):
            request["milestone_refs"] = [dict(sequence_id=seq, milestone_id="m")]
        options = dict(**self.baseline(), request=request)
        options.update(updates)
        return options

    def test_custom_worker_prompt_keeps_policy_and_legacy_license_record(self):
        custom = self.f.root / "custom-worker.md"
        custom.write_text("Execute the fixed supplied plan.", encoding="utf-8")
        legacy = "license_gate=review; c_license: 缺项或仍为 review 不通过。"
        for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
            with self.subTest(action=action):
                options = self.worker(action, prompt_path=custom)
                options["request"]["instructions"].append(legacy)
                before = deepcopy(options["request"])
                _, call = self.invoke(getattr(agent, action), self.f.attempt(), **options)
                self.assertIn("license-review-pass-v1", call["prompt"])
                self.assertIn(legacy, call["prompt"])
                self.assertEqual(options["request"], before)
                self.assertEqual(call["sandbox"], "workspace-write")

    def unbound_runtime(self, repos) -> dict[str, Any]:
        return dict(snapshot_root=repos[0]["snapshot_ref"], repository_runtime=[dict(
            repository=deepcopy(repo), workspace_id=None, workspace_root=None,
            snapshot_root=repo["snapshot_ref"]) for repo in repos])

    def build_call(self, index=1):
        unit = deepcopy(self.f.build["builds"][index]["result"])
        request = {key: deepcopy(unit[key]) for key in
                   ("input_id", "build_id", "inspection_ref", "workspace", "input_state_ref")}
        request["id_namespace"] = "build-call"
        options = dict(inspection_result=model("env_inspection_result", self.f.inspection["inspections"][index]["result"]),
                       request=request, **self.common())
        return unit, options

    def final_call(self, records):
        terminal = self.f.attempt()
        terminal["input_state_ref"] = deepcopy(self.f.initial)
        for row in terminal["repository_states"]:
            row["input_state_ref"] = self.f.selector(row["repository"], self.f.initial)
        request = {key: deepcopy(terminal[key]) for key in ("workspace", "input_state_ref", "output_state_ref",
                   "repository_states", "execution_status", "stop_reason", "execution_log_ref")}
        request.update(attempt_index_ref=self.f.history["history_index_ref"], instructions=["Summarise actual gaps"],
                       record_catalog_ref=self.f.save({}), history_context_ref=self.f.save(self.f.history))
        final = {key: deepcopy(value) for key, value in terminal.items()
                 if key not in {"stage_input_id", "attempt_id", "attempt_index", "plan_progress"}}
        final.update(input_id=self.f.fixed["stage_input_id"], attempt_index_ref=request["attempt_index_ref"],
                     source_attempt_refs=[], milestone_executions=[], sequences=[], provenance=[], plan_completion=None)
        for index, seq in enumerate(self.f.fixed["sequence_ids"]):
            attempt = self.f.attempt(seq)
            execution = attempt["milestone_executions"][0]
            execution["execution_id"] = "final-" + seq
            summary = attempt["sequences"][0]
            summary["selected_execution_ids"] = [execution["execution_id"]]
            for field in ("reproduction", "completion"):
                summary[field]["unmet_requirements"] = summary[field].pop("pending_checks")
            final["milestone_executions"].append(execution)
            final["sequences"].append(summary)
            for field in ("milestone_executions", "sequences"):
                final["provenance"].append(dict(result_pointer=f"/{field}/{index}",
                    sources=[dict(document_ref=self.f.fixed["context_ref"], pointer=f"/sequences/{index}")],
                    transformation="Explicit not-run coverage from the fixed plan and terminal gaps"))
        return final, dict(**self.baseline(), request=request, attempt_records=records, record_catalog={})

    def test_inspection_binds_full_scope_and_only_its_readonly_snapshot(self):
        raw = deepcopy(self.f.inspection["inspections"][1]["result"])
        request = dict(input_id=raw["input_id"], scope=raw["scope"], id_namespace="inspect")
        options: dict[str, Any] = dict(request=request, runtime_context=self.unbound_runtime([self.f.repos[1]]),
                       workspace=self.readonly, run_dir=self.f.root / "logs", timeout_s=7)
        result, call = self.invoke(agent.inspect_environment, raw, **options)
        self.assertEqual(result.scope.repo_id, "b")
        self.assertEqual(result.scope.workflow.paper_ids, ["p1", "p2"])
        access = section(call["prompt"], "adapter_execution_context")
        self.assertEqual(access["repository_bindings"], [{"repository": self.f.repos[1]}])
        self.assertIsNone(access["workspace_binding"])
        self.assertEqual(access["writable_roots"], [])
        self.assertEqual(call["sandbox"], "read-only")
        self.assertEqual(call["reasoning_effort"], "high")
        self.assertIn("不因本次只读调用创建 Git checkpoint 或重新采集状态", call["prompt"])
        self.assertNotIn("## Git 采集与本轮交接", call["prompt"])
        options["runtime_context"] = self.unbound_runtime([self.f.repos[0]])
        with patch.object(agent, "run_codex") as run, self.assertRaises(ValueError):
            agent.inspect_environment(**options)
        run.assert_not_called()

    def test_environment_prompts_project_only_the_plan_and_keep_full_inspection(self):
        build, options = self.build_call()
        inspection = options["inspection_result"].model_dump(mode="json")
        context = self.f.context
        context["sequences"][0]["protocol_refs"] = ["mpi"]
        context["protocols"] = [dict(
            protocol_id="mpi", description="MPI solver", input_artifact_refs=[], parameters=[], assumptions=[],
            procedure=["Full scientific procedure"], evaluation_method="Compare solution", randomness_controls=[],
            execution_requirements=[dict(requirement_id="auth", kind="network", phase="experiment",
                description="Online licence renewal", necessity="required", evidence=[evidence("network")])],
            material_requirements=[dict(material_id="mpi", kind="package", name="mpi4py",
                version_requirement=">=3.1", required_phases=["setup", "experiment"], acquisition_method="pip",
                missing_information=["Check MPI ABI"], evidence=[evidence("mpi")])],
            resource_estimates=[], schedule_assumptions=None, pending_issue_refs=[], evidence_refs=[])]
        before = deepcopy(context)
        request = dict(input_id=inspection["input_id"], scope=inspection["scope"], id_namespace="inspect",
                       reproduction_context=context, fixed_parameters={"sequence_ids": ["s"]})
        _, call = self.invoke(agent.inspect_environment, inspection, request=request,
            runtime_context=self.unbound_runtime([self.f.repos[1]]), workspace=self.readonly,
            run_dir=self.f.root / "inspection", timeout_s=7)
        rendered = section(call["prompt"], "inspection_request")
        view = rendered["reproduction_context"]
        self.assertEqual(rendered, dict(request, reproduction_context=view))
        self.assertEqual(view["sequence_repository_bindings"][0], dict(sequence_id="s", repo_ids=["a", "b", "helper"]))
        self.assertEqual(view["sequences"][0]["protocol_refs"], ["mpi"])
        self.assertNotIn("operation", view["sequences"][0]["milestones"][0])
        self.assertFalse({"source", "oracles", "acceptance_criteria", "reference_evidence"} & view.keys())
        protocol = view["protocols"][0]
        self.assertNotIn("procedure", protocol)
        self.assertEqual(protocol["execution_requirements"], [dict(kind="network", phase="experiment",
            description="Online licence renewal", necessity="required")])
        self.assertEqual(protocol["material_requirements"], [dict(kind="package", name="mpi4py",
            version_requirement=">=3.1", required_phases=["setup", "experiment"], acquisition_method="pip",
            availability="unknown", missing_information=["Check MPI ABI"])])
        verification = dict(requirement_id="imports", kind="dependency", sequence_id="s",
                            requirement_ids=[], allow_not_applicable=False)
        options["request"].update(reproduction_context=context, context_ref=self.f.save(context),
                                  verification_requirements=[verification])
        _, call = self.invoke(agent.build_environment, build, **options)
        self.assertEqual(section(call["prompt"], "build_request"), dict(options["request"], reproduction_context=view))
        self.assertEqual(section(call["prompt"], "EnvInspectionResult"), inspection)
        self.assertEqual(context, before)

    def test_build_keeps_complete_workspace_and_selects_only_scope_repo(self):
        raw, options = self.build_call()
        result, call = self.invoke(agent.build_environment, raw, **options)
        access = section(call["prompt"], "adapter_execution_context")
        self.assertEqual(access["workspace_binding"], self.f.ws)
        self.assertEqual(access["repository_bindings"], [{"repository": repo} for repo in self.f.repos])
        self.assertEqual(access["selected_repositories"], [self.f.repos[1]])
        self.assertEqual(access["writable_roots"], [str(self.f.workspace / "repos/b")])
        assert result.input_state_ref is not None
        assert result.environment is not None
        self.assertEqual(result.input_state_ref.repo_id, "b")
        self.assertEqual(result.environment.environment_ref, "repos/b/.venv")
        self.assertEqual(call["reasoning_effort"], "xhigh")
        self.assertNotIn("writable_roots", call)

    def test_build_without_workspace_is_readonly_and_preserves_the_gap(self):
        raw, options = self.build_call()
        raw.update(workspace=None, input_state_ref=None, output_state_ref=None, environment=None)
        options["request"].update(workspace=None, input_state_ref=None)
        options.update(workspace=self.readonly, runtime_context=self.unbound_runtime([self.f.repos[1]]))
        result, call = self.invoke(agent.build_environment, raw, **options)
        self.assertIsNone(result.workspace)
        self.assertIsNone(result.environment)
        self.assertEqual(call["sandbox"], "read-only")
        self.assertEqual(section(call["prompt"], "adapter_execution_context")["writable_roots"], [])

    def test_build_rejects_whole_state_in_place_of_repo_selector(self):
        _, options = self.build_call()
        options["request"]["input_state_ref"] = self.f.initial
        with patch.object(agent, "run_codex") as run, self.assertRaises(ValueError):
            agent.build_environment(**options)
        run.assert_not_called()

    def test_all_four_workers_keep_full_repo_and_paper_bindings(self):
        for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
            with self.subTest(action=action):
                options = self.worker(action)
                before = deepcopy(options["runtime_context"])
                result, call = self.invoke(getattr(agent, action), self.f.attempt(), **options)
                access = section(call["prompt"], "adapter_execution_context")
                self.assertEqual(access["selected_repositories"], self.f.repos)
                self.assertEqual(access["repository_bindings"], [{"repository": repo} for repo in self.f.repos])
                self.assertEqual([r.environment.repo_id for r in result.repository_states], ["a", "b", "helper"])
                self.assertEqual(result.repository_states[0].repository.paper_ids, ["p1", "p2"])
                self.assertEqual(result.repository_states[2].repository.paper_ids, [])
                self.assertEqual(call["workspace"], self.f.workspace)
                self.assertEqual(call["reasoning_effort"], "xhigh" if action.endswith("milestone") else "max")
                self.assertEqual(call["model"], "gpt-6-sol")
                self.assertEqual(options["runtime_context"], before)
                self.assertEqual(call["prompt"].count(agent.git_capture_handoff_prompt()), 1)
                self.assertNotIn("每次 agent 函数返回", call["prompt"])
                self.assertNotIn("environment", result.model_dump())
                self.assertTrue(all("workspace" not in row.model_dump() for row in result.repository_states))

    def test_selected_sequences_deduplicate_shared_repo_without_losing_catalog(self):
        raw = self.f.attempt()
        other = self.f.attempt("t")
        other["milestone_executions"][0]["execution_id"] = "execution-t"
        other["sequences"][0]["selected_execution_ids"] = ["execution-t"]
        raw["milestone_executions"] += other["milestone_executions"]
        raw["sequences"] += other["sequences"]
        options = self.worker()
        options["request"]["sequence_ids"] = ["t", "s"]
        _, call = self.invoke(agent.reproduce_sequence, raw, **options)
        self.assertEqual(section(call["prompt"], "adapter_execution_context")["selected_repositories"], self.f.repos)

    def test_subset_selection_and_explicit_shared_write_paths_reach_prompt(self):
        _, call = self.invoke(agent.reproduce_sequence, self.f.attempt("t"),
            **self.worker(seq="t", shared_writable_paths=("shared/outputs",)))
        access = section(call["prompt"], "adapter_execution_context")
        self.assertEqual(access["selected_repositories"], [self.f.repos[0]])
        self.assertEqual(access["writable_roots"], [str(self.f.workspace / path) for path in ("repos/a", "shared/outputs")])
        rows = section(call["prompt"], "runtime_context")["repository_runtime"]
        self.assertEqual({row["workspace_root"] for row in rows}, {str(self.f.workspace)})
        self.assertEqual([row["default_python_argv_prefix"] for row in rows],
                         [[str(self.f.workspace / repo["repo_path"] / ".venv/bin/python")] for repo in self.f.repos])
        self.assertNotIn("writable_roots", call)

    def test_shared_write_argument_cannot_select_other_repo_or_parent(self):
        for paths in (("repos/b",), ("repos",), ("../outside",)):
            with self.subTest(paths=paths), patch.object(agent, "run_codex") as run, self.assertRaises(ValueError):
                agent.reproduce_sequence(**self.worker(seq="t", shared_writable_paths=paths))
            run.assert_not_called()

    def test_missing_runtime_repo_and_prose_write_grants_are_rejected_before_call(self):
        for mutate in (lambda r: r["repository_runtime"].pop(),
                       lambda r: r.update(writable_roots=[str(self.f.workspace)]),
                       lambda r: r["repository_runtime"][1].update(workspace_root=str(self.readonly))):
            runtime = self.f.runtime()
            mutate(runtime)
            with self.subTest(mutate=mutate), patch.object(agent, "run_codex") as run, self.assertRaises(ValueError):
                agent.reproduce_sequence(**self.worker(runtime_context=runtime))
            run.assert_not_called()

    def test_missing_repo_directory_stays_visible_without_granting_it_writes(self):
        (self.f.workspace / "repos/b").rmdir()
        self.f.build["builds"][1]["result"]["environment"] = None
        self.f.history["resume"]["repository_resumes"][1].update(
            environment=None, pending_checks=["Repo unavailable"])
        raw = self.f.attempt("t")
        raw["repository_states"][1].update(environment=None, capture_gaps=["Repo unavailable"])
        result, call = self.invoke(agent.reproduce_sequence, raw, **self.worker(seq="t"))
        rows = section(call["prompt"], "runtime_context")["repository_runtime"]
        self.assertFalse(rows[1]["repository_available"])
        self.assertEqual(len(result.repository_states), 3)
        self.assertEqual(result.repository_states[1].capture_gaps, ["Repo unavailable"])
        self.assertEqual(section(call["prompt"], "adapter_execution_context")["writable_roots"], [str(self.f.workspace / "repos/a")])

    def test_single_repo_atomic_build_uses_same_full_identity_and_state_shape(self):
        self.f = WorkflowFixture(self, count=1)
        unit = self.f.build["builds"][0]["result"]
        self.f.fixed["env_build_ref"] = self.f.save(unit)
        self.f.history["env_build_ref"] = self.f.fixed["env_build_ref"]
        self.f.history["stage_input_ref"] = self.f.save(self.f.fixed)
        options = self.worker(env_build_result=model("env_build_result", unit), read_document=self.f.reader)
        result, call = self.invoke(agent.reproduce_sequence, self.f.attempt(), **options)
        self.assertEqual(section(call["prompt"], "adapter_execution_context")["selected_repositories"], self.f.repos)
        self.assertEqual(section(call["prompt"], "initial_EnvBuildResult")["scope"]["repo_id"], "a")
        self.assertEqual(len(result.repository_states), 1)

    def test_worker_resumes_actual_whole_state_after_multiple_attempts(self):
        self.f.retain(self.f.attempt(after=self.f.state("first", git_changes={"a": dict(head_commit_sha="d" * 40)})))
        self.f.retain(self.f.attempt(after=self.f.state("second", git_changes={"b": dict(head_commit_sha="e" * 40)})))
        result, call = self.invoke(agent.reproduce_sequence, self.f.attempt(), **self.worker(read_document=self.f.reader))
        self.assertEqual(result.attempt_index, 3)
        assert result.input_state_ref is not None
        self.assertEqual(result.input_state_ref.state_id, "second")
        history = section(call["prompt"], "BaselineReproductionHistoryContext")
        self.assertEqual([item["attempt_index"] for item in history["history"]], [1])
        self.assertEqual(history["latest"]["attempt_index"], 2)
        self.assertEqual({row["state_ref"]["workspace_state_ref"]["state_id"] for row in history["resume"]["repository_resumes"]}, {"second"})

    def test_unavailable_workspace_returns_readonly_blocked_candidate_with_full_gaps(self):
        raw = self.f.attempt("t")
        raw.update(workspace=None, input_state_ref=None, output_state_ref=None)
        for row in raw["repository_states"]:
            row.update(input_state_ref=None, output_state_ref=None, environment=None, capture_gaps=["Workspace unavailable"])
        self.f.build.update(workspace=None, input_state_ref=None, output_state_ref=None)
        for record in self.f.build["builds"]:
            record["result"].update(workspace=None, input_state_ref=None, output_state_ref=None, environment=None)
            record["build_ref"] = self.f.save(record["result"])
        self.f.fixed["env_build_ref"] = self.f.save(self.f.build)
        self.f.history.update(env_build_ref=self.f.fixed["env_build_ref"], stage_input_ref=self.f.save(self.f.fixed))
        raw["env_build_ref"] = self.f.fixed["env_build_ref"]
        self.f.history["resume"].update(workspace=None, state_ref=None, source_state_refs=[], pending_checks=["Workspace unavailable"])
        for row in self.f.history["resume"]["repository_resumes"]:
            row.update(state_ref=None, source_state_refs=[], environment=None, pending_checks=["Workspace unavailable"])
        result, call = self.invoke(agent.reproduce_sequence, raw, **self.worker(seq="t", workspace=self.readonly,
            runtime_context=self.unbound_runtime(self.f.repos), read_document=self.f.reader, workspaces={}))
        self.assertEqual(call["sandbox"], "read-only")
        self.assertIsNone(result.workspace)
        self.assertTrue(all(row.capture_gaps for row in result.repository_states))
        self.assertEqual(section(call["prompt"], "adapter_execution_context")["writable_roots"], [])

    def test_material_checks_resolve_references_without_signature_equality(self):
        workspaces = {"ws": model("workspace_ref", self.f.ws)}
        good = self.f.state("after-a", git_changes={"a": dict(head_commit_sha="d" * 40)})
        calls = []
        self.invoke(agent.reproduce_sequence, self.f.attempt("t", after=good),
            **self.worker(seq="t", read_document=self.f.reader, workspaces=workspaces, output_check=calls.append))
        self.assertEqual(len(calls), 1)
        later = self.f.state("after-b", git_changes={"b": dict(head_commit_sha="e" * 40)})
        self.invoke(agent.reproduce_sequence, self.f.attempt("t", after=later),
            **self.worker(seq="t", read_document=self.f.reader, workspaces=workspaces, output_check=calls.append))
        self.assertEqual(len(calls), 2)

    def test_registry_requires_reader_and_invalid_context_structure_prevents_dispatch(self):
        with patch.object(agent, "run_codex") as run, self.assertRaisesRegex(ValueError, "both read_document"):
            agent.reproduce_sequence(**self.worker(workspaces={"ws": model("workspace_ref", self.f.ws)}))
        run.assert_not_called()
        self.f.documents[self.f.fixed["context_ref"]["ref"]] = b"{}"
        with patch.object(agent, "run_codex") as run, self.assertRaisesRegex(ValueError, "ReproductionContext"):
            agent.reproduce_sequence(**self.worker(read_document=self.f.reader))
        run.assert_not_called()

    def test_cross_repo_artifact_binding_keeps_origin_and_destination(self):
        raw = self.f.attempt()
        artifact = dict(instance_id="artifact", artifact_id=None, content_kind="file", content_ref=self.f.save(b"output"),
            repository_ids=["a"], captured_state_ref=raw["output_state_ref"], source_record_ref=None, description="Origin a")
        raw["artifacts"] = [artifact]
        record = self.f.retain(raw)
        destination = self.f.state("destination", extras={"repos/b/input": b"output"})
        self.f.history["resume"] = self.f.resume(destination)
        self.f.history["resume"]["preparation_log_ref"] = self.f.save({"operation": "copy a to b"})
        self.f.history["artifact_bindings"] = [dict(binding_id="binding", source_record_ref=dict(document_ref=record["result_ref"], pointer="/artifacts/0"),
            artifact=deepcopy(artifact), repository_ids=["b"], availability="present", workspace_paths=["repos/b/input"],
            checked_state_ref=destination, evidence=[evidence("placed")], usage_note="Verify applicability separately")]
        _, call = self.invoke(agent.reproduce_sequence, self.f.attempt(), **self.worker(read_document=self.f.reader))
        binding = section(call["prompt"], "BaselineReproductionHistoryContext")["artifact_bindings"][0]
        self.assertEqual(binding["artifact"]["repository_ids"], ["a"])
        self.assertEqual(binding["repository_ids"], ["b"])
        self.assertEqual(binding["workspace_paths"], ["repos/b/input"])

    def test_router_remains_readonly_with_complete_catalog(self):
        ref = self.f.save(self.f.history)
        request = dict(request_id="route", history_context_ref=ref, allowed_actions=["stop"])
        raw = dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction", request_id="route",
            context_ref=self.f.fixed["context_ref"], history_context_ref=ref, action="stop", sequence_ids=[], milestone_refs=[],
            work_ids=[], instructions=[], expected_progress=None, reason="Input gaps", stop_reason="blocked")
        result, call = self.invoke(agent.route_baseline_reproduction, raw, **self.baseline(), request=request, read_document=self.f.reader)
        self.assertEqual(result.action, "stop")
        self.assertEqual(call["sandbox"], "read-only")
        self.assertEqual(call["reasoning_effort"], "high")
        access = section(call["prompt"], "router_execution_context")
        self.assertEqual(access["writable_roots"], [])
        self.assertEqual(len(access["repository_bindings"]), 3)
        self.assertNotIn("authorizations", section(call["prompt"], "routing_request"))
        self.assertNotIn("### adapter_execution_context\n", call["prompt"])
        self.assertNotIn("### runtime_context\n", call["prompt"])
        self.assertIn("不因本次只读调用创建 Git checkpoint 或重新采集状态", call["prompt"])
        self.assertNotIn("## Git 采集与本轮交接", call["prompt"])

    def test_router_omits_large_file_maps_but_keeps_decision_context(self):
        self.f.retain(self.f.attempt())
        options = self.baseline()
        runtime = options["runtime_context"]
        runtime["git_checkpoints"] = dict(
            input_commits={"a": "a" * 40},
            operation_feedback=dict(requests=[{"operation": "commit", "repo_id": "a"}],
                                    results=[{"status": "failed", "error": "capture unavailable"}]),
            operation_history=[{"attempt_id": "older", "operations": []}],
            pending_operations=[{"attempt_id": "older", "request_index": 0}],
        )
        runtime["capture_recovery_feedback"] = {"error": "capture unavailable"}
        runtime["explicit_resume"] = dict(requested_by="caller", mode="explicit_continuation",
            inherited_attempt_count=1, additional_attempt_limit=2, first_new_attempt_index=2,
            routing_policy="Use the current allocation; historical stop does not close this continuation.")
        runtime["material_copies"] = [dict(
            source={"ref": "/original/" + str(i) + "/" + "x" * 400, "sha256": "a" * 64},
            stored={"ref": "/retained/" + str(i) + "/" + "y" * 400, "sha256": "b" * 64},
        ) for i in range(1200)]
        runtime["sandbox_execution"] = dict(backend="sbx", mounts=[],
            documents=[dict(**row["source"], guest_path=row["stored"]["ref"])
                       for row in runtime["material_copies"]],
            document_diagnostics=[dict(ref="/missing/" + str(i) + "/" + "z" * 800,
                reason="Input expansion byte limit reached; reference was not materialized.")
                for i in range(1200)])
        before = deepcopy(runtime)
        self.assertGreater(len(json.dumps(runtime)), 1048576)
        ref = self.f.save(self.f.history)
        request = dict(request_id="route", history_context_ref=ref, allowed_actions=["stop"])
        raw = dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction", request_id="route",
            context_ref=self.f.fixed["context_ref"], history_context_ref=ref, action="stop", sequence_ids=[], milestone_refs=[],
            work_ids=[], instructions=[], expected_progress=None, reason="Input gaps", stop_reason="blocked")
        _, call = self.invoke(agent.route_baseline_reproduction, raw, **options, request=request)
        view = section(call["prompt"], "router_runtime_context")
        self.assertEqual(view["explicit_resume"], before["explicit_resume"])
        self.assertNotIn("material_copies", view)
        self.assertNotIn("documents", view["sandbox_execution"])
        self.assertEqual(view["git_checkpoints"], before["git_checkpoints"])
        self.assertEqual(view["capture_recovery_feedback"], before["capture_recovery_feedback"])
        self.assertNotIn("document_diagnostics", view["sandbox_execution"])
        self.assertNotIn("Input expansion byte limit reached", call["prompt"])
        history = section(call["prompt"], "BaselineReproductionHistoryContext")
        self.assertNotIn("latest_result", history)
        self.assertNotIn("history_results", history)
        self.assertEqual(history["latest"]["summary"], self.f.history["latest_result"]["summary"])
        for key in ("resume", "budget", "loop", "artifact_bindings", "repair_targets"):
            self.assertEqual(history[key], options["history_context"].model_dump(mode="json")[key])
        self.assertEqual(runtime, before)
        self.assertLess(len(call["prompt"]), 1048576)

        # Workers still need the same original file maps to read saved materials.
        _, worker_call = self.invoke(agent.reproduce_sequence, self.f.attempt(),
                                     **self.worker(runtime_context=runtime))
        worker_view = section(worker_call["prompt"], "runtime_context")
        self.assertEqual(worker_view["material_copies"], before["material_copies"])
        self.assertEqual(worker_view["sandbox_execution"], before["sandbox_execution"])
        self.assertEqual(runtime, before)

    def test_router_and_worker_reuse_all_summaries_without_result_bodies(self):
        for label in ("Earlier worker summary", "Latest worker summary"):
            result = self.f.attempt()
            result["summary"] = label
            result["milestone_executions"][0]["summary"] = "DETAILED_RESULT_ONLY" * 60000
            self.f.retain(result)
        original = deepcopy(self.f.history)
        for inline_older in (True, False):
            with self.subTest(inline_older=inline_older):
                self.f.history = deepcopy(original)
                if not inline_older:
                    self.f.history["history_results"] = {}
                options = self.baseline()
                before = options["history_context"].model_dump(mode="json")
                ref = self.f.save(self.f.history)
                request = dict(request_id="route", history_context_ref=ref, allowed_actions=["stop"])
                raw = dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction",
                    request_id="route", context_ref=self.f.fixed["context_ref"], history_context_ref=ref,
                    action="stop", sequence_ids=[], milestone_refs=[], work_ids=[], instructions=[],
                    expected_progress=None, reason="Input gaps", stop_reason="blocked")
                _, call = self.invoke(agent.route_baseline_reproduction, raw, **options,
                                      request=request, read_document=self.f.reader)
                history = section(call["prompt"], "BaselineReproductionHistoryContext")
                self.assertEqual(history["latest"]["summary"], "Latest worker summary")
                self.assertEqual(history["history"][0]["summary"], "Earlier worker summary")
                self.assertEqual(history["history"][0]["result_ref"], original["history"][0]["result_ref"])
                self.assertNotIn("latest_result", history)
                self.assertNotIn("history_results", history)
                self.assertNotIn("DETAILED_RESULT_ONLY", call["prompt"])
                self.assertLess(len(call["prompt"]), 200000)
                self.assertEqual(options["history_context"].model_dump(mode="json"), before)
                worker = self.worker(read_document=self.f.reader)
                _, call = self.invoke(agent.reproduce_sequence, self.f.attempt(), **worker)
                self.assertEqual(section(call["prompt"], "BaselineReproductionHistoryContext"), history)
                self.assertNotIn("DETAILED_RESULT_ONLY", call["prompt"])
                self.assertEqual(worker["history_context"].model_dump(mode="json"), before)

    def test_router_keeps_runtime_summary_and_diagnostics_without_result(self):
        record = self.f.retain()
        record.update(summary="Worker timed out; checkpoint retained.", execution_status="timed_out",
                      contract_status="unavailable", result_ref=None, validation_ref=None)
        record["diagnostics"] = [dict(category="execution", source_ref=dict(
            document_ref=self.f.save({"error": "timeout"}), pointer="/error"), message="Worker timed out.")]
        self.f.history["latest_result"] = None
        before = deepcopy(self.f.history)
        history = dict(agent._routing_sections(self.f.fixed, self.f.context, self.f.build,
            self.f.history, read_document=self.f.reader))["BaselineReproductionHistoryContext"]
        for key in ("summary", "execution_status", "contract_status", "result_ref", "diagnostics"):
            self.assertEqual(history["latest"][key], record[key])
        self.assertEqual(history["resume"], before["resume"])
        self.assertEqual(self.f.history, before)

    def routing_worker_case(self):
        ref = self.f.save(self.f.history)
        request = dict(request_id="route-worker", history_context_ref=ref,
            allowed_actions=["reproduce_milestone", "stop"],
            authorizations=dict(scope="stage_dispatched_workers", workspace_id="ws",
                sequence_ids=["t"], sequence_repository_bindings=[deepcopy(self.f.bindings[1])],
                sandbox="workspace-write", shared_writable_paths=[]))
        raw = dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction",
            request_id=request["request_id"], context_ref=self.f.fixed["context_ref"], history_context_ref=ref,
            action="reproduce_milestone", sequence_ids=["t"], milestone_refs=[dict(sequence_id="t", milestone_id="m")],
            work_ids=[], instructions=["Execute the fixed preparation node in repo a; retain repo b's gaps."],
            expected_progress="Retain preparation evidence for t/m.", reason="Independent preparation can proceed.",
            stop_reason=None)
        options = self.baseline()
        options["runtime_context"]["stage_workspace_access"] = dict(
            read_repo_ids=[repo["repo_id"] for repo in self.f.repos], write_repo_ids=[],
            whole_workspace_capture_allowed=False)
        return request, raw, options

    def test_readonly_router_can_propose_independent_preparation_with_local_repo_gap(self):
        (self.f.workspace / "repos/b").rmdir()
        self.f.build["builds"][1]["result"]["environment"] = None
        self.f.history["resume"]["repository_resumes"][1].update(
            environment=None, pending_checks=["Repo b unavailable; sequence s cannot run."])
        request, raw, options = self.routing_worker_case()
        result, call = self.invoke(agent.route_baseline_reproduction, raw, **options, request=request)
        self.assertEqual(result.sequence_ids, ["t"])
        self.assertEqual(call["sandbox"], "read-only")
        self.assertEqual(section(call["prompt"], "router_execution_context")["writable_roots"], [])
        runtime = section(call["prompt"], "router_runtime_context")
        self.assertEqual(runtime["stage_workspace_access"]["write_repo_ids"], [])
        self.assertFalse(runtime["repository_runtime"][1]["repository_available"])
        self.assertEqual(section(call["prompt"], "routing_request")["authorizations"], request["authorizations"])
        resume = section(call["prompt"], "BaselineReproductionHistoryContext")["resume"]
        self.assertEqual(resume["repository_resumes"][1]["pending_checks"],
                         ["Repo b unavailable; sequence s cannot run."])
        # Actual worker still receives only the selected repo's writable root.
        candidate = self.f.attempt("t")
        candidate["repository_states"][1].update(environment=None, capture_gaps=["Repo b unavailable"])
        _, worker_call = self.invoke(agent.reproduce_milestone, candidate,
                                    **self.worker(action="reproduce_milestone", seq="t"))
        self.assertEqual(worker_call["sandbox"], "workspace-write")
        self.assertEqual(section(worker_call["prompt"], "adapter_execution_context")["writable_roots"],
                         [str(self.f.workspace / "repos/a")])

    def test_worker_authorization_does_not_bypass_budget_or_loop_gates(self):
        for dispatch, loop in (("exhausted", "stop"), ("unconfirmed", "reconcile"), ("available", "stop")):
            with self.subTest(dispatch=dispatch, loop=loop):
                self.f.history["budget"]["dispatch_status"] = dispatch
                self.f.history["loop"]["decision"] = loop
                request, raw, options = self.routing_worker_case()
                with self.assertRaisesRegex(ValueError, "worker dispatch is not allowed"):
                    self.invoke(agent.route_baseline_reproduction, raw, **options, request=request)

    def test_finaliser_preserves_stage_initial_and_terminal_states_after_multiple_rounds(self):
        records = [self.f.retain(self.f.attempt(after=self.f.state("first")))]
        records.append(self.f.retain(self.f.attempt(after=self.f.state("terminal"))))
        raw, options = self.final_call(records)
        result, call = self.invoke(agent.finalise_baseline_reproduction, raw, **options,
            read_document=self.f.reader, workspaces={"ws": model("workspace_ref", self.f.ws)})
        assert result.input_state_ref is not None
        self.assertEqual(result.input_state_ref.state_id, "initial")
        assert result.output_state_ref is not None
        self.assertEqual(result.output_state_ref.state_id, "terminal")
        for row in result.repository_states:
            assert row.input_state_ref is not None
            self.assertEqual(row.input_state_ref.workspace_state_ref.state_id, "initial")
        self.assertEqual(len(section(call["prompt"], "attempt_reference_index")), 2)
        self.assertNotIn('"latest_result":', call["prompt"])
        self.assertNotIn('"history_results":', call["prompt"])
        self.assertNotIn("### complete_attempt_index", call["prompt"])
        self.assertNotIn("### stage_normalised_record_catalog", call["prompt"])
        self.assertEqual(call["sandbox"], "read-only")
        self.assertEqual(call["reasoning_effort"], "xhigh")
        self.assertIn("不因本次只读调用创建 Git checkpoint 或重新采集状态", call["prompt"])
        self.assertNotIn("## Git 采集与本轮交接", call["prompt"])
        self.assertNotIn("environment", section(call["prompt"], "fixed_output_bindings"))

    def test_finaliser_can_report_all_not_run_with_empty_complete_index(self):
        raw, options = self.final_call([])
        result, _ = self.invoke(agent.finalise_baseline_reproduction, raw, **options, read_document=self.f.reader)
        self.assertEqual(result.source_attempt_refs, [])
        self.assertEqual([seq.completion.status for seq in result.sequences], ["unknown", "unknown"])

    def test_finaliser_accepts_independent_workspace_checkpoint_but_rejects_foreign_workspace(self):
        records = [self.f.retain(self.f.attempt(after=self.f.state("terminal")))]
        raw, options = self.final_call(records)
        options["request"]["input_state_ref"] = deepcopy(self.f.history["resume"]["state_ref"])
        raw["input_state_ref"] = deepcopy(options["request"]["input_state_ref"])
        result, _ = self.invoke(agent.finalise_baseline_reproduction, raw, **options, read_document=self.f.reader)
        self.assertEqual(result.input_state_ref.state_id, "terminal")
        options["request"]["input_state_ref"]["workspace_id"] = "other"
        with patch.object(agent, "run_codex") as run, self.assertRaises(ValueError):
            agent.finalise_baseline_reproduction(**options)
        run.assert_not_called()

    def test_legacy_root_environment_and_wrong_repo_selector_outputs_are_rejected(self):
        for mutate in (lambda r: r.update(environment=None),
                       lambda r: r["repository_states"][1]["output_state_ref"].update(repo_id="a")):
            raw = self.f.attempt()
            mutate(raw)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                self.invoke(agent.reproduce_sequence, raw, **self.worker())

    def test_path_only_runner_fallback_validates_once_and_preserves_options(self):
        output = self.f.root / "candidate.json"
        output.write_text(json.dumps(self.f.attempt()))
        checked = []
        with patch.object(agent, "run_codex", return_value=output) as run:
            result = agent.reproduce_sequence(**self.worker(model=None, reasoning_effort="high", web_search="cached",
                profile="fixture", codex_bin="offline-cli", env={"FIXTURE": "1"}, output_check=checked.append))
        self.assertEqual(checked, [result])
        call = run.call_args.kwargs
        self.assertEqual({key: call[key] for key in ("model", "reasoning_effort", "web_search", "profile", "codex_bin", "env", "timeout_s")},
                         dict(model=None, reasoning_effort="high", web_search="cached", profile="fixture", codex_bin="offline-cli", env={"FIXTURE": "1"}, timeout_s=7))

    def test_real_runner_accepts_shared_workspace_without_overlapping_add_dirs(self):
        output = self.f.root / "candidate.json"
        output.write_text(json.dumps(self.f.attempt("t")))
        argv_record = self.f.root / "cli.json"
        cli = self.f.root / "offline-codex"
        cli.write_text(f"#!{sys.executable}\n" + "import json, sys\nfrom pathlib import Path\n"
            + f"Path({str(argv_record)!r}).write_text(json.dumps({{'argv':sys.argv,'cwd':str(Path.cwd())}}))\n"
            + f"Path(sys.argv[sys.argv.index('--output-last-message')+1]).write_text(Path({str(output)!r}).read_text())\n"
            + "sys.stdin.read()\nprint(json.dumps({'type':'turn.completed'}))\n")
        cli.chmod(0o755)
        checked = []
        result = agent.reproduce_sequence(**self.worker(seq="t", codex_bin=str(cli), output_check=checked.append))
        recorded = json.loads(argv_record.read_text())
        self.assertEqual(recorded["cwd"], str(self.f.workspace))
        self.assertNotIn("--add-dir", recorded["argv"])
        self.assertEqual(recorded["argv"][recorded["argv"].index("--sandbox") + 1], "workspace-write")
        self.assertEqual(checked, [result])
        with self.assertRaisesRegex(ValueError, "disjoint"):
            run_codex("unused", agent._SCHEMA_DIR / "baseline_reproduction_attempt_result.schema.json",
                self.f.workspace, self.f.root / "other-logs", 1, sandbox="workspace-write",
                writable_roots=[self.f.workspace / "repos/a"], codex_bin=str(cli))


class PromptContractTests(unittest.TestCase):
    def test_environment_reproduction_context_schema(self):
        name = "environment_reproduction_context"
        schema = json.loads((agent._SCHEMA_DIR / (name + ".schema.json")).read_text())
        self.assertEqual(schema, CONTRACT_MODELS[name].model_json_schema(mode="validation"))

    def test_output_field_lists_and_versions_match_current_contracts(self):
        mapping = {"env_inspection.md": "env_inspection_result", "env_build.md": "env_build_result",
                   "router.md": "baseline_reproduction_routing_decision", "baseline_reproduction_finalise.md": "baseline_reproduction_result"}
        mapping.update({f"baseline_reproduction_{level}_{mode}.md": "baseline_reproduction_attempt_result"
                        for level in ("milestone", "sequence") for mode in ("reproduce", "repair")})
        for filename, name in mapping.items():
            with self.subTest(filename=filename):
                prompt = (agent._PROMPT_DIR / filename).read_text()
                schema = json.loads((agent._SCHEMA_DIR / (name + ".schema.json")).read_text())
                self.assertEqual(schema, CONTRACT_MODELS[name].model_json_schema(mode="validation"))
                if filename == "router.md":
                    table = prompt.split("## 输出字段与动作组合", 1)[1].split("| action |", 1)[0]
                    fields = re.findall(r"^\| `([a-z_]+)` \|", table, re.M)
                    self.assertIn(f'`"{schema["properties"]["schema_version"]["const"]}"`', prompt)
                else:
                    field_line = next(line for line in prompt.splitlines() if "`schema_version`、" in line)
                    fields = re.findall(r"`([a-z_]+)`", field_line)
                    self.assertIn(f'schema_version="{schema["properties"]["schema_version"]["const"]}"', prompt)
                self.assertEqual(set(fields), set(CONTRACT_MODELS[name].model_fields))
                self.assertEqual(len(fields), len(set(fields)))


if __name__ == "__main__":
    unittest.main()
