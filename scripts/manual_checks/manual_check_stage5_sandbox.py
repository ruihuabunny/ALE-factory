"""Live WSL/sbx smoke check using fresh synthetic repositories, without model calls.

Checks exact RO/RW mounts, isolation from factory/other workflow files, venv
execution and offline Git state capture. Use --jobs 2 for the two-VM check.
All host/VM evidence is retained under the printed run directory on failure.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.config.config_loader import load_baseline_reproduction_config
from src.contracts.models.workspace import WorkspaceRef
from src.sandbox.builder import EnvironmentBuildStep, run_build_steps
from src.stages.env_building_and_baseline_reproduction.sandbox_execution import WorkflowSandbox
from src.stages.env_building_and_baseline_reproduction.stage_records import (
    local_reader, repository_access, workspace_exclusive, workspace_session, write_json,
)
from src.stages.env_building_and_baseline_reproduction.workspace_state import capture_workspace_state


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/baseline_reproduction.yaml")
    parser.add_argument("--jobs", type=int, choices=(1, 2), default=1)
    parser.add_argument("--workspaces-dir", type=Path)
    parser.add_argument("--wsl-distribution")
    args = parser.parse_args()
    project = Path(__file__).resolve().parents[2]
    options = load_baseline_reproduction_config(args.config).sandbox
    if options is None:
        raise ValueError("The selected config must enable sandbox.")
    if args.wsl_distribution:
        options = replace(options, wsl_distribution=args.wsl_distribution)
    options.controller()  # Fail before creating fixtures if WSL mapping is absent.
    identifier = "sandbox-smoke-" + uuid4().hex[:12]
    records = project / "runs" / "sandbox-checks" / identifier
    records.mkdir(parents=True)
    base = (args.workspaces_dir or project.parent / "ALE-factory-workspaces" / "workspaces").resolve()
    parent = base / identifier
    parent.mkdir(parents=True)
    sentinel = records / "unmounted-factory-sentinel.txt"
    sentinel.write_text("must not be readable from the sandbox")
    workflow_ref = write_json(records / "workflow.json", dict(workflow_id=identifier, paper_ids=[]))
    workspaces = []
    for index in range(args.jobs):
        root = parent / f"workflow-{index + 1}"
        root.mkdir()
        repos = []
        for repo_id in ("a", "b"):
            repo = root / "repos" / repo_id
            repo.mkdir(parents=True)
            (repo / "fixture.txt").write_text("synthetic baseline")
            (repo / ".gitignore").write_text(".venv/\n")
            def git(*command: str) -> bytes:
                return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *command], cwd=repo,
                    check=True, capture_output=True).stdout
            git("init", "-q")
            git("add", ".")
            git("-c", "user.name=ALE sandbox fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "synthetic fixture")
            snapshot = records / f"snapshot-{index}-{repo_id}"
            snapshot.mkdir()
            (snapshot / "fixture.txt").write_text("read-only synthetic snapshot")
            repos.append(dict(repo_id=repo_id, repo_path="repos/" + repo_id, paper_ids=[],
                source_id="fixture-" + repo_id, commit_sha=git("rev-parse", "HEAD").decode().strip(), snapshot_ref=str(snapshot)))
        workspace = WorkspaceRef.model_validate(dict(workspace_id=f"{identifier}-{index + 1}", workspace_ref=str(root),
            workflow=dict(workflow_id=identifier, paper_ids=[], definition_ref=workflow_ref.model_dump(mode="json")),
            repositories=repos, parent_state_ref=None))
        workspaces.append(workspace)
    print(f"Sandbox smoke evidence: {records}", flush=True)

    def check(workspace: WorkspaceRef) -> dict:
        directory = records / workspace.workspace_id
        directory.mkdir()
        root = Path(workspace.workspace_ref)
        manager = WorkflowSandbox(workspace, directory=directory / "sandbox",
            snapshots={r.repo_id: Path(r.snapshot_ref) for r in workspace.repositories},
            options=options, read_document=local_reader(records, root))
        other_paths = [Path(w.workspace_ref) / "repos/a/fixture.txt" for w in workspaces if w != workspace]
        names = []
        with workspace_session(workspace, run_id=str(directory)) as owner:
            with repository_access(owner, write_repo_ids=["a"], read_repo_ids=["b"]) as access:
                with manager.borrow(access, write_repo_ids=["a"]) as execution:
                    names.append(execution.name)
                    guest_a = execution.guest_path(root / "repos/a")
                    guest_b = execution.guest_path(root / "repos/b")
                    unmapped = [str(execution.options.paths.guest_path(path)) for path in [sentinel, *other_paths]]
                    program = """import json, pathlib, sys
a, b, hidden = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), json.loads(sys.argv[3])
(a / 'writable-probe.txt').write_text('allowed')
assert (b / 'fixture.txt').read_text() == 'synthetic baseline'
try:
    (b / 'forbidden-probe.txt').write_text('should fail')
except OSError:
    pass
else:
    raise RuntimeError('Read-only repository was writable')
for name in hidden:
    assert not pathlib.Path(name).exists(), 'Unmounted host path is visible: ' + name
print('mount isolation passed')
"""
                    result = run_build_steps(execution, [EnvironmentBuildStep(step_id="mount-isolation",
                        argv=("python3", "-c", program, guest_a, guest_b, json.dumps(unmapped)), cwd=root / "repos/a"),
                        EnvironmentBuildStep(step_id="create-venv", argv=("python3", "-m", "venv", guest_a + "/.venv"), cwd=root / "repos/a")], timeout_s=120)
                    if not result.succeeded:
                        raise RuntimeError(f"Mount/venv build smoke failed: {result.record_path}")
                probe = manager.probe(access, repo_id="a", timeout_s=30)
            with workspace_exclusive(owner) as access:
                with manager.git(access, timeout_s=120) as git_runner:
                    state = capture_workspace_state(workspace, access, state_id=workspace.workspace_id + ":smoke",
                        state_dir=directory / "state", environment_manifest_refs={"a": None, "b": None},
                        read_document=local_reader(records, root), git_runner=git_runner, timeout_s=120)
            manager.ensure_quiescent()
        result = dict(workspace_id=workspace.workspace_id, sandbox_names=names, probe=probe,
            state_ref=state.model_dump(mode="json"), status="passed")
        write_json(directory / "result.json", result)
        return result

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        results = list(pool.map(check, workspaces))
    names = [name for row in results for name in row["sandbox_names"]]
    if len(set(names)) != args.jobs:
        raise RuntimeError("Workflows unexpectedly shared a sandbox instance.")
    write_json(records / "result.json", dict(status="passed", workflows=results))
    print(f"Passed: {args.jobs} workflow(s), distinct sandboxes, RO/RW mounts, venv, isolated capture.")


if __name__ == "__main__":
    main()
