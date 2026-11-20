"""Shared Docker policy, model-free sandbox probe and updates for exported tasks."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


POLICY = Path(__file__).with_name("verifier_policy")
SECCOMP = "ale-bwrap-seccomp-v1.json"
MARKER = "x-ale-verifier-runtime"
PROBE = """
import errno, json, os, sys
from pathlib import Path

rubrics, public_task, candidate, control = map(Path, sys.argv[1:])
criteria = json.loads(rubrics.read_bytes())["rubrics"]["criteria"]
assert criteria, "empty frozen rubric"
assert public_task.read_bytes(), "empty public task"
assert (candidate / "TASK.md").read_bytes(), "empty candidate task"
list(candidate.iterdir())
try:
    fd = os.open(control, os.O_WRONLY)
except OSError as exc:
    if exc.errno not in (errno.EROFS, errno.EACCES, errno.EPERM):
        raise
else:
    os.close(fd)
    raise RuntimeError("read-only sandbox allowed a writable open")
print(f"ALE_VERIFIER_SANDBOX_OK: read {len(criteria)} criteria and candidate; write denied.")
"""


def atomic_write(path: Path, data: str) -> None:
    """Replace one generated file only after its complete content is written."""
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".ale-runtime-", delete=False) as temp:
        temporary = Path(temp.name)
        temp.write(data)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def security_options(apparmor_profile: str | None = None) -> list[str]:
    options = ["no-new-privileges:true", f"seccomp=${{CONTEXT_DIR}}/{SECCOMP}"]
    if apparmor_profile:
        options.append(f"apparmor={apparmor_profile}")
    return options


def install(tests: Path, apparmor_profile: str | None = None) -> None:
    """Apply the same verifier-only policy to a new or previously exported task."""
    compose = tests / "docker-compose.yaml"
    existing = compose.exists() or compose.is_symlink()
    if existing:
        try:
            owned = not compose.is_symlink() and json.loads(compose.read_bytes()).get(MARKER) == 1
        except (OSError, ValueError):
            owned = False
        if not owned:
            raise ValueError(f"Merge the custom verifier Compose file explicitly: {compose}")
    profile = tests / SECCOMP
    if profile.is_symlink() or (profile.exists() and not existing):
        raise ValueError(f"Unexpected existing security policy: {profile}")
    atomic_write(profile, (POLICY / "seccomp.json").read_text())
    # CONTEXT_DIR is supplied by Harbor for this verifier's tests/ directory.
    # Compose reads the profile on the CLI host before starting the container.
    overlay = {MARKER: 1, "services": {"main": {
        "cap_drop": ["SYS_ADMIN"], "security_opt": security_options(apparmor_profile)}}}
    atomic_write(compose, json.dumps(overlay, indent=2) + "\n")


def check_read_only(rubrics: Path, public_task: Path, candidate: Path,
                    work: Path, *, log: Path | None = None,
                    env: dict[str, str] | None = None) -> None:
    """Exercise the actual Codex shell before requesting a judge model turn."""
    with tempfile.NamedTemporaryFile(dir=work, prefix=".ale-write-probe-") as control:
        control.write(b"outer process can write this file\n")
        control.flush()
        command = ["codex", "sandbox", "-c", 'sandbox_mode="read-only"', "--",
                   sys.executable, "-I", "-c", PROBE,
                   str(rubrics.resolve()), str(public_task.resolve()),
                   str(candidate.resolve()), control.name]
        try:
            result = subprocess.run(command, cwd=work, capture_output=True, text=True,
                                    env={**os.environ, **(env or {})}, timeout=30)
            output = result.stdout + result.stderr
        except subprocess.TimeoutExpired as exc:
            output = "Codex sandbox preflight timed out after 30 seconds.\n"
            if log:
                log.write_text(output)
            raise RuntimeError(output.strip()) from exc
    if log:
        log.write_text(output)
    if result.returncode or "ALE_VERIFIER_SANDBOX_OK:" not in result.stdout:
        detail = f"see {log}" if log else output.strip()
        raise RuntimeError(f"Judge sandbox preflight failed before model call; {detail}")
    if not log:
        print(result.stdout.strip(), flush=True)


def check_image(image: str, apparmor_profile: str | None = None) -> None:
    """Check the shared template on this Docker daemon with dummy input files."""
    with tempfile.TemporaryDirectory(prefix="ale-verifier-probe-") as directory:
        fixture = Path(directory)
        fixture.chmod(0o755)
        shutil.copy2(Path(__file__), fixture / "probe.py")
        (fixture / "rubrics.json").write_text('{"rubrics":{"criteria":[{"criterion_id":"probe"}]}}')
        (fixture / "TASK.md").write_text("sandbox preflight input")
        command = ["docker", "run", "--rm", "--pull=never", "--user", "root",
                   "--network", "none", "--cap-drop", "SYS_ADMIN"]
        options = ["no-new-privileges:true", f"seccomp={POLICY / 'seccomp.json'}"]
        if apparmor_profile:
            options.append(f"apparmor={apparmor_profile}")
        for option in options:
            command += ["--security-opt", option]
        if "," in str(fixture):
            raise ValueError("Docker --mount requires a temporary path without a comma")
        command += ["--mount", f"type=bind,source={fixture},target=/ale-probe,readonly",
                    "--tmpfs", "/ale-work:rw,mode=1777", "--entrypoint", "python3",
                    image, "/ale-probe/probe.py", "--inside"]
        subprocess.run(command, check=True, timeout=90)


def exported_tasks(root: Path) -> list[Path]:
    """Accept one task, one dataset or the normal harbor_exports root."""
    if (root / "task.toml").is_file():
        return [root]
    files = sorted(root.glob("*/task.toml"))
    if not files:
        files = sorted(root.glob("batch-*/tasks/*/task.toml"))
    if not files:
        raise ValueError(f"No exported Harbor tasks found in {root}")
    return [path.parent for path in files]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", help="verifier_base_image to check on the actual Docker daemon")
    parser.add_argument("--apparmor-profile", help="optional profile already loaded on the Docker daemon host")
    parser.add_argument("--update-exports", type=Path, action="append", default=[],
                        help="apply the shared policy to one task, dataset or harbor_exports root; repeatable")
    parser.add_argument("--inside", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.inside:
        root = Path("/ale-probe")
        with tempfile.TemporaryDirectory(dir="/ale-work", prefix="codex-config-") as config:
            check_read_only(root / "rubrics.json", root / "TASK.md", root, Path("/ale-work"),
                            env={"CODEX_HOME": config})
        return
    if not args.image and not args.update_exports:
        parser.error("provide --image and/or --update-exports")
    if args.image:
        check_image(args.image, args.apparmor_profile)
    failed = 0
    seen = set()
    for root in args.update_exports:
        for task in exported_tasks(root.resolve(strict=True)):
            if task in seen:
                continue
            seen.add(task)
            try:
                if not (task / "tests/private/judge_config.json").is_file():
                    raise ValueError("not an ALE exported judge task")
                install(task / "tests", args.apparmor_profile)
                print(f"updated {task}", flush=True)
            except (OSError, ValueError) as exc:
                failed += 1
                print(f"failed {task}: {exc}", file=sys.stderr, flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
