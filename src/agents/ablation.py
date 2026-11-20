"""A/B 共用的单次合成 agent。"""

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
    """在指定 workspace 执行一次合成，返回与 input_id 绑定的结构化结果。

    config 是 stage 已解析的四项科学输入，材料引用使用 agent 可见的路径。
    workspace 和 run_dir 使用宿主路径。execution 接受 stage 已打开的独占
    SandboxSession，显式传 None 时使用 runtime 的本地执行后端。
    模型、推理强度、联网权限和本次超时由调用方按实验配置传入。

    runner 记录 prompt、实际使用的输出 schema、执行日志及 result.json。
    partial 和 failed 也是有效的合成结果；执行异常或输出校验失败则向上传播。
    工作区采集、私有引用核验、taskspace 写入及 B 的多次调度由 stage 处理。
    """
    prompt = render_synthesis_prompt(config, input_id=input_id)
    # 输入与输出 contract 均会去掉字符串首尾空白。
    expected_id = input_id.strip()

    def parse_result(raw: str) -> SingleRolloutSynthResult:
        result = SingleRolloutSynthResult.model_validate_json(raw)
        if result.input_id != expected_id:
            raise ValueError(f"Expected input_id {expected_id!r}, got {result.input_id!r}")
        return result

    # run_codex 接受宿主 schema 文件，并在每次调用的日志目录保存适配后的副本。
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