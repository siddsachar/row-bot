"""Sound decoded in a process of its own (``audio_decoder.py``).

A browser's recording (Dictate, Talk), a chat app's voice note and a file to transcribe are all decoded there, so a
broken or hostile file can at worst crash or stall that process, which is stopped after a time limit, never Row-Bot.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable

DECODER = Path(__file__).with_name("audio_decoder.py")


class DecodeError(RuntimeError):
    """``unavailable`` (no PyAV, or no process could start), ``timeout``, or ``unreadable`` (nothing it could hear)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def decoded_apart(source: bytes | Path, *, rate: int, seconds: float, timeout: float, start: float = 0.0,
                  decoder: Path | None = None, runner: Callable[..., Any] = subprocess.run) -> bytes:
    """*source* (a recording's bytes, or a file's path) as mono 16-bit PCM at *rate*: at most *seconds* of it, from
    *start* seconds (a file only)."""
    pyav = importlib.util.find_spec("av")
    if pyav is None or not pyav.origin:
        raise DecodeError("unavailable")
    command = [sys.executable, "-I", "-S", "-B", str(decoder or DECODER), str(Path(pyav.origin).parents[1]), str(rate),
               str(seconds)]
    if isinstance(source, Path):
        command += [str(start), str(source)]
        feed: dict[str, Any] = {"stdin": subprocess.DEVNULL}
    else:
        feed = {"input": source}
    try:
        completed = runner(command, **feed, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                           check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise DecodeError("timeout") from None
    except OSError:
        raise DecodeError("unavailable") from None
    if int(getattr(completed, "returncode", 1)) != 0:
        raise DecodeError("unreadable")
    return bytes(getattr(completed, "stdout", b"") or b"")
