"""Export one local Harbor dataset; each task has its own failure record."""
import argparse
from collections import Counter
from importlib.metadata import version
import json
from pathlib import Path
import shlex
from tempfile import mkdtemp

import yaml

from ...config.harbor_export import load_config
from .package import export_one


def run_batch(config: Path) -> tuple[Path, dict]:
    cfg = load_config(config)
    root = cfg["output_root"]
    for manifest in cfg["manifests"]:
        if root.is_relative_to(manifest.parent):
            raise ValueError("Configure output_root outside every source taskspace.")
    root.mkdir(parents=True, exist_ok=True)
    batch = Path(mkdtemp(prefix="batch-", dir=root))
    dataset = batch / "tasks"
    dataset.mkdir()
    record = {"harbor_version": version("harbor"), "dataset": str(dataset), "items": [], "counts": {}}
    for path in cfg["manifests"]:
        item = {"manifest": str(path)}
        try:
            task = export_one(path, dataset, cfg)
            item.update(status="exported", task=str(task))
        except Exception as exc:
            item.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        record["items"].append(item)
        record["counts"] = dict(Counter(row["status"] for row in record["items"]))
        temporary = batch / "batch.tmp"
        temporary.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(batch / "batch.json")
    if record["counts"].get("exported"):
        agent: dict[str, object] = {"name": "codex", "model_name": cfg.get("rollout_model", "openai/gpt-6.1-sol")}
        if cfg.get("rollout_reasoning_effort") is not None:
            agent["kwargs"] = {"reasoning_effort": cfg["rollout_reasoning_effort"]}
        job = {"n_concurrent_trials": 1, "agents": [agent], "datasets": [{"path": str(dataset)}]}
        job_path = batch / "rollout_job.yaml"
        job_path.write_text(yaml.safe_dump(job, sort_keys=False), encoding="utf-8")
        project = Path(__file__).resolve().parents[3]
        probe = ["python3", str(project / "src/stages/harbor_export/verifier_runtime.py"),
                 "--image", cfg["verifier_base_image"]]
        if cfg.get("verifier_apparmor_profile"):
            probe += ["--apparmor-profile", cfg["verifier_apparmor_profile"]]
        launcher = batch / "run_rollout.sh"
        launcher.write_text(
            "#!/bin/sh\nset -eu\n" + shlex.join(probe) + "\n"
            + "ALE_HARBOR_DEFAULT=" + shlex.quote(str(project / ".venv-harbor/bin/harbor")) + "\n"
            + 'exec "${ALE_HARBOR_BIN:-$ALE_HARBOR_DEFAULT}" run -c '
            + shlex.quote(str(job_path)) + ' "$@"\n',
            encoding="utf-8")
        launcher.chmod(0o755)
    return batch, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("configs/_shared/harbor_export.yaml"))
    batch, record = run_batch(parser.parse_args().config)
    print(f"Dataset: {batch / 'tasks'}\nBatch report: {batch / 'batch.json'}\n{record['counts']}")
    if record["counts"].get("exported"):
        print(f"Rollout job: {batch / 'rollout_job.yaml'}")
        print(f"Run with verifier preflight: {batch / 'run_rollout.sh'}")
    return int(bool(record["counts"].get("failed")))


if __name__ == "__main__":
    raise SystemExit(main())
