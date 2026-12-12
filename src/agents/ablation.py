"""Single synthesis agent shared by A and B."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from ..contracts.models.ablation.single_rollout_synth import SingleRolloutSynthResult
from ..runtime.codex_runner import CodexRunControl, run_codex
from .render_ablation_prompt import render_synthesis_prompt
from .task_construction import ReasoningEffort, WebSearch

if TYPE_CHECKING:
    from ..sandbox.runner import SandboxSession


def run_single_rollout_synth(
    config: Mapping[str, object],
    workspace: str | Path,
    run_dir: str | Path,
    timeout_s: float,
    *,
    input_id: str,
    execution: SandboxSession | None,
    model: str | None,
    reasoning_effort: ReasoningEffort | None,
    network_access: bool,
    web_search: WebSearch = "disabled",
    run_control: CodexRunControl | None = None,
    writable_roots: Sequence[str | Path] = (),
    profile: str | None = None,
    codex_bin: str = "codex",
    env: Mapping[str, str] | None = None,
) -> SingleRolloutSynthResult:
    """Run synthesis in the workspace and return a result bound to input_id.

    config contains four stage-resolved scientific inputs with agent-visible paths.
    workspace and run_dir are host paths. execution accepts an exclusive
    SandboxSession opened by the stage; explicit None uses the local backend.
    The caller supplies model, reasoning effort, network access and timeout.

    The runner records the prompt, actual output schema, logs and result.json.
    partial and failed are valid results; execution and validation errors propagate.
    The stage handles workspace collection, private reference checks, taskspace
    writes and B's multiple invocations.
    """
    prompt = render_synthesis_prompt(config, input_id=input_id)
    # Input and output contracts both strip surrounding whitespace.
    expected_id = input_id.strip()

    def parse_result(raw: str) -> SingleRolloutSynthResult:
        result = SingleRolloutSynthResult.model_validate_json(raw)
        if result.input_id != expected_id:
            raise ValueError(f"Expected input_id {expected_id!r}, got {result.input_id!r}")
        return result

    # run_codex accepts a host schema and saves an adapted copy in each invocation's log directory.
    with NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".schema.json") as schema_file:
        json.dump(SingleRolloutSynthResult.model_json_schema(), schema_file, ensure_ascii=False)
        schema_file.flush()
        result_path = run_codex(
            prompt=prompt,
            schema_path=Path(schema_file.name),
            workspace=Path(workspace).expanduser(),
            run_dir=Path(run_dir).expanduser(),
            timeout_s=timeout_s,
            model=model,
            reasoning_effort=reasoning_effort,
            sandbox="workspace-write",
            web_search=web_search,
            network_access=network_access,
            run_control=run_control,
            writable_roots=writable_roots,
            profile=profile,
            codex_bin=codex_bin,
            env=env,
            skip_git_repo_check=True,
            execution=execution,
            output_validator=parse_result,
        )

    return parse_result(result_path.read_text(encoding="utf-8"))
