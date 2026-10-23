"""Caller-owned license admission instructions shared by downstream agents.

Keep this separate from license evidence: review is admitted without rewriting
the original decision, and other stages' review outcomes keep their semantics.
"""

from pathlib import Path


_POLICY_PATH = Path(__file__).resolve().parents[1] / "prompts" / "shared" / "license_admission.md"


def with_license_admission_policy(instructions: str) -> str:
    """Append the current factory policy even when a custom role prompt is used."""
    policy = _POLICY_PATH.read_text(encoding="utf-8").strip()
    if not policy:
        raise ValueError(f"License admission policy is empty: {_POLICY_PATH}")
    return instructions.rstrip() + "\n\n" + policy
