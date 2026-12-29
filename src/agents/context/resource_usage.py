"""Shared resource guidance for analysis, execution and task generation."""

from pathlib import Path


_POLICY = Path(__file__).resolve().parents[1] / "prompts" / "shared" / "resource_usage.md"


def with_resource_policy(instructions: str) -> str:
    """Apply the same measurement rules to built-in and custom role prompts."""
    return instructions.rstrip() + "\n\n" + _POLICY.read_text(encoding="utf-8").strip()
