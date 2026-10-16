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
        runtime["git_checkpoints"] = {"operation_results_ref": receipt}
        self.f.history["resume"]["preparation_log_ref"] = receipt
        for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
            with self.subTest(action=action):
                result, call = self.invoke(self.f.attempt(), action=action, prompt_path=custom,
                    runtime_context=runtime)
                protocol = section(call["prompt"], "git_operation_protocol")
                self.assertEqual(protocol["operation_results_ref"], receipt)
                self.assertEqual(protocol["preparation_log_ref"], receipt)
                self.assertEqual(set(protocol["operations"]), {"commit", "reset", "merge"})
                self.assertEqual(protocol["operations"]["merge"],
                    ["operation", "repo_id", "source_state_refs", "message"])
                self.assertIn("执行该项 merge 请求时的当前 HEAD", protocol["merge_target"])
                self.assertIn("reset", protocol["merge_target"])
                self.assertIn("不填写 before_state_ref", protocol["reference_rule"])
                self.assertEqual(protocol["resume_repository_state_refs"], [row["state_ref"]
                    for row in self.f.history["resume"]["repository_resumes"]])
                self.assertIn("结束当前 attempt", call["prompt"])
                self.assertIn("所有 schema 字段", call["prompt"])
                self.assertIn("不自行执行 commit/reset/merge", call["prompt"])
                self.assertIn("stage 先自动 checkpoint 保存本轮终态", call["prompt"])
                self.assertIn("执行该项请求时的当前 HEAD", call["prompt"])
                self.assertIn("无需为 merge 额外提交 commit 请求", call["prompt"])
                self.assertIn("无需引用尚未生成的当前 checkpoint", call["prompt"])
                self.assertTrue(protocol["merge_preview"]["optional"])
                self.assertIn("git merge-tree --write-tree", call["prompt"])
                self.assertIn("未提交修复", call["prompt"])
                self.assertEqual(result.git_operation_requests, [])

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
