"""CLI entry point for ``python -m src.stages.repo_discovery``."""

from .discover import main


if __name__ == "__main__":
    raise SystemExit(main())
