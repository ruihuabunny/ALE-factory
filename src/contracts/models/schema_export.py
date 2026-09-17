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
import json
from pathlib import Path

from .repo_discovery import DiscoverySpec


def main() -> None:
    # 从 contract 类生成 schema 字典
    schema = DiscoverySpec.model_json_schema()

    # 写入 JSON 文件
    output_path = Path("schemas/discovery_spec.schema.json")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(schema, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()