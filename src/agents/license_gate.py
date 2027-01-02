"""License analysis agent; place this file at src/agents/license_gate.py.

The stage prepares the contracts and the pinned repository snapshot. This agent
assembles the prompt, calls the shared runner, and returns a LicenseInfo object.
The stage then checks input binding and semantics and evaluates admission policy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from ..contracts.models.license_gate.agent_context import LicenseAgentContext, LicenseManifestContext
from ..contracts.models.license_gate.common import (
    LicenseGatePolicy,
    LicenseInfo,
)
from ..contracts.models.repo_discovery.repo_discovery_analysis import RepoManifest
from ..contracts.validation.license_gate.agent_context import validate_agent_context
from ..runtime.codex_runner import CodexRunControl, run_codex



def analyze_license(
    license_info: LicenseInfo,
    manifest: RepoManifest | LicenseManifestContext,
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
    """分析固定仓库快照及所选 workflows 关联材料的许可信息。

    license_info 是 connector 准备的初始对象；本函数不原地修改它。
    manifest 提供 workflows、材料引用及已有线索，policy 提供检查要求。
    调用方须保证这些输入相互对应，workspace 对应指定 commit 的快照。

    prompt_path 应指向 src/agents/prompts/license_gate/license_gate.md。
    schema_path 应指向 schemas/license_gate/license_info.schema.json。
    run_dir 用于 runner 保存本次调用的日志与结果，应位于目标快照之外。

    返回新的 LicenseInfo。结果的来源绑定、业务语义及最终准入由 stage
    后续处理；模型调用失败或结构校验失败时，异常直接交给调用方处理。
    """
    # 1. 解析快照的绝对路径，确保 prompt 与 runner 使用相同目录。
    workspace = workspace.expanduser().resolve(strict=True)

    # 2. 复用 connector 的材料选择，直接传完整 manifest 的独立调用在此裁剪。
    instructions = prompt_path.read_text(encoding="utf-8")
    context = LicenseAgentContext.from_inputs(license_info, manifest, policy)
    validate_agent_context(context)

    # 3. 在固定指令后追加本次核查范围与快照位置。
    prompt = (
        f"{instructions}\n\n"
        "## 本次运行输入\n\n"
        "### LicenseAgentContext\n\n"
        "`license_info` 是初始 LicenseInfo，`manifest` 仅列所选 workflows 和材料核查线索。"
        "按 `policy.required_uses` 检查各项用途。\n\n"
        f"```json\n{context.model_dump_json()}\n```\n\n"
        "### 固定源码快照\n\n"
        f"- `snapshot_root`: `{workspace}`\n"
        f"- `commit_sha`: `{license_info.commit_sha}`\n\n"
        "当前工作目录就是上述快照根目录；源码证据路径相对于此目录。\n"
        "快照可能不含 `.git`，版本以调用方提供的 commit_sha 为准。\n"
        "不要通过父目录的 Git 上下文推断版本，或用线上默认分支替换快照。\n"
        "最终只返回一个 LicenseInfo JSON 对象，不输出准入决定。\n"
    )

    # 4. 复用通用 runner：调用 Codex、记录轨迹，并校验输出结构。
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

    # 5. runner 返回 Path；读取结果，再解析成供 stage 使用的模型对象。
    result_json = result_path.read_text(encoding="utf-8")
    return LicenseInfo.model_validate_json(result_json)
