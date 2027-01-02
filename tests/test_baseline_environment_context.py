"""Stage 5 prompt projections, without a live model or workspace execution."""

import unittest
from pathlib import Path

from src.agents import env_building_and_baseline_reproduction as agent
from src.contracts.models.env_building_and_baseline_reproduction.run import export_schemas, validate_json
from src.contracts.validation.env_building_and_baseline_reproduction.agent_context import prepare_agent_context
from src.stages.env_building_and_baseline_reproduction.connect_reproduction_history_context import initial_reproduction_resume
from workflow_workspace_fixtures import WorkflowFixture, evidence, model


def check(key, status, *, kind="dependency", requirements=(), pending=()):
    return dict(check_id=key, kind=kind, sequence_id="s", requirement_ids=list(requirements),
                required_for_readiness=False, checked_state_ref=None,
                result=dict(status=status, scope="import", reason=key, pending_checks=list(pending)))


def issue(description, status, *, checks=(), originals=()):
    return dict(issue_id=description, inspection_issue_ids=list(originals), status=status,
                description=description, check_ids=list(checks), disposition="Install development headers",
                next_stage=None, evidence=[])


class BaselineEnvironmentContextTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self)
        self.unit = self.f.build["builds"][0]["result"]
        self.source = self.f.inspection["inspections"][0]["result"]
        self.source.update(inspection_status="partial", sources=[
            dict(env_source_id=path, path=path, kind=kind, ecosystem=tool, read_status="read",
                 inspected_scope="FULL_INSPECTION_ONLY", referenced_paths=[])
            for path, kind, tool in [
                ("requirements.txt", "manifest", "pip"), ("pyproject.toml", "manifest", "uv"),
                ("CMakeLists.txt", "build_script", "CMake"), ("main.cpp", "source_code", "C++"),
            ]
        ], requirements=[
            dict(requirement_id=key, kind="package", role=role, ecosystem="pip", specification=spec,
                 basis="declared", applicability="runtime", source_ids=["requirements.txt"],
                 evidence=[evidence(key)])
            for key, role, spec in [("lib", "requirement", "pycairo>=1"), ("pin", "constraint", "numpy<2")]
        ], issues=[dict(issue_id="missing", kind="missing_declaration", description="Unconfirmed MPI",
                        impact="import", source_ids=[], requirement_ids=[], required_follow_up="Probe MPI",
                        evidence=[])])

    def test_router_and_selected_worker_use_only_outstanding_environment_evidence(self):
        self.unit.update(execution_status="completed", summary="FULL_BUILD_ONLY", checks=[
            check("old", "fail"), check("repaired", "pass"), check("plot", "pass", requirements=["lib"]),
            check("compile", "fail", kind="compilation", pending=["Install Fortran"]),
            check("model", "unknown", kind="smoke_test", pending=["Run scientific model"]),
        ], issues=[issue("MPI repaired", "resolved", checks=["old", "repaired"], originals=["missing"]),
                   issue("Cairo missing", "deferred", checks=["plot"]), issue("PDF unavailable", "open")])
        fixed, context, build, history = self.f.inputs()
        inspection = model("workflow_env_inspection_result", self.f.inspection)
        for selected in (None, ["a"]):
            with self.subTest(selected=selected):
                view = prepare_agent_context(build, history, worker_repo_ids=selected, inspection=inspection)
                self.assertEqual(validate_json("agent_context", view.model_dump_json()), view)
                sections = dict(agent._baseline_sections(
                    fixed, context, build.model_dump(mode="json"), history.model_dump(mode="json"),
                    worker_repo_ids=selected, agent_context=view))
                rows = sections["initial_WorkflowEnvBuildResult"]["repositories"]
                self.assertEqual([r["scope"]["repo_id"] for r in rows], selected or ["a", "b", "helper"])
                self.assertNotIn("FULL_", str(rows))
                gaps = rows[0]["unresolved_dependencies"]
                self.assertEqual([g["description"] for g in gaps], ["Cairo missing", "compile"])
                self.assertEqual(gaps[0]["related_requirements"], ["pycairo>=1"])
                self.assertEqual(gaps[0]["sequence_ids"], ["s"])
                if selected is None:
                    self.assertNotIn("dependencies", rows[0])
                    self.assertNotIn("follow_up", gaps[0])
                else:
                    deps = rows[0]["dependencies"]
                    self.assertEqual([f["path"] for f in deps["files"]],
                                     ["requirements.txt", "pyproject.toml", "CMakeLists.txt"])
                    self.assertEqual(deps["files"][-1]["ecosystem"], "CMake")
                    self.assertEqual(deps["requirements"], ["pycairo>=1"])
                    self.assertEqual(deps["constraints"], ["numpy<2"])
                    self.assertEqual(deps["managers"], ["venv", "pip"])
                    self.assertEqual(gaps[0]["follow_up"], ["Install development headers"])
                    self.assertEqual(gaps[1]["follow_up"], ["Install Fortran"])
        self.assertEqual(len(build.builds[0].result.checks), 5)

    def test_initial_resume_does_not_reopen_resolved_or_duplicate_diagnosed_checks(self):
        self.unit.update(checks=[
            check("mpi-original", "fail"), check("probe", "unknown", pending=["Run the actual model"]),
            check("compiler", "fail"), check("optional", "not_applicable"),
        ], issues=[issue("MPI repaired", "resolved", checks=["mpi-original"]),
                   issue("Needs model input", "deferred", checks=["probe"])])
        _, _, build, _ = self.f.inputs()
        before = build.model_dump_json()
        resume = initial_reproduction_resume(build)
        pending = resume.repository_resumes[0].pending_checks
        self.assertIn("compiler: compiler", pending)
        self.assertIn("Run the actual model", pending)
        self.assertTrue(any("Needs model input" in text for text in pending))
        for item in ("mpi-original", "probe: probe", "optional: optional"):
            self.assertNotIn(item, str(resume.pending_checks))
            self.assertNotIn(item, str(pending))
        self.assertEqual(build.model_dump_json(), before)

    def test_prompt_deduplicates_only_exact_repo_rollups_without_changing_resume(self):
        fixed, context, build, history = self.f.inputs()
        resume = history.resume
        resume.repository_resumes[0].pending_checks = ["Check MPI"]
        resume.pending_checks = ["a: Check MPI", "b: Check MPI", "a: Check MPI ABI", "Check MPI"]
        original = history.model_dump(mode="json")
        for selected in (None, ["a"]):
            sections = dict(agent._baseline_sections(
                fixed, context, build.model_dump(mode="json"), original, worker_repo_ids=selected))
            view = sections["BaselineReproductionHistoryContext"]["resume"]
            self.assertEqual(view["pending_checks"], ["b: Check MPI", "a: Check MPI ABI", "Check MPI"])
            self.assertEqual(view["repository_resumes"], original["resume"]["repository_resumes"])
            self.assertEqual(original, history.model_dump(mode="json"))

    def test_resumed_workflow_keeps_inspection_for_unbuilt_repo(self):
        self.f.build["builds"].pop(0)
        self.f.build["inspection_ref"] = self.f.save(self.f.inspection)
        _, _, build, history = self.f.inputs()
        view = prepare_agent_context(build, history, worker_repo_ids=["a"], read_document=self.f.reader)
        row, = view.environment.repositories
        self.assertIsNone(row.build_status)
        self.assertEqual(row.dependencies.requirements, ["pycairo>=1"])
        self.assertEqual(row.unresolved_dependencies[0].follow_up, ["Probe MPI"])

    def test_single_repo_fallback_and_interrupted_build(self):
        self.unit.update(inspection_ref=self.f.save(self.source), issues=[issue("Missing compiler", "open")])
        _, _, build, history = self.f.inputs()
        unit = build.builds[0].result
        for reader in (self.f.reader, None):
            env = prepare_agent_context(unit, history, worker_repo_ids=["a"], read_document=reader).environment
            self.assertEqual(env.inspection_status, "partial" if reader else None)
            self.assertEqual(env.unresolved_dependencies[0].description, "Missing compiler")
            self.assertEqual(len(env.unresolved_dependencies), 2 if reader else 1)

    def test_older_rejected_result_recovers_log_from_store_without_rewriting_ledger(self):
        log = self.f.save(b"solver failed")
        result = self.f.attempt()
        result.update(summary="Inputs prepared, solver failed", execution_log_ref=log)
        old = self.f.retain(result, status="needs_revision")
        self.f.retain()
        self.f.history["history_results"] = {}
        _, _, build, history = self.f.inputs()
        before = history.model_dump_json()
        for selected in (None, ["a"]):
            view = prepare_agent_context(build, history, worker_repo_ids=selected, read_document=self.f.reader)
            previous, = view.history
            self.assertEqual(previous.result_ref.ref, old["result_ref"]["ref"])
            self.assertEqual(previous.contract_status, "needs_revision")
            self.assertEqual(previous.summary, result["summary"])
            self.assertEqual(self.f.reader(previous.execution_log_ref), b"solver failed")
        del self.f.documents[log["ref"]]
        view = prepare_agent_context(build, history, worker_repo_ids=["a"], read_document=self.f.reader)
        self.assertIsNone(view.history[0].execution_log_ref)
        self.assertEqual(view.history[0].result_ref.ref, old["result_ref"]["ref"])
        self.assertEqual(history.model_dump_json(), before)

    def test_exported_schema_matches_registered_contract(self):
        paths = export_schemas(self.f.root)
        schema = next(p for p in paths if p.name == "agent_context.schema.json")
        checked_in = Path(__file__).resolve().parents[1] / "schemas" / schema.relative_to(self.f.root)
        self.assertEqual(schema.read_bytes(), checked_in.read_bytes())
