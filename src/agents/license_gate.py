"""License analysis agent; place this file at src/agents/license_gate.py.

The stage prepares the contracts and the pinned repository snapshot. This agent
assembles the prompt, calls the shared runner, and returns a LicenseInfo object.
The stage then checks input binding and semantics and evaluates admission policy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from ..contracts.models.license_gate.common import (
    LicenseGatePolicy,
    LicenseInfo,
)
from ..contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest
from ..runtime.codex_runner import CodexRunControl, run_codex



def analyze_license(
    license_info: LicenseInfo,
    manifest: RepoManifest,
    policy: LicenseGatePolicy,
    workspace: Path,
    run_dir: Path,
    timeout_s: float,
    *,
    prompt_path: Path,
    schema_path: Path,
    model: str | None = "gpt-6-sol",
    reasoning_effort: Literal[
        "minimal", "low", "medium", "high", "xhigh", "max", "ultra"
    ] | None = "max",
    run_control: CodexRunControl | None = None,
) -> LicenseInfo:
    """Analyze licenses for a fixed repository snapshot and materials associated with selected workflows.

    license_info is the connector-prepared initial object; this function does not
    modify it in place. manifest supplies workflows, material references, and
    leads; policy provides inspection requirements. The caller ensures inputs
    correspond and workspace is the snapshot at the specified commit.

    prompt_path should point to src/agents/prompts/license_gate/license_gate.md.
    schema_path should point to schemas/license_gate/license_info.schema.json.
    run_dir stores runner logs and results and should be outside the target snapshot.

    Return a new LicenseInfo. The stage handles source binding, business semantics,
    and admission; model call or structural validation exceptions propagate to caller.
    """
    # 1. Resolve the absolute snapshot path so the prompt and runner use the same directory.
    workspace = workspace.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)

    # 2. Read fixed instructions and serialize the three input objects as JSON.
    instructions = prompt_path.read_text(encoding="utf-8")
    license_info_json = license_info.model_dump_json(indent=2)
    manifest_json = manifest.model_dump_json(indent=2)
    policy_json = policy.model_dump_json(indent=2)

    # 3. Append this run's inputs to the instructions, with fields matching the existing prompt.
    prompt = (
        f"{instructions}\n\n"
        "## Inputs for this run\n\n"
        "### Initial LicenseInfo\n\n"
        "The following object is the input baseline for license analysis; retain identities and material inventories as instructed.\n\n"
        f"```json\n{license_info_json}\n```\n\n"
        "### Corresponding RepoManifest\n\n"
        "The following manifest provides selected workflows, material references, and leads to verify.\n\n"
        f"```json\n{manifest_json}\n```\n\n"
        "### LicenseGatePolicy\n\n"
        "Use required_uses to determine inspection requirements; the evaluator generates the final admission decision.\n\n"
        f"```json\n{policy_json}\n```\n\n"
        "### Fixed source snapshot\n\n"
        f"- `snapshot_root`: `{workspace}`\n"
        f"- `commit_sha`: `{license_info.commit_sha}`\n\n"
        "The current working directory is the snapshot root above; source evidence paths are relative to it.\n"
        "The snapshot may lack `.git`; use the commit_sha supplied by the caller.\n"
        "Do not infer the version from a parent Git context or replace the snapshot with the online default branch.\n"
        "Return only one LicenseInfo JSON object; do not output an admission decision.\n"
    )

    # 4. Reuse the shared runner to call Codex, record the trace, and validate output structure.
    result_path = run_codex(
        prompt=prompt,
        run_control=run_control,
        schema_path=schema_path,
        workspace=workspace,
        run_dir=run_dir,
        timeout_s=timeout_s,
        model=model,
        reasoning_effort=reasoning_effort,
        sandbox="read-only",
        web_search="live",
        skip_git_repo_check=True,
        output_validator=LicenseInfo.model_validate_json,
    )

    # 5. The runner returns a Path; read and parse the result into a model for the stage.
    result_json = result_path.read_text(encoding="utf-8")
    return LicenseInfo.model_validate_json(result_json)
