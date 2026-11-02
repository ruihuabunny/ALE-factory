"""Export one local Harbor dataset; each task has its own failure record."""
import argparse
from collections import Counter
from importlib.metadata import version
import json
from pathlib import Path
from tempfile import mkdtemp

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
    return batch, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("configs/harbor_export.yaml"))
    batch, record = run_batch(parser.parse_args().config)
    print(f"Dataset: {batch / 'tasks'}\nBatch report: {batch / 'batch.json'}\n{record['counts']}")
    return int(bool(record["counts"].get("failed")))


if __name__ == "__main__":
    raise SystemExit(main())
