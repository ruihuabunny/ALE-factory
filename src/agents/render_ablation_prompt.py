"""Render the A/B synthesis prompt. 

From the repository root:
    python -m src.agents.render_ablation_prompt --config TARGET.yaml --input-id RUN_ID

TARGET.yaml supplies the four scientific inputs, using sandbox-visible refs:

    paper: {ref: "<paper path>", pointer: "<version and section>"}
    repository_and_revision:
      - repo_id: "<repository name>"
        url: "<upstream URL>"
        commit_sha: "<full pinned commit SHA>"
        snapshot_ref: {ref: "<mounted repository path>"}
    target_experiment:
      target_id: "<target identifier>"
      objective: "<scientific objective>"
      scope: "<fixed coverage>"
      data_refs: []
    execution_context:
      environment: "<sandbox, resources and permissions>"
      allowed_tools: ["<available tool>"]
      budget: "<allocated rollout budget, with units and limits>"

A stage which already resolved the target and its budget can pass the four
values directly to render_synthesis_prompt(). This module performs no rollout.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Mapping
import json
from pathlib import Path
import re

from ..config.config_loader import read_config_mapping
from ..contracts.models.ablation.single_rollout_synth import (
    SingleRolloutSynthInput,
    SingleRolloutSynthResult,
)

_PROMPTS = Path(__file__).resolve().parent / "prompts"
_TEMPLATE = _PROMPTS / "ablation" / "single_rollout_task_compiler_prompt.md"
_RUBRIC_GUIDE = _PROMPTS / "task_construction" / "judge_rubrics_writing.md"
_CONFIG_FIELDS = ("paper", "repository_and_revision", "target_experiment", "execution_context")
_SHARED_FIELD = "shared_construction_contract"
_SLOT = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z_0-9]*)\s*\}\}")


def _section(guide: str, heading: str) -> str:
    """Read a named Stage 6 Markdown section, up to the next level-two heading."""
    marker = f"\n## {heading}\n"
    if guide.count(marker) != 1:
        raise ValueError(f"Expected one section {heading!r} in {_RUBRIC_GUIDE}")
    return guide.split(marker, 1)[1].split("\n## ", 1)[0].strip()


def _shared_contract() -> str:
    guide = _RUBRIC_GUIDE.read_text(encoding="utf-8")
    groups = _section(guide, "Result-focused group scoring")
    protocol = _section(guide, "Scientific conventions: comparing Stage 5 and Stage 8")
    # Only the shared penalty rule follows this marker. Earlier paragraphs
    # describe Stage 5 handoffs and a worked OSQP example.
    marker = "**Apply a fixed 20% instance-level score deduction for violations of scientific conventions:"
    if protocol.count(marker) != 1:
        raise ValueError(f"Cannot locate the shared protocol penalty rule in {_RUBRIC_GUIDE}")
    penalty = protocol[protocol.index(marker):]
    schema = SingleRolloutSynthResult.model_json_schema()
    return "\n".join((
        "In the scoring guide below, Stage 5 GT means the reproduction results independently obtained by this synthesis; Stage 8 means the candidate being evaluated.",
        "State the protocol deduction rule below in evaluation_instructions and score according to the contribution of affected instances.",
        "", groups, "", penalty, "",
        "SingleRolloutSynthResult JSON Schema", "```json",
        json.dumps(schema, ensure_ascii=False, indent=2), "```",
    ))


def render_synthesis_prompt(
    config: Mapping[str, object], *, input_id: str, template_path: Path = _TEMPLATE,
) -> str:
    """Render one host-bound invocation using the Stage 6 types in the result model."""
    if set(config) != set(_CONFIG_FIELDS):
        missing = sorted(set(_CONFIG_FIELDS) - set(config))
        extra = sorted(str(key) for key in set(config) - set(_CONFIG_FIELDS))
        raise ValueError(f"Invalid synthesis config keys: missing={missing}, extra={extra}")
    payload = SingleRolloutSynthInput.model_validate({
        **config, "input_id": input_id, _SHARED_FIELD: _shared_contract(),
    })
    values = payload.model_dump(mode="json")
    slots = {name: json.dumps(values[name], ensure_ascii=False, indent=2) for name in _CONFIG_FIELDS}
    slots[_SHARED_FIELD] = payload.shared_construction_contract
    template = template_path.read_text(encoding="utf-8")
    counts = Counter(_SLOT.findall(template))
    if counts != Counter(slots.keys()):
        raise ValueError(f"Expected one of each {tuple(slots)} in {template_path}, found {dict(counts)}")
    rendered = _SLOT.sub(lambda match: slots[match[1]], template)
    return f"{rendered.rstrip()}\n\ninput_id: {json.dumps(payload.input_id, ensure_ascii=False)}\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Render one A/B synthesis prompt to stdout.")
    parser.add_argument("--config", type=Path, required=True, help="resolved four-field YAML or JSON")
    parser.add_argument("--input-id", required=True, help="identifier assigned to this invocation")
    parser.add_argument("--template", type=Path, default=_TEMPLATE, help="ablation Markdown template")
    args = parser.parse_args()
    prompt = render_synthesis_prompt(
        read_config_mapping(args.config), input_id=args.input_id, template_path=args.template,
    )
    print(prompt, end="")


if __name__ == "__main__":
    main()
