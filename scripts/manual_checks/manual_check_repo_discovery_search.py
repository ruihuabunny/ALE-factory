import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Add the project root to the import path when running this script directly.
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agents.repo_discovery import search_repository
from src.config.config_loader import load_discovery_spec
from src.contracts.models.repo_discovery import RepoDiscoverySearchResult
from src.contracts.models.repo_discovery.run import export_schemas


def main() -> None:
    # 1. Resolve all paths from the project root.
    root = PROJECT_ROOT

    # 2. Export the schema from the contract using the existing entry point.
    export_schemas(output_dir=root / "schemas")

    # 3. Load the existing configuration.
    spec = load_discovery_spec(root / "configs/osqp/repo_discovery.yaml")

    # Modify only this run’s object for easier inspection; leave the YAML unchanged.
    spec.max_candidates = 1

    # 4. Call search_repository.
    run_dir = root / "runs/search_smoke"
    print(f"Starting search; log directory: {run_dir}")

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

    # 5. Check the return type and candidate count.
    assert isinstance(result, RepoDiscoverySearchResult)
    assert len(result.candidates) <= spec.max_candidates

    # Print the complete result for inspection.
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
