"""Saved two-repository workflow fixture shared by offline integration tests."""
from typing import Any
from copy import deepcopy
from pathlib import Path

from workflow_workspace_fixtures import WorkflowFixture
from src.contracts.models.env_building_and_baseline_reproduction.env_build import WorkflowEnvBuildResult
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_history_context import BaselineReproductionHistoryContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_context import ReproductionContext
from src.contracts.models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from src.contracts.validation.env_building_and_baseline_reproduction import run as validation


class MultiRepoFixture:
    """s requires both repositories; t only requires the context-source anchor."""

    def __init__(self, test_case):
        self.base = WorkflowFixture(test_case, count=2)
        self.snapshot = Path(self.base.repos[0]["snapshot_ref"])
        self.secondary_snapshot = Path(self.base.repos[1]["snapshot_ref"])
        self.secondary_workspace = self.base.workspace / self.base.repos[1]["repo_path"]
        self.repositories = self.base.repos
        self.units = [record["result"] for record in self.base.build["builds"]]

    def __getattr__(self, name):
        return getattr(self.base, name)

    def inputs(self):
        return (self.fixed, ReproductionContext.model_validate(self.context),
                WorkflowEnvBuildResult.model_validate(self.build), BaselineReproductionHistoryContext.model_validate(self.history))

    def gate(self, *, documents=False):
        return validation.prepare_baseline_call(*self.inputs(), read_document=self.reader if documents else None)

    def attempt(self, seq="s", index=1) -> dict[str, Any]:
        result = self.base.attempt(seq, index)
        for state, resume in zip(result["repository_states"], self.history["resume"]["repository_resumes"]):
            state.update(input_state_ref=deepcopy(resume["state_ref"]), output_state_ref=deepcopy(resume["state_ref"]),
                         environment=deepcopy(resume["environment"]))
        return result

    def request(self, seq="s", index=1, action="reproduce_sequence") -> dict[str, Any]:
        request = self.base.request(seq, index)
        request["action"] = action
        if action.endswith("milestone"):
            request["milestone_refs"] = [dict(sequence_id=seq, milestone_id="m")]
        return request

    def output_check(self, seq="s"):
        _, context, build, history = self.inputs()
        return validation.make_reproduction_output_check(context, sequence_ids=[seq],
            reference_criteria_refs=self.fixed["reference_criteria_refs"], history=history, env_build_result=build)

    def check(self, result, *, seq="s", materials=False):
        if materials:
            return self.base.check(result, seq=seq, materials=True)
        self.output_check(seq)(BaselineReproductionAttemptResult.model_validate(result))

    def state(self, state_id):
        return self.base.state(state_id)
