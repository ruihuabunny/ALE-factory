"""Net changes from upstream candidate plans to the full revised plan.

PlanChange represents plan-level changes, not code patches or repair-success records.
This round's before references the fixed ReproducibilityInput.upstream_triage report;
after references final objects in ReproducibilityAnalysis.plan. Records imply no
execution order and do not reference intermediate versions not output this round.
Downstream consumes the complete plan directly.

This file only defines the contract; it does not resolve JSON Pointers, apply changes, or validate.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from .common import ContractModel, EvidenceRef, NonEmptyStr


PlanObjectKind = Literal[
    "plan", "target", "protocol", "artifact", "oracle", "criterion",
    "sequence", "milestone", "sequence_group",
]

PlanChangeOperation = Literal["add", "revise", "split", "merge", "remove", "relink"]

ObjectPointer = Annotated[str, Field(min_length=1, pattern=r"^/")]


class SourcePlanObjectRef(ContractModel):
    """Precisely reference a plan object or plan-definition fragment in the fixed upstream report.

    report_id must equal this round's input.upstream_triage.report_id, whose file version
    is bound by the input SHA-256. result_pointer is a JSON Pointer relative to the complete
    report root, e.g. /suitability_analysis/task_construction/
    sequential_milestone_candidates/0/milestones/1, not relative to a projected view.

    object_kind expresses the fragment's plan role without requiring an upstream model of
    the same name. Upstream artifact_id may only be unique within a milestone, so use the
    report and pointer for complete location, not object_id alone. Retain existing object_id;
    use null for fragments without IDs, such as natural-language acceptance conditions,
    rather than inventing upstream IDs.
    """

    report_id: NonEmptyStr = Field(description="This round's input.upstream_triage.report_id.")
    result_pointer: ObjectPointer = Field(description="JSON Pointer relative to the complete upstream report root.")
    object_kind: PlanObjectKind = Field(description="Semantic plan role of the upstream fragment, without requiring an upstream type of the same name.")
    object_id: NonEmptyStr | None = Field(
        default=None,
        description="Existing upstream object ID; null for fragments without IDs, which are still located by result_pointer.",
    )


class PlanObjectRef(ContractModel):
    """Reference an object in the final plan for this round without copying its definition.

    object_kind determines the queried collection: criterion means plan.acceptance_criteria,
    sequence_group means plan.sequence_groups, and other names resolve to same-named plan
    collections. A plan object's object_id equals plan.plan_id.

    A milestone object's object_id is milestone_id and requires sequence_id. Other IDs are
    unique in their respective plan collection and use sequence_id=null. after_refs points
    only to definitions actually present in this round's final plan, not intermediate drafts
    or placeholders for objects yet to be created.
    """

    object_kind: PlanObjectKind = Field(
        description="Determines which final-plan collection resolves the ID; criterion maps to acceptance_criteria and sequence_group to sequence_groups.",
    )
    object_id: NonEmptyStr = Field(
        description="Actual final-plan ID for this role; milestone uses milestone_id and plan uses the root plan_id.",
    )
    sequence_id: NonEmptyStr | None = Field(
        default=None,
        description="Used only for milestones, identifying their final parent sequence.",
    )


class PlanChange(ContractModel):
    """One bounded net transformation from old to new objects, with its reason.

    Operations follow these conventions; cross-field relationships are for later validation:
    - add: before=[], after nonempty; add plan objects.
    - revise: one before -> one after, same role; modify plan content.
    - split: one before -> multiple after, same role; split a milestone or sequence.
    - merge: multiple before -> one after, same role; merge milestones or sequences.
    - remove: before nonempty, after=[]; justify why the object no longer applies and do not
      discard required objectives, acceptance conditions, issues, or constraints.
    - relink: one before -> one after, same role; change only dependencies, input bindings,
      protocol/acceptance references, or sequence-group relationships. A new node's own
      dependencies are described with add.

    before/after are object sets for one change, not index-paired batch edits. Put actual
    final field and edge values in the complete plan; reason explains the net change and basis.
    Consolidate repeated changes to one field into the final difference from upstream, rather
    than simulating patch execution. ID normalization or ordinary projection to a new model
    is not itself a substantive change.

    issue_refs points to issue_id in the same analysis.plan.issue_resolutions; justified plan
    extensions without issues may use [] but still require reason. The association is stored
    only here; IssueResolutionPlan has no reverse change ID list. source_*_refs gives lineage
    only; this object specifies revision method and reasons.

    Inserting a kind='repair' milestone only schedules future repair. No number of added
    PlanChanges can change an execution issue's disposition from open to resolved on that basis.
    """

    change_id: NonEmptyStr = Field(description="Unique within this round's analysis.plan_changes.")
    issue_refs: list[NonEmptyStr] = Field(
        description="Reference analysis.plan.issue_resolutions; explicitly use [] if no issue is associated.",
    )
    operation: PlanChangeOperation = Field(
        description="add adds, revise modifies, split/merge splits or merges, remove deletes, and relink reconnects references; record net changes without executing a patch.",
    )
    before_refs: list[SourcePlanObjectRef] = Field(
        description="Old objects in the fixed upstream report; explicitly use [] for add.",
    )
    after_refs: list[PlanObjectRef] = Field(
        description="Final new objects in analysis.plan; explicitly use [] for remove.",
    )
    reason: NonEmptyStr = Field(description="Explain what changed, why, and its scope.")
    evidence: list[EvidenceRef] = Field(default_factory=list)


__all__ = [
    "PlanObjectKind", "PlanChangeOperation", "SourcePlanObjectRef", "PlanObjectRef",
    "PlanChange",
]
