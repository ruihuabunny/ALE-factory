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

PLAN_ROUTER = """C 组只有一轮路由和一次 worker 调用。具备规划条件时，首轮直接选 `action=finalize`，
在 `instructions` 中要求同一个 worker 从固定的 TriageContext 规划完整 sequence 并完成全局归并。
首轮没有局部结果时用 `selected_result_request_ids=[]`，按 finalize 的字段约定返回路由决定。"""

PLAN_WORKER = """本轮由 finalize 入口承接 sequence 规划和全局归并。根据 TriageContext 和固定 scope，
直接把整条 sequence 的依赖、输入产物、执行步骤和验收判据写入最终 plan，覆盖本次选定的序列。
局部结果列表为空时也从上游材料开始规划。前面的 sequence 规划说明用于设计 DAG，
本次只输出一个符合 finalize schema 的 `ReproducibilityAnalysis`，在 `plan.sequences` 中提交完整定义。"""

BASELINE_ROUTER = """C 组只有一次 worker attempt。存在获准执行的工作时，首轮选择 `action=reproduce_sequence`，
在 `sequence_ids` 列出本次固定范围内的全部获授权序列，`milestone_refs=[]`。在 `instructions` 中要求 worker
在这一次调用内执行完整 sequence、核对验收判据并保存 finalise 所需的证据与缺口。随后由 stage 进入 finalise。
预算耗尽、取消或确实没有可执行工作的情况仍按实际状态收尾。"""

BASELINE_WORKER = """本轮是可执行的 `reproduce_sequence` 调用。按已授予的 workspace 权限推进整个选定 DAG，
在同一 attempt 内完成可执行步骤、必要修复、结果核验和收尾。上面的 finalise 说明提供最终验收与证据要求，
其中的只读角色、终态引用和最终报告格式属于之后的 finaliser。本轮只输出一个 `BaselineReproductionAttemptResult`，
在 `artifacts`、`criterion_evaluations`、`sequences` 和 `plan_progress` 中交接实测结果、证据与未完成项。
stage 采集本次 attempt 后，由已有 finaliser 使用实际终态出具 `BaselineReproductionResult`。"""


@contextmanager
def c_prompts():
    # Adapters read prompt_path on the host before handing text to the runner or sandbox.
    with TemporaryDirectory(prefix="ale-ablation-c-") as temp, ExitStack() as overrides:
        def bind(module, name, templates, instruction):
            parts = [path.read_text(encoding="utf-8").rstrip() for path in templates]
            parts.append("## 消融 C 组本轮调用\n\n" + instruction)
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
        cli.error("请从目标的 C-generated/run_c.sh 启动")
    forwarded = ["--config", str(config), *arguments]
    args = cli.parse_args(forwarded)
    if args.config != config:
        cli.error(f"此入口使用目标的 C 组配置 {config}")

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
                cli.error(f"请指定此 C 组输出目录中的续跑记录 {run_root}")

    with c_prompts():
        return pipeline.main(forwarded)


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1]), sys.argv[2:]))
