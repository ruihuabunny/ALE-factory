"""Structural regression checks for workflow workspace contracts 0.3.

Run from the project root:
    python -m unittest scripts.manual_checks.check_workflow_workspace_contracts -v

Fixtures are synthetic and do not claim actual Git/venv execution, evidence validity,
path isolation or semantic validation. Those gates remain a separate migration.
"""
from __future__ import annotations

from typing import Any
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pydantic import ValidationError

from src.contracts.models.workspace import RepositoryStateRef, WorkspaceRef
from src.contracts.models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from src.contracts.models.env_building_and_baseline_reproduction.env_build import BuiltEnvironment, EnvBuildResult, WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.env_inspection import EnvInspectionResult, WorkflowEnvInspectionResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_common import ReproductionArtifact, ReproductionChange
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import (
    BaselineReproductionHistoryContext, ReproductionArtifactBinding,
    ReproductionAttemptRecord, ReproductionResumeContext,
)
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryExecutionState
from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS, export_schemas, validate_json
from src.contracts.models.env_building_and_baseline_reproduction.workspace_manifest import DirectoryManifest, WorkspaceStateManifest


def ref(name):
    # A deterministic test-only reference; no production artifact is fabricated.
    return {"ref": f"fixtures/{name}", "sha256": hashlib.sha256(name.encode()).hexdigest()}


def evidence(name):
    return {"evidence_id": name, "location": f"fixtures/{name}",
            "summary": "Synthetic structural fixture, not execution evidence", "basis": "declared"}


def fixture(count=3):
    workflow = {"workflow_id": "workflow_1", "definition_ref": ref("workflow.json"),
                "paper_ids": ["paper_1", "paper_2"]}
    repos = [dict(repo_id=name, repo_path=f"repos/{name}", paper_ids=papers,
                  source_id=f"github:{name}", commit_sha=letter * 40,
                  snapshot_ref=f"snapshots/{name}")
             for name, papers, letter in [("model_a", ["paper_1", "paper_2"], "a"),
                                           ("model_b", ["paper_2"], "b"),
                                           ("helper", [], "c")]][:count]
    workspace = dict(workspace_id="ws_1", workspace_ref="workspaces/ws_1",
                     workflow=workflow, repositories=repos, parent_state_ref=None)
    return workflow, repos, workspace


def state(index):
    document = ref(f"state_{index}.json")
    return dict(workspace_id="ws_1", state_id=f"state_{index}",
                manifest_ref=document["ref"], manifest_sha256=document["sha256"])


def repo_state(repo, index):
    return dict(workspace_state_ref=state(index), repo_id=repo["repo_id"])


def environment(repo):
    return dict(environment_id=f"env_{repo['repo_id']}", workspace_id="ws_1",
                repo_id=repo["repo_id"], environment_ref=f"{repo['repo_path']}/.venv",
                managers=["venv", "pip"], platform="Linux test fixture",
                runtimes=[dict(name="python", argv_prefix=[f"/workspaces/ws_1/{repo['repo_path']}/.venv/bin/python"],
                               working_directory=repo["repo_path"], version=None,
                               evidence=[evidence(repo["repo_id"])])],
                manifest_ref=ref(f"{repo['repo_id']}_env.json"), rebuild_recipe_ref=None)


def rows(repos, before=0, after=1):
    return [dict(repository=repo, input_state_ref=repo_state(repo, before),
                 output_state_ref=repo_state(repo, after), environment=environment(repo),
                 capture_gaps=[]) for repo in repos]


def attempt(index=1) -> dict[str, Any]:
    _, repos, workspace = fixture()
    return dict(schema_version="0.3", stage_input_id="stage_input_1", reproduction_id="repro_1",
                input_id=f"input_{index}", attempt_id=f"attempt_{index}", attempt_index=index,
                context_ref=ref("context.json"), env_build_ref=ref("build.json"),
                workspace=workspace, input_state_ref=state(index - 1), output_state_ref=state(index),
                repository_states=rows(repos, index - 1, index), execution_status="blocked",
                stop_reason="Synthetic fixture; no scientific execution", execution_log_ref=None,
                artifacts=[], milestone_executions=[], criterion_evaluations=[], sequences=[],
                checkers=[], changes=[], issues=[], plan_progress=None, summary="Structural fixture")


def attempt_record(index) -> dict[str, Any]:
    result = attempt(index)
    return dict(attempt_index=index, reproduction_id=result["reproduction_id"],
                stage_input_id=result["stage_input_id"], attempt_id=result["attempt_id"],
                input_id=result["input_id"], input_ref=ref(f"input_{index}.json"),
                result_ref=ref(f"attempt_{index}.json"), raw_output_ref=ref(f"raw_{index}.txt"),
                validation_ref=None, contract_status="unavailable", diagnostics=[],
                execution_status=result["execution_status"], input_state_ref=result["input_state_ref"],
                output_state_ref=result["output_state_ref"], repository_states=result["repository_states"],
                execution_log_ref=None, summary="Structural fixture; not semantically validated")


def resume(index) -> dict[str, Any]:
    _, repos, workspace = fixture()
    return dict(workspace=workspace, state_ref=state(index), source_state_refs=[state(index)],
                preparation_log_ref=None, effective_spec_sources=[], pending_checks=["Validate fixture semantics"],
                repository_resumes=[dict(repository=repo, state_ref=repo_state(repo, index),
                    environment=environment(repo), source_state_refs=[repo_state(repo, index)],
                    preparation_log_ref=None, pending_checks=[]) for repo in repos])


def context() -> dict[str, Any]:
    workflow, repos, _ = fixture()
    milestone = dict(milestone_id="prepare", source_milestone_refs=[], objective="Prepare both implementations",
        kind="prepare", purpose="reference_preparation", rationale="Multi-paper fixture", target_refs=[],
        protocol_refs=[], component_refs=[dict(paper_id=paper, component_kind="experiment", component_id="exp_1")
                                         for paper in workflow["paper_ids"]],
        depends_on=[], inputs=[], precondition_refs=[], operation="Use separate repo environments",
        expected_output_refs=[], acceptance_criteria_refs=[], editable_targets=[], evidence_refs=[])
    sequence = dict(sequence_id="sequence_1", source_sequence_refs=[], objective="Joint workflow",
        rationale="Shared workspace, separate runtimes", target_refs=[], protocol_refs=[],
        initial_input_refs=[], milestones=[milestone], final_output_refs=[], completion_criteria_refs=[], evidence_refs=[])
    source = dict(report_ref=ref("report.json"), report_id="report_1",
        upstream_triage={**ref("triage.json"), "report_id": "triage_1", "decision": "review"},
        triage_context_ref=ref("triage_context.json"), input_id="analysis_input", plan_id="plan_1",
        source_id=repos[0]["source_id"], commit_sha=repos[0]["commit_sha"], snapshot_ref=repos[0]["snapshot_ref"],
        scope=dict(scope_id="scope_1", workflow_id=workflow["workflow_id"], paper_ids=workflow["paper_ids"],
                   dataset_ids=[], description="Both papers"), report_status="completed", stop_reason="Planning fixture")
    return dict(schema_version="0.3", workflow=workflow, repositories=repos,
        sequence_repository_bindings=[dict(sequence_id="sequence_1", repositories=repos)], source=source,
        objective="Test structural multi-repo representation", planning_coverage="unknown",
        planning_pending_checks=["Validate plan and reference evidence separately"], sequences=[sequence],
        targets=[], protocols=[], artifacts=[], oracles=[], acceptance_criteria=[], issues=[], resolved_issue_refs=[],
        sequence_groups=[], plan_completion_criteria_refs=[], deferred_items=[], reference_evidence=[])


class WorkflowWorkspaceContractChecks(unittest.TestCase):
    def test_single_and_multiple_repos_use_one_workspace(self):
        for count in (1, 3):
            with self.subTest(repo_count=count):
                _, repos, payload = fixture(count)
                parsed = WorkspaceRef.model_validate(payload)
                self.assertEqual(WorkspaceRef.model_validate_json(parsed.model_dump_json()), parsed)
                self.assertEqual(len(parsed.repositories), count)
                self.assertEqual(parsed.workflow.paper_ids, ["paper_1", "paper_2"])
                refs = [RepositoryStateRef.model_validate(repo_state(repo, 0)) for repo in repos]
                self.assertEqual(len({r.workspace_state_ref.workspace_id for r in refs}), 1)
                self.assertEqual(len({r.repo_id for r in refs}), count)
                for repo in repos:
                    env = BuiltEnvironment.model_validate(environment(repo))
                    self.assertEqual(env.environment_ref, f"{repo['repo_path']}/.venv")
                    self.assertEqual(env.runtimes[0].working_directory, repo["repo_path"])

    def test_state_preserves_separate_git_heads_envs_files_and_failure(self):
        _, repos, _ = fixture()
        entries = []
        for repo in repos[:2]:
            entries.append(dict(repo_id=repo["repo_id"], git=dict(repo_path=repo["repo_path"],
                head_commit_sha=repo["commit_sha"], history=dict(kind="bundle", repository_ref=None,
                retained_ref=None, bundle_ref=ref(f"{repo['repo_id']}.bundle")), tracked_changes="modified",
                diff_ref=ref(f"{repo['repo_id']}.patch"), file_inventory=None),
                environment_manifest_ref=environment(repo)["manifest_ref"], capture_gaps=["Inventory not captured"]))
        entries.append(dict(repo_id="helper", git=None, environment_manifest_ref=None, capture_gaps=["Clone failed"]))
        manifest = WorkspaceStateManifest.model_validate(dict(schema_version="0.3", workspace_id="ws_1",
            state_id="state_1", captured_at="2026-10-09T00:00:00Z", repositories=entries,
            files_manifest_ref=ref("files.json"), deleted_paths=[dict(path="repos/model_a/old-output.json",
            previous_state_ref=state(0), evidence_ref=ref("deletion.json"))],
            capture_gaps=["Inventory not captured", "helper clone failed"]))
        assert manifest.repositories[0].git is not None
        assert manifest.repositories[1].git is not None
        self.assertNotEqual(manifest.repositories[0].git.head_commit_sha, manifest.repositories[1].git.head_commit_sha)
        self.assertNotEqual(manifest.repositories[0].environment_manifest_ref, manifest.repositories[1].environment_manifest_ref)
        self.assertIsNone(manifest.repositories[2].git)
        paths = ["repos/model_a/result.json", "repos/model_b/result.json", "outputs/joint.json"]
        directory = DirectoryManifest.model_validate(dict(schema_version="0.2", root_path=".",
            entries=[dict(path=path, kind="file", content_ref=ref(path), mode=0o644, symlink_target=None)
                     for path in paths], omitted_paths={}, capture_gaps=[]))
        self.assertEqual([e.path for e in directory.entries], paths)
        failed = RepositoryExecutionState.model_validate(dict(repository=repos[2], input_state_ref=None,
            output_state_ref=None, environment=None, capture_gaps=["Clone failed"]))
        self.assertEqual(failed.repository.repo_id, "helper")

    def test_context_keeps_many_to_many_papers_and_explicit_repo_catalog(self):
        parsed = ReproductionContext.model_validate(context())
        self.assertEqual(parsed.repositories[0].paper_ids, ["paper_1", "paper_2"])
        self.assertEqual(parsed.repositories[1].paper_ids, ["paper_2"])
        self.assertEqual(parsed.repositories[2].paper_ids, [])
        self.assertNotEqual(parsed.repositories[1].source_id, parsed.source.source_id)
        self.assertEqual(len(parsed.sequence_repository_bindings[0].repositories), 3)
        components = parsed.sequences[0].milestones[0].component_refs
        self.assertEqual({(c.paper_id, c.component_id) for c in components},
                         {("paper_1", "exp_1"), ("paper_2", "exp_1")})
        self.assertEqual(ReproductionContext.model_validate_json(parsed.model_dump_json()), parsed)

    def test_inspection_and_build_keep_common_workspace_and_separate_envs(self):
        workflow, repos, workspace = fixture(2)
        inspections, builds = [], []
        for repo in repos:
            scope = {**repo, "workflow": workflow, "sequence_ids": ["sequence_1"], "inspection_scope": "Declared inputs"}
            inspection = EnvInspectionResult.model_validate(dict(schema_version="0.3", input_id=f"inspect_{repo['repo_id']}",
                scope=scope, sources=[], requirements=[], setup_instructions=[], issues=[], inspection_status="blocked",
                summary="Synthetic inspection, no claims of completeness"))
            inspections.append(dict(inspection_ref=ref(f"inspect_{repo['repo_id']}.json"), result=inspection))
            build = EnvBuildResult.model_validate(dict(schema_version="0.3", input_id=f"build_input_{repo['repo_id']}",
                build_id=f"build_{repo['repo_id']}", inspection_ref=inspections[-1]["inspection_ref"], scope=scope,
                workspace=workspace, input_state_ref=repo_state(repo, 0), output_state_ref=repo_state(repo, 1),
                execution_status="blocked", execution_log_ref=None, selected_recipe_ids=[], environment=environment(repo),
                checks=[], readiness=[], changes=[], issues=[], summary="Environment fixture, readiness not verified"))
            builds.append(dict(build_ref=ref(f"build_{repo['repo_id']}.json"), result=build))
        common = dict(schema_version="0.3", workflow=workflow, sequence_ids=["sequence_1"], repositories=repos,
                      sequence_repository_bindings=[dict(sequence_id="sequence_1", repositories=repos)])
        inspected = WorkflowEnvInspectionResult.model_validate(dict(**common, input_id="inspect_all", inspections=inspections,
                                                   inspection_status="blocked", summary="Fixture"))
        built = WorkflowEnvBuildResult.model_validate(dict(**common, input_id="build_all", build_id="build_all",
            inspection_ref=ref("inspect_all.json"), workspace=workspace, input_state_ref=state(0), output_state_ref=state(1),
            builds=builds, readiness=[], execution_status="blocked", execution_log_ref=None, summary="Fixture"))
        self.assertEqual(len(inspected.inspections), 2)
        environment_refs = set()
        for build in built.builds:
            assert build.result.workspace is not None
            assert build.result.environment is not None
            self.assertEqual(build.result.workspace.workspace_id, "ws_1")
            environment_refs.add(build.result.environment.environment_ref)
        self.assertEqual(len(environment_refs), 2)

    def test_two_attempts_and_final_result_keep_whole_state_trajectory(self):
        first, second = [BaselineReproductionAttemptResult.model_validate(attempt(i)) for i in (1, 2)]
        records = [ReproductionAttemptRecord.model_validate(attempt_record(i)) for i in (1, 2)]
        handoff = ReproductionResumeContext.model_validate(resume(2))
        history = BaselineReproductionHistoryContext.model_validate(dict(schema_version="0.3", reproduction_id="repro_1",
            stage_input_id="stage_input_1", stage_input_ref=ref("stage_input.json"), next_attempt_index=3,
            context_ref=ref("context.json"), env_build_ref=ref("build.json"), history_index_ref=ref("index.json"),
            latest=records[1], latest_result=second, history=[records[0]], history_results={"attempt_1": first},
            resume=handoff, artifact_bindings=[], repair_targets=[], budget=dict(constraints_ref=ref("constraints.json"),
                ledger_ref=ref("ledger.json"), snapshot_at="2026-10-09T00:00:00Z", attempt_limit=3, attempts_started=2,
                attempts_remaining=1, resources=[], dispatch_status="unconfirmed", reason="Test fixture, not a runtime ledger"),
            loop=dict(consecutive_no_progress=0, no_progress_limit=None, consecutive_repeated_attempts=0,
                repeated_attempt_limit=None, decision="reconcile", reason="Validate runtime facts", decision_ref=ref("loop.json")),
            summary="Two attempts share one workspace"))
        self.assertEqual(first.output_state_ref, second.input_state_ref)
        self.assertEqual(history.resume.state_ref, second.output_state_ref)
        for repo in handoff.repository_resumes:
            assert repo.state_ref is not None
            self.assertEqual(repo.state_ref.workspace_state_ref, handoff.state_ref)
        final = attempt(2)
        for key in ("stage_input_id", "attempt_id", "attempt_index", "plan_progress"):
            del final[key]
        final.update(input_id="stage_input_1", input_state_ref=state(0), repository_states=rows(fixture()[1], 0, 2),
                     attempt_index_ref=ref("index.json"), source_attempt_refs=[ref("attempt_1.json"), ref("attempt_2.json")],
                     plan_completion=None, provenance=[])
        result = BaselineReproductionResult.model_validate(final)
        self.assertEqual(result.output_state_ref, history.resume.state_ref)
        self.assertEqual(result.input_state_ref, first.input_state_ref)
        self.assertNotIn("environment", result.model_dump())

    def test_cross_repo_handoff_retains_origin_and_explicit_destination(self):
        artifact = ReproductionArtifact.model_validate(dict(instance_id="artifact_1", artifact_id=None,
            content_kind="file", content_ref=ref("output.json"), repository_ids=["model_a"],
            captured_state_ref=state(1), source_record_ref=None, description="Producer output"))
        binding = ReproductionArtifactBinding.model_validate(dict(binding_id="binding_1",
            source_record_ref=dict(document_ref=ref("attempt_1.json"), pointer="/artifacts/0"), artifact=artifact,
            availability="present", repository_ids=["model_b"], workspace_paths=["repos/model_b/input.json"],
            checked_state_ref=state(2), evidence=[evidence("handoff")], usage_note="Consumer copy; must recheck applicability"))
        self.assertEqual(binding.artifact.repository_ids, ["model_a"])
        self.assertEqual(binding.repository_ids, ["model_b"])
        self.assertNotEqual(binding.artifact.captured_state_ref, binding.checked_state_ref)
        for repo, path in [("model_b", "repos/model_b/config.json"), (None, "outputs/joint.json")]:
            change = ReproductionChange.model_validate(dict(change_id="change_1", kind="configuration", execution_id=None,
                workspace_id="ws_1", repo_id=repo, description="Fixture", affected_paths=[path], patch_ref=None,
                method_impact="unknown", impact_reason="Not evaluated", evidence=[evidence("change")]))
            self.assertEqual(change.repo_id, repo)

    def test_rejects_legacy_anchor_and_implicit_empty_repo_records(self):
        workspace = fixture()[2]
        legacy = dict(workspace_id="ws_1", workspace_ref="workspaces/ws_1", source_id="old",
                      source_commit_sha="a" * 40, source_snapshot_ref="old/snapshot", parent_state_ref=None)
        with self.assertRaises(ValidationError):
            WorkspaceRef.model_validate(legacy)
        for mutation in (lambda p: p.update(schema_version="0.1"), lambda p: p.update(environment=None),
                         lambda p: p.update(repository_states=[]), lambda p: p.pop("repository_states"),
                         lambda p: p["repository_states"][0].update(workspace=workspace),
                         lambda p: p["repository_states"][0].update(input_state_ref=state(0))):
            payload = attempt()
            mutation(payload)
            with self.subTest(payload_keys=list(payload)), self.assertRaises(ValidationError):
                BaselineReproductionAttemptResult.model_validate(payload)
        for field in ("workflow", "repositories", "sequence_repository_bindings"):
            payload = context()
            del payload[field]
            with self.subTest(missing=field), self.assertRaises(ValidationError):
                ReproductionContext.model_validate(payload)
        with self.assertRaises(ValidationError):
            ReproductionContext.model_validate({**context(), "schema_version": "0.2"})
        with self.assertRaises(ValidationError):
            WorkspaceStateManifest.model_validate(dict(schema_version="0.2", workspace_id="ws_1", state_id="state_1",
                captured_at="2026-10-09T00:00:00Z", git=None, environment_manifest_ref=None,
                files_manifest_ref=None, deleted_paths=[], capture_gaps=[]))
        for model, payload, field in [(ReproductionResumeContext, resume(1), "repository_resumes"),
                                      (ReproductionAttemptRecord, attempt_record(1), "repository_states")]:
            payload[field] = []
            with self.assertRaises(ValidationError):
                model.model_validate(payload)

    def test_exported_schemas_are_current_and_all_refs_resolve(self):
        schema_root = Path(__file__).resolve().parents[2] / "schemas"
        with TemporaryDirectory() as temporary:
            paths = export_schemas(temporary)
            self.assertEqual(len(paths), len(CONTRACT_MODELS))
            for path in paths:
                with self.subTest(schema=path.name):
                    schema = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual(schema, json.loads((schema_root / path.parent.name / path.name).read_text(encoding="utf-8")))
                    def walk(node):
                        if isinstance(node, dict):
                            if "$ref" in node:
                                pointer = node["$ref"]
                                self.assertTrue(pointer.startswith("#/"))
                                target = schema
                                for part in pointer[2:].split("/"):
                                    target = target[part.replace("~1", "/").replace("~0", "~")]
                            for value in node.values():
                                walk(value)
                        elif isinstance(node, list):
                            for value in node:
                                walk(value)
                    walk(schema)
            parsed = validate_json("workspace_ref", json.dumps(fixture()[2]))
            assert isinstance(parsed, WorkspaceRef)
            self.assertEqual(len(parsed.repositories), 3)


if __name__ == "__main__":
    unittest.main()
