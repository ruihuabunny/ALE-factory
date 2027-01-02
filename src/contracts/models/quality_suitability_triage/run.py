"""导出 quality_suitability_triage schemas，并解析/校验 contract JSON。

目标位置：src/contracts/models/quality_suitability_triage/run.py。

在项目根目录运行：
    python -m src.contracts.models.quality_suitability_triage.run
    python -m src.contracts.models.quality_suitability_triage.run export --output-dir schemas
    python -m src.contracts.models.quality_suitability_triage.run validate agent_context PATH
    python -m src.contracts.models.quality_suitability_triage.run validate triage_report PATH

无子命令时默认导出本阶段的所有已注册 schema。校验使用 Pydantic 的模型字段、
类型、默认值及基础约束，返回对应模型对象；不证明 ID 引用、材料覆盖、
证据、许可绑定或准入决定在语义上正确。相关检查由 validation 及 stage
处理，准入聚合由 evaluator 负责。

本模块直接引用本阶段的模型，导入时不写文件、不调用 agent 或访问网络。
summary contract 实现后，可在 CONTRACT_MODELS 中增加独立的注册项。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .ALE_suitability import SuitabilityAnalysis
from .agent_context import TriageAgentContext
from .report import TriageReport
from .research_quality import QualityAnalysis
from .triage import TriageInput, TriagePolicy


# 只注册需要独立交换、保存或校验的顶层 contract。
# TriageScope、PaperQualityAnalysis、SequenceDecision、各 policy/check 子模型
# 会随所属顶层模型进入 schema 的 $defs，不重复导出单独文件。
# 命名同时用作 validate 的 model 参数及 schema 文件名。
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "triage_policy": TriagePolicy,
    "triage_input": TriageInput,
    "agent_context": TriageAgentContext,
    "quality_analysis": QualityAnalysis,
    "suitability_analysis": SuitabilityAnalysis,
    "triage_report": TriageReport,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """导出本阶段所有已注册的 JSON Schema，返回它们的绝对路径。

    output_dir 是所有阶段共享的 schema 根目录；本阶段写入其中的
    quality_suitability_triage/ 子目录。默认使用项目根目录下的 schemas/，
    不受当前工作目录影响。显式相对路径则相对于调用者的工作目录解析。

    已注册文件按当前模型重新生成；不删除目录内的其他文件。
    agent_context 描述裁剪后的模型输入。模型输出使用对应的 analysis schema，
    triage_report 描述由 stage/evaluator 组装的最终产物。
    """
    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    # 先完成所有模型的 schema 生成，再开始写入。
    documents = {
        name: json.dumps(
            model.model_json_schema(mode="validation"),
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        ) + "\n"
        for name, model in CONTRACT_MODELS.items()
    }

    stage_dir = schema_root / "quality_suitability_triage"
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
    """按注册名称执行模型结构校验，返回对应的 Pydantic 模型对象。

    未知模型名抛出 ValueError；JSON 或字段不符合模型时抛出 ValidationError。
    保留各模型既有的默认值、类型转换及约束行为，不额外执行业务语义校验。
    输入必须是 JSON 文本或字节；policy YAML 的读取、runtime 字段拆分仍由
    config loader 完成。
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
        help="Export this stage's JSON Schemas (default command).",
    )
    export_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Schema root directory; defaults to project schemas/.",
    )

    validate_parser = commands.add_parser(
        "validate",
        help="Validate contract JSON structure; no business semantic checks.",
    )
    validate_parser.add_argument(
        "model",
        choices=sorted(CONTRACT_MODELS),
        help="Contract model to use.",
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
    except (OSError, ValidationError) as exc:
        parser.exit(1, f"{exc}\n")


__all__ = ["CONTRACT_MODELS", "export_schemas", "validate_json", "main"]


if __name__ == "__main__":
    main()
