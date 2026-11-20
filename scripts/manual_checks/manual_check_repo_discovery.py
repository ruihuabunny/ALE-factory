import json
import logging
import sys
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 直接运行脚本时，将项目根目录加入导入路径，确保可以导入 src 包。
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config.config_loader import load_discovery_spec
from src.contracts.models.repo_discovery import (
    DiscoverySpec,
    RepoDiscoveryAnalysis,
    RepoDiscoverySearchResult,
    RepoManifest,
)
from src.stages.repo_discovery import discover


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_artifacts(run_dir: Path) -> int:
    """检查已经保存的产物，返回成功 manifest 数量。"""
    RepoDiscoverySearchResult.model_validate_json(
        (run_dir / "search_result.json").read_bytes()
    )

    record = read_json(run_dir / "run.json")
    checked = 0

    for item in record["candidates"]:
        print(f"[{item['status']}] {item['repo_url']}")

        if item["status"] == "failed":
            print("  失败详情：", item["error"])
            continue

        if item["status"] == "skipped":
            print("  跳过原因：", item["reason"])
            continue

        if item["status"] != "completed":
            raise RuntimeError(f"候选未结束：{item}")

        candidate_dir = Path(item["artifact_dir"])
        manifest = RepoManifest.model_validate_json(
            Path(item["manifest_ref"]).read_bytes()
        )
        analysis = RepoDiscoveryAnalysis.model_validate_json(
            (candidate_dir / "analysis_result.json").read_bytes()
        )
        snapshot = read_json(candidate_dir / "snapshot.json")

        if not Path(manifest.snapshot_ref).is_dir():
            raise RuntimeError("manifest 指向的源码快照不存在")

        if manifest.commit_sha != snapshot["commit_sha"]:
            raise RuntimeError("manifest 与 snapshot 的 commit 不一致")

        if (
            manifest.repo_identity.model_dump(mode="json")
            != snapshot["repo_identity"]
        ):
            raise RuntimeError("manifest 与 snapshot 的仓库身份不一致")

        if manifest.analysis != analysis:
            raise RuntimeError("manifest 未正确保存 analysis 结果")

        print("  Manifest：", item["manifest_ref"])
        print("  源码快照：", manifest.snapshot_ref)
        checked += 1

    if checked != record["completed_count"]:
        raise RuntimeError("成功产物数量与 run.json 不一致")

    return checked


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    # 1. 加载配置；仅覆盖本次检查的候选数。
    spec = load_discovery_spec(
        PROJECT_ROOT / "configs/osqp/repo_discovery.yaml"
    )
    spec = DiscoverySpec.model_validate({
        **spec.model_dump(),
        "max_candidates": 2,
    })

    # 2. 每次使用独立目录，保留日志和中间产物。
    output_root = PROJECT_ROOT / "runs/manual_check_repo_discovery"
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="check-", dir=output_root))
    print(f"本次检查目录：{run_dir}", flush=True)

    # 3. 调用正式 stage。异常直接保留 traceback，方便定位。
    manifests = discover(
        spec,
        run_dir=run_dir,
        timeout_s=900,
        search_reasoning_effort="medium",
        analysis_reasoning_effort="medium",
    )

    # 4. 从磁盘重新读取并检查产物。
    checked = check_artifacts(run_dir)
    record = read_json(run_dir / "run.json")

    if checked != len(manifests):
        raise RuntimeError("返回结果数量与保存的 manifest 数量不一致")

    print(f"Stage 状态：{record['status']}；有效 manifest：{checked}")

    if record["status"] != "completed":
        print("本轮存在失败，请查看 run.json 和对应 error.json。")
        return 1

    if checked == 0:
        print("本轮没有成功候选，尚未覆盖完整的 analysis → manifest 链路。")
        return 2

    print("链路与产物检查通过；接下来人工核对分析证据。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())