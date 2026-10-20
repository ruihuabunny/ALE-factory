"""Reference availability checks, independent of cross-attempt text equality.

The owning stage supplies the reader. A source may be reused, copied or cited
through a different saved document; it need not equal another record or source
set. Workspace capture integrity still uses the separate manifest validators.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ValidationError

from ...models.env_building_and_baseline_reproduction.baseline_reproduction import BaselineReproductionResult
from ...models.env_building_and_baseline_reproduction.reproduction_attempt import BaselineReproductionAttemptResult
from ...models.env_building_and_baseline_reproduction.reproduction_history_context import ReproductionResumeContext, ReproductionArtifactBinding
from ...models.env_building_and_baseline_reproduction.reproduction_repository import RepositoryEnvironment
from ...models.env_building_and_baseline_reproduction.git_operations import GitOperationRequestBase
from ...models.env_building_and_baseline_reproduction.reproduction_common import ReproductionRecordRef, ReproductionArtifact
from ...models.env_building_and_baseline_reproduction.reproduction_common import CriterionEvaluationResult
from ...models.reproducibility_analysis.acceptance import AcceptanceCriterion
from ...models.reproducibility_analysis.common import DocumentRef
from ...models.workspace import RepositoryStateRef, WorkspaceStateRef
from .common import DocumentReader, json_value, strict_json_loads


def read_nonempty_reference(reference: DocumentRef, read_document: DocumentReader) -> bytes:
    """Require readable, nonblank bytes; do not compare with another reference.

    This is an availability check, not a claim of immutable-byte integrity or
    scientific validity. Missing/unreadable documents propagate the reader error.
    """
    if not reference.ref.strip():
        raise ValueError("document.ref: reference must be nonempty")
    content = read_document(reference)
    if not isinstance(content, bytes):
        raise TypeError("DocumentReader must return exact bytes.")
    if not content.strip():
        raise ValueError(f"document.empty: referenced file is empty: {reference.ref}")
    return content


def require_nonempty_target(value: Any, label: str) -> None:
    """Zero and False are observations, not missing evidence."""
    if value is None or isinstance(value, (str, bytes)) and not value.strip():
        raise ValueError(f"{label}: reference target is empty")
    if isinstance(value, (Mapping, list, tuple)) and not value:
        raise ValueError(f"{label}: reference target is empty")


def environment_history_reference(environment: RepositoryEnvironment | None) -> DocumentRef | None:
    """The cited history document is independent of legacy recipe metadata."""
    return environment if environment is None or isinstance(environment, DocumentRef) else environment.manifest_ref


def validate_environment_history(environment: RepositoryEnvironment | None, *, read_document: DocumentReader,
                                 first_attempt: bool = False) -> None:
    """Read the cited record, without treating historical metadata as live state.

    Initial direct document refs cite build/inspection results. Recognize only
    their result-kind fields, without revalidating the full contract, status,
    nested dependencies or current-checkpoint equality. Later calls can cite
    previous attempts. Legacy BuiltEnvironment snapshots use manifest_ref alone.
    """
    reference = environment_history_reference(environment)
    if reference is not None:
        content = read_nonempty_reference(reference, read_document)
        if first_attempt and isinstance(environment, DocumentRef):
            saved = strict_json_loads(content)
            if not (isinstance(saved, Mapping) and (
                    {"build_id", "inspection_ref"} <= saved.keys() or "inspection_status" in saved)):
                raise ValueError("environment: first-attempt document reference must cite an env_build/env_inspection result")


def validate_checkpoint_documents(value: Any, *, read_document: DocumentReader) -> None:
    """Resolve whole/repo checkpoints and every listed preparation source.

    This availability gate reads nonempty saved JSON, not the target's material
    dependencies. Existing workspace/manifest validators retain those duties.
    """
    seen: set[tuple[str, str]] = set()

    def walk(item: Any) -> None:
        if isinstance(item, (ReproductionArtifact, ReproductionArtifactBinding)):
            return
        if isinstance(item, GitOperationRequestBase):
            from .git_operations import validate_git_operation_request
            validate_git_operation_request(item, read_document=read_document)
        elif isinstance(item, RepositoryStateRef):
            walk(item.workspace_state_ref)
        elif isinstance(item, WorkspaceStateRef):
            key = (item.manifest_ref, item.manifest_sha256)
            if key not in seen:
                ref = DocumentRef(ref=item.manifest_ref, sha256=item.manifest_sha256)
                require_nonempty_target(strict_json_loads(read_nonempty_reference(ref, read_document)),
                                        "checkpoint_ref")
                seen.add(key)
        elif isinstance(item, BaseModel):
            for field in type(item).model_fields:
                walk(getattr(item, field))
        elif isinstance(item, Mapping):
            for child in item.values():
                walk(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                walk(child)

    walk(value)


# Backward-compatible entry point for callers introduced with R05.
validate_repository_state_documents = validate_checkpoint_documents


def validate_resume_documents(resume: ReproductionResumeContext, *, read_document: DocumentReader,
                              first_attempt: bool = False) -> None:
    """Resolve saved handoff references without requiring predecessor equality.

    A preparation log is optional, even for a different capture or environment.
    Any log/manifest actually supplied must be readable and nonblank. Null state
    refs remain available for recovery under the existing explicit-gap rules.
    """
    validate_checkpoint_documents(resume, read_document=read_document)
    references = [resume.preparation_log_ref]
    for row in resume.repository_resumes:
        references.append(row.preparation_log_ref)
        validate_environment_history(row.environment, read_document=read_document, first_attempt=first_attempt)
    for reference in references:
        if reference is not None:
            read_nonempty_reference(reference, read_document)


def validate_record_reference(
    reference: ReproductionRecordRef | Mapping[str, Any], *, read_document: DocumentReader,
) -> Any:
    """Resolve a real JSON target; reproduction-result issues=[] is legal.

    An empty issues list says that the saved reproduction result has no issues.
    It does not make a missing field, null, empty object or any other empty list
    valid. No traversal of the target's own references is needed for this check.
    """
    from .result_semantics import pointer_tokens, resolve_pointer

    ref = ReproductionRecordRef.model_validate(json_value(reference))
    document = strict_json_loads(read_nonempty_reference(ref.document_ref, read_document))
    value = resolve_pointer(document, ref.pointer, "record_ref.pointer")
    tokens = pointer_tokens(ref.pointer, "record_ref.pointer")
    if isinstance(value, list) and not value and tokens and tokens[-1] == "issues":
        parent_pointer = ref.pointer.rsplit("/", 1)[0]
        parent = resolve_pointer(document, parent_pointer, "record_ref.pointer")
        for model in (BaselineReproductionResult, BaselineReproductionAttemptResult):
            try:
                model.model_validate(parent)
            except ValidationError:
                continue
            return value
    require_nonempty_target(value, "record_ref.pointer")
    return value


def validate_criterion_spec_reference(
    evaluation: CriterionEvaluationResult, *, read_document: DocumentReader,
) -> AcceptanceCriterion | None:
    """Resolve this evaluation's version without comparing it with an old spec."""
    if evaluation.effective_spec_ref is None:
        return None
    from .result_semantics import require

    specification = AcceptanceCriterion.model_validate(strict_json_loads(
        read_nonempty_reference(evaluation.effective_spec_ref, read_document)))
    require(specification.criterion_id == evaluation.criterion_id, "effective_spec_ref",
            "saved specification does not match the evaluation's criterion ID")
    if evaluation.result.status == "pass":
        require(specification.expected.determination != "pending", "effective_spec_ref",
                "a still-pending effective specification cannot pass")
    return specification


__all__ = ["read_nonempty_reference", "require_nonempty_target", "validate_record_reference", "environment_history_reference", "validate_environment_history",
           "validate_criterion_spec_reference", "validate_checkpoint_documents",
           "validate_repository_state_documents", "validate_resume_documents"]
