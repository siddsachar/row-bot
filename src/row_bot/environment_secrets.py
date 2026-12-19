"""Secrets a host hands Row-Bot in its environment, taken out as soon as they are read."""

from __future__ import annotations

import os
import sys
from typing import MutableMapping

_PR_SET_DUMPABLE = 4


def keep_environment_private() -> None:
    """On Linux, show this process's starting environment to root alone.

    ``take_secret`` keeps a secret from the programs Row-Bot starts, but the kernel still shows the
    environment a process started with at ``/proc/<pid>/environ`` to every program of the same
    user, and the agent's shell commands run as that user. A process that isn't dumpable shows it
    (and its memory) to root alone. Elsewhere this does nothing.
    """
    if not sys.platform.startswith("linux"):
        return
    import ctypes

    library = ctypes.CDLL(None, use_errno=True)
    if library.prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "Row-Bot couldn't keep its environment private")


def take_secret(name: str, environ: MutableMapping[str, str] | None = None) -> str | None:
    """The value of ``name``, removed from the environment so no program Row-Bot starts inherits it.

    Shells, MCP servers, Claude Code and every other child get a copy of the environment; a secret
    still in it would reach them all. Linux and macOS also keep the environment this process started
    with, so the value is blanked there. ``None`` when it is unset or blank.
    """
    env = os.environ if environ is None else environ
    if env is os.environ and sys.platform != "win32":
        _blank(name)
    value = env.pop(name, None)
    return value if value and value.strip() else None


def _blank(name: str) -> None:
    """Zero the value where the process holds it; ``os.environ`` has its own copy."""
    import ctypes

    library = ctypes.CDLL(None)
    library.getenv.argtypes, library.getenv.restype = [ctypes.c_char_p], ctypes.c_void_p
    held = library.getenv(os.fsencode(name))
    if held:
        ctypes.memset(held, 0, len(ctypes.string_at(held)))


__all__ = ["keep_environment_private", "take_secret"]
