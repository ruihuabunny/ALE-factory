"""Offline integration of real grants/locks, adapters, collectors and state records.

Only VM transport is substituted. Any local commands below run on synthetic test
repositories. These tests do not assert real Docker mount/network enforcement.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4
from pydantic import BaseModel

from workflow_workspace_fixtures import WorkflowFixture, model
from src.agents import env_building_and_baseline_reproduction as agent
from src.config.config_loader import load_baseline_reproduction_config, baseline_runtime_snapshot
from src.config.sandbox_options import BaselineSandboxOptions
from src.contracts.environment_capture import CACHE_DIRECTORY_NAMES, ENVIRONMENT_DIRECTORY_ROOTS
from src.contracts.models.workspace import WorkspaceRef
from src.contracts.models.reproducibility_analysis.common import DocumentRef
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.runtime.codex_runner import CodexRunControl, CodexRunCancelled
from src.sandbox.resources import SbxPathMapping
from src.sandbox.runner import SandboxSession, SandboxCommandResult, SandboxCleanupError, SbxOptions
from src.sandbox import workspace as files
from src.stages.env_building_and_baseline_reproduction import sandbox_execution as sx, workspace_state
from src.stages.env_building_and_baseline_reproduction.stage_records import (
    workspace_session, workspace_exclusive, repository_access, LockUsageError,
)


class FixtureSession(SandboxSession):
    def __init__(self, spec, directory, options):
        self.spec, self.state_dir, self.options = spec, directory, options
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.name = "fixture-" + directory.name
        self.stopped = not options.workflow_lifetime
        self.idle = True
        self.stop_count = 0
        self.fail_stop = False
        self.calls = []

    @property
    def quiescent(self):
        return self.idle or self.stopped

    def stop(self):
        if self.fail_stop:
            raise SandboxCleanupError("fixture stop unconfirmed", name=self.name, state_dir=self.state_dir)
        self.stop_count += 1
        self.stopped = True
        self.idle = True

    def run(self, argv, *, cwd, timeout_s, stdin=None, cancel_check=None, check=False, **kwargs):
        if cancel_check:
            cancel_check()
        self.stopped = False
        self.idle = False
        self.calls.append(tuple(argv))
        assert self.options.paths.wsl_distribution is None, "Only native paths in synthetic local commands"
        # This fixture must never be used against an external/user repository.
        result = subprocess.run(argv, cwd=cwd, input=stdin, capture_output=True, timeout=timeout_s)
        operation = self.state_dir / "operations" / uuid4().hex
        operation.mkdir(parents=True)
        stdout, stderr, record = operation / "stdout.bin", operation / "stderr.bin", operation / "command.json"
        stdout.write_bytes(result.stdout)
        stderr.write_bytes(result.stderr)
        record.write_text("{}")
        self.idle = self.options.workflow_lifetime
        return SandboxCommandResult(sandbox_name=self.name, argv=tuple(argv), guest_cwd=str(cwd),
            returncode=result.returncode, elapsed_s=0, stdout_path=stdout, stderr_path=stderr, record_path=record)


SOLVER_PATHS = (
    "GRB_LICENSE_FILE=/home/agent/gurobi.lic",
    "MOSEKLM_LICENSE_FILE=/home/agent/mosek/mosek.lic",
    "COPT_LICENSE_DIR=/home/agent/copt/client.ini",
)


class WiringTests(unittest.TestCase):
    def setUp(self):
        self.f = WorkflowFixture(self, count=2)
        self.ws = WorkspaceRef.model_validate(self.f.ws)
        self.manager = sx.WorkflowSandbox(self.ws, directory=self.f.root / "run" / "sandbox",
            snapshots={r["repo_id"]: Path(r["snapshot_ref"]) for r in self.f.repos},
            options=BaselineSandboxOptions(sbx_bin="sbx"), read_document=self.f.reader)
        self.sessions = []
        self.reused = []
        self.fail_close = False
        self.enterContext(patch.object(sx, "sandbox_session", self.session))
        self.enterContext(patch.object(files, "sandbox_session", self.session))
        self.owner = self.enterContext(workspace_session(self.ws, run_id="fixture"))
        self.addCleanup(self.manager.close)

    @contextmanager
    def session(self, spec, *, state_dir, options=None, reuse=False):
        execution = FixtureSession(spec, state_dir, options or SbxOptions())
        self.sessions.append(execution)
        self.reused.append(reuse)
        try:
            yield execution
        finally:
            execution.fail_stop = self.fail_close
            execution.stop()

    def test_one_workflow_vm_survives_grant_changes_until_owner_closes(self):
        with repository_access(self.owner, read_repo_ids=["b"], write_repo_ids=["a"]) as access:
            with self.manager.borrow(access, write_repo_ids=["a"]) as first:
                grant = {m.host_path: m.mode for m in first.spec.mounts}
                self.assertEqual(grant[self.f.workspace / "repos/a"], "rw")
                self.assertEqual(grant[self.f.workspace / "repos/b"], "rw")
                self.assertNotIn(self.f.workspace, grant)
                self.assertNotIn(self.manager.directory.parent, grant)
                self.assertEqual(grant[Path(self.f.repos[0]["snapshot_ref"])], "ro")
            with self.manager.borrow(access, write_repo_ids=["a"]) as repeated:
                self.assertIs(first, repeated)
            with self.manager.borrow(access) as readonly:
                self.assertIs(first, readonly)
                self.assertFalse(readonly.stopped)
        self.assertEqual(self.reused, [False])
        self.assertEqual(first.stop_count, 0)
        self.manager.close()
        self.manager.close()
        self.assertEqual(first.stop_count, 1)

    def test_snapshot_grant_cannot_expose_factory_parent(self):
        self.manager.snapshots["a"] = self.manager.factory_root
        with workspace_exclusive(self.owner) as access:
            with self.assertRaisesRegex(ValueError, "factory"), self.manager.borrow(access):
                pass
        self.assertEqual(self.sessions, [])

    def test_stale_and_insufficient_locks_never_open_vm(self):
        with repository_access(self.owner, read_repo_ids=["a"]) as access:
            with self.assertRaises(LockUsageError), self.manager.borrow(access, write_repo_ids=["a"]):
                pass
        with self.assertRaises(LockUsageError), self.manager.borrow(access):
            pass
        self.assertEqual(self.sessions, [])

    def test_unconfirmed_job_cleanup_blocks_capture_and_later_dispatch(self):
        with workspace_exclusive(self.owner) as access:
            with self.assertRaises(SandboxCleanupError), self.manager.borrow(access, write_repo_ids=["a"]) as execution:
                execution.idle = False
            with self.assertRaises(SandboxCleanupError), self.manager.git(access, timeout_s=10):
                self.fail("collector must not start")
            with self.assertRaises(SandboxCleanupError), self.manager.borrow(access):
                self.fail("new dispatch must not start")
        self.assertEqual(len(self.sessions), 1)
        self.assertTrue(list(self.manager.directory.glob("quarantine-*.json")))

    def test_input_documents_are_hash_verified_readonly_copies(self):
        reference = self.f.save({"description": "immutable stage input"})
        calls = []
        def method(**arguments):
            calls.append(arguments)
            return "ok"
        with workspace_exclusive(self.owner) as access:
            result = self.manager.call(method, access=access, runtime_context={}, request={"document": reference})
        self.assertEqual(result, "ok")
        row = calls[0]["runtime_context"]["sandbox_execution"]["documents"][0]
        self.assertEqual(row["ref"], reference["ref"])
        self.assertEqual(sha256(Path(row["guest_path"]).read_bytes()).hexdigest(), reference["sha256"])
        self.assertNotEqual(row["ref"], row["guest_path"])
        mounts = {m.host_path: m.mode for m in calls[0]["execution"].spec.mounts}
        self.assertEqual(mounts[self.manager.directory / "inputs"], "ro")

    def test_document_indexes_preserve_versions_and_missing_reference_diagnostics(self):
        old = self.f.save(b"old bytes")
        captured = []

        def method(**arguments):
            runtime = arguments["runtime_context"]
            descriptor = runtime["sandbox_execution"]["documents_index"]
            path = Path(descriptor["guest_path"])
            captured.append((path, path.read_bytes(), json.loads(path.read_bytes())))
            return "ok"

        with workspace_exclusive(self.owner) as access:
            self.manager.call(method, access=access, runtime_context={}, request=old)
            self.f.documents[old["ref"]] = b"new bytes"
            new = dict(ref=old["ref"], sha256=sha256(b"new bytes").hexdigest())
            missing = dict(ref="fixture://missing-document", sha256="0" * 64)
            copies = [dict(source=old, stored=self.manager.input_copies[(old["ref"], old["sha256"])].model_dump(mode="json"))]
            self.manager.call(method, access=access, runtime_context={"material_copies": copies},
                              request=[old, new, missing])
        first_path, first_bytes, _ = captured[0]
        second_path, _, index = captured[1]
        self.assertNotEqual(first_path, second_path)
        self.assertEqual(first_path.read_bytes(), first_bytes)
        for ref, expected in ((old, b"old bytes"), (new, b"new bytes")):
            row = next(row for row in index["documents"]
                       if row["ref"] == ref["ref"] and row["sha256"] == ref["sha256"])
            self.assertEqual(Path(row["guest_path"]).read_bytes(), expected)
        self.assertEqual(index["material_copies"], copies)
        self.assertIn(missing["ref"], [row["ref"] for row in index["document_diagnostics"]])
        mounts = {m.host_path: m.mode for m in self.sessions[0].spec.mounts}
        self.assertEqual(mounts[first_path.parent], "ro")

    def test_router_skips_materialization_for_direct_and_wrapped_calls(self):
        fixed, context, build, history = self.f.inputs()
        history_ref = self.f.save(history.model_dump(mode="json"))
        request = dict(request_id="route", history_context_ref=history_ref, allowed_actions=["stop"])
        raw = dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction",
            request_id="route", context_ref=fixed["context_ref"], history_context_ref=history_ref,
            action="stop", sequence_ids=[], milestone_refs=[], work_ids=[], instructions=[],
            expected_progress=None, reason="Input gaps", stop_reason="blocked")
        runtime = self.f.runtime()
        missing = dict(ref="fixture://router-must-not-open-this", sha256="0" * 64)
        runtime["material_copies"] = [dict(source=missing, stored=missing)]
        runtime["git_checkpoints"] = dict(operation_feedback=dict(
            requests=[{"operation": "commit", "repo_id": "a"}],
            results=[{"status": "failed", "error": "capture unavailable"}]))
        before = deepcopy(runtime)
        # A previous worker's diagnostics must not leak into the router either.
        self.manager.document_diagnostics = [dict(ref=missing["ref"], reason="Input expansion byte limit reached")]
        inputs_before = set((self.manager.directory / "inputs").iterdir())

        def section(prompt, name):
            return json.loads(prompt.split(f"### {name}\n\n```json\n", 1)[1].split("\n```", 1)[0])

        def fake_codex(**arguments):
            view = section(arguments["prompt"], "router_runtime_context")
            for path in SOLVER_PATHS:
                self.assertNotIn(path, arguments["prompt"])
            self.assertNotIn("material_copies", view)
            for key in ("documents", "documents_index", "document_diagnostics"):
                self.assertNotIn(key, view["sandbox_execution"])
            self.assertEqual(view["git_checkpoints"], runtime["git_checkpoints"])
            self.assertEqual(section(arguments["prompt"], "routing_request"), request)
            arguments["output_validator"](json.dumps(raw))
            return self.f.root / "already-parsed.json"

        def wrapped_router(**arguments):
            return agent.route_baseline_reproduction(**arguments)

        with workspace_exclusive(self.owner) as access, \
                patch.object(self.manager, "_documents", side_effect=AssertionError("Router expanded materials")), \
                patch.object(agent, "run_codex", side_effect=fake_codex) as run:
            for wrapped in (False, True):
                with self.subTest(wrapped=wrapped):
                    arguments = dict(stage_input=fixed, reproduction_context=context, env_build_result=build,
                        history_context=history, request=request, runtime_context=runtime,
                        workspace=self.f.workspace, run_dir=self.f.root / f"route-{wrapped}", timeout_s=10)
                    if wrapped:
                        result = sx.call_agent(wrapped_router, sandbox=self.manager, access=access,
                            agent_role="route_baseline_reproduction", **arguments)
                    else:
                        result = self.manager.call(agent.route_baseline_reproduction, access=access, **arguments)
                    self.assertEqual(result.action, "stop")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(set((self.manager.directory / "inputs").iterdir()), inputs_before)
        self.assertEqual(runtime, before)

    def test_workers_read_large_file_maps_through_the_mounted_index(self):
        runtime = self.f.runtime()
        copies = []
        for number in range(1200):
            raw = f"material-{number}".encode()
            stored = self.f.save(raw)
            source = dict(ref="/original/" + ("long-directory/" * 50) + str(number), sha256=stored["sha256"])
            self.f.documents[source["ref"]] = raw
            copies.append(dict(source=source, stored=stored))
        runtime["material_copies"] = copies
        runtime["git_checkpoints"] = dict(input_commits={"a": "a" * 40},
            operation_feedback=dict(requests=[{"operation": "commit", "repo_id": "a"}], results=[]),
            pending_operations=[{"attempt_id": "old", "request_index": 0}])
        before = deepcopy(runtime)
        self.assertGreater(len(json.dumps(copies)), 1048576)
        fixed, context, build, history = self.f.inputs()

        def section(prompt, name):
            return json.loads(prompt.split(f"### {name}\n\n```json\n", 1)[1].split("\n```", 1)[0])

        def fake_codex(**arguments):
            prompt = arguments["prompt"]
            view = section(prompt, "runtime_context")
            for path in SOLVER_PATHS:
                self.assertEqual(prompt.count(path), 1)
            self.assertIn("实际运行的求解器进程", prompt)
            self.assertNotIn("history.resume.repository_resumes", prompt)
            self.assertNotIn("material_copies", view)
            self.assertNotIn("documents", view["sandbox_execution"])
            self.assertNotIn("document_diagnostics", view["sandbox_execution"])
            self.assertLess(len(prompt), 1048576)
            self.assertEqual(view["git_checkpoints"], runtime["git_checkpoints"])
            self.assertEqual(section(prompt, "BaselineReproductionHistoryContext"),
                             history.model_dump(mode="json", exclude={"latest_result", "history_results"}))
            self.assertIn("不要 cat 整份索引", prompt)
            descriptor = view["sandbox_execution"]["documents_index"]
            index = json.loads(Path(descriptor["guest_path"]).read_bytes())
            self.assertEqual(descriptor["document_count"], len(index["documents"]))
            self.assertEqual(index["material_copies"], copies)
            target = copies[-1]["source"]
            row = next(row for row in index["documents"]
                       if row["ref"] == target["ref"] and row["sha256"] == target["sha256"])
            self.assertEqual(Path(row["guest_path"]).read_bytes(), b"material-1199")
            arguments["output_validator"](json.dumps(self.f.attempt()))
            return self.f.root / "already-parsed.json"

        with workspace_exclusive(self.owner) as access, patch.object(agent, "run_codex", side_effect=fake_codex):
            for action in ("reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence"):
                with self.subTest(action=action):
                    request = self.f.request()
                    request["action"] = action
                    if action.endswith("milestone"):
                        request["milestone_refs"] = [dict(sequence_id="s", milestone_id="m")]
                    self.manager.call(getattr(agent, action), access=access, write_repo_ids=["a", "b"],
                        stage_input=fixed, reproduction_context=context, env_build_result=build,
                        history_context=history, request=request, runtime_context=runtime,
                        workspace=self.f.workspace, run_dir=self.f.root / action, timeout_s=10)
        self.assertEqual(runtime, before)

    def test_generated_documents_are_published_after_job_idle_and_raw_output_survives(self):
        class Result(BaseModel):
            manifest_ref: DocumentRef
        repo = self.f.workspace / "repos/a"
        path = repo / "environment.json"
        child = repo / "command.log"
        child.write_bytes(b"captured command evidence")
        child_ref = dict(ref=str(child), sha256=sha256(child.read_bytes()).hexdigest())
        raw = json.dumps(dict(packages={"fixture": "1"}, log_ref=child_ref)).encode()
        path.write_bytes(raw)
        candidate = Result(manifest_ref=DocumentRef(ref=str(path), sha256=sha256(raw).hexdigest()))
        logs = self.manager.directory.parent / "call"
        def method(**arguments):
            execution = arguments["execution"]
            execution.stopped = False
            target = logs / "codex-fixture"
            target.mkdir(parents=True)
            (target / "result.json").write_text(candidate.model_dump_json())
            return candidate
        with workspace_exclusive(self.owner) as access:
            result = self.manager.call(method, access=access, write_repo_ids=["a"], runtime_context={}, run_dir=logs)
        self.assertTrue(self.sessions[-1].quiescent)
        self.assertFalse(Path(result.manifest_ref.ref).is_relative_to(self.f.workspace))
        self.assertEqual(Path(result.manifest_ref.ref).read_bytes(), raw)
        original = json.loads((logs / "codex-fixture/agent_result.json").read_text())
        self.assertEqual(original["manifest_ref"]["ref"], str(path))
        path.write_text("later mutation")
        self.assertEqual(Path(result.manifest_ref.ref).read_bytes(), raw)
        child.write_text("later log mutation")
        preserved = self.manager.output_copies[(child_ref["ref"], child_ref["sha256"])]
        self.assertEqual(Path(preserved.ref).read_bytes(), b"captured command evidence")

    def test_followup_evidence_is_retained_without_discarding_result_for_missing_reference(self):
        repo = self.f.workspace / "repos/a"
        evidence = repo / "followup-check.log"
        evidence.write_bytes(b"actual repair check")
        missing = dict(ref=str(repo / "missing-check.log"), sha256="0" * 64)
        raw = self.f.attempt()
        raw["git_operation_followups"] = [dict(attempt_id="older", request_index=0,
            status="resolved", note="Record check evidence.", evidence_refs=[
                dict(ref=str(evidence), sha256=sha256(evidence.read_bytes()).hexdigest()), missing])]
        candidate = BaselineReproductionAttemptResult.model_validate(raw)
        logs = self.manager.directory.parent / "followup-call"

        def method(**arguments):
            target = logs / "codex-fixture"
            target.mkdir(parents=True)
            (target / "result.json").write_text(candidate.model_dump_json())
            return candidate

        with workspace_exclusive(self.owner) as access:
            result = self.manager.call(method, access=access, write_repo_ids=["a"], runtime_context={}, run_dir=logs)
        refs = result.git_operation_followups[0].evidence_refs
        self.assertFalse(Path(refs[0].ref).is_relative_to(self.f.workspace))
        self.assertEqual(refs[1].model_dump(), missing)
        evidence.write_text("later modification")
        self.assertEqual(Path(refs[0].ref).read_bytes(), b"actual repair check")

    def test_environment_prompts_keep_solver_paths_in_project_image_only(self):
        repo = self.f.repos[0]
        inspection = self.f.inspection["inspections"][0]["result"]
        build = self.f.build["builds"][0]["result"]
        build_request = {k: build[k] for k in ("input_id", "build_id", "inspection_ref", "workspace", "input_state_ref")}
        runtime = dict(snapshot_root=repo["snapshot_ref"], repository_runtime=[dict(
            repository=repo, workspace_id=None, workspace_root=None, snapshot_root=repo["snapshot_ref"])])
        prompts = []

        def fake_codex(**arguments):
            prompts.append(arguments["prompt"])
            arguments["output_validator"](json.dumps(inspection if "### inspection_request" in arguments["prompt"] else build))
            return self.f.root / "already-parsed.json"

        with workspace_exclusive(self.owner) as access, patch.object(agent, "run_codex", side_effect=fake_codex):
            def inspect(manager, folder):
                manager.call(agent.inspect_environment, access=access, runtime_context=runtime,
                    workspace=repo["snapshot_ref"], run_dir=self.f.root / folder, timeout_s=10,
                    request=dict(input_id=inspection["input_id"], scope=inspection["scope"], id_namespace="inspect",
                                 reproduction_context=self.f.context))
            inspect(self.manager, "inspection")
            self.manager.call(agent.build_environment, access=access, write_repo_ids=["a"],
                inspection_result=model("env_inspection_result", inspection), runtime_context=self.f.runtime(),
                workspace=self.f.workspace, run_dir=self.f.root / "build", timeout_s=10,
                request=dict(build_request, id_namespace="build", reproduction_context=self.f.context))
            custom = sx.WorkflowSandbox(self.ws, directory=self.f.root / "other-sandbox",
                snapshots={r["repo_id"]: Path(r["snapshot_ref"]) for r in self.f.repos},
                options=BaselineSandboxOptions(template="custom:v1"), read_document=self.f.reader)
            self.addCleanup(custom.close)
            inspect(custom, "custom")
        self.assertEqual(len(prompts), 3)
        self.assertIn("只读检查无需探测许可", prompts[0])
        self.assertIn("environment.manifest_ref", prompts[1])
        for path in SOLVER_PATHS:
            self.assertIn(path, prompts[0])
            self.assertIn(path, prompts[1])
            self.assertNotIn(path, prompts[2])
        for prompt in prompts:
            self.assertNotIn("Original operation", prompt)
            self.assertIn("preparation_issues", prompt)

    def test_build_adapter_separates_business_root_and_command_cwd_with_wsl_paths(self):
        self.manager.controller = SbxOptions(sbx_bin="sbx.exe", paths=SbxPathMapping(wsl_distribution="Ubuntu"),
            workflow_lifetime=True)
        unit = deepcopy(self.f.build["builds"][0]["result"])
        request = {key: deepcopy(unit[key]) for key in ("input_id", "build_id", "inspection_ref", "workspace", "input_state_ref")}
        request["id_namespace"] = "fixture-build"
        calls = []
        def fake_codex(**arguments):
            calls.append(arguments)
            host = str(self.f.workspace / "repos/a/.venv/bin/python")
            guest = "/wsl.localhost/Ubuntu" + host
            output = deepcopy(unit)
            output["environment"]["runtimes"][0]["argv_prefix"] = [guest]
            transported = arguments["output_transformer"](json.dumps(output))
            self.assertEqual(json.loads(transported)["environment"]["runtimes"][0]["argv_prefix"], [host])
            arguments["output_validator"](transported)
            return self.f.root / "already-parsed.json"
        with workspace_exclusive(self.owner) as access, patch.object(agent, "run_codex", side_effect=fake_codex):
            self.manager.call(agent.build_environment, access=access, write_repo_ids=["a"],
                inspection_result=model("env_inspection_result", self.f.inspection["inspections"][0]["result"]),
                request=request, runtime_context=self.f.runtime(), workspace=self.f.workspace,
                run_dir=self.f.root / "agent-logs", timeout_s=10)
        call = calls[0]
        self.assertEqual(call["workspace"], call["execution"].spec.primary_workspace)
        self.assertEqual(call["writable_roots"], [str(self.f.workspace / "repos/a")])
        self.assertIn("guest_path", call["prompt"])
        self.assertNotEqual(call["workspace"], self.f.workspace)

    def test_initial_workflow_mount_skips_environment_bodies(self):
        repo = self.f.workspace / "repos/a"
        wheel = self.f.root / "cached-wheel"
        wheel.write_bytes(b"installed package")
        for name in (*ENVIRONMENT_DIRECTORY_ROOTS,
                     *("build-env/nested/" + name for name in CACHE_DIRECTORY_NAMES)):
            body = repo / name
            body.mkdir(parents=True)
            os.link(wheel, body / "package.py")
            (body / "python").symlink_to("/usr/bin/python3")
        with repository_access(self.owner, write_repo_ids=["a"]) as access:
            with self.manager.borrow(access, write_repo_ids=["a"]):
                pass
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(wheel.read_bytes(), b"installed package")

    def test_workflow_mount_still_checks_build_env_source_and_results(self):
        repo = self.f.workspace / "repos/a"
        wheel = self.f.root / "cached-wheel"
        wheel.write_bytes(b"installed package")
        cache = repo / "build-env/uv-cache"
        cache.mkdir(parents=True)
        os.link(wheel, cache / "package.py")
        for relative in ("build-env/setup.py", "reproduction/results.json", "src/cache/helpers.py"):
            with self.subTest(path=relative):
                path = repo / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                os.link(wheel, path)
                try:
                    with repository_access(self.owner, write_repo_ids=["a"]) as access:
                        with self.assertRaises(files.WorkspaceSafetyError):
                            self.manager.start(access)
                finally:
                    path.unlink()

    def test_workflow_mount_rejects_source_links_into_skipped_caches(self):
        repo = self.f.workspace / "repos/a"
        cache = repo / "build-env/nested/uv-cache"
        cache.mkdir(parents=True)
        (cache / "package.py").write_text("installed package")
        (repo / "solver.py").symlink_to("build-env/nested/uv-cache/package.py")
        with repository_access(self.owner, write_repo_ids=["a"]) as access:
            with self.assertRaises(files.WorkspaceSafetyError):
                self.manager.start(access)

    def test_workflow_mount_checks_cache_directory_boundaries(self):
        repo = self.f.workspace / "repos/a"
        outside = self.f.root / "outside-cache"
        outside.mkdir()
        (repo / "uv-cache").symlink_to(outside, target_is_directory=True)
        with repository_access(self.owner, write_repo_ids=["a"]) as access:
            with self.assertRaises(files.WorkspaceSafetyError):
                self.manager.start(access)

    def test_audit_accepts_single_directories_and_redundant_slashes(self):
        repo = self.f.workspace / "repos/a"
        wheel = self.f.root / "cached-wheel"
        wheel.write_bytes(b"installed package")
        for relative in (".venv", "build-env/uv-cache"):
            body = repo / relative
            body.mkdir(parents=True)
            os.link(wheel, body / "package.py")
        for roots, caches in (
            (".venv/", "uv-cache/"),
            (("./.venv//",), ("./uv-cache//",)),
            (b".venv/", b"uv-cache/"),
            (".venv/", "./build-env//uv-cache/"),
        ):
            with self.subTest(roots=roots, caches=caches):
                files.audit_workspace(repo, guest_symlink_roots=roots,
                    guest_cache_directory_names=caches, inspect_guest_environment_contents=False)

    def test_explicit_cache_path_does_not_exclude_other_directories(self):
        repo = self.f.workspace / "repos/a"
        wheel = self.f.root / "cached-wheel"
        wheel.write_bytes(b"installed package")
        for relative in ("build-env/uv-cache", "other/uv-cache"):
            body = repo / relative
            body.mkdir(parents=True)
            os.link(wheel, body / "package.py")
        with self.assertRaises(files.WorkspaceSafetyError):
            files.audit_workspace(repo, guest_cache_directory_names="build-env/uv-cache/",
                                  inspect_guest_environment_contents=False)

    def test_standalone_git_collector_skips_environment_and_cache_bodies(self):
        repo = self.f.workspace / "repos/a"
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        wheel = self.f.root / "cached-wheel"
        wheel.write_bytes(b"installed package")
        for name in (".venv", "build-env/nested/uv-cache"):
            body = repo / name
            body.mkdir(parents=True)
            os.link(wheel, body / "package.py")
        result = files.collect_git_evidence(repo,
            [files.GitCollectionCommand(arguments=("status", "--porcelain", "--untracked-files=no"))],
            workspace_id="fixture", environment_id="fixture-env", template="fixture:v1",
            output_directory=self.f.root / "git-output", state_dir=self.f.root / "git-control",
            writers=(), guest_symlink_roots=ENVIRONMENT_DIRECTORY_ROOTS,
            guest_cache_directory_names=CACHE_DIRECTORY_NAMES)
        self.assertTrue(result.succeeded)
        self.assertEqual(wheel.read_bytes(), b"installed package")

    def test_normal_venv_links_are_guest_only_and_hardlinks_still_fail(self):
        repo = self.f.workspace / "repos/a"
        (repo / ".venv/bin").mkdir(parents=True)
        (repo / ".venv/bin/python").symlink_to("/usr/bin/python3")
        with self.assertRaises(files.WorkspaceSafetyError):
            files.audit_workspace(repo)
        files.audit_workspace(repo, guest_symlink_roots=(".venv",))
        with self.assertRaises((OSError, files.WorkspaceSafetyError)):
            files.read_workspace_file(repo, ".venv/bin/python")
        with self.assertRaises(files.WorkspaceSafetyError):
            files.snapshot_workspace(repo, paths=(".",))
        secret = self.f.root / "unmounted"
        secret.write_bytes(b"private")
        os.link(secret, repo / ".venv/linked")
        with self.assertRaises(files.WorkspaceSafetyError):
            files.audit_workspace(repo, guest_symlink_roots=(".venv",))
        files.audit_workspace(repo, guest_symlink_roots=(".venv",),
                              inspect_guest_environment_contents=False)

    def test_git_capture_retains_binary_diff_and_fixed_ref_without_ignored_files(self):
        for row in self.f.repos:
            repo = self.f.workspace / row["repo_path"]
            def git(*args):
                return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
            git("init", "-q")
            git("config", "user.email", "fixture@example.invalid")
            git("config", "user.name", "Fixture")
            (repo / "file.bin").write_bytes(b"\x00original")
            (repo / ".gitignore").write_text(".venv/\nignored.txt\n")
            git("add", ".")
            git("commit", "-qm", "fixture")
            git("update-ref", "refs/ale/checkpoints/fixture/1", "HEAD")
            (repo / "file.bin").write_bytes(b"\x00changed")
            (repo / "ignored.txt").write_text("retained")
            (repo / ".venv/bin").mkdir(parents=True)
            (repo / ".venv/bin/python").symlink_to("/usr/bin/python3")
        state_dir = self.manager.directory.parent / "state"
        with workspace_exclusive(self.owner) as access, self.manager.git(access, timeout_s=30) as git_runner:
            reference = workspace_state.capture_workspace_state(self.ws, access,
                state_id="isolated", state_dir=state_dir,
                environment_manifest_refs={r["repo_id"]: None for r in self.f.repos},
                read_document=self.f.reader, git_runner=git_runner, timeout_s=30)
        manifest = json.loads(Path(reference.manifest_ref).read_text())
        for row in manifest["repositories"]:
            self.assertEqual(row["git"]["tracked_changes"], "modified")
            self.assertEqual(row["git"]["history"]["kind"], "repository")
            self.assertIsNone(row["git"]["history"]["bundle_ref"])
            self.assertNotIn("ignored_paths", row["git"]["file_inventory"])
            self.assertNotIn("ignore_sources", row["git"]["file_inventory"])
        self.assertTrue(all(s.quiescent for s in self.sessions))
        self.assertEqual(len(self.sessions), 1)
        self.assertFalse(self.sessions[0].stopped)
        self.assertEqual(self.sessions[0].stop_count, 0)
        self.assertGreater(len(self.sessions[0].calls), 8)

    def test_collectors_never_spawn_host_git_from_state_layer(self):
        records = []
        state = self.f.root / "receipt"
        state.mkdir()
        (state / "objects").mkdir()
        with patch.object(workspace_state.subprocess, "Popen", side_effect=AssertionError("host Git forbidden")):
            result = workspace_state._git(self.f.workspace / "repos/a", ["rev-parse", "HEAD"],
                state_dir=state, deadline=time.monotonic() + 10, records=records,
                git_runner=lambda *a, **k: subprocess.CompletedProcess(["git", "rev-parse", "HEAD"], 0, b"fixture\n", b""))
        self.assertEqual(result.stdout, b"fixture\n")
        self.assertEqual(records[0]["backend"], "sbx")

    def test_probe_uses_same_live_vm_and_no_host_python(self):
        with workspace_exclusive(self.owner) as access:
            with self.manager.borrow(access, write_repo_ids=["a"]):
                pass
            with patch.object(sx, "probe_python_environment", return_value=SimpleNamespace(succeeded=True,
                failure=None, sandbox_name="fixture", expected_prefix="guest-prefix", record_path=Path("/receipt"), reported=None)) as probe:
                self.manager.probe(access, repo_id="a", timeout_s=10)
            self.assertEqual(probe.call_args.args[0].spec, self.sessions[0].spec)
        self.assertEqual(self.reused, [False])
        self.assertFalse(self.sessions[0].stopped)

    def test_config_resolves_sandbox_without_credentials_or_host_side_effects(self):
        result = load_baseline_reproduction_config("configs/_shared/baseline_reproduction.yaml")
        self.assertEqual(result.max_codex_per_workflow, 1)
        self.assertIsInstance(result.sandbox, BaselineSandboxOptions)
        self.assertEqual(baseline_runtime_snapshot(result)["sandbox"]["template"], "docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1")

    def test_config_rejects_overlapping_codex_calls_in_one_workflow(self):
        with self.assertRaisesRegex(ValueError, "workflow attempts run serially"):
            load_baseline_reproduction_config("configs/_shared/baseline_reproduction.yaml",
                runtime_overrides={"max_codex_per_workflow": 2})


class ConcurrencyTests(unittest.TestCase):
    def test_local_queue_does_not_consume_global_slots_and_cancellation_releases(self):
        global_control = CodexRunControl(2)
        first = global_control.child(max_concurrent=1)
        second = global_control.child(max_concurrent=1)
        release, admitted, cancelled = threading.Event(), threading.Event(), threading.Event()
        queued = first.child()
        def wait_first():
            try:
                with queued.slot():
                    self.fail("cancelled local queue was admitted")
            except CodexRunCancelled:
                cancelled.set()
        with first.slot():
            thread = threading.Thread(target=wait_first)
            thread.start()
            with second.slot():
                admitted.set()
            queued.cancel()
            thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertTrue(admitted.is_set() and cancelled.is_set())
        with first.slot(), second.slot():
            pass
