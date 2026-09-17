"""Goal: Generate JSON Schemas from the authoritative Python contract models.

Planned inputs:
    The registered contract models and their schema versions.
Planned outputs:
    Generated schemas/*.schema.json files with consistent model-to-filename mappings.

Responsibilities:
    Retain the existing per-stage model split instead of introducing duplicate field definitions.
    Map EnvironmentManifest, SourceBaselineResult, TaskWorkspaceManifest, and ALEInstance to their documented schema filenames.
    Export only implemented models; empty placeholder files are not usable validators.
    Keep schema generation separate from stage execution and scientific verification.

Related modules:
    src/contracts/common.py
    schemas/
    src/README.md

This module is a documentation scaffold; its types and runtime behavior are not implemented yet.
"""
from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from .repo_discovery import (
    DiscoverySpec,
    RepoAssessment,
    RepoDiscoveryAnalysis,
    RepoManifest,
)


# 路径相对于 schemas/；以后增加 stage 时，在这里注册已实现的顶层模型。
SCHEMA_MODELS: dict[str, type[BaseModel]] = {
    "repo_discovery/discovery_spec.schema.json": DiscoverySpec,
    "repo_discovery/repo_discovery_analysis.schema.json": RepoDiscoveryAnalysis,
    "repo_discovery/repo_manifest.schema.json": RepoManifest,
    "repo_discovery/repo_assessment.schema.json": RepoAssessment,
}


def export_schemas(output_dir: str | Path | None = None) -> list[Path]:
    """生成已注册的 schema，返回写入文件的绝对路径。

    output_dir 指 schemas 的根目录，函数会在其中创建 stage 子目录。
    未指定时，根据本脚本在 src/contracts/models/ 中的位置定位项目根目录，
    输出位置不依赖调用时的工作目录。
    已有同名 schema 会被重新生成，确保与当前 Python contract 一致。
    """
    if output_dir is None:
        project_root = Path(__file__).resolve().parents[3]
        schema_root = project_root / "schemas"
    else:
        schema_root = Path(output_dir).expanduser().resolve()

    exported_paths: list[Path] = []

    for relative_path, model in SCHEMA_MODELS.items():
        schema = model.model_json_schema(mode="validation")
        output_path = schema_root / relative_path
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(schema, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        exported_paths.append(output_path)

    return exported_paths


def main() -> None:
    for output_path in export_schemas():
        print(f"Exported: {output_path}")


if __name__ == "__main__":
    main()