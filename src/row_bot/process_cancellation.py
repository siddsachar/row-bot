"""Cancellation-aware helpers for Row-Bot owned subprocesses."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from row_bot.cancellation import current_cancellation_scope

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessRunResult:
    args: Sequence[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    cancelled: bool = False


def run_cancellable_subprocess(
    args: Sequence[str],
    *,
    cwd: str,
    timeout: int | float,
    text: bool = True,
    encoding: str | None = None,
    errors: str | None = None,
    env: Mapping[str, str] | None = None,
) -> ProcessRunResult:
    """Run a subprocess and bind the current cancellation scope to it.

    ``env`` replaces the inherited environment when given.
    """

    scope = current_cancellation_scope()
    if scope is not None and scope.is_cancelled():
        return ProcessRunResult(
            args=args,
            returncode=130,
            stderr="Command stopped before it started.",
            cancelled=True,
        )

    # Capture to files rather than pipes. A deliberately detached descendant
    # can inherit its parent's stdout/stderr handles; with PIPE, communicate()
    # then waits for descendant EOF even after the process we launched exits.
    # File-backed capture keeps the lifecycle boundary on the direct process.
    with tempfile.TemporaryFile(mode="w+b") as stdout_capture, tempfile.TemporaryFile(
        mode="w+b"
    ) as stderr_capture:
        popen_kwargs: dict[str, Any] = {
            "cwd": cwd,
            "stdout": stdout_capture,
            "stderr": stderr_capture,
            "text": text,
            "shell": False,
        }
        if encoding is not None:
            popen_kwargs["encoding"] = encoding
        if errors is not None:
            popen_kwargs["errors"] = errors
        if env is not None:
            popen_kwargs["env"] = dict(env)
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            popen_kwargs["start_new_session"] = True

        proc = subprocess.Popen(list(args), **popen_kwargs)
        unregister = None
        if scope is not None:
            unregister = scope.register(
                lambda: request_process_stop(proc),
                "subprocess.terminate",
            )

        communicated_stdout: Any = None
        communicated_stderr: Any = None
        timed_out = False
        try:
            try:
                communicated_stdout, communicated_stderr = proc.communicate(
                    timeout=timeout
                )
            except subprocess.TimeoutExpired:
                timed_out = True
                _stop_process_tree_sync(proc)
        finally:
            if unregister is not None:
                unregister()

        stdout = _read_capture(
            stdout_capture,
            fallback=communicated_stdout,
            encoding=encoding,
            errors=errors,
        )
        stderr = _read_capture(
            stderr_capture,
            fallback=communicated_stderr,
            encoding=encoding,
            errors=errors,
        )
        cancelled = bool(scope is not None and scope.is_cancelled())
        if timed_out:
            return ProcessRunResult(
                args=args,
                returncode=124,
                stdout=stdout,
                stderr=stderr,
                timed_out=True,
                cancelled=cancelled,
            )
        return ProcessRunResult(
            args=args,
            returncode=130 if cancelled else int(proc.returncode or 0),
            stdout=stdout,
            stderr=stderr,
            cancelled=cancelled,
        )


def signal_group(process: subprocess.Popen, number: int) -> None:
    """Send signal *number* to the process group *process* was started to lead (POSIX); raises as ``os.killpg`` does.

    Children it left behind are still reached after it has ended: its number isn't given out while a process or a group
    has it. So once its end was collected, a process with that number is somebody else's, and nothing of ours is left.
    """
    if process.returncode is not None:
        try:
            os.kill(process.pid, 0)
        except ProcessLookupError:
            pass
        except PermissionError:
            raise ProcessLookupError(process.pid) from None
        else:
            raise ProcessLookupError(process.pid)
    os.killpg(process.pid, number)


def request_process_stop(proc: subprocess.Popen, *, kill_after: float = 0.75) -> None:
    """Ask an owned subprocess tree to stop without blocking the caller."""

    if proc.poll() is not None:
        return
    _terminate_process_tree(proc)

    def _late_kill() -> None:
        try:
            proc.wait(timeout=kill_after)
            return
        except subprocess.TimeoutExpired:
            pass
        except Exception:
            logger.debug("Failed while waiting for process termination", exc_info=True)
            return
        _kill_process_tree(proc)

    threading.Thread(target=_late_kill, name="row-bot-process-cancel", daemon=True).start()


def kill_process_tree(process: Any, *, timeout: float = 3.0) -> bool:
    """Kill a psutil process and everything it started; True when all of it ended.

    The descendants are listed before anything is killed: on Windows a child
    whose parent has gone is no longer found from it.
    """
    import psutil

    try:
        family = process.children(recursive=True) + [process]
    except psutil.Error:
        family = [process]
    for member in family:
        try:
            member.kill()
        except psutil.Error:
            pass
    _gone, alive = psutil.wait_procs(family, timeout=timeout)
    return not alive


def _stop_process_tree_sync(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    _terminate_process_tree(proc)
    try:
        proc.wait(timeout=0.75)
        return
    except subprocess.TimeoutExpired:
        pass
    _kill_process_tree(proc)
    try:
        proc.wait(timeout=2)
    except Exception:
        logger.debug("Timed out waiting for killed subprocess", exc_info=True)


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            signal_group(proc, signal.SIGTERM)
    except Exception:
        try:
            proc.terminate()
        except Exception:
            logger.debug("Failed to terminate subprocess", exc_info=True)


def _kill_process_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        else:
            signal_group(proc, signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            logger.debug("Failed to kill subprocess", exc_info=True)


def _coerce_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _read_capture(
    capture: Any,
    *,
    fallback: Any = None,
    encoding: str | None = None,
    errors: str | None = None,
) -> str:
    """Read the output available when the direct subprocess finished."""

    try:
        capture.flush()
        capture.seek(0)
        value = capture.read()
    except Exception:
        logger.debug("Could not read subprocess output capture", exc_info=True)
        value = None
    if value in {None, b"", ""}:
        value = fallback
    if isinstance(value, bytes):
        return value.decode(encoding or "utf-8", errors=errors or "replace")
    return _coerce_text(value)
