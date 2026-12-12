"""Experiment conventions and execution requirements, without execution."""

from __future__ import annotations

from pydantic import Field

from ..quality_suitability_triage.ALE_suitability import (
    ExecutionRequirement,
    MaterialRequirement,
    ResourceEstimate,
)
from .common import ContractModel, EvidenceRef, NonEmptyStr


class ProtocolParameter(ContractModel):
    """A fixed parameter; value preserves source text and does not execute formulas or expressions."""

    name: NonEmptyStr
    value: NonEmptyStr = Field(description="Source text for the parameter value, including required precision or expressions; stored as data, not automatically executed.")
    unit: NonEmptyStr | None = Field(default=None, description="Applicable unit; null means none was declared, not necessarily dimensionless.")
    basis: NonEmptyStr = Field(description="State whether the parameter value derives from a source requirement, derivation, or explicit planning choice.")
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ProtocolAssumption(ContractModel):
    """Applicability premises and pending confirmations; stating a premise does not mean it is verified."""

    statement: NonEmptyStr = Field(description="Premise required for the protocol; stating it does not mean it is verified.")
    justification: NonEmptyStr = Field(description="Basis for applying the premise to the current objective and known limitations.")
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference issue_id in plan.issue_resolutions for premises still requiring confirmation; [] does not automatically establish them.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ReproductionProtocol(ContractModel):
    """Input, method, and evaluation conventions followed by a target/sequence.

    Method descriptions express the scientific process; milestones express execution
    dependencies and artifacts. Specify applicable metrics, baselines, data splits, and
    aggregation in the evaluation method; explain inapplicable items. Use pending_issue_refs
    for undetermined parameters or environment needs; do not invent versions.

    execution_requirements/material_requirements/resource_estimates reuse upstream types.
    This stage updates static evidence only, without inventing measured values. Estimates
    cover this protocol; wall_time for alternative protocols is not summed. Explain concurrency
    assumptions in schedule_assumptions. ReproducibilityInput binds actual budget and
    CPU/code-only and other constraints.
    """

    protocol_id: NonEmptyStr = Field(description="Unique within current plan.protocols.")
    description: NonEmptyStr
    input_artifact_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference artifact_id in plan.artifacts for protocol inputs; [] means no input materials listed.",
    )
    parameters: list[ProtocolParameter] = Field(
        default_factory=list,
        description="Fixed parameters explicitly used by this protocol and their basis; record undetermined parameters through pending_issue_refs.",
    )
    assumptions: list[ProtocolAssumption] = Field(
        default_factory=list,
        description="Applicability premises for the protocol and their basis; [] does not prove there are no necessary premises.",
    )
    procedure: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Scientific process and necessary method conventions; milestone depends_on and input bindings separately express execution dependencies.",
    )
    evaluation_method: NonEmptyStr = Field(description="Describe applicable metrics, baselines, splits, and aggregation methods; explain inapplicable parts.")
    randomness_controls: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Planned controls such as seeds and repeated experiments; [] does not establish determinism.",
    )
    execution_requirements: list[ExecutionRequirement] = Field(
        default_factory=list,
        description="Execution requirements for this protocol, using upstream types; their existence does not mean the environment satisfies them.",
    )
    material_requirements: list[MaterialRequirement] = Field(
        default_factory=list,
        description="Materials needed for this protocol and known availability; [] does not prove there are no external dependencies.",
    )
    resource_estimates: list[ResourceEstimate] = Field(
        default_factory=list,
        description="Static resource range estimates for this protocol, not measurements from this stage; wall_time for alternative protocols is not summed.",
    )
    schedule_assumptions: NonEmptyStr | None = Field(
        default=None,
        description="Concurrency, scheduling, and hardware assumptions underlying resource estimates; null means not stated.",
    )
    pending_issue_refs: list[NonEmptyStr] = Field(
        default_factory=list,
        description="Reference issue_id in plan.issue_resolutions identifying specifications, materials, or evidence still missing from the protocol.",
    )
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = ["ProtocolParameter", "ProtocolAssumption", "ReproductionProtocol"]
