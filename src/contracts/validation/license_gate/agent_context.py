"""Stage 2 调用模型前的最小引用校验。"""

from ...models.license_gate.agent_context import LicenseAgentContext
from .license_gate import LicenseGateSemanticError, _check_same_ids


def validate_agent_context(context: LicenseAgentContext) -> None:
    """只核对裁剪后的 ID 和已有引用。允许空材料清单、未核实身份和缺失许可线索。"""
    info = context.license_info
    view = context.manifest
    issues: list[str] = []
    paper_ids = {p.paper_id for p in info.papers}
    dataset_ids = {d.dataset_id for d in info.datasets}

    _check_same_ids(
        {w.workflow_id for w in view.workflows}, set(info.workflow_ids),
        "context.manifest.workflows", issues,
    )
    _check_same_ids({p.paper_id for p in view.papers}, paper_ids, "context.manifest.papers", issues)
    _check_same_ids({d.dataset_id for d in view.datasets}, dataset_ids, "context.manifest.datasets", issues)

    def check_refs(refs: list[str], ids: set[str], path: str) -> None:
        if missing := sorted(set(refs) - ids):
            issues.append(f"context.manifest.{path}: unknown IDs {missing}")

    for i, workflow in enumerate(view.workflows):
        check_refs(workflow.paper_refs, paper_ids, f"workflows[{i}].paper_refs")
        check_refs(workflow.dataset_refs, dataset_ids, f"workflows[{i}].dataset_refs")
    for i, dataset in enumerate(view.datasets):
        check_refs(dataset.paper_refs, paper_ids, f"datasets[{i}].paper_refs")

    if issues:
        raise LicenseGateSemanticError(issues)
