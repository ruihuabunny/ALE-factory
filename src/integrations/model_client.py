r"""Run candidate models on exported Harbor tasks with a shared agent and judge.

Run these examples in the Python environment from requirements-harbor.txt.

    python -m src.integrations.model_client "$JOB" --model "openai/$OPENAI_MODEL" \
        --model "anthropic/$ANTHROPIC_MODEL" --dry-run
    python -m src.integrations.model_client "$JOB" --model "openai/$DEPLOYMENT" \
        base_url="$API_BASE" api_key_env=CANDIDATE_API_KEY api_format=openai_chat_completions
    python -m src.integrations.model_client "$JOB" --agent pi \
        --model "openai/$OPENAI_MODEL" api_format=openai_chat_completions \
        --model "anthropic/$ANTHROPIC_MODEL" api_format=anthropic_messages

Terminus-2 (default) executes terminal commands parsed from model replies.
Pi runs models with native tools. Codex uses a Responses-compatible model
and the same agent as a Stage 7 rollout. Every model in a job uses the same
agent. Omit --dry-run to run the trials. Each task supplies its own judge.

Each --model takes its own connection options. Harbor resolves provider
prefixes (e.g. openai/, anthropic/, gemini/) and credentials. Set api_format
to openai_chat_completions, openai_responses or anthropic_messages to select a
protocol explicitly. Set reasoning_effort per candidate to override its default.
For Terminus-2 or connect() with openai_responses, LiteLLM 1.108.0 uses its
optional MCP dependency. Install it in the Harbor environment with
    python -m pip install 'litellm[mcp]==1.108.0'
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from harbor.llms.lite_llm import LiteLLM
    from harbor.models.trial.config import AgentConfig


_API_FORMATS = ("openai_chat_completions", "openai_responses", "anthropic_messages")
_AGENTS = ("terminus-2", "pi", "codex")
_MODEL_OPTIONS = ("base_url", "api_key_env", "api_format", "reasoning_effort")


@dataclass(frozen=True)
class ModelClient:
    """A candidate connection. api_key_env names a variable in the host environment."""

    model: str
    base_url: str | None = None
    api_key_env: str | None = None
    api_format: str | None = None
    reasoning_effort: str | None = None

    def __post_init__(self) -> None:
        if not self.model.strip():
            raise ValueError("A candidate model name is required.")
        if self.api_key_env is not None and not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", self.api_key_env
        ):
            raise ValueError("api_key_env must be an environment variable name.")
        if self.api_format is not None and self.api_format not in _API_FORMATS:
            raise ValueError(f"api_format must be one of {', '.join(_API_FORMATS)}.")

    def agent_config(self, agent: str = "terminus-2") -> AgentConfig:
        """Build the candidate entry used by a Harbor job."""
        from harbor.models.model_api_format import ModelApiFormat
        from harbor.models.trial.config import AgentConfig

        if agent not in _AGENTS:
            raise ValueError(f"agent must be one of {', '.join(_AGENTS)}.")
        if agent == "codex" and self.api_format not in (None, "openai_responses"):
            raise ValueError("The Harbor Codex agent requires an OpenAI Responses-compatible endpoint.")
        return AgentConfig(
            name=agent,
            model_name=self.model,
            base_url=self.base_url,
            model_api_key_name=self.api_key_env,
            model_api_format=ModelApiFormat(self.api_format) if self.api_format else None,
            kwargs={"reasoning_effort": self.reasoning_effort} if self.reasoning_effort else {},
        )

    def connect(self) -> LiteLLM:
        """Use await client.call(prompt) for text and usage. run_evaluation drives the agent's tools."""
        from harbor.agents.agent_auth_resolution import (
            require_api_key_for_default_endpoint,
            resolve_agent_model_connection,
        )
        from harbor.llms.lite_llm import LiteLLM
        from harbor.llms.litellm_config import litellm_api_base, litellm_credential_kwargs
        from harbor.models.model_api_format import ModelApiFormat

        agent = self.agent_config()
        connection = resolve_agent_model_connection(agent)
        require_api_key_for_default_endpoint(connection, "terminus-2")
        return LiteLLM(
            model_name=self.model,
            model_api_format=agent.model_api_format,
            api_base=litellm_api_base(connection, model_api_format=agent.model_api_format),
            use_responses_api=connection.model_api_format == ModelApiFormat.OPENAI_RESPONSES,
            reasoning_effort=self.reasoning_effort,
            **litellm_credential_kwargs(connection),
        )


def run_evaluation(
    source: Path,
    models: Sequence[ModelClient],
    *,
    agent: str = "terminus-2",
    mode: Literal["run", "dry-run", "print-config"] = "run",
) -> int:
    """Run the same local job, dataset or task for every model and return Harbor's exit code."""
    if not models:
        raise ValueError("At least one candidate model is required.")
    if mode not in ("run", "dry-run", "print-config"):
        raise ValueError(f"Unknown evaluation mode {mode!r}.")
    source = source.resolve(strict=True)
    if source.is_dir() and (source / "rollout_job.yaml").is_file():
        source = source / "rollout_job.yaml"
    harbor_bin = os.environ.get("ALE_HARBOR_BIN")
    harbor = [harbor_bin] if harbor_bin else [sys.executable, "-m", "harbor.cli.main"]
    launcher = source.parent / "run_rollout.sh"
    if mode == "run" and source.name == "rollout_job.yaml" and launcher.is_file():
        command = [str(launcher)]  # Stage 7's verifier runtime preflight.
    else:
        selector = "--path" if source.is_dir() else "--config"
        command = [*harbor, "run", selector, str(source)]

    agents = [
        model.agent_config(agent).model_dump(mode="json", exclude_defaults=True) for model in models
    ]
    with TemporaryDirectory(prefix="ale-harbor-models-") as tmp:
        # Harbor appends agent lists across config files. An empty list clears
        # the exported Codex entry before adding the selected candidates.
        clear = Path(tmp) / "clear-agents.json"
        clear.write_text('{"agents": []}', encoding="utf-8")
        candidates = Path(tmp) / "candidates.json"
        candidates.write_text(json.dumps({"agents": agents}), encoding="utf-8")
        command.extend(["--config", str(clear), "--config", str(candidates)])
        if mode != "run":
            command.append(f"--{mode}")
        return subprocess.run(command, check=False).returncode


def _parse_model(values: list[str]) -> ModelClient:
    options: dict[str, str] = {}
    for item in values[1:]:
        key, sep, value = item.partition("=")
        if key not in _MODEL_OPTIONS or not sep or not value:
            raise ValueError(f"Expected key=value. Valid model options are {', '.join(_MODEL_OPTIONS)}.")
        if key in options:
            raise ValueError(f"Duplicate {key} for candidate {values[0]!r}.")
        options[key] = value
    return ModelClient(values[0], **options)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        usage=("%(prog)s SOURCE [--agent AGENT] --model MODEL [KEY=VALUE ...] "
               "[--model ...] [--dry-run | --print-config]"),
    )
    parser.add_argument(
        "source", type=Path, help="Stage 7 batch, rollout job YAML, tasks directory or individual task",
    )
    parser.add_argument(
        "--model", action="append", nargs="+", required=True, metavar="MODEL_OR_OPTION",
        help="provider/model followed by optional key=value settings. Repeat for each candidate.",
    )
    parser.add_argument("--agent", choices=_AGENTS, default="terminus-2", help="candidate agent for all models")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--dry-run", dest="mode", action="store_const", const="dry-run", help="validate with Harbor",
    )
    modes.add_argument(
        "--print-config", dest="mode", action="store_const", const="print-config", help="show the effective job",
    )
    args = parser.parse_args(argv)
    try:
        models = [_parse_model(values) for values in args.model]
        return run_evaluation(args.source, models, agent=args.agent, mode=args.mode or "run")
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
