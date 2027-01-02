"""导出 license gate schemas，并校验 JSON 是否符合对应模型。"""

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, ValidationError

from .agent_context import LicenseAgentContext
from .common import (
    LicenseGateDecision,
    LicenseGatePolicy,
    LicenseInfo,
)


# 1. 模型注册表：名字 -> Pydantic 模型类。
CONTRACT_MODELS: dict[str, type[BaseModel]] = {
    "agent_context": LicenseAgentContext,
    "license_info": LicenseInfo,
    "license_gate_policy": LicenseGatePolicy,
    "license_gate_decision": LicenseGateDecision,
}


# 2. 导出 JSON Schema。
def export_schemas(
    output_dir: str | Path | None = None,
) -> list[Path]:
    """output_dir 是 schema 根目录；文件写入其 license_gate 子目录。"""

    if output_dir is None:
        schema_root = Path(__file__).resolve().parents[4] / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    stage_dir = schema_root / "license_gate"
    stage_dir.mkdir(parents=True, exist_ok=True)

    exported_paths: list[Path] = []

    for name, model in CONTRACT_MODELS.items():
        schema = model.model_json_schema(mode="validation")
        output_path = stage_dir / f"{name}.schema.json"

        output_path.write_text(
            json.dumps(
                schema,
                indent=2,
                ensure_ascii=False,
                allow_nan=False,
            ) + "\n",
            encoding="utf-8",
        )
        exported_paths.append(output_path)

    return exported_paths


# 3. JSON 结构校验：返回解析后的模型对象。
def validate_json(
    model_name: str,
    data: str | bytes | bytearray,
) -> BaseModel:
    """执行 Pydantic 模型校验；额外业务语义由 validation 模块检查。"""

    if model_name not in CONTRACT_MODELS:
        raise ValueError(f"Unknown contract: {model_name}")

    model = CONTRACT_MODELS[model_name]
    return model.model_validate_json(data)


# 4. 命令行接口。
def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")

    # export 子命令。
    export_parser = commands.add_parser(
        "export",
        help="Export license gate JSON Schemas.",
    )
    export_parser.add_argument(
        "--output-dir",
        type=Path,
        help="Schema root directory; defaults to project schemas/.",
    )

    # validate 子命令。
    validate_parser = commands.add_parser(
        "validate",
        help="Validate JSON against a license gate model.",
    )
    validate_parser.add_argument(
        "model",
        choices=sorted(CONTRACT_MODELS),
        help="Contract model to use.",
    )
    validate_parser.add_argument(
        "path",
        type=Path,
        help="Path to the JSON data file.",
    )

    args = parser.parse_args(argv)

    try:
        # 不传子命令时，默认导出 schema。
        if args.command in (None, "export"):
            paths = export_schemas(
                getattr(args, "output_dir", None)
            )
            for path in paths:
                print(f"Exported: {path}")

        elif args.command == "validate":
            result = validate_json(
                args.model,
                args.path.read_bytes(),
            )
            print(
                f"Structure valid: {type(result).__name__} "
                f"({args.path})"
            )

    except (OSError, ValidationError) as exc:
        parser.exit(1, f"{exc}\n")


# 导入此模块时不会自动执行 CLI。
if __name__ == "__main__":
    main()