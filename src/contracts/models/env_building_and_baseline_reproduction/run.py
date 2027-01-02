"""Export env-building/baseline-reproduction schemas and validate contract JSON.

在项目根目录运行：
    python -m src.contracts.models.env_building_and_baseline_reproduction.run
    python -m src.contracts.models.env_building_and_baseline_reproduction.run export --output-dir schemas
    python -m src.contracts.models.env_building_and_baseline_reproduction.run validate baseline_reproduction_result PATH

无子命令时导出注册表中的全部 JSON Schema。--output-dir 指定所有阶段
共用的 schema 根目录，本模块会在其中创建本阶段子目录。

注册当前已定义且独立交换的顶层模型，以及 registry/state 交换所需的
workflow、workspace 与 repo 状态引用。产物、检查、预算等子模型随父模型进入 $defs。后续阶段输入/每轮请求 contract 定稿后，
再显式加入注册表；不通过忽略 ImportError 来静默跳过缺失模型。

validate_json 只使用 Pydantic 的字段、类型、默认值和基础约束，返回
模型对象；它不检查跨对象 ID、状态/材料连续性、预算账本或实际验收证据。
语义校验由 src/contracts/validation 的本阶段入口处理。

本模块导入时不写文件、不运行 stage，也不调用 agent。attempt 与最终
result 分别注册：中间 agent 使用 attempt 的 schema，最终 result 的
schema 用于 stage 汇总产物，不把最终结果送回内部 repair 循环。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from ..workspace import WorkflowRef, WorkspaceRef, RepositoryStateRef
from .agent_context import BaselineAgentContext
from .baseline_reproduction import BaselineReproductionResult
from .env_build import EnvBuildResult, WorkflowEnvBuildResult
from .env_inspection import EnvInspectionResult, WorkflowEnvInspectionResult
from .environment_reproduction_context import EnvironmentReproductionContext
from .git_capture import GitCaptureRequest, GitCaptureResult
from .git_operations import GitOperationRequestDocument, GitOperationResult
from .reproduction_attempt import BaselineReproductionAttemptResult
from .reproduction_context import ReproductionContext
from .reproduction_history_context import BaselineReproductionHistoryContext
from .router import BaselineReproductionRoutingDecision
from .workspace_manifest import DirectoryManifest, WorkspaceStateManifest


_SCHEMA_SUBDIRECTORY = "env_building_and_baseline_reproduction"

# 注册名称同时用于 validate 的 model 参数和导出文件名。
# 新增顶层 contract 时在此显式注册；不要复制各模型的字段定义。
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "agent_context": BaselineAgentContext,
    "environment_reproduction_context": EnvironmentReproductionContext,
    "workflow_ref": WorkflowRef,
    "workspace_ref": WorkspaceRef,
    "repository_state_ref": RepositoryStateRef,
    "env_inspection_result": EnvInspectionResult,
    "env_build_result": EnvBuildResult,
    "workflow_env_inspection_result": WorkflowEnvInspectionResult,
    "workflow_env_build_result": WorkflowEnvBuildResult,
    "reproduction_context": ReproductionContext,
    "baseline_reproduction_attempt_result": BaselineReproductionAttemptResult,
    "baseline_reproduction_history_context": BaselineReproductionHistoryContext,
    "baseline_reproduction_result": BaselineReproductionResult,
    "baseline_reproduction_routing_decision": BaselineReproductionRoutingDecision,
    "directory_manifest": DirectoryManifest,
    "workspace_state_manifest": WorkspaceStateManifest,
    "git_operation_request": GitOperationRequestDocument,
    "git_operation_result": GitOperationResult,
    "git_capture_request": GitCaptureRequest,
    "git_capture_result": GitCaptureResult,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """导出全部已注册模型，按注册顺序返回 schema 文件的绝对路径。

    默认根目录为项目的 schemas/，由本模块的部署路径定位，与当前 cwd
    无关。显式 output_dir 相对于调用者 cwd 解析，并展开 ~；本阶段始终
    写入该根目录的 env_building_and_baseline_reproduction/ 子目录。

    先生成全部 schema 再开始写文件，使模型生成错误不会导致部分模型
    已被更新。已注册文件会重新生成；目录内其他文件不删除。
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    documents = {
        name: json.dumps(
            model.model_json_schema(mode="validation"),
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
        for name, model in CONTRACT_MODELS.items()
    }

    stage_dir = schema_root / _SCHEMA_SUBDIRECTORY
    stage_dir.mkdir(parents=True, exist_ok=True)
    exported_paths: list[Path] = []
    for name, document in documents.items():
        output_path = stage_dir / f"{name}.schema.json"
        output_path.write_text(document, encoding="utf-8")
        exported_paths.append(output_path)
    return exported_paths


def validate_json(
    model_name: str,
    data: str | bytes | bytearray,
) -> BaseModel:
    """解析并校验一个已注册 contract 的 JSON，保留模型自身的转换规则。

    未知模型名抛出 ValueError；JSON/结构不符合模型时抛出 ValidationError。
    结构通过不表示环境 ready、预算可继续或 baseline 复现已通过。
    """
    try:
        model = CONTRACT_MODELS[model_name]
    except KeyError:
        available = ", ".join(CONTRACT_MODELS)
        raise ValueError(
            f"Unknown contract: {model_name!r}. Available: {available}"
        ) from None
    return model.model_validate_json(data)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")

    export_parser = commands.add_parser(
        "export",
        help="Export all registered JSON Schemas (default command).",
    )
    export_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Schema root directory; defaults to the project schemas/ directory.",
    )

    validate_parser = commands.add_parser(
        "validate",
        help="Validate contract JSON structure; no business semantic checks.",
    )
    validate_parser.add_argument(
        "model",
        choices=sorted(CONTRACT_MODELS),
        help="Registered contract model to use.",
    )
    validate_parser.add_argument("path", type=Path, help="Path to the JSON file.")

    args = parser.parse_args(argv)
    try:
        if args.command in (None, "export"):
            for output_path in export_schemas(getattr(args, "output_dir", None)):
                print(f"Exported: {output_path}")
        elif args.command == "validate":
            path = args.path.expanduser()
            result = validate_json(args.model, path.read_bytes())
            print(f"Structure valid: {type(result).__name__} ({path})")
    except (OSError, ValidationError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


__all__ = ["CONTRACT_MODELS", "export_schemas", "validate_json", "main"]


if __name__ == "__main__":
    main()

