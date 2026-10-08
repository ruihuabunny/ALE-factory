"""Saved two-repository workflow fixture shared by offline integration tests."""
from copy import deepcopy
from pathlib import Path

import test_baseline_joint_validation as joint
from src.contracts.models.env_building_and_baseline_reproduction.env_build import WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import BaselineReproductionHistoryContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


class MultiRepoFixture:
    """s requires both repositories; t only requires the context-source anchor."""

    def __init__(self, test_case):
        self.base = joint.BaselineJointValidationTests()
        self.base.setUp()
        test_case.addCleanup(self.base.doCleanups)
        self.secondary_snapshot = self.root / "secondary-snapshot"
        self.secondary_workspace = self.root / "secondary-workspace"
        self.secondary_snapshot.mkdir()
        self.secondary_workspace.mkdir()
        (self.workspace / "repo").mkdir()
        (self.secondary_workspace / "repo").mkdir()
        self.secondary_ws = dict(workspace_id="secondary", workspace_ref=str(self.secondary_workspace),
            source_id="secondary-source", source_commit_sha="b" * 40,
            source_snapshot_ref=str(self.secondary_snapshot), parent_state_ref=None)
        self.repositories = [dict(source_id=ws["source_id"], commit_sha=ws["source_commit_sha"],
                                 snapshot_ref=ws["source_snapshot_ref"]) for ws in (self.ws, self.secondary_ws)]
        self.bindings = [dict(sequence_id="s", repositories=deepcopy(self.repositories)),
                         dict(sequence_id="t", repositories=[deepcopy(self.repositories[0])])]
        self.units = [deepcopy(self.base.build), deepcopy(self.base.build)]
        self.units[1].update(input_id="secondary-build-input", build_id="secondary-build", workspace=self.secondary_ws)
        self.units[1]["scope"].update(**self.repositories[1], sequence_ids=["s"])
        self.units[1]["readiness"] = [dict(sequence_id="s", status="unknown", check_ids=[], reason="Not run")]
        inspections = []
        for i, unit in enumerate(self.units):
            inspection = dict(schema_version="0.1", input_id=f"inspection-{i}", scope=unit["scope"],
                inspection_status="blocked", sources=[], requirements=[], setup_instructions=[], issues=[], summary="Fixture")
            reference = self.save(inspection)
            unit["inspection_ref"] = reference
            inspections.append(dict(inspection_ref=reference, result=inspection))
        self.inspection = dict(schema_version="0.1", input_id="workflow-inspection", workflow_id="workflow",
            sequence_ids=["s", "t"], repositories=self.repositories, sequence_repository_bindings=self.bindings,
            inspections=inspections, inspection_status="blocked", summary="Fixture")
        self.build = dict(schema_version="0.1", input_id="workflow-build-input", build_id="workflow-build",
            inspection_ref=self.save(self.inspection), workflow_id="workflow", sequence_ids=["s", "t"],
            repositories=self.repositories, sequence_repository_bindings=self.bindings,
            builds=[dict(build_ref=self.save(unit), result=unit) for unit in self.units],
            readiness=[dict(sequence_id=seq, status="unknown", missing_repositories=[],
                repository_build_ids=[unit["build_id"] for unit in self.units if seq in unit["scope"]["sequence_ids"]],
                reason="Not run") for seq in ("s", "t")], execution_status="blocked", execution_log_ref=None, summary="Fixture")
        self.fixed["env_build_ref"] = self.save(self.build)
        self.history.update(env_build_ref=self.fixed["env_build_ref"], stage_input_ref=self.save(self.fixed))
        self.history["resume"]["repository_resumes"] = [dict(repository=deepcopy(repo), workspace=deepcopy(unit["workspace"]),
            state_ref=None, environment=None, source_state_refs=[], preparation_log_ref=None, pending_checks=["Not run"])
            for repo, unit in zip(self.repositories, self.units)]

    def __getattr__(self, name):
        return getattr(self.base, name)

    def inputs(self):
        return (self.fixed, ReproductionContext.model_validate(self.context),
                WorkflowEnvBuildResult.model_validate(self.build), BaselineReproductionHistoryContext.model_validate(self.history))

    def gate(self, *, documents=False):
        return validation.prepare_baseline_call(*self.inputs(), read_document=self.reader if documents else None)

    def attempt(self, seq="s", index=1):
        result = self.base.attempt(seq, index)
        result["repository_states"] = [dict(repository=deepcopy(row["repository"]), workspace=deepcopy(row["workspace"]),
            input_state_ref=deepcopy(row["state_ref"]), output_state_ref=deepcopy(row["state_ref"]), environment=deepcopy(row["environment"]))
            for row in self.history["resume"]["repository_resumes"]]
        result["input_state_ref"] = deepcopy(self.history["resume"]["state_ref"])
        result["output_state_ref"] = deepcopy(self.history["resume"]["state_ref"])
        return result

    def output_check(self, seq="s"):
        _, context, build, history = self.inputs()
        return validation.make_reproduction_output_check(context, sequence_ids=[seq],
            reference_criteria_refs=self.fixed["reference_criteria_refs"], history=history, env_build_result=build)

    def check(self, result, *, seq="s"):
        self.output_check(seq)(BaselineReproductionAttemptResult.model_validate(result))

    def state(self, workspace_id, state_id="capture"):
        ref = self.save({"workspace_id": workspace_id, "state_id": state_id})
        return dict(workspace_id=workspace_id, state_id=state_id,
                    manifest_ref=ref["ref"], manifest_sha256=ref["sha256"])
