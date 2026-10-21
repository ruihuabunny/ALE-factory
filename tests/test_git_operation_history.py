"""Cross-batch retention and explicit, reversible request dispositions."""
from copy import deepcopy
from hashlib import sha256
import json
import unittest

from src.contracts.models.env_building_and_baseline_reproduction.git_operations import GitOperationFollowup
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.stages.env_building_and_baseline_reproduction.git_operation_history import (
    git_operation_history_context, prepare_git_operation_followups,
)


class GitOperationHistoryTests(unittest.TestCase):
    def setUp(self):
        self.documents = {}
        self.batches, self.followups = [], []
        state = dict(repo_id="repo", workspace_state_ref=dict(workspace_id="ws", state_id="old",
            manifest_ref="manifest", manifest_sha256="0" * 64))
        self.request = dict(operation="reset", before_state_ref=state, target_state_ref=deepcopy(state))

    def save(self, value):
        raw = json.dumps(value).encode()
        ref = DocumentRef(ref=f"document:{len(self.documents)}", sha256=sha256(raw).hexdigest())
        self.documents[ref.ref] = raw
        return ref

    def read(self, ref):
        return self.documents[ref.ref]

    def batch(self, attempt, statuses):
        results = [dict(request_index=i, request=self.request, status=status, error="failed" if status == "failed" else None)
                   for i, status in enumerate(statuses) if status in {"completed", "failed"}]
        reference = self.save(dict(attempt_id=attempt, attempt_result_ref=self.save({"attempt": attempt}).model_dump(),
            requests=[deepcopy(self.request) for _ in statuses], results=results,
            result_refs=[self.save(result).model_dump() for result in results], error=None,
            unconfirmed_request_index=next((i for i, status in enumerate(statuses) if status == "unconfirmed"), None),
            unexecuted_request_indices=[i for i, status in enumerate(statuses) if status == "not_executed"]))
        self.batches.append(reference)
        return reference

    def feedback(self, status, *, attempt="a", index=0, evidence=(), note="Investigate the original request."):
        candidate = GitOperationFollowup(attempt_id=attempt, request_index=index, status=status,
            note=note, evidence_refs=list(evidence))
        payload = prepare_git_operation_followups([candidate], attempt_id="later",
            attempt_result_ref=self.save({"git_operation_followups": [candidate.model_dump(mode="json")]}),
            batch_refs=self.batches, read_document=self.read)
        self.followups.append(self.save(payload))
        return payload

    def context(self):
        return git_operation_history_context(self.batches, self.followups, read_document=self.read)

    def test_unconfirmed_and_not_executed_keep_full_details_across_new_batches(self):
        original = self.batch("a", ["completed", "unconfirmed", "not_executed"])
        self.batch("b", ["completed"])
        before = self.read(original)
        view = self.context()
        pending = view["pending_operations"]
        self.assertEqual([(r["attempt_id"], r["request_index"], r["execution_status"]) for r in pending],
                         [("a", 1, "unconfirmed"), ("a", 2, "not_executed")])
        self.assertTrue(all(r["request"] == self.request and r["next_action"] for r in pending))
        self.assertIn("never blindly retry", pending[0]["next_action"])
        summary = view["operation_history"][0]
        self.assertEqual(summary["batch_ref"], original.model_dump())
        self.assertEqual(summary["operations"][0]["handling_status"], "handled")
        self.assertNotIn("request", summary["operations"][0])
        self.assertEqual(self.read(original), before)

    def test_resolution_is_evidenced_and_reopening_is_explicit(self):
        original = self.batch("a", ["failed"])
        self.assertTrue(self.feedback("resolved")["errors"])
        self.assertEqual(len(self.context()["pending_operations"]), 1)
        self.assertTrue(self.feedback("withdrawn", attempt="unknown")["errors"])
        evidence = self.save({"check": "confirmed repaired"})
        self.assertEqual(self.feedback("resolved", evidence=[evidence])["errors"], [])
        self.assertEqual(self.context()["pending_operations"], [])
        latest = self.context()["operation_dispositions"][0]
        self.assertEqual(latest["execution_status"], "failed")
        self.assertEqual(latest["handling_status"], "resolved")
        self.feedback("pending", note="New check failed; inspect before retrying.")
        pending = self.context()["pending_operations"][0]
        self.assertEqual(pending["next_action"], "New check failed; inspect before retrying.")
        self.assertEqual(pending["execution_status"], "failed")
        self.assertEqual(json.loads(self.read(original))["results"][0]["status"], "failed")

    def test_same_operation_in_new_batch_does_not_implicitly_resolve_old_request(self):
        self.batch("a", ["failed"])
        self.batch("b", ["completed"])
        self.assertEqual(self.context()["pending_operations"][0]["attempt_id"], "a")
        self.feedback("withdrawn", note="Original intent replaced after reviewing the successful receipt.")
        self.assertEqual(self.context()["pending_operations"], [])
        summary = self.context()["operation_history"][0]["operations"][0]
        self.assertEqual(summary["handling_status"], "withdrawn")
        self.assertEqual(summary["execution_status"], "failed")
        self.assertIn("source_ref", summary["disposition"])

    def test_missing_or_empty_evidence_does_not_close_request(self):
        self.batch("a", ["failed"])
        missing = DocumentRef(ref="missing", sha256="0" * 64)
        empty = DocumentRef(ref="empty", sha256=sha256(b" ").hexdigest())
        self.documents[empty.ref] = b" "
        for evidence in (missing, empty):
            with self.subTest(reference=evidence.ref):
                self.assertTrue(self.feedback("resolved", evidence=[evidence])["errors"])
                self.assertEqual(len(self.context()["pending_operations"]), 1)

    def test_no_batches_is_compatible_with_first_call(self):
        view = self.context()
        self.assertEqual(view["operation_history"], [])
        self.assertEqual(view["pending_operations"], [])
        self.assertEqual(view["operation_dispositions"], [])
        self.assertIsNone(view["followup_feedback"])


if __name__ == "__main__":
    unittest.main()
