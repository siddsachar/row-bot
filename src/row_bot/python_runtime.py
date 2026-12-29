"""Python for the person's own code (L3-5): one CPython, installed by uv after the person agrees.

Row-Bot's own Python never runs the person's code (G8), so a computer without Python had none for it. The first
command that needs Python there asks once: "Install Python for your projects?". uv (Row-Bot's managed copy, as
app connections use it) downloads a python-build-standalone build and checks it against the fingerprint uv ships
with, into the models-and-runtimes location (SB1). Commands then find it on their PATH after any Python the
computer already has, so the person's own Python always comes first. It is the person's: uv's EXTERNALLY-MANAGED
marker is removed, so ``pip install`` works in it. Settings › Storage shows its version and removes it.
"""

from __future__ import annotations

from row_bot.refusals import BLOCKED_PREFIX
import json
import logging
import os
import re
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

VERSION = "3.13"
# The download (uv's python-build-standalone archive of 3.13, December 2026), and the room it needs unpacked.
DOWNLOAD_BYTES = {"win32": 22_000_000, "darwin": 25_000_000}.get(sys.platform, 35_000_000)
DISK_BYTES = 100_000_000
HOST = "github.com"
INSTALL_SECONDS = 20 * 60
_FOLDER = "python"
_RECORD = "install.json"
_LOCK = threading.Lock()
_VERSION_WORDS = re.compile(r"Python (\d+\.\d+\.\d+)")
# Apple's stand-ins in /usr/bin: real Python only once its command-line tools are installed.
_APPLE_STUBS = frozenset({"/usr/bin/python3", "/usr/bin/python", "/usr/bin/pip3"})


class PythonRuntimeError(RuntimeError):
    """Installing or removing it failed; the message is for the person."""


def install_root() -> Path:
    from row_bot.mcp_client.requirements import runtimes_dir

    return runtimes_dir() / _FOLDER


def _check_start_path(root: Path) -> None:
    """Before downloading: Windows must start it, and load its libraries, where uv will put it."""
    from row_bot.windows_start_paths import managed_python, refusal

    reason = refusal("Python", **managed_python(root, VERSION))
    if reason is not None:
        raise PythonRuntimeError(reason)


def size_words() -> str:
    return f"about {round(DOWNLOAD_BYTES / 1_000_000)} MB"


def installed() -> dict[str, str] | None:
    """The installed one, ``{"version", "executable"}``, or None. Only a program inside its own folder counts."""
    root = install_root()
    try:
        record = json.loads((root / _RECORD).read_text(encoding="utf-8"))
        # Kept relative to its folder, so moving the models and runtimes (SB1) takes it along.
        executable = root / str(record.get("executable") or "")
        inside = executable.resolve().is_relative_to(root.resolve()) and executable != root
    except (OSError, ValueError, AttributeError, TypeError):
        return None
    if not inside or not executable.is_file():
        return None
    return {"version": str(record.get("version") or ""), "executable": str(executable)}


def path_folders() -> list[str]:
    """The folders that put it on a command's PATH: its programs and those pip installs."""
    found = installed()
    if found is None:
        return []
    folder = Path(found["executable"]).parent
    return [str(folder), str(folder / "Scripts")] if os.name == "nt" else [str(folder)]


def _ours(found: str) -> bool:
    """Not a Python of the computer's own: under Row-Bot's runtimes (this Python, the macOS no-Python note), the
    Windows Store's stand-in, which opens the Store instead of running anything, or Apple's stub while its
    command-line tools aren't installed, which opens their install dialog instead (R14; never run to check)."""
    from row_bot.mcp_client.requirements import runtimes_dir

    if found in _APPLE_STUBS and sys.platform == "darwin":
        from row_bot.developer.runtime import _apple_tools

        if not _apple_tools():
            return True
    path = Path(found)
    try:
        if path.resolve().is_relative_to(runtimes_dir().resolve()):
            return True
    except OSError:
        return True
    return "windowsapps" in (part.lower() for part in path.parts)


def on_path(path: str) -> str | None:
    """A Python the computer already has on *path* (a command's PATH), never one of Row-Bot's: folder by folder,
    so the Store's stand-in early on the PATH doesn't hide a real one after it."""
    for folder in filter(None, path.split(os.pathsep)):
        for name in ("python3", "python", "py"):
            found = shutil.which(name, path=folder)
            if found and not _ours(found):
                return found
    return None


def consent_request(tool: str) -> dict[str, Any]:
    """The card: short, with where from, how it's checked and the folder under Details."""
    from row_bot.data_paths import display_path, downloads_dir
    from row_bot.mcp_client.requirements import managed_command_path

    size = size_words()
    # uv, which fetches it, comes first when it isn't here: 15 to 17 MB on every system (uv 0.14, December 2026).
    first = "" if managed_command_path("uv", "uv") else " and uv, the tool that installs it (about 17 MB),"
    return {
        "tool": tool,
        "label": "Install Python",
        "question": "Install Python for your projects?",
        "approve_verb": "Install",
        "description": (
            f"This command needs Python, and this computer has none. Row-Bot downloads Python {VERSION} ({size}){first} "
            "from GitHub, checks it, and keeps it in its models folder. You can remove it in Settings › Storage. "
            "This happens once."),
        "risk_class": "medium",
        "args": {"download": f"Python {VERSION} ({size})", "from": f"{HOST}, by uv",
                 "checked": "against the fingerprint uv ships with", "kept in": display_path(downloads_dir())},
    }


def consent_risks() -> tuple[str, ...]:
    from row_bot.tools.approval_gate import OWN_DOWNLOAD_RISK

    return (OWN_DOWNLOAD_RISK, f"downloads Python ({size_words()}) from GitHub and keeps it in Row-Bot's models folder")


def ensure(tool: str, path: str) -> tuple[dict[str, str] | None, str]:
    """Python for a command whose PATH is *path*: the computer's own, this one, or (after asking) this one
    installed while the turn waits. Returns (installed or None when the computer has its own, approval line),
    or (None, the refusal in plain words)."""
    from row_bot.tools.approval_gate import approval_check

    if on_path(path) is not None:
        return None, ""
    found = installed()
    if found is not None:
        return found, ""
    refusal, line = approval_check(
        consent_request(tool),
        risks=consent_risks(),
        blocked_message=(f"{BLOCKED_PREFIX}This command needs Python, which this computer doesn't have, and installing it "
                         "needs approval, but this chat is on Block. Ask the person to install Python themselves "
                         "or change the approval level."),
        cancelled_message=("The person said no: Row-Bot didn't install Python, and the command didn't run. "
                           "Don't install Python another way unless they ask."),
    )
    if refusal:
        return None, refusal
    from row_bot import disk_space

    try:
        return install(), line
    except disk_space.NotEnoughSpace as error:
        return None, f"Python couldn't be installed: {error} {disk_space.TELL_THE_PERSON}"
    except PythonRuntimeError as error:
        # Never "try again": the next Python command would ask the person all over again.
        return None, f"{error} Tell the person; don't install Python another way unless they ask."


def _uv() -> str:
    """Row-Bot's managed uv, installed first when it isn't here yet."""
    from row_bot.mcp_client import requirements

    found = requirements.managed_command_path("uv", "uv")
    if found:
        return found
    result = requirements.install_managed_runtime("uv")
    found = requirements.managed_command_path("uv", "uv") if result.ok else None
    if not found:
        said = " ".join(str(result.message).split()).rstrip(".")
        raise PythonRuntimeError(f"Python couldn't be installed: {said[:300]}.")
    return found


def _run(args: list[str], env: dict[str, str]) -> str:
    from row_bot.process_cancellation import run_cancellable_subprocess

    result = run_cancellable_subprocess(args, cwd=str(install_root()), timeout=INSTALL_SECONDS, env=env,
                                        encoding="utf-8", errors="replace")
    if result.timed_out:
        raise PythonRuntimeError("Installing Python took too long, so it was stopped.")
    if result.returncode != 0:
        logger.warning("uv failed (%s): %s", result.returncode, (result.stderr or "")[-2000:])
        raise PythonRuntimeError("Python couldn't be installed: uv couldn't download it.")
    return (result.stdout or "").strip()


def install() -> dict[str, str]:
    """Install it (once; a second caller waits and gets the same one)."""
    from row_bot import disk_space
    from row_bot.api_keys import child_environment

    with _LOCK:
        found = installed()
        if found is not None:
            return found
        root = install_root()
        _check_start_path(root)
        root.mkdir(parents=True, exist_ok=True)
        disk_space.require(root, DOWNLOAD_BYTES + DISK_BYTES)
        cache = root / ".uv-cache"
        # Only this folder: no shims in ~/.local/bin, no Windows registry entry, no user or project uv config,
        # and never a virtual environment that happens to be active (uv would find that first).
        env = {name: value for name, value in child_environment().items()
               if name.upper() not in {"VIRTUAL_ENV", "CONDA_PREFIX"}}
        env.update({"UV_PYTHON_INSTALL_DIR": str(root), "UV_CACHE_DIR": str(cache), "UV_NO_CONFIG": "1"})
        uv = _uv()
        try:
            _run([uv, "python", "install", VERSION, "--no-bin", "--no-registry", "--no-config"], env)
            executable = Path(_run([uv, "python", "find", VERSION, "--managed-python", "--system", "--no-config"],
                                   env))
        finally:
            shutil.rmtree(cache, ignore_errors=True)
        if not executable.is_file() or not executable.resolve().is_relative_to(root.resolve()):
            raise PythonRuntimeError("Python couldn't be installed: uv didn't put it in Row-Bot's folder.")
        # uv also links "cpython-3.13-…" to the patch's folder by its full path: Row-Bot never uses it, a sizing
        # walk would count Python twice through it, and moving the models and runtimes would leave it dangling.
        executable = executable.resolve()
        for child in root.iterdir():
            if child.is_junction():
                os.rmdir(child)
            elif child.is_symlink():
                child.unlink()
        version = _VERSION_WORDS.search(_run([str(executable), "--version"], env))
        home = executable.parent if os.name == "nt" else executable.parent.parent
        for marker in (*home.glob("Lib/EXTERNALLY-MANAGED"), *home.glob("lib/python3*/EXTERNALLY-MANAGED")):
            marker.unlink()
        record = {"version": version.group(1) if version else VERSION,
                  "executable": executable.relative_to(root.resolve()).as_posix()}
        (root / _RECORD).write_text(json.dumps(record), encoding="utf-8")
        logger.info("Installed Python %s for the person's code", record["version"])
        return {**record, "executable": str(executable)}


def remove() -> None:
    """Remove it and everything pip put in it."""
    with _LOCK:
        root = install_root()
        if not root.exists():
            return
        try:
            shutil.rmtree(root)
        except OSError as error:
            raise PythonRuntimeError("Python couldn't be removed: a program may still be using it. Close it and "
                                     "try again.") from error
        logger.info("Removed the Python for the person's code")
