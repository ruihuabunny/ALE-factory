from pathlib import Path
import subprocess

def run_codex(prompt: str, schema_path: Path, workspace:Path, run_dir: Path, timeout_s: int) -> Path:
    