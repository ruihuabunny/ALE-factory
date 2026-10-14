"""Resolved baseline runtime values; no stage, file loading or result rules.

config_loader owns parsing/merging and validates these options. The arguments
methods only adapt a resolved role to the existing single-call agent API.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import math
from typing import TypedDict

from src.agents.env_building_and_baseline_reproduction import (
    DEFAULT_AGENT_REASONING_EFFORT, ReasoningEffort, WebSearch,
)
from src.contracts.validation.env_building_and_baseline_reproduction.common import WorkerAction
from .sandbox_options import BaselineSandboxOptions


WORKER_ACTIONS: tuple[WorkerAction, ...] = (
    "reproduce_milestone", "repair_milestone", "reproduce_sequence", "repair_sequence",
)


class BaselineCallArguments(TypedDict):
    timeout_s: float
    model: str | None
    reasoning_effort: ReasoningEffort | None
    web_search: WebSearch
    network_access: bool
    profile: str | None
    codex_bin: str
    env: dict[str, str] | None


def positive_timeout(value: float, name: str) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0):
        raise ValueError(f"{name} must be finite and positive.")


@dataclass(frozen=True)
class EnvironmentAgentOptions:
    """Resolved inspection/build settings, also usable by standalone env calls."""
    timeout_s: float
    model: str | None = "gpt-6-sol"
    reasoning_effort: ReasoningEffort | None = None
    web_search: WebSearch = "disabled"
    profile: str | None = None
    codex_bin: str = "codex"
    env: Mapping[str, str] | None = field(default=None, repr=False)
    network_access: bool = False

    def arguments(self, role: str) -> BaselineCallArguments:
        positive_timeout(self.timeout_s, "Agent timeout_s")
        return BaselineCallArguments(timeout_s=self.timeout_s, model=self.model,
            reasoning_effort=self.reasoning_effort or DEFAULT_AGENT_REASONING_EFFORT[role],
            web_search=self.web_search, profile=self.profile, codex_bin=self.codex_bin,
            network_access=self.network_access,
            env=None if self.env is None else dict(self.env))


@dataclass(frozen=True, kw_only=True)
class BaselineAgentOptions:
    """Resolved settings for one baseline role; no implicit per-call retry."""
    timeout_s: float
    model: str | None = "gpt-6-sol"
    reasoning_effort: ReasoningEffort | None = None
    web_search: WebSearch = "disabled"
    profile: str | None = None
    codex_bin: str = "codex"
    env: Mapping[str, str] | None = field(default=None, repr=False)
    network_access: bool = False

    def arguments(self, role: str, remaining_s: float) -> BaselineCallArguments:
        positive_timeout(self.timeout_s, "Agent timeout_s")
        positive_timeout(remaining_s, "remaining call allocation")
        return BaselineCallArguments(timeout_s=min(self.timeout_s, remaining_s), model=self.model,
            reasoning_effort=self.reasoning_effort or DEFAULT_AGENT_REASONING_EFFORT[role],
            web_search=self.web_search, profile=self.profile, codex_bin=self.codex_bin,
            network_access=self.network_access,
            env=None if self.env is None else dict(self.env))


@dataclass(frozen=True, kw_only=True)
class BaselineRunOptions:
    """Workflow allocation, separate from fixed scientific constraints.

    The finalisation reserve is inside the total allocation. Native in-flight
    HTTP/filesystem cleanup uses its operation timeout. Optional total tokens
    count input + output without double-counting cached input; unknown usage
    blocks new model requests. This is admission, not a running-call hard cap.
    CPU/memory/disk/network enforcement belongs to the execution runtime.
    """
    total_timeout_s: float
    attempt_limit: int
    router_call_limit: int
    max_finalise_calls: int
    inspection: EnvironmentAgentOptions
    build: EnvironmentAgentOptions
    router: BaselineAgentOptions
    workers: Mapping[WorkerAction, BaselineAgentOptions]
    finalise: BaselineAgentOptions
    finalise_reserve_s: float = 60.0
    capture_timeout_s: float = 120.0
    lock_timeout_s: float = 30.0
    fork_wait_timeout_s: float = 180.0
    clone_timeout_s: float = 600.0
    no_progress_limit: int | None = 3
    repeated_attempt_limit: int | None = 3
    max_total_tokens: int | None = None
    required_extra_paths: tuple[str, ...] = ()
    # One Codex call owns the workflow attempt/state chain at a time.
    max_codex_per_workflow: int = 1
    sandbox: BaselineSandboxOptions | None = None
