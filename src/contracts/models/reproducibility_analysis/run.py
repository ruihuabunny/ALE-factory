"""导出 reproducibility_analysis schemas，并解析/校验 contract JSON。


在项目根目录运行：
    python -m src.contracts.models.reproducibility_analysis.run
    python -m src.contracts.models.reproducibility_analysis.run export --output-dir schemas
    python -m src.contracts.models.reproducibility_analysis.run validate reproducibility_analysis PATH

无子命令时默认导出本阶段全部已注册 schema。校验使用 Pydantic 的模型字段、
类型、默认值及基础约束，返回对应模型对象；不证明 ID 引用、依赖图、
计划变更、问题覆盖或验收依据在语义上正确。相关检查由 validation 及
stage 处理，后续准入聚合由 evaluator 负责。

本模块直接引用已有模型，导入时不写文件、不调用 agent 或访问网络。
它不解析上游报告引用、不执行 milestone，也不判断修复或复现是否成功。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .input import ReproducibilityInput
from .plan import ReproductionPlan
from .report import ReproducibilityAnalysis, ReproducibilityReport
from .context import TriageContext
from .prompt_context import ReproducibilityAgentContext, RoutingAgentContext
from .planning_result import SequencePlanningResult, MilestonePlanningResult
from .router import ReproductionRoutingDecision
from .revision_context import PlanningRevisionContext


# 只注册需要独立交换、保存或校验的顶层 contract。
# reproduction_plan 供下游单独保存、读取最终完整计划。
# MilestonePlan、MilestoneSequence、PlanChange 等子模型随所属顶层模型
# 进入 schema 的 $defs，不重复导出单独文件。
# 命名同时用作 validate 的 model 参数及 schema 文件名。
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "reproducibility_input": ReproducibilityInput,
    "reproducibility_analysis": ReproducibilityAnalysis,
    "reproducibility_report": ReproducibilityReport,
    "reproduction_plan": ReproductionPlan,
    "triage_context": TriageContext,
    "agent_context": ReproducibilityAgentContext,
    "routing_context": RoutingAgentContext,
    "sequence_planning_result": SequencePlanningResult,
    "milestone_planning_result": MilestonePlanningResult,
    "reproduction_routing_decision": ReproductionRoutingDecision,
    "planning_revision_context": PlanningRevisionContext
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """导出本阶段全部已注册 JSON Schema，返回它们的绝对路径。

    output_dir 是所有阶段共享的 schema 根目录；本阶段写入其中的
    reproducibility_analysis/ 子目录。默认使用项目根目录下的 schemas/，
    不受当前工作目录影响。显式相对路径则相对于调用者的工作目录解析。

    已注册文件按当前模型重新生成；不删除目录内的其他文件。
    agent 的输出 schema 使用 reproducibility_analysis，包含完整 plan
    和必填 plan_changes；reproducibility_report 描述 stage 组装的报告。
    reproduction_plan 仅描述计划本身，不替代 agent 的完整分析输出。
    triage_context 保存完整交接，agent_context 与 routing_context 描述模型实际读取的规划和路由视图。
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

    stage_dir = schema_root / "reproducibility_analysis"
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
    输入必须是 JSON 文本或字节；上游报告、预算文件和快照的加载仍由调用方
    完成。本函数不补造 plan_changes，不把结构通过解释为计划已可执行。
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
