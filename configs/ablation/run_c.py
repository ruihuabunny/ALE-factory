"""Launch one C target using process-local prompt_path overrides for its four agent roles."""

from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from scripts.manual_checks import manual_check_first_five_stages as pipeline
from src.agents import env_building_and_baseline_reproduction as baseline
from src.agents import reproducibility_analysis as planning
from src.config.config_loader import load_integration_config, read_config_mapping


PROMPTS = pipeline.PROJECT_ROOT / "src/agents/prompts"
PLAN = PROMPTS / "reproducibility_analysis"
BASELINE = PROMPTS / "env_building_and_baseline_reproduction"

PLAN_ROUTER = """C has one routing round and one worker invocation. When planning is possible, select `action=finalize` in the first round.
In `instructions`, direct the same worker to plan complete sequences from the fixed TriageContext and perform global integration.
When there are no local results in the first round, use `selected_result_request_ids=[]` and return the routing decision according to the finalize fields."""

PLAN_WORKER = """The finalize entry point handles sequence planning and global integration in this round. From TriageContext and the fixed scope,
write the dependencies, input artifacts, execution steps and acceptance criteria for complete sequences directly into the final plan, covering the selected sequences.
Plan from upstream materials even if the local result list is empty. Use the preceding sequence planning instructions to design the DAG.
Return only one `ReproducibilityAnalysis` conforming to the finalize schema, with complete definitions in `plan.sequences`."""

BASELINE_ROUTER = """C has one worker attempt. When authorized work is available, select `action=reproduce_sequence` in the first round.
List all authorized sequences within the fixed scope in `sequence_ids`, with `milestone_refs=[]`. In `instructions`, direct the worker
to execute the complete sequences, check acceptance criteria, and save evidence and gaps needed for finalise in this one invocation. The stage then enters finalise.
If the budget is exhausted, the run is cancelled, or no work can actually be executed, conclude according to the actual state."""

BASELINE_WORKER = """This is an executable `reproduce_sequence` invocation. Advance the entire selected DAG within granted workspace permissions;
complete executable steps, necessary repairs, result verification and cleanup in the same attempt. The finalise instructions above provide final acceptance and evidence requirements;
the read-only role, terminal references and final report format belong to the later finaliser. Return only one `BaselineReproductionAttemptResult`,
handing off measured results, evidence and outstanding items in `artifacts`, `criterion_evaluations`, `sequences` and `plan_progress`.
After the stage collects this attempt, the existing finaliser produces `BaselineReproductionResult` using the actual terminal state."""


@contextmanager
def c_prompts():
    # Adapters read prompt_path on the host before handing text to the runner or sandbox.
    with TemporaryDirectory(prefix="ale-ablation-c-") as temp, ExitStack() as overrides:
        def bind(module, name, templates, instruction):
            parts = [path.read_text(encoding="utf-8").rstrip() for path in templates]
            parts.append("## Ablation C group invocation\n\n" + instruction)
            prompt = Path(temp) / f"{name}.md"
            prompt.write_text("\n\n".join(parts) + "\n", encoding="utf-8")
            original = getattr(module, name)
            overrides.callback(setattr, module, name, original)
            setattr(module, name, partial(original, prompt_path=prompt))

        bind(planning, "route_reproduction_analysis", [PLAN / "reproducibility_analysis_router.md"], PLAN_ROUTER)
        bind(
            planning, "finalize_reproduction_plan",
            [PLAN / "reproducibility_analysis_sequence_plan.md", PLAN / "reproducibility_analysis_plan_finalise.md"],
            PLAN_WORKER,
        )
        bind(baseline, "route_baseline_reproduction", [BASELINE / "router.md"], BASELINE_ROUTER)
        bind(
            baseline, "reproduce_sequence",
            [BASELINE / "baseline_reproduction_sequence_reproduce.md", BASELINE / "baseline_reproduction_finalise.md"],
            BASELINE_WORKER,
        )
        yield


def main(entry: Path, arguments: list[str]) -> int:
    entry = entry.resolve()
    config = entry / "first_five_stages.yaml"
    cli = pipeline.parser()
    if entry.name != "C-generated" or entry.parent.parent != Path(__file__).resolve().parent:
        cli.error("Launch from the target C-generated/run_c.sh")
    forwarded = ["--config", str(config), *arguments]
    args = cli.parse_args(forwarded)
    if args.config != config:
        cli.error(f"This entry point uses the target C group configuration {config}")

    target = read_config_mapping(entry.parent / "c.yaml").get("c_target", {})
    if not args.workflow_ids and target.get("workflow_id"):
        forwarded += ["--workflow-id", target["workflow_id"]]
    if args.source_id is None and target.get("source_id"):
        forwarded += ["--source-id", target["source_id"]]
    if args.resume_check or args.resume_run:
        settings = load_integration_config(config, required_stages=tuple(pipeline.STAGE_CONFIG_ARGS))
        run_root = settings["manual_check"]["output_root"]
        for resume in (args.resume_check, args.resume_run):
            if resume is not None and not resume.is_relative_to(run_root):
                cli.error(f"Specify a resume record within this C group output directory {run_root}")

    with c_prompts():
        return pipeline.main(forwarded)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2:]))
