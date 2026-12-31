"""Programs Row-Bot starts (an ngrok agent, a local app's server), recorded so a later Row-Bot can stop
the ones it provably owned after a crash or a forced stop.

A ledger (``<data>/runtime/<file>``) holds each program's pid, creation time and name, and the pid and
creation time of the Row-Bot process that started it. ``cleanup`` stops a recorded program (with its
process tree when asked) only when its Row-Bot has ended (gone, or its pid now belongs to another
process) and the pid still has the recorded creation time and name. Anything else (a reused pid, a
program that already ended, one whose Row-Bot still runs) is left alone. A record goes once its program
is gone or stopped, or its pid is another program's; one that still runs keeps it for the next start.

A program can turn into another one (``npx`` is a script that becomes ``node``; macOS and Linux keep the
pid and creation time, not the name) and start the real server as its child. ``note`` writes down again
what it is by now, and its ``family``: what it started, each with its own pid, creation time and name, so
that they are found also when the program that started them has ended.
"""
from __future__ import annotations

from collections.abc import Iterable
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

logger = logging.getLogger(__name__)
CREATE_TIME_SLACK = 2.0
_SAME_READING = 0.01  # Two readings by one Row-Bot of one creation time; the slack is for a later Row-Bot's.
_lock = threading.Lock()
_FIELDS = ("pid", "created", "owner_pid", "owner_created")


def ledger_path(file: str) -> Path:
    from row_bot.data_paths import get_row_bot_data_dir
    return get_row_bot_data_dir(create=False) / "runtime" / file


def _read(path: Path) -> list[dict]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = value.get("agents") if isinstance(value, dict) else None
    return [dict(item) for item in entries or []
            if isinstance(item, dict) and all(isinstance(item.get(key), (int, float)) for key in _FIELDS)]


def _write(path: Path, entries: list[dict]) -> None:
    from row_bot.integrations.safe import write_atomic
    if entries:
        write_atomic(path, json.dumps({"agents": entries}, indent=2))
    else:
        path.unlink(missing_ok=True)


def started(pid: int) -> float | None:
    """Creation time of a running process, or None when it is gone."""
    try:
        import psutil

        return float(psutil.Process(int(pid)).create_time())
    except Exception:
        return None


def same_process(pid: int, created: float) -> bool:
    found = started(pid)
    return found is not None and abs(found - float(created)) <= CREATE_TIME_SLACK


def _name(pid: int) -> str:
    try:
        import psutil

        return str(psutil.Process(int(pid)).name())
    except Exception:
        return ""


def record(path: Path, pid: int, **labels: str) -> bool:
    """Remember a program this process started (``labels``: what it is, for the logs). One whose creation
    time or name cannot be read is not recorded: cleanup could not tell it from a later program."""
    created, owner_created, name = started(pid), started(os.getpid()), _name(pid)
    if not created or owner_created is None or not name:
        return False
    with _lock:
        entries = [entry for entry in _read(path) if int(entry["pid"]) != int(pid)]
        entries.append({"pid": int(pid), "created": created, "name": name, "owner_pid": os.getpid(),
                        "owner_created": owner_created, **{key: str(value)[:128] for key, value in labels.items()}})
        _write(path, entries)
    return True


def note(path: Path, pid: int) -> bool:
    """Write down again what a program this process recorded is now, and what it has started. Only while its pid still
    has the creation time recorded: a pid that has become another program's changes nothing."""
    with _lock:
        entries = _read(path)
        entry = next((entry for entry in entries
                      if int(entry["pid"]) == int(pid) and int(entry["owner_pid"]) == os.getpid()), None)
        if entry is None:
            return False
        try:
            now = _as_it_is(entry)
            if now is None:
                return False
            if any(entry.get(key) != value for key, value in now.items()):
                entry.update(now)
                _write(path, entries)
        except Exception:  # What was recorded before stays.
            logger.debug("A recorded program couldn't be noted again", exc_info=True)
            return False
    return True


def _family(entry: dict) -> list[dict]:
    members = entry.get("family")
    return [member for member in members if isinstance(member, dict) and isinstance(member.get("pid"), int)
            and isinstance(member.get("created"), (int, float))] if isinstance(members, list) else []


def _running(entry: dict) -> Any | None:
    """The recorded program, while its pid still has the very creation time recorded by this Row-Bot."""
    import psutil

    try:
        process = psutil.Process(int(entry["pid"]))
        same = abs(float(process.create_time()) - float(entry["created"])) <= _SAME_READING
    except psutil.NoSuchProcess:
        return None
    return process if same else None


def _as_it_is(entry: dict) -> dict | None:
    process = _running(entry)
    if process is None:
        return None
    name, found = str(process.name()), {}
    # One noted before counts also when what stood between it and the program has ended.
    for parent in [process, *filter(None, map(_running, _family(entry)))]:
        if parent is not process:
            found[parent.pid] = parent
        with suppress(Exception):
            found.update({child.pid: child for child in parent.children(recursive=True)})
    family = []
    for member in found.values():
        with suppress(Exception):  # It ended meanwhile.
            family.append({"pid": int(member.pid), "created": float(member.create_time()), "name": str(member.name())})
    # Read again last, so nothing above came from a later program with this pid.
    return {"name": name, "family": family} if name and _running(entry) is not None else None


def forget(path: Path, pid: int | None = None) -> None:
    """Drop this process's record of ``pid`` (or all of its records) once that program has ended."""
    with _lock:
        _write(path, [entry for entry in _read(path) if int(entry["owner_pid"]) != os.getpid()
                      or (pid is not None and int(entry["pid"]) != int(pid))])


def cleanup(path: Path, *, dead_owner: int | Iterable[int] | None = None, name: str = "", tree: bool = False) -> int:
    """Stop recorded programs whose Row-Bot process has ended; returns how many were stopped.

    ``dead_owner`` is a server process (or tree) the launcher has just stopped by force, which may still
    look alive. ``name`` also requires the program's name to contain it (``ngrok``); a recorded name must
    match either way. A record with neither a recorded name nor ``name`` to check, or without a creation
    time, is dropped and never acted on. ``tree`` stops the program's own child processes too, and those
    noted earlier, each only with its own creation time and name."""
    dead = {dead_owner} if isinstance(dead_owner, int) else set(dead_owner or ())
    stopped = 0
    with _lock:
        kept = []
        for entry in _read(path):
            owner = int(entry["owner_pid"])
            if owner == os.getpid() or (owner not in dead and same_process(owner, float(entry["owner_created"]))):
                kept.append(entry)
                continue
            ended = [_stop(entry, name, tree), *(_stop(member, "", tree) for member in _family(entry) if tree)]
            stopped += _STOPPED in ended
            if _LEFT in ended:
                logger.warning("Program %s, which a Row-Bot that has ended started, still runs: it couldn't be stopped, "
                               "or isn't surely that one. The next start looks again", entry["pid"])
                kept.append(entry)
        _write(path, kept)
    return stopped


_GONE, _STOPPED, _LEFT = "gone", "stopped", "left"


def _runs(pid: int, created: float) -> bool:
    """Whether the program still runs. One that has ended and only waits to be collected doesn't."""
    import psutil

    now = started(pid)
    if now is None or abs(now - created) > _SAME_READING:
        return False
    with suppress(Exception):
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    return started(pid) is not None


def _stop(entry: dict, name: str, tree: bool) -> str:
    """Stop one recorded program. Gone: it has ended, or its pid is another program's. Left: it (or one it started)
    still runs, because it couldn't be stopped or isn't surely the one recorded."""
    pid, created, recorded = int(entry["pid"]), float(entry["created"]), str(entry.get("name") or "")
    if not created or not (recorded or name):
        return _GONE  # No name to check (5.0.0's ngrok records have none, but ngrok's cleanup names it).
    try:
        import psutil

        process = psutil.Process(pid)
        now = float(process.create_time())
        if abs(now - created) > CREATE_TIME_SLACK or not _runs(pid, now):
            return _GONE
        actual = process.name()
    except psutil.NoSuchProcess:
        return _GONE
    except Exception:
        return _LEFT
    if (recorded and actual.lower() != recorded.lower()) or (name and name not in actual.lower()):
        return _LEFT
    members = [(process, now)]
    if tree:
        with suppress(Exception):
            members += [(child, float(child.create_time())) for child in process.children(recursive=True)]
    for member, _born in members:
        with suppress(Exception):
            member.terminate()
    for member, _born in members:
        with suppress(Exception):
            try:
                member.wait(timeout=3)
            except psutil.TimeoutExpired:
                member.kill()
                member.wait(timeout=3)
    return _LEFT if any(_runs(member.pid, born) for member, born in members) else _STOPPED
