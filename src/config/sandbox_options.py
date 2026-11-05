"""Resolved Stage 5 sandbox settings; no sessions or stage permissions here."""
from __future__ import annotations

from dataclasses import dataclass
import os

from src.sandbox.resources import SandboxLimits, SandboxNetwork, SbxPathMapping, positive_seconds
from src.sandbox.runner import SbxOptions


@dataclass(frozen=True, kw_only=True)
class BaselineSandboxOptions:
    template: str = "docker.io/library/ale-codex-base:mosek-gurobi-wls-copt-v1"
    sbx_bin: str = "/usr/bin/sbx"
    wsl_distribution: str | None = None
    cpus: int = 2
    memory_mib: int = 4096
    operation_timeout_s: float = 120.0
    cleanup_timeout_s: float = 30.0
    git_timeout_s: float = 300.0
    allow_hosts: tuple[str, ...] = ()
    deny_hosts: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.template, str) or not self.template.strip() or self.template.startswith("-"):
            raise ValueError("sandbox.template must be an explicit image reference.")
        if not isinstance(self.sbx_bin, str) or not self.sbx_bin.strip():
            raise ValueError("sandbox.sbx_bin must be nonempty.")
        SandboxLimits(cpus=self.cpus, memory_mib=self.memory_mib)
        SbxPathMapping(wsl_distribution=self.wsl_distribution)
        positive_seconds(self.operation_timeout_s, "sandbox.operation_timeout_s")
        positive_seconds(self.cleanup_timeout_s, "sandbox.cleanup_timeout_s")
        positive_seconds(self.git_timeout_s, "sandbox.git_timeout_s")
        network = SandboxNetwork(allow_hosts=self.allow_hosts, deny_hosts=self.deny_hosts)
        object.__setattr__(self, "allow_hosts", network.allow_hosts)
        object.__setattr__(self, "deny_hosts", network.deny_hosts)

    def controller(self) -> SbxOptions:
        distribution = self.wsl_distribution
        if distribution is None and self.sbx_bin.lower().endswith(".exe"):
            distribution = os.environ.get("WSL_DISTRO_NAME")
            if not distribution:
                raise ValueError("Set sandbox.wsl_distribution or run inside WSL with WSL_DISTRO_NAME.")
        return SbxOptions(sbx_bin=self.sbx_bin, paths=SbxPathMapping(wsl_distribution=distribution),
            operation_timeout_s=self.operation_timeout_s, cleanup_timeout_s=self.cleanup_timeout_s,
            workflow_lifetime=True)
