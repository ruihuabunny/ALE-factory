"""Agent handoff tests with real validators and a local runner stub."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from src.agents import env_building_and_baseline_reproduction as agent
from workflow_workspace_fixtures import WorkflowFixture


def section(prompt, name):
    return json.loads(prompt.split(f"### {name}\n\n```json\n", 1)[1].split("\n```", 1)[0])


class GitOperationAgentTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)

    def invoke(self, output, *, action="reproduce_sequence", **updates):
        fixed, context, build, history = self.f.inputs()
        request = self.f.request()
        request["action"] = action
        if action.endswith("milestone"):
            request["milestone_refs"] = [dict(sequence_id="s", milestone_id="m")]
        options = dict(stage_input=fixed, reproduction_context=context, env_build_result=build,
                       history_context=history, request=request, runtime_context=self.f.runtime(),
                       workspace=self.f.workspace, run_dir=self.f.root / "logs", timeout_s=1)
        options.update(updates)
        calls = []

        def run(**call):
            calls.append(call)
            call["output_validator"](json.dumps(output))
            return self.f.root / "unused-result.json"

        with patch.object(agent, "run_codex", side_effect=run) as runner:
            result = getattr(agent, action)(**options)
            runner.assert_called_once()
        return result, calls[0]

    def selector(self, value):
        reference = self.f.save(value)
        return dict(repo_id="a", workspace_state_ref=dict(workspace_id="ws", state_id="old-source",
            manifest_ref=reference["ref"], manifest_sha256=reference["sha256"]))

    def test_all_four_custom_prompts_receive_request_protocol_and_receipts(self):
        custom = self.f.root / "custom.md"
        custom.write_text("Execute the supplied worker task.")
        receipt = self.f.save({"results": []})
        runtime = self.f.runtime()
        feedback = dict(git_state_confirmed=True, current_resume_state_ref=None,
                        error={"message": "capture unavailable"}, unexecuted_request_indices=[1])
        runtime["git_checkpoints"] = {"operation_results_ref": receipt, "operation_feedback": feedback}
        runtime["git_checkpoints"].update(operation_history=[dict(attempt_id="older", operations=[])],
            pending_operations=[dict(attempt_id="older", request_index=1, next_action="Inspect the original request.")])
        self.f.history["resume"]["preparation_log_ref"] = receipt
        for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
            with self.subTest(action=action):
                result, call = self.invoke(self.f.attempt(), action=action, prompt_path=custom,
                    runtime_context=runtime)
                protocol = section(call["prompt"], "git_operation_protocol")
                self.assertEqual(protocol["operation_results_ref"], receipt)
                self.assertEqual(protocol["preparation_log_ref"], receipt)
                self.assertEqual(section(call["prompt"], "runtime_context")["git_checkpoints"]["operation_feedback"], feedback)
                self.assertEqual(section(call["prompt"], "runtime_context")["git_checkpoints"], runtime["git_checkpoints"])
                self.assertEqual(protocol["followup_field"], "git_operation_followups")
                self.assertIn("do not require inventing a checkpoint before worker startup", call["prompt"])
                self.assertIn("blindly resend successful requests", call["prompt"])
                self.assertEqual(set(protocol["operations"]), {"commit", "reset", "merge"})
                self.assertEqual(protocol["operations"]["merge"],
                    ["operation", "repo_id", "source_state_refs", "message"])
                self.assertIn("Current HEAD when this merge request executes", protocol["merge_target"])
                self.assertIn("reset", protocol["merge_target"])
                self.assertIn("do not fill before_state_ref", protocol["reference_rule"])
                self.assertEqual(protocol["resume_repository_state_refs"], [row["state_ref"]
                    for row in self.f.history["resume"]["repository_resumes"]])
                self.assertIn("immediately stop this attempt's experiment or repair execution", call["prompt"])
                self.assertIn("all schema fields", call["prompt"])
                self.assertIn("do not themselves commit/reset/merge", call["prompt"])
                self.assertIn("stage first automatically checkpoints this invocation's terminal state", call["prompt"])
                self.assertIn("current HEAD when the request executes", call["prompt"])
                self.assertIn("A separate commit request", call["prompt"])
                self.assertIn("not-yet-generated current checkpoint", call["prompt"])
                self.assertTrue(protocol["merge_preview"]["optional"])
                self.assertIn("git merge-tree --write-tree", call["prompt"])
                self.assertIn("uncommitted repairs", call["prompt"])
                self.assertEqual(call["prompt"].count(agent.git_capture_handoff_prompt()), 1)
                self.assertIn("captures actual resulting state and updates `resume`", call["prompt"])
                self.assertIn("If finalising directly, the stage still completes this invocation's cleanup first", call["prompt"])
                self.assertIn("not because of the router's read-only decision", call["prompt"])
                self.assertIn("the next router or finalise reads the updated resume", protocol["result_rule"])
                self.assertEqual(result.git_operation_requests, [])
                self.assertEqual(result.git_operation_followups, [])

    def test_router_receives_capture_failure_inline_and_can_dispatch_repair(self):
        resume = self.f.history["resume"]
        resume.update(state_ref=None, pending_checks=["Post-operation capture failed."])
        for row in resume["repository_resumes"]:
            row.update(state_ref=None, pending_checks=["Capture unavailable."])
        reference = self.f.save(self.f.history)
        request = dict(request_id="repair-route", history_context_ref=reference,
                       allowed_actions=["repair_sequence", "stop"])
        raw = dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction",
            request_id=request["request_id"], context_ref=self.f.fixed["context_ref"], history_context_ref=reference,
            action="repair_sequence", sequence_ids=["t"], milestone_refs=[], work_ids=[],
            instructions=["Inspect repo a after the saved Git request; retain missing capture as a gap."],
            expected_progress="Record inspection and retry capture at the next stage boundary.",
            reason="Git state confirmed; a missing capture does not prevent bounded inspection.", stop_reason=None)
        runtime = self.f.runtime()
        feedback = dict(git_state_confirmed=True, current_resume_state_ref=None,
                        error={"message": "capture unavailable"}, pending_checks=resume["pending_checks"])
        runtime["git_checkpoints"] = {"operation_feedback": feedback}
        runtime["git_checkpoints"]["operation_history"] = [dict(attempt_id="older", operations=[])]
        runtime["git_checkpoints"]["pending_operations"] = [dict(attempt_id="older", request_index=1)]
        calls = []

        def run(**call):
            calls.append(call)
            call["output_validator"](json.dumps(raw))
            return self.f.root / "unused-result.json"

        fixed, context, build, history = self.f.inputs()
        custom = self.f.root / "custom-router.md"
        custom.write_text("Choose an authorized next action.")
        with patch.object(agent, "run_codex", side_effect=run):
            result = agent.route_baseline_reproduction(stage_input=fixed, reproduction_context=context,
                env_build_result=build, history_context=history, request=request, runtime_context=runtime,
                workspace=self.f.workspace, run_dir=self.f.root / "logs", timeout_s=1,
                read_document=self.f.reader, prompt_path=custom)
        self.assertEqual(result.action, "repair_sequence")
        self.assertEqual(calls[0]["sandbox"], "read-only")
        self.assertEqual(section(calls[0]["prompt"], "router_runtime_context")["git_checkpoints"]["operation_feedback"], feedback)
        self.assertEqual(section(calls[0]["prompt"], "router_runtime_context")["git_checkpoints"], runtime["git_checkpoints"])
        self.assertIn("original attempt_id/request_index", calls[0]["prompt"])
        self.assertIn("this alone does not justify stop/finalise", calls[0]["prompt"])
        self.assertIn("it does not create a Git checkpoint or recapture state for this read-only invocation", calls[0]["prompt"])
        self.assertIn("the stage recaptures when a writable worker finishes", calls[0]["prompt"])
        self.assertNotIn("## Git capture and this invocation's handoff", calls[0]["prompt"])

    def test_reader_only_resolves_old_git_refs_without_full_material_validation(self):
        # This saved identity intentionally has no directory/environment manifests,
        # and does not occur in the inline history or current workspace state.
        source = self.selector({"repositories": [{"repo_id": "a", "git": {"head_commit_sha": "d" * 40}}]})
        raw = self.f.attempt()
        raw["git_operation_requests"] = [dict(operation="merge", repo_id="a",
            source_state_refs=[source, deepcopy(source)], message="Combine saved work")]
        result, _ = self.invoke(raw, read_document=self.f.reader)
        self.assertEqual(result.git_operation_requests[0].repo_id, "a")
        self.assertNotIn("before_state_ref", result.git_operation_requests[0].model_dump())
        self.assertEqual(result.git_operation_requests[0].source_state_refs[0].workspace_state_ref.state_id,
            "old-source")
        self.assertEqual(len(result.git_operation_requests[0].source_state_refs), 2)

    def test_reader_only_rejects_empty_git_identity(self):
        source = self.selector({"repositories": [{"repo_id": "a", "git": {}}]})
        raw = self.f.attempt()
        raw["git_operation_requests"] = [dict(operation="commit", before_state_ref=source, message=None)]
        with self.assertRaisesRegex(ValueError, "Git identity is empty"):
            self.invoke(raw, read_document=self.f.reader)

    def test_reader_only_rejects_missing_reset_target(self):
        source = self.f.selector(self.f.repos[0], self.f.initial)
        target = deepcopy(source)
        target["workspace_state_ref"]["state_id"] = "missing-target"
        target["workspace_state_ref"]["manifest_ref"] = "fixture://missing-target"
        raw = self.f.attempt()
        raw["git_operation_requests"] = [dict(operation="reset", before_state_ref=source, target_state_ref=target)]
        with self.assertRaises(KeyError):
            self.invoke(raw, read_document=self.f.reader)


if __name__ == "__main__":
    unittest.main()
