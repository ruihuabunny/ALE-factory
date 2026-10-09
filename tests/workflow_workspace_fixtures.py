"""Offline 0.3 fixtures; saved bytes are real, Git/env observations are synthetic.

No stage connector, agent, network or subprocess is used to construct fixtures.
"""
from typing import Any
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from src.contracts.models.env_building_and_baseline_reproduction.run import CONTRACT_MODELS
from src.contracts.models.reproducibility_analysis.report import ReproducibilityReport
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionMilestoneContext, ReproductionSequenceContext
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


def model(name, value) -> Any:
    return CONTRACT_MODELS[name].model_validate(value)


def evidence(name):
    return dict(evidence_id=name, location="fixture://" + name, summary="Synthetic fixture observation", basis="declared")


class WorkflowFixture:
    def __init__(self, test, count=3, workspace_name="workspace"):
        temporary = TemporaryDirectory(prefix="workflow-validation-")
        test.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.workspace = self.root / workspace_name
        self.workspace.mkdir()
        self.documents = {}
        self.repos: list[dict[str, Any]] = [dict(repo_id=name, repo_path="repos/" + name, paper_ids=papers,
            source_id="source-" + name, commit_sha=char * 40, snapshot_ref=str(self.root / ("snapshot-" + name)))
            for name, char, papers in [("a", "a", ["p1", "p2"]), ("b", "b", ["p2"]), ("helper", "c", [])]][:count]
        for repo in self.repos:
            Path(repo["snapshot_ref"]).mkdir()
            (self.workspace / repo["repo_path"]).mkdir(parents=True)
        self.bindings: list[dict[str, Any]] = [dict(sequence_id="s", repositories=deepcopy(self.repos)),
                         dict(sequence_id="t", repositories=[deepcopy(self.repos[0])])]
        self.workflow: dict[str, Any] = dict(workflow_id="workflow", paper_ids=["p1", "p2"],
            definition_ref=self.save(dict(workflow_id="workflow", paper_ids=["p1", "p2"],
                repositories=self.repos, sequence_repository_bindings=self.bindings)))
        self.ws: dict[str, Any] = dict(workspace_id="ws", workspace_ref=str(self.workspace), workflow=self.workflow,
                       repositories=deepcopy(self.repos), parent_state_ref=None)
        self.environments: dict[str, dict[str, Any]] = {repo["repo_id"]: dict(environment_id="env-" + repo["repo_id"], workspace_id="ws",
            repo_id=repo["repo_id"], environment_ref=repo["repo_path"] + "/.venv", managers=["venv", "pip"],
            platform="Synthetic Linux fixture", runtimes=[dict(name="python", version="3.12", evidence=[evidence("runtime-" + repo["repo_id"])],
                working_directory=repo["repo_path"], argv_prefix=[str(self.workspace / repo["repo_path"] / ".venv/bin/python")])],
            manifest_ref=self.save(dict(repo_id=repo["repo_id"], packages={"fixture": "1"})), rebuild_recipe_ref=None)
            for repo in self.repos}
        self.initial = self.state("initial")
        upstream = self.save({"fixture": "upstream"})
        self.report = ReproducibilityReport.model_validate(dict(report_id="report", created_at="2026-10-09T00:00:00Z",
            input=dict(input_id="planning-input", upstream_triage=dict(**upstream, report_id="triage", decision="allow"),
                source_id=self.repos[0]["source_id"], commit_sha=self.repos[0]["commit_sha"], snapshot_ref=self.repos[0]["snapshot_ref"],
                scope=dict(scope_id="scope", workflow_id="workflow", paper_ids=["p1", "p2"], dataset_ids=[], description="Both papers"),
                selected_source_sequence_ids=[], execution_constraints={}, budget_profile=upstream),
            status="completed", stop_reason="fixture", analysis=dict(input_id="planning-input", plan=dict(plan_id="plan",
                objective="fixture", sequences=[dict(sequence_id=seq, objective="fixture", rationale="fixture",
                    milestones=[dict(milestone_id="m", objective="fixture", kind="prepare", purpose="reference_preparation",
                        operation="Original operation", rationale="fixture", component_refs=[dict(paper_id=paper,
                        component_kind="experiment", component_id="same-local-id") for paper in ["p1", "p2"]])]) for seq in ["s", "t"]],
                sequence_groups=[dict(group_id="all", target_refs=[], sequence_ids=["s", "t"], completion_mode="all", reason="fixture")]),
                plan_changes=[], coverage=dict(status="unknown", scope="fixture", reason="Not run", pending_checks=["Not run"]), summary="fixture"),
            context_ref=upstream, materials_ref=upstream, feedback_ref=upstream, pending_result_refs=[], deferred_items=[], open_issue_refs=[], error=None))
        assert self.report.analysis is not None
        report_ref = self.save(self.report.model_dump(mode="json"))
        def project(original, output):
            value = {name: ([item.evidence_id for item in original.evidence] if name == "evidence_refs"
                           else getattr(original, name)) for name in output.model_fields if name != "milestones"}
            if "milestones" in output.model_fields:
                value["milestones"] = [project(item, ReproductionMilestoneContext) for item in original.milestones]
            return output.model_validate(value).model_dump(mode="json")
        source = self.report.input
        self.context: dict[str, Any] = dict(schema_version="0.3", workflow=deepcopy(self.workflow), repositories=deepcopy(self.repos),
            sequence_repository_bindings=deepcopy(self.bindings), source=dict(report_ref=report_ref, report_id="report",
                upstream_triage=source.upstream_triage.model_dump(mode="json"), triage_context_ref=upstream,
                input_id=source.input_id, plan_id="plan", source_id=source.source_id, commit_sha=source.commit_sha,
                snapshot_ref=source.snapshot_ref, scope=source.scope.model_dump(mode="json"), report_status="completed", stop_reason="fixture"),
            objective="fixture", planning_coverage="unknown", planning_pending_checks=["Not run"],
            sequences=[project(item, ReproductionSequenceContext) for item in self.report.analysis.plan.sequences],
            targets=[], protocols=[], artifacts=[], oracles=[], acceptance_criteria=[], issues=[], resolved_issue_refs=[],
            sequence_groups=[item.model_dump(mode="json") for item in self.report.analysis.plan.sequence_groups],
            plan_completion_criteria_refs=[], deferred_items=[], reference_evidence=[])
        inspections, builds = [], []
        for repo in self.repos:
            seqs = [item["sequence_id"] for item in self.bindings if repo in item["repositories"]]
            scope = dict(**deepcopy(repo), workflow=deepcopy(self.workflow), sequence_ids=seqs, inspection_scope="fixture")
            inspection = dict(schema_version="0.3", input_id="inspect-" + repo["repo_id"], scope=scope,
                sources=[], requirements=[], setup_instructions=[], issues=[], inspection_status="blocked", summary="fixture")
            ir = self.save(inspection)
            inspections.append(dict(inspection_ref=ir, result=inspection))
            unit = dict(schema_version="0.3", input_id="build-input-" + repo["repo_id"], build_id="build-" + repo["repo_id"],
                inspection_ref=ir, scope=scope, workspace=deepcopy(self.ws), input_state_ref=self.selector(repo, self.initial),
                output_state_ref=self.selector(repo, self.initial), execution_status="blocked", execution_log_ref=None,
                selected_recipe_ids=[], environment=deepcopy(self.environments[repo["repo_id"]]), checks=[],
                readiness=[dict(sequence_id=seq, status="unknown", check_ids=[], reason="Not run") for seq in seqs],
                changes=[], issues=[], summary="fixture")
            builds.append(dict(build_ref=self.save(unit), result=unit))
        common = dict(schema_version="0.3", workflow=deepcopy(self.workflow), sequence_ids=["s", "t"],
                      repositories=deepcopy(self.repos), sequence_repository_bindings=deepcopy(self.bindings))
        self.inspection: dict[str, Any] = dict(**common, input_id="inspect-workflow", inspections=inspections, inspection_status="blocked", summary="fixture")
        self.build: dict[str, Any] = dict(**deepcopy(common), input_id="build-workflow-input", build_id="build-workflow", inspection_ref=self.save(self.inspection),
            workspace=deepcopy(self.ws), input_state_ref=deepcopy(self.initial), output_state_ref=deepcopy(self.initial), builds=builds,
            readiness=[dict(sequence_id=item["sequence_id"], status="unknown", repository_build_ids=["build-" + repo["repo_id"]
                        for repo in item["repositories"]], missing_repositories=[], reason="Not run") for item in self.bindings],
            execution_status="blocked", execution_log_ref=None, summary="fixture")
        self.fixed: dict[str, Any] = dict(stage_input_id="stage-input", reproduction_id="reproduction", context_ref=self.save(self.context),
            env_build_ref=self.save(self.build), sequence_ids=["s", "t"], reference_criteria_refs={"s": [], "t": []})
        self.history: dict[str, Any] = dict(schema_version="0.3", reproduction_id="reproduction", stage_input_id="stage-input",
            stage_input_ref=self.save(self.fixed), next_attempt_index=1, context_ref=self.fixed["context_ref"],
            env_build_ref=self.fixed["env_build_ref"], history_index_ref=self.save([]), latest=None, latest_result=None,
            history=[], history_results={}, resume=self.resume(self.initial), artifact_bindings=[], repair_targets=[],
            budget=dict(constraints_ref=self.save({}), ledger_ref=self.save({}), snapshot_at="2026-10-09T00:00:00Z",
                attempt_limit=4, attempts_started=0, attempts_remaining=4, resources=[], dispatch_status="available", reason="fixture"),
            loop=dict(consecutive_no_progress=0, no_progress_limit=3, consecutive_repeated_attempts=0, repeated_attempt_limit=3,
                decision="continue", reason="fixture", decision_ref=self.save({})), summary="fixture")

    def save(self, value):
        raw = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
        reference = dict(ref="fixture://document-" + str(len(self.documents)), sha256=sha256(raw).hexdigest())
        self.documents[reference["ref"]] = raw
        return reference

    def reader(self, reference):
        return self.documents[reference.ref]

    def state(self, name, *, git_changes=None, extras=None, repo_changes=None):
        extras = {} if extras is None else extras
        entries = [dict(path=path, kind="file", content_ref=self.save(content), mode=0o644, symlink_target=None)
                   for path, content in extras.items()]
        directory = self.save(dict(schema_version="0.2", root_path=".", entries=entries, omitted_paths={}, capture_gaps=[]))
        rows = []
        for repo in self.repos:
            extra_paths = [path[len(repo["repo_path"]) + 1:] for path in extras if path.startswith(repo["repo_path"] + "/")]
            git = dict(repo_path=repo["repo_path"], head_commit_sha=repo["commit_sha"], tracked_changes="clean", diff_ref=None,
                history=dict(kind="bundle", bundle_ref=self.save(b"Synthetic bundle bytes"), repository_ref=None, retained_ref=None),
                file_inventory=dict(status="complete", untracked_paths=extra_paths, ignored_paths=[], deleted_tracked_paths=[],
                    ignore_sources=[], evidence_ref=self.save({"inventory": extra_paths}), capture_gaps=[]))
            git.update(deepcopy((git_changes or {}).get(repo["repo_id"], {})))
            row = dict(repo_id=repo["repo_id"], git=git,
                environment_manifest_ref=self.environments[repo["repo_id"]]["manifest_ref"], capture_gaps=[])
            row.update(deepcopy((repo_changes or {}).get(repo["repo_id"], {})))
            rows.append(row)
        manifest = dict(schema_version="0.3", workspace_id="ws", state_id=name, captured_at="2026-10-09T00:00:00Z",
            repositories=rows, files_manifest_ref=directory, deleted_paths=[],
            capture_gaps=[f"{repo['repo_id']}: {gap}" for repo in rows for gap in repo["capture_gaps"]])
        document = self.save(manifest)
        return dict(workspace_id="ws", state_id=name, manifest_ref=document["ref"], manifest_sha256=document["sha256"])

    @staticmethod
    def selector(repo, state):
        return dict(repo_id=repo["repo_id"], workspace_state_ref=deepcopy(state))

    def resume(self, state) -> dict[str, Any]:
        return dict(workspace=deepcopy(self.ws), state_ref=deepcopy(state), source_state_refs=[deepcopy(state)],
            preparation_log_ref=None, effective_spec_sources=[], pending_checks=[], repository_resumes=[dict(repository=deepcopy(repo),
                state_ref=self.selector(repo, state), environment=deepcopy(self.environments[repo["repo_id"]]),
                source_state_refs=[self.selector(repo, state)], preparation_log_ref=None, pending_checks=[]) for repo in self.repos])

    def attempt(self, seq="s", index=None, after=None) -> dict[str, Any]:
        index = self.history["next_attempt_index"] if index is None else index
        before = self.history["resume"]["state_ref"]
        after = before if after is None else after
        assessment = dict(status="unknown", scope="fixture", reason="Not run", evidence=[], pending_checks=["Not run"])
        execution = dict(execution_id="execution", milestone_ref=dict(sequence_id=seq, milestone_id="m"), attempt_index=None,
            execution_status="not_run", repository_ids=[repo["repo_id"] for b in self.bindings if b["sequence_id"] == seq for repo in b["repositories"]],
            input_state_ref=None, output_state_ref=None, input_artifact_instance_ids=[], output_artifact_instance_ids=[],
            evaluation_ids=[], execution_log_ref=None, reused_from=[], summary="Not run")
        return dict(schema_version="0.3", stage_input_id="stage-input", reproduction_id="reproduction", input_id=f"input-{index}",
            attempt_id=f"attempt-{index}", attempt_index=index, context_ref=self.fixed["context_ref"], env_build_ref=self.fixed["env_build_ref"],
            workspace=deepcopy(self.ws), input_state_ref=deepcopy(before), output_state_ref=deepcopy(after),
            repository_states=[dict(repository=deepcopy(repo), input_state_ref=self.selector(repo, before), output_state_ref=self.selector(repo, after),
                environment=deepcopy(self.environments[repo["repo_id"]]), capture_gaps=[]) for repo in self.repos],
            execution_status="blocked", stop_reason="Not run", execution_log_ref=None, artifacts=[], milestone_executions=[execution],
            criterion_evaluations=[], sequences=[dict(sequence_id=seq, selected_execution_ids=["execution"], reference_artifact_instance_ids=[],
                reference_criteria_refs=[], evaluation_ids=[], reproduction=deepcopy(assessment), completion=deepcopy(assessment))],
            checkers=[], changes=[], issues=[], plan_progress=None, summary="fixture")

    def inputs(self):
        return (self.fixed, model("reproduction_context", self.context), model("workflow_env_build_result", self.build),
                model("baseline_reproduction_history_context", self.history))

    def gate(self, *, documents=False, **kwargs):
        return validation.prepare_baseline_call(*self.inputs(), read_document=self.reader if documents else None, **kwargs)

    def check(self, result, *, seq="s", materials=False):
        _, context, build, history = self.inputs()
        check = validation.make_reproduction_output_check(context, sequence_ids=[seq],
            reference_criteria_refs=self.fixed["reference_criteria_refs"], env_build_result=build, history=history,
            read_document=self.reader if materials else None,
            workspaces={"ws": model("workspace_ref", self.ws)} if materials else None)
        check(model("baseline_reproduction_attempt_result", result))

    def request(self, seq="s", index=None) -> dict[str, Any]:
        index = self.history["next_attempt_index"] if index is None else index
        return dict(input_id=f"input-{index}", attempt_id=f"attempt-{index}", attempt_index=index, action="reproduce_sequence",
            sequence_ids=[seq], milestone_refs=[], work_ids=[], instructions=["fixture"], id_namespace=f"round-{index}")

    def retain(self, result=None, *, status="valid", runtime_result=None) -> dict[str, Any]:
        result = deepcopy(self.attempt() if result is None else result)
        actual = result if runtime_result is None else runtime_result
        index = self.history["next_attempt_index"]
        record = dict(attempt_index=index, reproduction_id="reproduction", stage_input_id="stage-input",
            attempt_id=f"attempt-{index}", input_id=f"input-{index}", input_ref=self.save({"worker_request": self.request(index=index)}),
            result_ref=self.save(result), raw_output_ref=None, validation_ref=self.save({"status": status}), contract_status=status,
            diagnostics=[], execution_status=actual["execution_status"], input_state_ref=deepcopy(actual["input_state_ref"]),
            output_state_ref=deepcopy(actual["output_state_ref"]), repository_states=deepcopy(actual["repository_states"]),
            execution_log_ref=None, summary="Runtime fixture")
        if self.history["latest"] is not None:
            self.history["history"].append(self.history["latest"])
            self.history["history_results"][self.history["latest"]["attempt_id"]] = self.history["latest_result"]
        self.history.update(latest=record, latest_result=result, next_attempt_index=index + 1,
            history_index_ref=self.save([*self.history["history"], record]), resume=self.resume(actual["output_state_ref"]))
        self.history["budget"].update(attempts_started=index, attempts_remaining=max(0, 4 - index))
        return record

    def runtime(self) -> dict[str, Any]:
        return dict(snapshot_root=self.repos[0]["snapshot_ref"], repository_runtime=[dict(repository=deepcopy(repo),
            workspace_id="ws", workspace_root=str(self.workspace), snapshot_root=repo["snapshot_ref"]) for repo in self.repos])
