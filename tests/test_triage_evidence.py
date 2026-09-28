"""Offline evidence normalization checks; no model or network calls."""

import unittest

from pydantic import BaseModel, Field

from src.contracts.models.repo_discovery.common import EvidenceRef
from src.contracts.models.quality_suitability_triage.common import CheckResult
from src.contracts.validation.quality_suitability_triage.common import collect_check_and_evidence_issues
from src.stages.quality_suitability_triage.evidence import normalize_evidence_ids


def evidence(label="p5", location="paper.pdf#page=15"):
    return EvidenceRef.model_validate(dict(
        evidence_id=label, location=location, summary="Observed source content",
        basis="observed", source_version="v1",
    ))


class Analysis(BaseModel):
    paper_id: str = "p5"
    left: list[EvidenceRef] = Field(default_factory=list)
    right: list[EvidenceRef] = Field(default_factory=list)


class EvidenceNormalizationTests(unittest.TestCase):
    def test_conflicting_label_is_split_without_mutating_input_or_facts(self):
        original = Analysis(left=[evidence(), evidence(location="paper.pdf#page=16")])
        before = original.model_dump(mode="json")
        issues = []
        collect_check_and_evidence_issues(original, issues)
        self.assertTrue(any("conflicts" in issue for issue in issues))
        normalized, audit = normalize_evidence_ids(original, namespace="scope:quality:paper")
        self.assertEqual(original.model_dump(mode="json"), before)
        self.assertEqual(normalized.paper_id, "p5")
        self.assertNotEqual(normalized.left[0].evidence_id, normalized.left[1].evidence_id)
        for old, new in zip(original.left, normalized.left):
            self.assertEqual(old.model_dump(exclude={"evidence_id"}), new.model_dump(exclude={"evidence_id"}))
        self.assertEqual([item.old_id for item in audit], ["p5", "p5"])
        self.assertEqual([item.path for item in audit], ["analysis.left[0]", "analysis.left[1]"])
        issues = []
        collect_check_and_evidence_issues(normalized, issues)
        self.assertEqual(issues, [])

    def test_exact_duplicates_are_removed_only_within_their_list(self):
        shared = evidence()
        original = Analysis(left=[shared, evidence(label="different-label")], right=[shared])
        normalized, audit = normalize_evidence_ids(original, namespace="scope:quality:paper")
        self.assertEqual((len(normalized.left), len(normalized.right)), (1, 1))
        self.assertEqual(normalized.left[0], normalized.right[0])
        self.assertEqual(audit[1].duplicate_of, "analysis.left[0]")
        self.assertEqual(audit[2].old_id, "p5")  # Shared model instances keep their original label.
        self.assertIsNone(audit[2].duplicate_of)
        self.assertEqual(len(original.left), 2)

    def test_ids_are_stable_but_preserve_record_and_namespace_differences(self):
        a = evidence()
        variants = [a] + [a.model_copy(update=change) for change in (
            {"summary": "A different supported observation"},
            {"basis": "declared"}, {"source_version": "v2"},
        )]
        first, _ = normalize_evidence_ids(Analysis(left=variants), namespace="one")
        reordered, _ = normalize_evidence_ids(Analysis(left=list(reversed(variants))), namespace="one")
        twice, _ = normalize_evidence_ids(first, namespace="one")
        other, _ = normalize_evidence_ids(Analysis(left=variants), namespace="two")
        ids = [item.evidence_id for item in first.left]
        self.assertEqual(len(set(ids)), len(variants))
        self.assertEqual(ids, list(reversed([item.evidence_id for item in reordered.left])))
        self.assertEqual(first, twice)
        self.assertTrue(set(ids).isdisjoint(item.evidence_id for item in other.left))

    def test_real_fail_and_missing_evidence_are_not_repaired(self):
        failed = CheckResult(status="fail", scope="baseline", reason="Unequal time limits",
                             evidence=[evidence(), evidence(location="paper.pdf#page=16")])
        normalized, _ = normalize_evidence_ids(failed, namespace="one")
        self.assertEqual(normalized.status, "fail")
        self.assertEqual(normalized.reason, failed.reason)
        missing = failed.model_copy(update={"evidence": []})
        normalized, _ = normalize_evidence_ids(missing, namespace="one")
        issues = []
        collect_check_and_evidence_issues(normalized, issues)
        self.assertTrue(any("required for status='fail'" in issue for issue in issues))


if __name__ == "__main__":
    unittest.main()
