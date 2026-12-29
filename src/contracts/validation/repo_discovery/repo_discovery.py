from collections import Counter

from src.contracts.models.repo_discovery import RepoDiscoveryAnalysis, RepoIdentity


class RepoDiscoverySemanticError(ValueError):
    """Raised when discovery output contains inconsistent references."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = issues
        super().__init__("\n".join(issues))


def is_local_git_source(source_id: str) -> bool:
    """Local identities are stable across imports. Paths are supplied by the host."""
    kind, _, name = source_id.partition(":")
    return kind in {"local_git", "wiscientist"} and bool(name.strip())


def repo_identity_issues(identity: RepoIdentity, path: str = "repo_identity") -> list[str]:
    """Return issues for direct validation or aggregation in a downstream contract."""
    if identity.repo_url is None and not is_local_git_source(identity.source_id):
        return [f"{path}.repo_url: remote sources require an HTTP(S) repo_url"]
    return []


def validate_repo_identity_semantics(identity: RepoIdentity) -> None:
    issues = repo_identity_issues(identity)
    if issues:
        raise RepoDiscoverySemanticError(issues)


def validate_analysis_semantics(
    analysis: RepoDiscoveryAnalysis,
) -> None:
    """Check ID uniqueness and reference integrity.

    Returns None on success; raises RepoDiscoverySemanticError on failure.
    """
    issues: list[str] = []

    def collect_ids(values: list[str], label: str) -> set[str]:
        duplicates = [
            value
            for value, count in Counter(values).items()
            if count > 1
        ]
        if duplicates:
            issues.append(f"{label}: duplicate IDs {duplicates}")
        return set(values)

    def check_refs(
        refs: list[str],
        known_ids: set[str],
        location: str,
    ) -> None:
        missing = sorted(set(refs) - known_ids)
        if missing:
            issues.append(f"{location}: unknown IDs {missing}")

    paper_ids = collect_ids(
        [paper.paper_id for paper in analysis.paper_hints],
        "paper_hints",
    )
    dataset_ids = collect_ids(
        [dataset.dataset_id for dataset in analysis.dataset_hints],
        "dataset_hints",
    )
    collect_ids(
        [
            workflow.workflow_info.workflow_id
            for workflow in analysis.candidate_workflows
        ],
        "candidate_workflows",
    )

    for index, dataset in enumerate(analysis.dataset_hints):
        check_refs(
            dataset.paper_refs,
            paper_ids,
            f"dataset_hints[{index}].paper_refs",
        )

    for index, workflow in enumerate(analysis.candidate_workflows):
        info = workflow.workflow_info
        location = f"candidate_workflows[{index}].workflow_info"

        check_refs(
            info.paper_refs,
            paper_ids,
            f"{location}.paper_refs",
        )
        check_refs(
            info.dataset_refs,
            dataset_ids,
            f"{location}.dataset_refs",
        )
        check_refs(
            [result.paper_id for result in info.paper_result_refs],
            paper_ids,
            f"{location}.paper_result_refs",
        )

    if issues:
        raise RepoDiscoverySemanticError(issues)