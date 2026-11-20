import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 直接运行脚本时，将项目根目录加入导入路径，确保可以导入 src 包。
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agents.repo_discovery import search_repository
from src.config.config_loader import load_discovery_spec
from src.contracts.models.repo_discovery import RepoDiscoverySearchResult
from src.contracts.models.repo_discovery.run import export_schemas


def main() -> None:
    # 1. 脚本位于 scripts/manual_checks/，所有路径统一从项目根目录开始。
    root = PROJECT_ROOT

    # 2. 使用现有入口，从 contract 导出 schema
    export_schemas(output_dir=root / "schemas")

    # 3. 加载已有配置
    spec = load_discovery_spec(root / "configs/osqp/repo_discovery.yaml")

    # 只修改本次运行的对象，让返回结果便于检查；不修改 YAML
    spec.max_candidates = 1

    # 4. 真实调用 search_repository
    run_dir = root / "runs/search_smoke"
    print(f"开始搜索，日志目录：{run_dir}")

    result = search_repository(
        spec=spec,
        workspace=root,
        run_dir=run_dir,
        timeout_s=300,
        prompt_path=(
            root
            / "src/agents/prompts/repo_discovery/repo_discovery_search.md"
        ),
        schema_path=(
            root
            / "schemas/repo_discovery/repo_discovery_search.schema.json"
        ),
        model="gpt-6-astra"
    )

    # 5. 检查返回类型和候选数量
    assert isinstance(result, RepoDiscoverySearchResult)
    assert len(result.candidates) <= spec.max_candidates

    # 打印完整结果，检查实际搜索内容
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
