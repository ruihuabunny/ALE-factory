"""Linux guest job supervisor, sent to the VM as Python source by runner.

No factory code is mounted. A child subreaper owns orphaned grandchildren,
including double-fork/setsid children. A receipt is published only after every
descendant has been reaped. This manages a job; it never shuts down the VM.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import time


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--timeout", type=float, required=True)
    parser.add_argument("--cleanup", type=float, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command or args.timeout <= 0 or args.cleanup <= 0:
        raise ValueError("A command and positive job budgets are required.")
    # Adopt orphaned descendants even when they detach from our process group.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
        raise OSError(ctypes.get_errno(), "Cannot establish guest child subreaper")
    # procfs can be mounted by an outer PID namespace. Walk its parent IDs,
    # then translate descendants into our namespace before sending signals.
    own_pid = int(Path("/proc/self/stat").read_text().split(" ", 1)[0])
    def namespace_pids(path: Path) -> list[int]:
        for line in path.read_text().splitlines():
            if line.startswith("NSpid:"):
                return [int(pid) for pid in line.split()[1:]]
        raise RuntimeError("procfs must expose namespace process IDs")
    namespace = len(namespace_pids(Path("/proc/self/status"))) - 1
    interrupted = False

    def interrupt(_signum, _frame):
        nonlocal interrupted
        interrupted = True

    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    started = time.monotonic()
    process = None
    timed_out = False
    error = None
    returncode = None
    cleanup_error = None

    def descendants() -> set[int]:
        parents: dict[int, int] = {}
        for entry in Path("/proc").iterdir():
            if not entry.name.isdecimal():
                continue
            try:
                fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                parents[int(entry.name)] = int(fields[1])
            except FileNotFoundError:
                continue
        found = {own_pid}
        while True:
            expanded = found | {pid for pid, parent in parents.items() if parent in found}
            if expanded == found:
                result = set()
                for pid in found - {own_pid}:
                    try:
                        result.add(namespace_pids(Path(f"/proc/{pid}/status"))[namespace])
                    except FileNotFoundError:
                        continue
                return result
            found = expanded

    try:
        process = subprocess.Popen(command, start_new_session=True)
        while process.poll() is None:
            timed_out = time.monotonic() - started >= args.timeout
            if interrupted or timed_out:
                break
            time.sleep(0.05)
        returncode = process.poll()
    except BaseException as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        deadline = time.monotonic() + args.cleanup
        terminate_until = min(deadline, time.monotonic() + 1.0)
        try:
            while True:
                # Let Popen reap its own child before collecting adopted children.
                if process is not None:
                    observed = process.poll()
                    if returncode is None and observed is not None:
                        returncode = observed
                active = descendants()
                sig = signal.SIGTERM if time.monotonic() < terminate_until else signal.SIGKILL
                for pid in active:
                    try:
                        os.kill(pid, sig)
                    except ProcessLookupError:
                        pass
                no_children = False
                if process is None or process.returncode is not None:
                    while True:
                        try:
                            reaped, _ = os.waitpid(-1, os.WNOHANG)
                            if reaped == 0:
                                break
                        except ChildProcessError:
                            no_children = True
                            break
                if no_children and not descendants():
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError("Guest descendants did not exit before the cleanup deadline")
                time.sleep(0.02)
        except BaseException as exc:
            cleanup_error = f"{type(exc).__name__}: {exc}"
        receipt = dict(job_id=args.job_id, returncode=returncode, timed_out=timed_out,
            interrupted=interrupted, error=error, cleanup_error=cleanup_error,
            idle=cleanup_error is None, elapsed_s=time.monotonic() - started)
        destination = Path(args.receipt)
        temporary = destination.with_suffix(".tmp")
        with temporary.open("x") as stream:
            json.dump(receipt, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    if cleanup_error or error:
        return 125
    if interrupted:
        return 130
    if timed_out:
        return 124
    return returncode if returncode is not None and returncode >= 0 else 128 - (returncode or 0)


if __name__ == "__main__":
    raise SystemExit(main())
