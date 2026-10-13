from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from threading import BoundedSemaphore, Event
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from src.sandbox.runner import SandboxSession


class CodexRunCancelled(RuntimeError):
    """The caller cancelled this run (including while it was queued)."""


class CodexRunControl:
    """Share a process limit across workflows, with local cancellation scopes.

    A child shares its parent's semaphore. Cancelling a child stops only that
    workflow; cancelling a parent also stops all its children. No process-wide
    environment or signal handlers are changed, so worker threads can use it.
    """

    def __init__(self, max_concurrent: int = 4) -> None:
        if isinstance(max_concurrent, bool) or not isinstance(max_concurrent, int) or max_concurrent < 1:
            raise ValueError("max_concurrent must be a positive integer")
        self._slots = BoundedSemaphore(max_concurrent)
        self._local_slots: tuple[BoundedSemaphore, ...] = ()
        self._cancelled = Event()
        self._parent: CodexRunControl | None = None
        self._before_start: Callable[[], None] | None = None

    def child(self, *, before_start: Callable[[], None] | None = None, max_concurrent: int | None = None) -> CodexRunControl:
        """Optionally check a shared allocation after queueing, before launch.

        Admission checks are inherited by descendants and never run while a
        process is already executing. They must not acquire another run slot.
        """
        if max_concurrent is not None and (type(max_concurrent) is not int or max_concurrent < 1):
            raise ValueError("Child max_concurrent must be a positive integer.")
        child = CodexRunControl.__new__(CodexRunControl)
        child._slots = self._slots
        child._local_slots = (*self._local_slots, *(() if max_concurrent is None else (BoundedSemaphore(max_concurrent),)))
        child._cancelled = Event()
        child._parent = self
        child._before_start = before_start
        return child

    def _check_admission(self) -> None:
        if self._parent is not None:
            self._parent._check_admission()
        if self._before_start is not None:
            self._before_start()

    def cancel(self) -> None:
        self._cancelled.set()

    def raise_if_cancelled(self) -> None:
        if self._cancelled.is_set():
            raise CodexRunCancelled("Codex run cancelled by caller")
        if self._parent is not None:
            self._parent.raise_if_cancelled()

    @contextmanager
    def slot(self):
        acquired: list[BoundedSemaphore] = []
        try:
            # Queue locally first so a busy workflow cannot occupy global slots.
            for gate in (*self._local_slots, self._slots):
                while True:
                    self.raise_if_cancelled()
                    if gate.acquire(timeout=0.1):
                        acquired.append(gate)
                        break
            self.raise_if_cancelled()
            self._check_admission()
            yield
        finally:
            for gate in reversed(acquired):
                gate.release()



class CodexRunError(RuntimeError):
    """一次调用失败；stage 可通过 kind 和 attempt_dir 定位原因与日志。"""

    def __init__(self, kind: str, message: str, attempt_dir: Path) -> None:
        self.kind = kind
        self.attempt_dir = attempt_dir
        super().__init__(f"{message} [kind={kind}; logs={attempt_dir}]")

def _write_json(path: Path, data: Any) -> None:
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )

def _reject_non_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")

def _read_events(path: Path) -> dict[str, Any]:
    """按行读取日志，避免将完整长轨迹加载进内存；保留终止状态及 usage。"""
    summary: dict[str, Any] = {
        "thread_id": None,
        "terminal_event": None,
        "usage": None,
        "malformed_event_lines": 0,
    }
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                summary["malformed_event_lines"] += 1
                continue
            if not isinstance(event, dict):
                summary["malformed_event_lines"] += 1
                continue
            kind = event.get("type")
            if kind == "thread.started":
                summary["thread_id"] = event.get("thread_id")
            elif kind in {"turn.completed", "turn.failed"}:
                summary["terminal_event"] = kind
                if kind == "turn.completed":
                    summary["usage"] = event.get("usage")
            # error 事件可能随后恢复；由最终 turn 状态和退出码判断是否失败。
            # 其他事件完整保留在 events.jsonl，runner 不解释其业务语义。
    return summary

def _stop_process_group(process: subprocess.Popen[bytes]) -> None:
    """Linux/WSL：终止本次进程组，覆盖普通 shell/tool 子进程。"""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    # 即使主进程已退出，仍清理同组中忽略 SIGTERM 的子进程。
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()
    # 主动脱离进程组的守护进程不由此函数管理；严格资源隔离应使用容器/cgroup。

def _prepare_codex_output_schema(schema: dict[str, Any]) -> None:
    """原地适配当前 contract 导出的 schema。"""

    # 默认值由本地 Pydantic 模型处理
    schema.pop("default", None)
    
    if "$ref" in schema:
        schema.pop("description", None)
        schema.pop("title", None)

    # uri 不在官方支持的 format 列表中；
    # URL 合法性仍由返回结果的 HttpUrl 类型校验
    if schema.get("format") == "uri":
        schema.pop("format")

    # 当前对象定义的所有字段，都要求显式输出
    properties = schema.get("properties")
    if properties is not None:
        schema["required"] = list(properties)

    # 继续处理字段和被引用的模型定义
    for keyword in ("properties", "$defs"):
        for child in schema.get(keyword, {}).values():
            _prepare_codex_output_schema(child)

    # 处理数组元素
    items = schema.get("items")
    if isinstance(items, dict):
        _prepare_codex_output_schema(items)

    # 处理联合类型，包括“字符串或 null”
    for child in schema.get("anyOf", []):
        _prepare_codex_output_schema(child)


def _validate_sandbox_paths(
    execution: SandboxSession,
    workspace: Path,
    extra_roots: Sequence[Path],
    log_root: Path,
    sandbox: str,
) -> None:
    """Check an existing grant; never add mounts or infer permissions."""
    from src.sandbox.resources import paths_overlap

    mounts = execution.spec.all_mounts
    if any(paths_overlap(log_root, mount.host_path) for mount in mounts):
        raise ValueError("Runner logs must be separate from every sandbox mount.")
    for path in (workspace, *extra_roots):
        execution.guest_path(path)  # Also rejects unmapped/noncanonical paths.
        if sandbox == "workspace-write" and not any(
            mount.mode == "rw" and path.is_relative_to(mount.host_path)
            for mount in mounts
        ):
            raise ValueError(f"Writable path is not covered by an RW sandbox mount: {path}")


def _collect_sandbox_result(io_dir: Path, result_path: Path, attempt_dir: Path) -> None:
    """After confirmed stop, archive ordinary bytes without following links.

    A missing output is classified by the common exit/event checks below.
    Keep partial output on failed commands when it can be read safely.
    """
    from src.sandbox.workspace import WorkspaceSafetyError, read_workspace_file

    try:
        entry = read_workspace_file(io_dir, "result.json")
    except FileNotFoundError:
        return
    except WorkspaceSafetyError as exc:
        raise CodexRunError(
            "unsafe_output", "Sandbox response failed safe file collection", attempt_dir
        ) from exc
    if entry.data is None:
        raise CodexRunError("missing_output", "Sandbox response has no file bytes", attempt_dir)
    result_path.write_bytes(entry.data)


def run_codex(
    prompt: str,
    schema_path: Path,
    workspace: Path,
    run_dir: Path,
    timeout_s: float,
    *,
    model: str | None = "gpt-6-astra",
    reasoning_effort: Literal["minimal", "low", "medium", "high", "xhigh", "max", "ultra"] | None = "max",
    sandbox: Literal["read-only", "workspace-write"] = "read-only",
    web_search: Literal["disabled", "cached", "live"] = "disabled",
    network_access: bool = False,
    profile: str | None = None,
    codex_bin: str = "codex",
    env: Mapping[str, str] | None = None,
    skip_git_repo_check: bool = False,
    output_validator: Callable[[str], Any] | None = None,
    output_transformer: Callable[[str], str] | None = None,
    run_control: CodexRunControl | None = None,
    writable_roots: Sequence[str | Path] = (),
    execution: SandboxSession | None = None,
) -> Path:
    """执行一次 Codex 任务；成功返回最终 JSON 的绝对路径，失败抛出异常。

    timeout_s 限制本地 Codex 进程或沙箱 exec 调用，包括推理、工具调用及 CLI
    内部等待。排队不计入此预算；本地终止清理约额外 5 秒，沙箱身份查询、
    生命周期操作及停止确认使用 SbxOptions 中各自的超时。输出文件采集和
    schema/业务校验不计入执行预算，也不代表 stage 的累计时间分配。
    output_validator 接收原始 JSON 文本，必须在校验失败时抛异常（返回值不使用）。
    未传 output_validator 时，本地只检查 JSON 语法；CLI 负责请求 schema 输出。
    参数/输入文件错误在启动前直接抛出 ValueError/OSError，不会调用模型。
    run_control 共享并发进程配额和取消信号；排队不计入 timeout_s。
    每次调用仍使用独立 attempt_dir 及 stdout/stderr 文件。
    writable_roots 只为 workspace-write 指定额外的独立工作目录，由调用方
    绑定并校验业务归属；逐项转为 --add-dir，不扩大到这些目录的共同父目录。
    network_access 控制 workspace-write 沙箱内命令的联网权限，与 web_search
    独立；默认显式关闭，开启时必须使用 workspace-write，不改变文件写入范围。

    execution=None 保留本地执行；否则借用已打开且确认停止的 SandboxSession。
    调用方须独占该会话，并在整个调用期间持有 stage 的工作区/仓库锁。
    本函数不会创建、关闭、移除会话或扩展挂载；执行后会停止 VM，再回收结果。
    SandboxCleanupError 原样向上传播：调用方不得继续采集或调度该工作区。
    会话的 primary_workspace 承载每次调用独立的 schema/结果交换目录；
    run_dir 必须与所有挂载目录分离，成功返回值仍是宿主机 result.json 路径。
    codex_bin 在沙箱分支表示 guest 可执行文件，env 仅传显式值；不复制宿主机
    环境。CLI 路径由 runner 转换，prompt 正文中的路径须由调用方事先映射。
    sandbox/network_access 仍是 Codex 内层设置；外层网络策略由会话决定。
    失败时保留交换目录和沙箱 operations 日志，位置记录于 run.json。
    """
    if os.name != "posix":
        raise NotImplementedError("This runner targets Linux/WSL; run it inside WSL.")
    if not prompt.strip():
        raise ValueError("prompt must not be empty")
    if not math.isfinite(timeout_s) or timeout_s <= 0:
        raise ValueError("timeout_s must be a finite positive number")
    if sandbox not in {"read-only", "workspace-write"}:
        raise ValueError("sandbox must be read-only or workspace-write")
    if web_search not in {"disabled", "cached", "live"}:
        raise ValueError("web_search must be disabled, cached, or live")
    if not isinstance(network_access, bool):
        raise ValueError("network_access must be a boolean")
    if network_access and sandbox != "workspace-write":
        raise ValueError("network_access=True requires workspace-write sandbox")
    if reasoning_effort not in {None, "minimal", "low", "medium", "high", "xhigh", "max", "ultra"}:
        raise ValueError("Unsupported reasoning_effort")
    if writable_roots and sandbox != "workspace-write":
        raise ValueError("Additional writable roots require workspace-write sandbox.")
    if isinstance(writable_roots, (str, bytes, Path)):
        raise TypeError("writable_roots must be a sequence of directory paths.")

    if execution is not None:
        from src.sandbox.resources import canonical_path
        from src.sandbox.runner import SandboxSession as SessionType

        if not isinstance(execution, SessionType):
            raise TypeError("execution must be an opened SandboxSession or None.")
        workspace = canonical_path(Path(workspace).expanduser().absolute(), "workspace")
    else:
        workspace = Path(workspace).expanduser().resolve(strict=True)
    schema_path = Path(schema_path).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    extra_roots: list[Path] = []
    for value in writable_roots:
        root = Path(value).expanduser()
        if not root.is_absolute():
            raise ValueError("Each writable root must be an absolute path.")
        if execution is not None:
            from src.sandbox.resources import canonical_path

            root = canonical_path(root, "writable root")
        else:
            root = root.resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        if any(root == other or root in other.parents or other in root.parents
               for other in [workspace, *extra_roots]):
            raise ValueError("Writable roots must be distinct and disjoint from the main workspace.")
        extra_roots.append(root)
    log_root = Path(run_dir).expanduser().resolve()
    if any(root == log_root or root in log_root.parents or log_root in root.parents for root in extra_roots):
        raise ValueError("Additional writable roots must be separate from runner logs.")
    if execution is not None:
        _validate_sandbox_paths(execution, workspace, extra_roots, log_root, sandbox)
    schema = json.loads(
        schema_path.read_text(encoding="utf-8"),
        parse_constant=_reject_non_json_constant,
    )
    if not isinstance(schema, dict) or not schema:
        raise ValueError("schema_path must contain a nonempty JSON Schema object")

    # 新增：在保存并传给 Codex 之前适配
    _prepare_codex_output_schema(schema)

    if execution is None:
        child_env = os.environ.copy()
        if env is not None:
            child_env.update(env)
        executable = shutil.which(codex_bin, path=child_env.get("PATH", os.defpath))
        if executable is None:
            raise FileNotFoundError(f"Cannot find Codex executable: {codex_bin}")
        executable = str(Path(executable).resolve())
    else:
        # This executable and these explicit environment values belong to guest.
        executable = codex_bin
        child_env = dict(env or {})

    run_dir = Path(run_dir).expanduser().resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    attempt_dir = Path(tempfile.mkdtemp(prefix="codex-", dir=run_dir))
    prompt_path = attempt_dir / "prompt.txt"
    schema_copy = attempt_dir / "output_schema.json"
    result_path = attempt_dir / "result.json"
    events_path = attempt_dir / "events.jsonl"
    stderr_path = attempt_dir / "stderr.log"
    metadata_path = attempt_dir / "run.json"
    prompt_path.write_text(prompt, encoding="utf-8")
    _write_json(schema_copy, schema)
    # Keep the established log files even when cancellation happens in queue.
    events_path.touch()
    stderr_path.touch()

    metadata: dict[str, Any] = {
        "schema_version": "0.2",  # 本文件的日志格式版本，不是业务 contract 版本
        "attempt_id": attempt_dir.name,
        "status": "queued",
        "started_at": datetime.now(timezone.utc).isoformat(),
        "workspace": str(workspace),
        "writable_roots": [str(root) for root in extra_roots],
        "schema_source": str(schema_path),
        "command": None,
        "execution_backend": "local" if execution is None else "sbx",
        "requested_model": model,
        "reasoning_effort": reasoning_effort,
        "network_access": network_access,
        "profile": profile,
        "timeout_s": timeout_s,
        "contract_validated": False,
        "returncode": None,
        "error_kind": None,
        "queue_wait_s": None,
    }
    if execution is not None:
        metadata.update(
            sandbox_name=execution.name,
            sandbox_state_dir=str(execution.state_dir),
            sandbox_operations_dir=str(execution.state_dir / "operations"),
            sandbox_io_dir=None,
            sandbox_command_record=None,
            quiescent=execution.quiescent,
        )
    _write_json(metadata_path, metadata)
    started = time.monotonic()
    process: subprocess.Popen[bytes] | None = None
    returncode: int | None = None
    control = run_control if run_control is not None else CodexRunControl(1)
    try:
        with control.slot():
            io_dir: Path | None = None
            if execution is None:
                command_workspace = str(workspace)
                command_schema = str(schema_copy)
                command_result = str(result_path)
                command_roots = [str(root) for root in extra_roots]
            else:
                from src.sandbox.runner import SandboxBusyError

                # Preparation must not race a previous writer or another borrower.
                if not execution.quiescent:
                    raise SandboxBusyError("Borrow a confirmed stopped, exclusively held sandbox session.")
                execution.spec.validate_paths(private_directory=attempt_dir)
                _validate_sandbox_paths(execution, workspace, extra_roots, run_dir, sandbox)
                io_dir = Path(tempfile.mkdtemp(prefix="codex-", dir=execution.spec.primary_workspace))
                metadata["sandbox_io_dir"] = str(io_dir)
                _write_json(io_dir / "output_schema.json", schema)
                command_workspace = execution.guest_path(workspace)
                command_schema = execution.guest_path(io_dir / "output_schema.json")
                command_result = execution.guest_path(io_dir / "result.json")
                command_roots = [execution.guest_path(root) for root in extra_roots]
                metadata.update(guest_workspace=command_workspace, guest_writable_roots=command_roots)

            # argv is passed without a shell; '-' reads the prompt through stdin.
            command = [
                executable, "exec",
                "--cd", command_workspace,
                "--sandbox", sandbox,
                "--json",
                "--color", "never",
                "--output-schema", command_schema,
                "--output-last-message", command_result,
                "-c", 'approval_policy="never"',
                "-c", f"web_search={json.dumps(web_search)}",
            ]
            if sandbox == "workspace-write":
                command.extend(["-c", f"sandbox_workspace_write.network_access={json.dumps(network_access)}"])
            if model is not None:
                command.extend(["--model", model])
            if reasoning_effort is not None:
                command.extend(["-c", f"model_reasoning_effort={json.dumps(reasoning_effort)}"])
            if profile is not None:
                command.extend(["--profile", profile])
            if skip_git_repo_check:
                command.append("--skip-git-repo-check")
            for root in command_roots:
                command.extend(["--add-dir", root])
            command.append("-")

            metadata.update(status="running", queue_wait_s=round(time.monotonic() - started, 3),
                            process_started_at=datetime.now(timezone.utc).isoformat(), command=command)
            _write_json(metadata_path, metadata)
            if execution is None:
                # Spool streams directly; long traces cannot fill a PIPE.
                with prompt_path.open("rb") as stdin, events_path.open("wb") as stdout, \
                        stderr_path.open("wb") as stderr:
                    process = subprocess.Popen(
                        command,
                        cwd=workspace,
                        env=child_env,
                        stdin=stdin,
                        stdout=stdout,
                        stderr=stderr,
                        start_new_session=True,
                    )
                    deadline = time.monotonic() + timeout_s
                    try:
                        while True:
                            control.raise_if_cancelled()
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                raise subprocess.TimeoutExpired(command, timeout_s)
                            try:
                                process.wait(timeout=min(0.1, remaining))
                                break
                            except subprocess.TimeoutExpired:
                                continue
                    except subprocess.TimeoutExpired as exc:
                        _stop_process_group(process)
                        raise CodexRunError("timeout", "Codex exceeded timeout_s", attempt_dir) from exc
                    except BaseException:
                        _stop_process_group(process)
                        raise

                    # Stop ordinary tool children before releasing the slot.
                    _stop_process_group(process)
                    returncode = process.returncode
            else:
                # Lazy imports preserve the original local-only import path.
                from src.sandbox.runner import (
                    SandboxCancelledError, SandboxCleanupError, SandboxTimeoutError,
                )

                try:
                    outcome = execution.run(
                        command, cwd=workspace, env=child_env,
                        stdin=prompt.encode("utf-8"), timeout_s=timeout_s,
                        cancel_check=control.raise_if_cancelled, check=False,
                    )
                    try:
                        returncode = outcome.returncode
                        metadata.update(
                            sandbox_command_record=str(outcome.record_path),
                            sandbox_stdout_path=str(outcome.stdout_path),
                            sandbox_stderr_path=str(outcome.stderr_path),
                        )
                    finally:
                        # run() completion does not rule out background writers.
                        # run() already handles its own failures; do not blindly
                        # retry stop() after an uncertain-cleanup exception.
                        execution.stop()
                except SandboxCleanupError:
                    metadata.update(status="failed", error_kind="sandbox_cleanup", quiescent=False)
                    raise
                except SandboxTimeoutError as exc:
                    raise CodexRunError(
                        "timeout", "Sandbox Codex execution timed out; see sandbox operations", attempt_dir
                    ) from exc
                except SandboxCancelledError as exc:
                    raise CodexRunCancelled("Sandbox Codex run cancelled") from exc

                shutil.copyfile(outcome.stdout_path, events_path)
                shutil.copyfile(outcome.stderr_path, stderr_path)
                if io_dir is not None:
                    _collect_sandbox_result(io_dir, result_path, attempt_dir)

        control.raise_if_cancelled()
        if returncode != 0:
            raise CodexRunError("process_failed", "Codex exited unsuccessfully; see stderr.log", attempt_dir)
        events = _read_events(events_path)
        if events["malformed_event_lines"] or events["terminal_event"] != "turn.completed":
            raise CodexRunError("incomplete_turn", "Missing successful terminal event or invalid event stream", attempt_dir)
        if not result_path.is_file():
            raise CodexRunError("missing_output", "Codex did not write a final response", attempt_dir)
        try:
            output_text = result_path.read_text(encoding="utf-8")
            json.loads(output_text, parse_constant=_reject_non_json_constant)
        except (UnicodeError, ValueError) as exc:
            raise CodexRunError("invalid_json", "Final response is not valid JSON", attempt_dir) from exc
        if output_transformer is not None:
            # Preserve guest bytes before applying a caller-owned path transport.
            (attempt_dir / "guest_result.json").write_text(output_text, encoding="utf-8")
            output_text = output_transformer(output_text)
            json.loads(output_text, parse_constant=_reject_non_json_constant)
            result_path.write_text(output_text, encoding="utf-8")
        if output_validator is not None:
            try:
                output_validator(output_text)
            except Exception as exc:
                raise CodexRunError("invalid_output", "Final response failed output_validator", attempt_dir) from exc
            metadata["contract_validated"] = True
        metadata["status"] = "completed"
        return result_path
    except CodexRunError as exc:
        metadata.update(status="failed", error_kind=exc.kind)
        raise
    except (CodexRunCancelled, KeyboardInterrupt, SystemExit):
        metadata.update(status="cancelled", error_kind="cancelled")
        raise
    except OSError as exc:
        metadata.update(status="failed", error_kind="io_error")
        raise CodexRunError("io_error", "Could not launch Codex or read/write run files", attempt_dir) from exc
    except Exception:
        # Preserve infrastructure classifications, especially cleanup uncertainty.
        if metadata["error_kind"] is None:
            metadata.update(status="failed", error_kind="runner_error")
        raise
    finally:
        # Failed diagnostics must never hide SandboxCleanupError (or cancellation).
        active_error = sys.exception()
        try:
            metadata["finished_at"] = datetime.now(timezone.utc).isoformat()
            metadata["elapsed_s"] = round(time.monotonic() - started, 3)
            metadata["returncode"] = process.returncode if process is not None else returncode
            if execution is not None:
                metadata["quiescent"] = execution.quiescent
            if events_path.exists():
                metadata.update(_read_events(events_path))
            _write_json(metadata_path, metadata)
        except Exception as log_error:
            if active_error is None:
                raise
            active_error.add_note(f"Could not finalise Codex run metadata: {log_error}")
