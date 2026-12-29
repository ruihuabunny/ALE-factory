"""Offline concurrency integration checks; real collection/validators/evaluator.

Only paper acquisition and LLM calls are replaced. Synchronization barriers
verify overlapping work without relying on a wall-clock speedup threshold.
Run: python -m unittest discover -s tests -p 'test_triage_concurrency.py' -v
"""

from typing import Any, cast
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from threading import Barrier, Event, Lock
import unittest
from unittest.mock import patch

import httpx
import yaml

from src.agents import quality_suitability_triage as agents
from src.contracts.models.license_gate.common import LicenseGateDecision
from src.contracts.models.quality_suitability_triage.ALE_suitability import ComponentRef, SuitabilityAnalysis
from src.contracts.models.quality_suitability_triage.research_quality import QualityAnalysis
from src.contracts.models.quality_suitability_triage.report import TriageReport
from src.contracts.models.quality_suitability_triage.triage import TriagePolicy
from src.contracts.validation.quality_suitability_triage.triage import validate_triage_input_semantics
from src.contracts.validation.quality_suitability_triage.common import TriageSemanticError
from src.contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest
from src.contracts.models.repo_discovery.common import EvidenceRef
from src.integrations.papers import PaperClient
from src.stages.quality_suitability_triage import batch, collection
from src.stages.reproducibility_analysis.connect_triage import connect_triage
from src.stages.quality_suitability_triage import quality_suitability_triage as stage
from scripts.manual_checks.manual_check_first_three_stages import check_triage


def unknown() -> dict[str, Any]:
    return dict(status="unknown", scope="Synthetic static scope", reason="Insufficient test evidence",
                evidence=[], pending_checks=["Verify the synthetic scope"])


@dataclass
class FakeMaterial:
    paper_id: str
    local_path: Path | None = None

    def to_dict(self):
        return dict(paper_id=self.paper_id, local_path=None, status="needs_resolution")


class FakePapers:
    def prepare_paper(self, paper, **kwargs):
        return FakeMaterial(paper.paper_id)


class TriageConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.snapshot_root = self.root / "snapshots"
        source = self.snapshot_root / "discovery" / "candidate" / "snapshot" / "repo"
        source.mkdir(parents=True)
        self.manifest_path = self.root / "manifest.json"
        self.decision_path = self.root / "license.json"
        self.manifest = RepoManifest.model_validate(dict(
            repo_identity=dict(source_id="test-repo", repo_url="https://github.com/example/test",
                               owner="example", name="test"),
            commit_sha="a" * 40, snapshot_ref=str(source),
            discovery_config=dict(keywords=["test"], venues=["test"]),
            analysis=dict(schema_version="0.2", repo_probe={}, scan_scope=["test"], pending_checks=[],
                candidate_workflows=[dict(workflow_info=dict(
                    workflow_id=wid, name=wid, summary="Synthetic workflow scope", paper_refs=["p2", "p1"]
                )) for wid in ("w1", "w2", "w3")],
                paper_hints=[dict(paper_id=pid, paper_identity=dict(title=pid)) for pid in ("p2", "p1")],
                dataset_hints=[]),
        ))
        self.manifest_path.write_text(self.manifest.model_dump_json(), encoding="utf-8")
        self.decision = LicenseGateDecision.model_validate(dict(
            schema_version="0.2", decision="review", reason_summary="Synthetic upstream review",
            policy=dict(schema_version="0.2", policy_id="test", policy_version="1", required_uses=[
                dict(material_type="repo", scenario="commercial", actions=["execute"])]),
            license_info=dict(schema_version="0.2", manifest_ref=str(self.manifest_path),
                manifest_sha256=sha256(self.manifest_path.read_bytes()).hexdigest(),
                workflow_ids=["w1", "w2", "w3"], repo_identity=self.manifest.repo_identity,
                commit_sha=self.manifest.commit_sha, repo_licenses=[], papers=[], datasets=[],
                coverage_status="incomplete", checked_scope=[], pending_checks=["Synthetic review"]),
            evaluated_scope=[], obligation_handling=[], pending_checks=["Synthetic review"],
        ))
        self.decision_path.write_text(self.decision.model_dump_json(), encoding="utf-8")
        self.policy = TriagePolicy(policy_id="test", policy_version="1", budget_profile_ref="test-budget")
        self.budget = dict(profile_ref="test-budget", limits=[
            dict(phase="experiment", resource="wall_time", unit="seconds", maximum=60)])
        self.runtime: dict[str, Any] = dict(output_root=self.root / "output", workspace=stage.PROJECT_ROOT,
                            max_quality_workers=2, max_workflow_workers=2, max_codex_processes=4)
        prepared = self.collect("w1")
        assert isinstance(prepared, collection.PreparedTriageInput)
        self.prepared = prepared
        budget_path = self.root / "budget.json"
        budget_path.write_text(json.dumps(self.budget), encoding="utf-8")
        self.config_path = self.root / "config.yaml"
        self.config_path.write_text(yaml.safe_dump({**self.policy.model_dump(mode="json"), "runtime": {
            **{key: str(value) if isinstance(value, Path) else value for key, value in self.runtime.items()},
            "budget_profile": str(budget_path), "collection": {"snapshot_root": str(self.snapshot_root)},
        }}), encoding="utf-8")
        self.license_batch_path = self.root / "license-batch.json"
        self.license_batch_path.write_text(json.dumps(dict(status="completed", total=1, items=[dict(
            job_id="license-1", status="completed", manifest_ref=str(self.manifest_path),
            decision_ref=str(self.decision_path), workflow_ids=["w1", "w2", "w3"], decision="review"
        )])), encoding="utf-8")

    def collect(self, workflow_id):
        return collection.collect_triage_input(
            self.manifest_path, self.decision_path, workflow_id=workflow_id, scope_id=f"scope-{workflow_id}",
            policy=self.policy, budget_loader=lambda ref: self.budget,
            snapshot_root=self.snapshot_root, paper_client=cast(PaperClient, FakePapers()), project_root=stage.PROJECT_ROOT)

    def quality(self, **kwargs):
        triage_input, manifest, pid = kwargs["triage_input"], kwargs["manifest"], kwargs["paper_id"]
        paper = next(p for p in manifest.analysis.paper_hints if p.paper_id == pid)
        return QualityAnalysis.model_validate(dict(
            assessment_scope=triage_input.scope.description,
            source_reliability=dict(implementation_origin="unknown", implementation_origin_check=unknown(),
                source_traceability=dict(paper=paper.paper_identity, repo=manifest.repo_identity,
                    paper_repo_alignment=unknown(), dataset_coverage=unknown())),
            experiments=[dict(experiment_id=f"exp-{triage_input.scope.workflow_id}-{pid}", description="Synthetic experiment",
                **{name: unknown() for name in ("method_specification", "paper_method_vs_implementation",
                    "paper_method_vs_documentation", "documentation_vs_implementation", "method_rigor")})],
            paper_code_alignment=dict(coverage=unknown()), coverage=unknown(),
        ))

    def suitability(self, **kwargs):
        qualities = kwargs["quality_analyses"]
        refs = [] if qualities is None else [dict(paper_id=q.paper_id, component_kind="experiment",
                                                  component_id=q.analysis.experiments[0].experiment_id)
                                             for q in qualities]
        return SuitabilityAnalysis.model_validate(dict(
            scope_id=kwargs["triage_input"].scope.scope_id,
            execution=dict(requirements=[dict(requirement_id="cpu", kind="hardware", phase="experiment",
                description="Synthetic CPU requirement", component_refs=refs)],
                **{name: unknown() for name in ("cpu_compatibility", "code_only_compatibility",
                                                "runtime_accessibility", "resource_feasibility")}),
            materials=dict(data_availability=unknown(), dependency_feasibility=unknown()),
            task_construction={}, coverage=unknown(),
        ))

    def run_stage(self, **overrides):
        return stage.run_quality_suitability_triage(self.prepared, runtime_config={**self.runtime, **overrides})

    def test_remote_workflow_can_still_download_an_indexed_paper(self):
        data = self.manifest.model_dump(mode="json")
        url = "https://example.org/paper.pdf"
        data["analysis"]["paper_hints"][0]["paper_identity"]["url"] = url
        self.manifest_path.write_text(json.dumps(data), encoding="utf-8")

        def serve_pdf(request, **kwargs):
            self.assertEqual(str(request.url), url)
            return httpx.Response(200, request=request, headers={"Content-Type": "application/pdf"},
                                  content=b"%PDF-1.4\n%%EOF\n")

        with patch("httpx.Client.send", side_effect=serve_pdf) as send:
            prepared = collection.collect_triage_input(
                self.manifest_path, workflow_id="w1", scope_id="remote", policy=self.policy,
                budget_loader=lambda ref: self.budget, snapshot_root=self.snapshot_root,
            )
            send.assert_called_once()
        assert isinstance(prepared, collection.PreparedTriageInput)
        materials = {m.paper_id: m for m in prepared.paper_materials}
        self.assertEqual(materials["p2"].status, "ready")
        self.assertEqual(materials["p1"].status, "needs_resolution")

    def test_local_triplet_uses_pdf_cache_and_dataset_evidence_without_http(self):
        data = self.manifest.model_dump(mode="json")
        data.pop("discovery_config")
        data["repo_identity"].update(source_id="wiscientist:example", repo_url=None)
        analysis = data["analysis"]
        analysis["paper_hints"] = [
            dict(paper_id="p1"),
            dict(paper_id="p2", paper_identity=dict(url="https://example.org/paper.pdf", doi="10.1234/example")),
        ]
        analysis["dataset_hints"] = [dict(dataset_id="d1", paper_refs=["p1"], evidence=[
            dict(evidence_id="data", location="examples.csv", summary="Local input", basis="observed")])]
        analysis["candidate_workflows"][0]["workflow_info"]["dataset_refs"] = ["d1"]
        self.manifest_path.write_text(json.dumps(data), encoding="utf-8")
        (Path(self.manifest.snapshot_ref) / "examples.csv").write_text("x\n1\n")
        pdf = self.root / "paper.pdf"
        pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
        with patch("httpx.Client.send", side_effect=AssertionError("unexpected HTTP")) as send:
            for local_pdfs in ({"p1": pdf}, {}):
                prepared = collection.collect_triage_input(
                    self.manifest_path, workflow_id="w1", scope_id="local", policy=self.policy,
                    budget_loader=lambda ref: self.budget, snapshot_root=self.snapshot_root,
                    local_pdfs=local_pdfs,
                )
                assert isinstance(prepared, collection.PreparedTriageInput)
                validate_triage_input_semantics(prepared.triage_input, manifest=prepared.discovery.manifest)
                materials = {m.paper_id: m for m in prepared.paper_materials}
                self.assertEqual(materials["p1"].status, "ready")
                self.assertEqual(materials["p1"].sha256, sha256(pdf.read_bytes()).hexdigest())
                self.assertEqual(materials["p2"].status, "needs_resolution")
                dataset, = prepared.discovery.datasets
                self.assertIsNone(dataset.dataset_identity.url)
                self.assertIsNone(dataset.dataset_identity.persistent_id)
                self.assertEqual(dataset.evidence[0].location, "examples.csv")
            send.assert_not_called()
        prompt = agents._build_prompt(
            prompt_path=agents._PROMPT_DIR / "research_quality.md", triage_input=prepared.triage_input,
            manifest=prepared.discovery.manifest, source_dir=prepared.workspace.source_dir,
            workspace=self.root, paper_materials=prepared.paper_materials, sections=[], output_name="Analysis",
        )
        self.assertIn("不为补齐这些元数据而联网", prompt)

    def test_direct_workflow_omits_license_context_and_keeps_solver_configuration(self):
        prepared = collection.collect_triage_input(
            self.manifest_path, workflow_id="w1", scope_id="direct", policy=self.policy,
            budget_loader=lambda ref: self.budget, snapshot_root=self.snapshot_root,
            paper_client=cast(PaperClient, FakePapers()),
        )
        assert isinstance(prepared, collection.PreparedTriageInput)
        self.assertIsNone(prepared.license_gate)
        validate_triage_input_semantics(prepared.triage_input, manifest=self.manifest)
        for role in ("research_quality", "ALE_suitability"):
            prompt = agents._build_prompt(
                prompt_path=agents._PROMPT_DIR / f"{role}.md", triage_input=prepared.triage_input,
                manifest=self.manifest, source_dir=prepared.workspace.source_dir,
                workspace=self.root, paper_materials=[], sections=[], output_name="Analysis",
            )
            self.assertNotIn("LicenseGateDecision", prompt)
            self.assertNotIn("license-review-pass-v1", prompt)
            self.assertNotIn("license_decision_ref", prompt)
            self.assertIn("商业求解器", prompt)
            self.assertIn("禁止主动测量资源用量", prompt)
            self.assertIn("wall_time", prompt)
        with patch.object(stage, "analyze_research_quality", side_effect=self.quality) as quality, \
                patch.object(stage, "analyze_ale_suitability", side_effect=self.suitability) as suitability:
            result = stage.run_quality_suitability_triage(prepared, runtime_config=self.runtime)
        for call in quality.call_args_list + suitability.call_args_list:
            self.assertNotIn("license_decision", call.kwargs)
        self.assertIsNone(result.license_decision)
        self.assertFalse((result.run_dir / "upstream_license_decision.json").exists())
        assert result.report_path is not None and result.report is not None
        self.assertEqual(TriageReport.model_validate_json(result.report_path.read_bytes()), result.report)
        self.assertEqual(result.can_proceed, result.report.decision == "allow")
        for name in ("triage_input.json", "triage_report.json", "paper_materials.json", "run.json"):
            self.assertNotIn("license_decision", (result.run_dir / name).read_text(encoding="utf-8"))

    def test_remote_repo_requires_url_at_collection_and_semantic_validation(self):
        data = self.manifest.model_dump(mode="json")
        del data["repo_identity"]["repo_url"]
        manifest = RepoManifest.model_validate(data)
        self.manifest_path.write_text(manifest.model_dump_json(), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "repo_url"):
            self.collect("w1")
        with self.assertRaisesRegex(TriageSemanticError, "manifest.repo_identity.repo_url"):
            validate_triage_input_semantics(self.prepared.triage_input, manifest=manifest, license_decision=self.decision)

    def test_reloading_report_checks_embedded_bindings_without_an_evaluator(self):
        with patch.object(stage, "analyze_research_quality", side_effect=self.quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=self.suitability):
            result = self.run_stage(parallel_analyses=False)
        assert result.report is not None
        path = self.root / "edited_report.json"
        for field in ("license_decision_ref", "license_decision_sha256", "repo_url"):
            with self.subTest(field=field):
                data = result.report.model_dump(mode="json")
                if field == "repo_url":
                    quality = data["quality_analyses"][0]["analysis"]
                    del quality["source_reliability"]["source_traceability"]["repo"][field]
                else:
                    del data["triage_input"][field]
                path.write_text(json.dumps(data), encoding="utf-8")
                TriageReport.model_validate_json(path.read_bytes())
                with self.assertRaisesRegex(TriageSemanticError, field):
                    connect_triage(path)

    def test_supplied_license_binding_cannot_be_partially_dropped(self):
        fixed = self.prepared.triage_input
        with self.assertRaises(TriageSemanticError):
            validate_triage_input_semantics(fixed, manifest=self.manifest)
        for field in ("license_decision_ref", "license_decision_sha256"):
            incomplete = type(fixed).model_validate(fixed.model_dump(exclude={field}))
            with self.assertRaisesRegex(TriageSemanticError, "must be supplied together"):
                validate_triage_input_semantics(incomplete, manifest=self.manifest, license_decision=self.decision)
        self.decision_path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.collect("w1")

    def test_license_allow_and_review_pass_without_overriding_triage_decisions(self):
        with patch.object(stage, "analyze_research_quality", side_effect=self.quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=self.suitability):
            result = self.run_stage(parallel_analyses=False)
        assert result.report is not None
        original = self.decision.model_dump_json()
        for license_status in ("allow", "review", "reject"):
            for triage_status in ("allow", "review", "reject"):
                with self.subTest(license=license_status, triage=triage_status):
                    candidate = replace(result,
                        license_decision=self.decision.model_copy(update={"decision": license_status}),
                        report=result.report.model_copy(update={"decision": triage_status}))
                    self.assertEqual(candidate.can_proceed,
                        license_status in {"allow", "review"} and triage_status == "allow")
                    self.assertFalse(replace(candidate, status="skipped").can_proceed)
                    self.assertFalse(replace(candidate, report=None).can_proceed)
        self.assertEqual(self.decision.model_dump_json(), original)

    def test_license_review_coverage_gaps_do_not_become_a_second_gate(self):
        original = self.decision.model_dump_json()
        # This fixture has incomplete coverage, pending checks, no evaluated
        # scopes and no per-paper license records, but correct input identity.
        validate_triage_input_semantics(self.prepared.triage_input,
            manifest=self.manifest, license_decision=self.decision)
        self.assertEqual(self.decision.model_dump_json(), original)
        rejected = self.decision.model_copy(update={"decision": "reject"})
        with self.assertRaisesRegex(TriageSemanticError, "reject cannot enter"):
            validate_triage_input_semantics(self.prepared.triage_input,
                manifest=self.manifest, license_decision=rejected)

    def test_review_still_requires_correct_source_and_workflow_bindings(self):
        for update in ({"commit_sha": "b" * 40}, {"manifest_sha256": "c" * 64},
                       {"workflow_ids": ["different-workflow"]}):
            with self.subTest(update=update), self.assertRaises(TriageSemanticError):
                decision = self.decision.model_copy(update={"license_info":
                    self.decision.license_info.model_copy(update=update)})
                validate_triage_input_semantics(self.prepared.triage_input,
                    manifest=self.manifest, license_decision=decision)

    def test_triage_custom_prompt_keeps_license_policy_and_original_decision(self):
        path = self.root / "custom-triage.md"
        path.write_text("Use this custom quality prompt.", encoding="utf-8")
        original = self.decision.model_dump_json()
        prompt = agents._build_prompt(prompt_path=path,
            triage_input=self.prepared.triage_input, manifest=self.manifest,
            license_decision=self.decision, source_dir=Path(self.manifest.snapshot_ref),
            workspace=self.root, paper_materials=[], sections=[], output_name="QualityAnalysis")
        self.assertIn("license-review-pass-v1", prompt)
        self.assertIn('"decision": "review"', prompt)
        self.assertIn('"coverage_status": "incomplete"', prompt)
        self.assertEqual(self.decision.model_dump_json(), original)

    def test_papers_and_suitability_overlap_then_bind_and_keep_scope_order(self):
        barrier = Barrier(3)  # two paper analyses and one suitability draft
        finished = Event()
        lock = Lock()
        completed = []
        finalizations = []

        def quality(**kwargs):
            barrier.wait(timeout=3)
            result = self.quality(**kwargs)
            if kwargs["paper_id"] == "p2":
                self.assertTrue(finished.wait(3))  # force reverse completion order
            else:
                finished.set()
            with lock:
                completed.append(kwargs["paper_id"])
            return result

        def suitability(**kwargs):
            if kwargs["quality_analyses"] is None:
                barrier.wait(timeout=3)
            else:
                self.assertEqual(set(completed), {"p1", "p2"})
                self.assertIsNotNone(kwargs["draft_analysis"])
                finalizations.append(True)
            return self.suitability(**kwargs)

        before = self.prepared.triage_input.model_dump(mode="json")
        with patch.object(stage, "analyze_research_quality", side_effect=quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=suitability):
            result = self.run_stage()
        self.assertEqual(result.status, "completed")
        assert result.report is not None
        assert result.report_path is not None
        self.assertEqual(finalizations, [True])
        self.assertEqual([q.paper_id for q in result.report.quality_analyses], ["p2", "p1"])
        self.assertEqual(result.report.triage_input.model_dump(mode="json"), before)
        self.assertEqual(result.can_proceed, result.report.decision == "allow")
        self.assertEqual(result.license_decision.decision, "review")
        saved = TriageReport.model_validate_json(result.report_path.read_text())
        self.assertEqual(saved, result.report)
        self.assertTrue((result.run_dir / "suitability_draft.raw.json").is_file())

    def test_evidence_conflicts_are_normalized_before_real_validators(self):
        def records():
            first = EvidenceRef(evidence_id="p5", location="paper.pdf#page=15",
                                summary="Synthetic dataset evidence", basis="observed")
            second = EvidenceRef(evidence_id="p5", location="paper.pdf#page=16",
                                 summary="Synthetic baseline evidence", basis="observed")
            return [first, second, first.model_copy(update={"evidence_id": "repeat"})]

        def quality(**kwargs):
            result = self.quality(**kwargs)
            check = result.experiments[0].paper_method_vs_implementation
            check.status = "fail"
            check.reason = "Synthetic baseline mismatch"
            check.evidence = records()
            return result

        def suitability(**kwargs):
            if kwargs["draft_analysis"] is not None:
                draft = kwargs["draft_analysis"].execution.requirements[0].evidence
                self.assertEqual(len(draft), 2)
                self.assertTrue(all(item.evidence_id.startswith("ev_") for item in draft))
            result = self.suitability(**kwargs)
            result.execution.requirements[0].evidence = records()
            return result

        with patch.object(stage, "analyze_research_quality", side_effect=quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=suitability):
            result = self.run_stage()
        self.assertEqual(result.status, "completed")
        assert result.report is not None
        assert result.report_path is not None
        self.assertEqual(result.report.decision, "reject")
        self.assertTrue(result.report_path.is_file())
        for paper in result.report.quality_analyses:
            check = paper.analysis.experiments[0].paper_method_vs_implementation
            self.assertEqual(check.status, "fail")
            self.assertEqual(len(check.evidence), 2)
            self.assertNotEqual(check.evidence[0].evidence_id, check.evidence[1].evidence_id)
        paper_dir = result.run_dir / "quality" / "0001"
        raw = json.loads((paper_dir / "analysis.raw.json").read_text())
        raw_evidence = raw["experiments"][0]["paper_method_vs_implementation"]["evidence"]
        self.assertEqual([item["evidence_id"] for item in raw_evidence], ["p5", "p5", "repeat"])
        audit = json.loads((paper_dir / "evidence_normalization.json").read_text())["occurrences"]
        self.assertEqual(sum(item["duplicate_of"] is not None for item in audit), 1)
        draft = json.loads((result.run_dir / "suitability_draft.evidence_normalization.json").read_text())
        final = json.loads((result.run_dir / "suitability_analysis.evidence_normalization.json").read_text())
        self.assertEqual(draft["namespace"], final["namespace"])
        self.assertEqual([item["new_id"] for item in draft["occurrences"]],
                         [item["new_id"] for item in final["occurrences"]])

    def test_serial_compatibility_uses_one_full_suitability_call(self):
        with patch.object(stage, "analyze_research_quality", side_effect=self.quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=self.suitability) as suitability:
            result = self.run_stage(parallel_analyses=False, max_quality_workers=1)
        self.assertEqual(result.status, "completed")
        assert result.report is not None
        assert result.report_path is not None
        self.assertEqual(suitability.call_count, 1)
        self.assertIsNone(suitability.call_args.kwargs["draft_analysis"])
        self.assertFalse((result.run_dir / "suitability_draft.raw.json").exists())

    def test_bad_final_reference_fails_real_semantic_validation(self):
        def suitability(**kwargs):
            result = self.suitability(**kwargs)
            if kwargs["quality_analyses"] is not None:
                result.execution.requirements[0].component_refs[0].component_id = "wrong-workflow"
            return result
        with patch.object(stage, "analyze_research_quality", side_effect=self.quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=suitability):
            with self.assertRaisesRegex(ValueError, "unknown component"):
                self.run_stage()
        self.assertEqual(list(self.root.glob("output/*/triage_report.json")), [])

    def test_quality_failure_cancels_sibling_and_preserves_original_error(self):
        started = Event()
        stopped = Event()
        def quality(**kwargs):
            self.assertTrue(started.wait(3))
            raise ValueError("original quality failure")
        def suitability(**kwargs):
            started.set()
            try:
                while not stopped.wait(0.01):
                    kwargs["run_control"].raise_if_cancelled()
            finally:
                stopped.set()
        with patch.object(stage, "analyze_research_quality", side_effect=quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=suitability):
            with self.assertRaisesRegex(ValueError, "original quality failure"):
                self.run_stage()
        self.assertTrue(stopped.is_set())
        record = json.loads(next(self.root.glob("output/*/run.json")).read_text())
        self.assertEqual(record["status"], "failed")

    def test_batch_workflow_limit_failure_isolation_and_stable_reports(self):
        gate = Barrier(2)
        lock = Lock()
        running, maximum = 0, 0
        original_stage = stage.run_quality_suitability_triage
        collected = []
        verified = []

        def collect(**kwargs):
            self.assertEqual(running, 0)  # shared PDF preparation precedes worker launch
            result = collection.collect_triage_input(**kwargs, paper_client=cast(PaperClient, FakePapers()))
            collected.append(result)
            return result

        def run(prepared, **kwargs):
            nonlocal running, maximum
            with lock:
                running += 1
                maximum = max(maximum, running)
            try:
                if prepared.discovery.scope.workflow_id in {"w1", "w2"}:
                    gate.wait(timeout=3)
                return original_stage(prepared, **kwargs)
            finally:
                with lock:
                    running -= 1

        def quality(**kwargs):
            if kwargs["triage_input"].scope.workflow_id == "w1":
                raise ValueError("one workflow fails")
            return self.quality(**kwargs)

        def verify(result, prepared):
            check_triage(result, prepared)
            verified.append(prepared.discovery.scope.workflow_id)

        with patch.object(batch, "collect_triage_input", side_effect=collect), \
                patch.object(stage, "run_quality_suitability_triage", side_effect=run), \
                patch.object(stage, "analyze_research_quality", side_effect=quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=self.suitability):
            result = batch.run_quality_suitability_triage_batch(
                self.config_path, self.license_batch_path,
                result_validator=verify)
        self.assertEqual(maximum, 2)
        self.assertEqual(len(collected), 3)
        self.assertEqual(result["status"], "partial")
        self.assertEqual([i["workflow_id"] for i in result["items"]], ["w1", "w2", "w3"])
        self.assertEqual([i["status"] for i in result["items"]], ["failed", "completed", "completed"])
        self.assertEqual(set(verified), {"w2", "w3"})
        self.assertEqual(json.loads((Path(result["batch_dir"]) / "batch.json").read_text()), result)
        for item in result["items"][1:]:
            report = TriageReport.model_validate_json(Path(item["report_ref"]).read_text())
            self.assertEqual(report.triage_input.scope.workflow_id, item["workflow_id"])
            for ref in report.suitability_analysis.execution.requirements[0].component_refs:
                self.assertIn(item["workflow_id"], ref.component_id)

    def test_batch_interrupt_cancels_running_and_queued_workflows(self):
        def collect(**kwargs):
            return collection.collect_triage_input(**kwargs, paper_client=cast(PaperClient, FakePapers()))

        def blocked_agent(**kwargs):
            while True:
                kwargs["run_control"].raise_if_cancelled()
                Event().wait(0.01)

        with patch.object(batch, "collect_triage_input", side_effect=collect), \
                patch.object(batch, "wait", side_effect=KeyboardInterrupt), \
                patch.object(stage, "analyze_research_quality", side_effect=blocked_agent), \
                patch.object(stage, "analyze_ale_suitability", side_effect=blocked_agent):
            with self.assertRaises(KeyboardInterrupt):
                batch.run_quality_suitability_triage_batch(self.config_path, self.license_batch_path)
        record = json.loads(next(self.root.glob("output/*/batch.json")).read_text())
        self.assertEqual(record["status"], "cancelled")
        self.assertEqual(record["total"], len(record["items"]))
        self.assertEqual([item["status"] for item in record["items"]], ["cancelled"] * 3)
        self.assertEqual(list(self.root.glob("output/**/triage_report.json")), [])

    def test_license_reject_skips_without_model_calls(self):
        self.decision.decision = "reject"
        self.decision_path.write_text(self.decision.model_dump_json(), encoding="utf-8")
        prepared = self.collect("w1")
        assert isinstance(prepared, collection.SkippedTriageInput)
        with patch.object(stage, "analyze_research_quality") as quality, \
                patch.object(stage, "analyze_ale_suitability") as suitability:
            result = stage.run_quality_suitability_triage(prepared, runtime_config=self.runtime)
        quality.assert_not_called()
        suitability.assert_not_called()
        self.assertEqual(result.status, "skipped")
        check_triage(result, prepared)

    def test_draft_cannot_invent_component_ids(self):
        def suitability(**kwargs):
            result = self.suitability(**kwargs)
            result.execution.requirements[0].component_refs = [
                ComponentRef(paper_id="p2", component_kind="experiment", component_id="guessed")]
            return result
        with patch.object(stage, "analyze_research_quality", side_effect=self.quality), \
                patch.object(stage, "analyze_ale_suitability", side_effect=suitability):
            with self.assertRaisesRegex(ValueError, "must not invent"):
                self.run_stage()

    def test_invalid_concurrency_settings_fail_before_agents(self):
        for key in ("max_workflow_workers", "max_quality_workers", "max_codex_processes"):
            for invalid in (0, -1, True, 1.5, "2"):
                with self.subTest(key=key, value=invalid), self.assertRaises(ValueError):
                    stage._runtime({key: invalid})
        with self.assertRaises(ValueError):
            stage._runtime({"parallel_analyses": "true"})

    def test_agent_finalization_disables_search_and_keeps_shared_control(self):
        kwargs = stage._agent_inputs(self.prepared, stage._runtime(self.runtime), stage.CodexRunControl(2))
        quality = self.quality(**kwargs, paper_id="p2")
        binding = stage.PaperQualityAnalysis(paper_id="p2", analysis=quality)
        draft = self.suitability(**kwargs, quality_analyses=None)
        final = self.suitability(**kwargs, quality_analyses=[binding])
        path = self.root / "agent-output.json"
        path.write_text(final.model_dump_json(), encoding="utf-8")
        with patch.object(agents, "run_codex", return_value=path) as runner:
            agents.analyze_ale_suitability(**kwargs, quality_analyses=[binding], draft_analysis=draft,
                budget_profile=self.budget, run_dir=self.root / "agent")
        call = runner.call_args.kwargs
        self.assertEqual(call["web_search"], "disabled")
        self.assertIs(call["run_control"], kwargs["run_control"])
        self.assertIn('"mode": "finalize"', call["prompt"])


if __name__ == "__main__":
    unittest.main()
