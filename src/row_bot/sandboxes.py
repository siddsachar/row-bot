"""Sandboxes (5.3.1 B4): a second Row-Bot on its own data folder, port and workspace.

A sandbox is for trying a workflow or skill before it touches real accounts, filming demos and
screenshots, and showing Row-Bot to someone without your data. It starts empty or with a made-up
data pack (``sandbox_packs``) in its workspace.

It runs as its own process on this computer only (127.0.0.1), started by this Row-Bot as its
launcher:

- Nothing of the real profile reaches it but the person's preferences (SB2: appearance, voice,
  vision, model choices and the media tools' settings, copied when it is made or reset to its
  pack, never a key). It has its own data folder (so its own memory, chats and, through the
  keyring's per-folder service, its own saved keys). Its environment carries no keys, tokens
  or passwords. The real data folder is private to it,
  the way Row-Bot's own data folder is to itself.
- It never updates the install or counts installs, and starts no Ollama of its own: local
  models are the computer's. It uses this Row-Bot's models and runtimes (SB1: llama.cpp and its
  models, voice and speech models, ffmpeg, browsers, Node.js, uv), so it downloads none again.
- It may use the person's sign-ins they chose when it was made (SB4): their API keys are copied
  into the sandbox's own keychain entry then, kept through a reset, and removed when it is
  deleted. A ChatGPT or Grok sign-in renews itself, so it is lent instead, never copied: while
  the sandbox runs it asks this Row-Bot for a current access token with a lending token of its
  own (``providers.lent_sign_ins``), and only this Row-Bot renews. Stopping or deleting the
  sandbox, or quitting Row-Bot, ends the lending. The Claude plan runs the person's own Claude
  app, which keeps its own sign-in on this computer: Row-Bot never reads or copies a Claude
  credential. Offered, the sandbox runs that app as this Row-Bot does; left off, its Claude stays
  unavailable (``claude_subscription.NOT_OFFERED_ENV``). Anything else signs in inside the sandbox.
- The sign-ins this computer's own tools keep (GitHub's CLI, Git, cloud tools, Docker, npm) are not
  its to use: it has settings places of its own for them (``sandbox_places``). The person may lend it
  their GitHub sign-in, when it is made or later in its row, and take it back there.
- A person opens it through a one-time sign-in link this Row-Bot asks it for with its launch
  secret, so only that window or browser may change anything there.
- It shows a "Sandbox" mark.

Reset brings it back to its pack, Stop ends its process, and Delete removes its folder. Every
sandbox stops when Row-Bot quits.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from row_bot import file_replace, sandbox_lending, sandbox_places
from row_bot.secret_store import SANDBOX_ENTRIES

logger = logging.getLogger(__name__)

SANDBOX_ID = re.compile(r"box-[0-9a-f]{8}")
Status = Literal["stopped", "starting", "running", "failed"]
START_SECONDS = 120
# S4: a sandbox unused this long is deleted in the idle pass, after a notice this many days before.
IDLE_DAYS = 30
NOTICE_DAYS = 7
_DAY = 86400.0
SANDBOX_ENV = "ROW_BOT_SANDBOX"
# The real data folder, private to the sandbox (its file tools never read or change it).
SANDBOX_OF_ENV = "ROW_BOT_SANDBOX_OF"
# That Row-Bot's own port, which a sandbox never opens (``outside_ports``).
HOST_PORT_ENV = "ROW_BOT_SANDBOX_HOST_PORT"
_FOLDER = "sandboxes"
# An unnamed empty sandbox is just a sandbox; one made from a pack is named after it.
_DEFAULT_NAME = {"empty": "Sandbox"}
# Never passed on: anything that looks like a key, token, password or credential, and Row-Bot's own settings
# (the sandbox gets its own below).
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL|AUTH|COOKIE|SESSION"
                          r"|(^|_)(PASS|PAT|DSN)$|DATABASE_URL|CONNECTION_STRING)", re.IGNORECASE)
_LOCK = threading.RLock()
_PROCESSES: dict[str, subprocess.Popen] = {}
_SECRETS: dict[str, str] = {}
# Sign-ins lent rather than copied (SB4): each running sandbox's lending token, in memory only, so stopping or
# deleting it, or quitting, ends the lending.
LENT = sandbox_lending.LENT
# GitHub is lent too, to the commands it runs: no model provider, and switched on or off in its row at any time.
GITHUB = sandbox_places.GITHUB
# The Claude plan: the person's own Claude app with its own sign-in, never copied or lent.
CLAUDE_PLAN = "claude_subscription"
LEND_PATH = "/api/launcher/sandbox-sign-in"
_LENDS: dict[str, str] = {}


class SandboxError(ValueError):
    """The sandbox can't do that now; the message says why."""


@dataclass
class Sandbox:
    sandbox_id: str
    name: str
    pack: str
    created_at: float
    status: str = "stopped"
    port: int = 0
    problem: str = ""
    # Its process, by id and start time: one a crash of this Row-Bot left running is ended before it starts again.
    pid: int = 0
    pid_birth: float = 0.0
    # The approval level its new chats start at: the level of the chat that made it ("" for Ask).
    approval: str = ""
    # The person's sign-ins it may use (provider ids), copied into its own keychain entry when it was made.
    sign_ins: tuple[str, ...] = ()
    # When "Save as starting point" last kept it as it was (X3), or 0: Reset goes back there, else to its pack.
    saved_at: float = 0.0
    # When it last started or stopped, and when the idle pass gave notice it will be deleted (S4), or 0.
    used_at: float = 0.0
    noticed_at: float = 0.0
    # The port it starts on each time (SB3), so its sign-in tabs and bookmarks keep working; a new one only when
    # something else has taken it.
    home_port: int = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/app-v2/" if self.port else ""


def sandboxes_root() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / _FOLDER


def _folder(sandbox_id: str) -> Path:
    return sandboxes_root() / sandbox_id


def _deleted_note(sandbox_id: str) -> Path:
    """Beside its folder from when its deletion starts until nothing of it is left."""
    return sandboxes_root() / f"{sandbox_id}.deleted"


def _save(sandbox: Sandbox, folder: Path | None = None) -> None:
    path = (folder or _folder(sandbox.sandbox_id)) / "sandbox.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"sandbox.json.{uuid.uuid4().hex[:6]}.part")
    partial.write_text(json.dumps(asdict(sandbox)), encoding="utf-8", newline="\n")
    # Windows refuses the replace while anyone has sandbox.json open (another thread reading it, such as
    # wait_running's poll, or an antivirus scan); a moment later it succeeds.
    try:
        file_replace.replace(partial, path)
    except OSError:
        partial.unlink(missing_ok=True)
        raise


def _read(path: Path) -> str:
    """The file's text. Windows refuses opening sandbox.json for a moment while a save replaces it (Access is
    denied, or in use): read again then, as a save does (a start's wait read it as gone, and a change made then
    was dropped). Opening a file reports that as EACCES with no ``winerror``, unlike a move or a delete."""
    for attempt in range(5):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if sys.platform != "win32" or attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise AssertionError("unreachable")


def _load(path: Path) -> Sandbox | None:
    """The sandbox saved at *path*; None if there is none. A file that is there but can't be read raises, so a
    change is never dropped as if the sandbox were gone."""
    try:
        text = _read(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        logger.warning("Couldn't read sandbox %s (errno %s, winerror %s)", path.parent.name, exc.errno,
                       getattr(exc, "winerror", None))
        raise
    try:
        data = json.loads(text)
        if not SANDBOX_ID.fullmatch(str(data.get("sandbox_id") or "")):
            return None
        return Sandbox(sandbox_id=data["sandbox_id"], name=str(data.get("name") or "Sandbox")[:60],
                       pack=str(data.get("pack") or "empty"), created_at=float(data.get("created_at") or 0),
                       status=str(data.get("status") or "stopped"), port=int(data.get("port") or 0),
                       problem=str(data.get("problem") or "")[:300], pid=int(data.get("pid") or 0),
                       pid_birth=float(data.get("pid_birth") or 0), approval=_level(data.get("approval")),
                       sign_ins=tuple(str(item) for item in data.get("sign_ins") or [] if isinstance(item, str)),
                       saved_at=float(data.get("saved_at") or 0), used_at=float(data.get("used_at") or 0),
                       noticed_at=float(data.get("noticed_at") or 0), home_port=int(data.get("home_port") or 0))
    except (ValueError, TypeError, KeyError):
        return None


def get(sandbox_id: str) -> Sandbox | None:
    if not SANDBOX_ID.fullmatch(str(sandbox_id or "")) or _deleted_note(sandbox_id).exists():
        return None
    sandbox = _load(_folder(sandbox_id) / "sandbox.json")
    if sandbox is not None and sandbox.status in {"running", "starting"} and sandbox_id not in _PROCESSES:
        # Its process ended with the Row-Bot that started it (one a crash left running is ended at its next start).
        sandbox.status, sandbox.port = "stopped", 0
    return sandbox


def _end_left_over(sandbox: Sandbox) -> bool:
    """A sandbox process a crash of this Row-Bot left running, still the one it started: ended. True if one was."""
    from row_bot.background_processes import _same_process
    from row_bot.process_cancellation import kill_process_tree

    left = _same_process(sandbox.pid, sandbox.pid_birth or None) if sandbox.pid else None
    if left is None:
        return False
    kill_process_tree(left)
    logger.info("Ended a sandbox a crash left running")
    return True


def list_sandboxes() -> list[Sandbox]:
    root = sandboxes_root()
    found = [get(path.name) for path in root.iterdir() if path.is_dir()] if root.is_dir() else []
    return sorted((item for item in found if item is not None), key=lambda item: item.created_at)


def _level(value: Any) -> str:
    """A sandbox's starting level: Block, Ask or Auto; Hands-off is only ever chosen by the person, there."""
    from row_bot.approval_policy import known_approval_mode

    level = known_approval_mode(value)
    return "auto" if level == "full" else (level or "")


# Its model sign-in: the model chosen, its providers and their saved credentials, and the keys it may use
# (keychain entries are kept by the data folder's path). A reset keeps them, so a sandbox signs in once.
_SIGN_IN = ("model_settings.json", "providers.json", "api_keys.json", "secure-secrets", SANDBOX_ENTRIES)


def _sign_ins() -> set[str]:
    """Its data folder's sign-ins, keys and tokens: what a backup leaves out, and its model sign-in. Both a reset
    and a starting point keep them as they are then (X3), so no starting point holds one."""
    from row_bot.profile_restore import SECRET_ENTRIES

    names = set(_SIGN_IN) | SECRET_ENTRIES
    # And what SQLite keeps beside a database among them: an older one put back beside it would damage it.
    return names | {name + beside for name in names if name.endswith(".db") for beside in ("-wal", "-shm", "-journal")}


# What "Save as starting point" keeps (X3): its data folder and workspace, and what was brought in (X2).
_STARTING_POINT = "starting-point"
_BROUGHT = "brought.json"
_pause = time.sleep  # Replaced in tests.


def _move_in(partial: Path, point: Path) -> None:
    """*partial* renamed to *point*. On Windows a file just copied can be held for a moment (a virus scan, the
    search indexer), which refuses the rename: tried again a few times before giving up."""
    for attempt in range(10):
        try:
            os.replace(partial, point)
            return
        except PermissionError:
            if attempt == 9:
                raise
            _pause(0.1 * (attempt + 1))


def _seed(sandbox: Sandbox, *, keep_sign_in: bool = False) -> None:
    """Its workspace and data folder from its saved starting point, else the pack's made-up files and a fresh data
    folder; its sign-in kept, if asked."""
    from row_bot.sandbox_packs import FILES

    folder = _folder(sandbox.sandbox_id)
    point = folder / _STARTING_POINT
    kept = folder / "kept-sign-in"
    shutil.rmtree(kept, ignore_errors=True)
    if keep_sign_in:
        for name in _sign_ins():
            if (folder / "data" / name).exists():
                kept.mkdir(exist_ok=True)
                file_replace.replace(folder / "data" / name, kept / name)
    for name in ("data", "workspace"):
        shutil.rmtree(folder / name, ignore_errors=True)
        (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / _BROUGHT).unlink(missing_ok=True)
    shutil.rmtree(folder / sandbox_places.FOLDER, ignore_errors=True)  # Made again when it starts.
    if kept.is_dir():
        for item in kept.iterdir():
            file_replace.replace(item, folder / "data" / item.name)
        kept.rmdir()
    if sandbox.saved_at and point.is_dir():
        for name in ("data", "workspace"):
            shutil.copytree(point / name, folder / name, symlinks=True, dirs_exist_ok=True)
        if (point / _BROUGHT).is_file():
            shutil.copy2(point / _BROUGHT, folder / _BROUGHT)
        return
    for relative, text in FILES.get(sandbox.pack, {}).items():
        target = folder / "workspace" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    _copy_preferences(folder / "data", sandbox.sign_ins)


# SB2: this Row-Bot's preferences that hold no secret, so a new sandbox looks and sounds the same. Whole files: its
# appearance, voice and speech (with the speech language), and vision. Never its memory, chats, workspace, channels
# or keys.
_PREFERENCES = ("appearance.json", "voice_settings.json", "tts_settings.json", "voice_runtime_settings.json",
                "vision_settings.json")
# From the model settings: how much each model reads, and each local model's own settings (its chat model comes from
# its sign-ins). From the tools: whether the media tools are on, and the model each uses.
_MODEL_PREFERENCES = ("context_policy_version", "local_context_mode", "context_size", "cloud_context_override",
                      "cloud_context_size", "local_model_settings")
_MEDIA_TOOLS = ("image_gen", "video_gen")


def _read_object(path: Path) -> dict[str, Any]:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def _copy_preferences(data: Path, sign_ins: tuple[str, ...] = ()) -> None:
    """This Row-Bot's no-secret preferences as they are now (SB2), into a sandbox's data folder started afresh, and
    the models of its catalog the sandbox may use (those on this computer and of its *sign_ins*)."""
    from row_bot.data_paths import get_row_bot_data_dir

    host = get_row_bot_data_dir(create=False)
    try:
        for name in _PREFERENCES:
            if (host / name).is_file() and not (host / name).is_symlink():
                shutil.copyfile(host / name, data / name)
        models = {key: value for key, value in _read_object(host / "model_settings.json").items()
                  if key in _MODEL_PREFERENCES}
        if models:  # Beside the chat model a reset keeps.
            models = {**_read_object(data / "model_settings.json"), **models}
            (data / "model_settings.json").write_text(json.dumps(models), encoding="utf-8", newline="\n")
        tools = _read_object(host / "tools_config.json")
        switched = tools.get("tools") if isinstance(tools.get("tools"), dict) else tools
        configs = tools.get("tool_configs") if isinstance(tools.get("tool_configs"), dict) else {}
        media = {"tools": {name: bool(switched[name]) for name in _MEDIA_TOOLS if name in switched},
                 "tool_configs": {name: configs[name] for name in _MEDIA_TOOLS
                                  if isinstance(configs.get(name), dict)}}
        if media["tools"] or media["tool_configs"]:
            (data / "tools_config.json").write_text(json.dumps(media), encoding="utf-8", newline="\n")
        _copy_catalog(host, data, sign_ins)
    except OSError:
        logger.warning("A sandbox couldn't take this Row-Bot's preferences; it starts with its own", exc_info=True)


def _copy_catalog(host: Path, data: Path, sign_ins: tuple[str, ...]) -> None:
    """This Row-Bot's catalog rows for the models a sandbox may use, so its model menu lists them from the start: those
    on this computer (the same Ollama serves both) and those of the sign-ins it was given. A new data folder has no
    catalog, and nothing fills one before its first refresh; no other provider's models are copied."""
    from dataclasses import replace

    from row_bot.providers.model_catalog_cache import (
        empty_catalog_cache, read_model_catalog_cache, write_model_catalog_cache)
    from row_bot.providers.selection import parse_model_ref

    name = "model_catalog_cache.json"
    found = read_model_catalog_cache(host / name, allow_runtime_bootstrap=False)
    cloud = {ref: row for ref, row in found.cloud_cache.items()
             if (parse_model_ref(ref) or ("",))[0] in sign_ins}
    if found.ollama_rows or cloud:
        write_model_catalog_cache(replace(empty_catalog_cache(), generated_at=found.generated_at, cloud_cache=cloud,
                                          ollama_rows=found.ollama_rows, reason="sandbox"), data / name)


# A model on this computer (Ollama) needs no sign-in: a sandbox can start with it chosen.
LOCAL_MODEL_PREFIX = "model:ollama:"


def offered_sign_ins() -> list[dict[str, Any]]:
    """The person's sign-ins a new sandbox may use (SB4), by name and ``how``: providers with an API key saved here,
    copied; a ChatGPT or Grok sign-in, lent; the Claude plan while it is ready here, through the person's own
    Claude app (``own_app``); and the GitHub sign-in this Row-Bot uses, lent."""
    from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV, get_provider_secret
    from row_bot.providers.claude_subscription import claude_plan_status
    from row_bot.providers.selection import provider_display_label
    from row_bot.secret_store import SecretStoreError

    found: list[dict[str, Any]] = []
    for provider_id in sorted(PROVIDER_API_KEY_ENV):
        try:
            if get_provider_secret(provider_id):
                found.append({"provider_id": provider_id, "name": provider_display_label(provider_id), "how": "copied"})
        except (SecretStoreError, OSError, ValueError):
            continue
    for provider_id in LENT:
        if sandbox_lending.can_lend(provider_id):
            found.append({"provider_id": provider_id, "name": provider_display_label(provider_id), "how": "lent"})
    try:
        if claude_plan_status().ready:
            found.append({"provider_id": CLAUDE_PLAN, "name": "Claude (your Claude plan)", "how": "own_app"})
    except Exception:
        logger.debug("Claude Code's status couldn't be checked for a sandbox", exc_info=True)
    if sandbox_places.can_lend_github():
        found.append({"provider_id": GITHUB, "name": sign_in_name(GITHUB), "how": "lent"})
    return found


def sign_in_name(provider_id: str) -> str:
    """How a sign-in a sandbox may use is named."""
    from row_bot.providers.selection import provider_display_label

    return "GitHub" if provider_id == GITHUB else provider_display_label(provider_id)


def lend_github(sandbox_id: str, on: bool) -> Sandbox:
    """The person's switch in its row: their GitHub sign-in lent to it from now on, or no longer. It works at once,
    as a running sandbox asks each time."""
    with _LOCK:
        sandbox = get(sandbox_id)
        if sandbox is None:
            raise SandboxError("That sandbox is no longer here.")
        if on and not sandbox_places.can_lend_github():
            raise SandboxError("Your Row-Bot isn't signed in to GitHub.")
        others = tuple(item for item in sandbox.sign_ins if item != GITHUB)
        _set(sandbox_id, sign_ins=(*others, GITHUB) if on else others)
    return get(sandbox_id)  # type: ignore[return-value]


def lend(token: str, provider_id: str) -> dict[str, Any] | None:
    """A running sandbox's borrowed sign-in: its lending token must match, and the sign-in be one the person lent
    it. None when this Row-Bot isn't signed in to it now."""
    given = str(token or "").encode("utf-8")
    with _LOCK:
        sandbox_id = next((held_by for held_by, held in _LENDS.items()
                           if given and secrets.compare_digest(held.encode("utf-8"), given)), "")
        sandbox = get(sandbox_id) if sandbox_id else None
    if sandbox is None or provider_id not in (*LENT, GITHUB) or provider_id not in sandbox.sign_ins:
        raise SandboxError("That sandbox may not use this sign-in.")
    if provider_id == GITHUB:
        return sandbox_places.github_to_lend()
    return sandbox_lending.current(provider_id)


def _key_service(sandbox_id: str) -> str:
    from row_bot.secret_store import service_name_for

    return service_name_for(_folder(sandbox_id) / "data")


def _unused_name(base: str) -> str:
    """A name no sandbox has yet, for one the person didn't name: *base*, else "*base* 2", "*base* 3"…
    A name the person typed is kept as typed."""
    taken = {item.name.casefold() for item in list_sandboxes()}
    number = 1
    name = base
    while name.casefold() in taken:
        number += 1
        name = f"{base[:60 - len(str(number)) - 1]} {number}"
    return name


def create(name: str, pack: str = "empty", *, approval: str = "", model: str = "",
           sign_ins: list[str] | tuple[str, ...] = ()) -> Sandbox:
    """A new sandbox, seeded with its pack; it starts with ``start``. Its new chats start at *approval*
    (Hands-off becomes Auto; empty is Ask). *sign_ins* (provider ids from ``offered_sign_ins()``) are the person's
    sign-ins it may use: keys copied into its own keychain entry, the rest lent or (the Claude plan) its own. It
    starts with *model* chosen when that is a model on this computer or of one of those sign-ins, else with the
    first sign-in's own pick; with neither, it has no model until the person signs in inside it."""
    from row_bot.api_keys import set_key_for_data_dir
    from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV, get_provider_secret
    from row_bot.providers.config import normalize_provider_config, write_provider_metadata
    from row_bot.providers.selection import parse_model_ref
    from row_bot.sandbox_packs import PACKS

    if pack not in PACKS:
        raise SandboxError(f"A sandbox starts with one of: {', '.join(PACKS)}.")
    chosen = list(dict.fromkeys(str(item) for item in sign_ins))
    offered = {item["provider_id"] for item in offered_sign_ins()} if chosen else set()
    if not set(chosen) <= offered:
        raise SandboxError("A sandbox can use only your sign-ins listed here.")
    typed = re.sub(r"\s+", " ", str(name or "")).strip()[:60]
    sandbox = Sandbox(sandbox_id=f"box-{uuid.uuid4().hex[:8]}",
                      name=typed or _unused_name(_DEFAULT_NAME.get(pack, PACKS[pack])),
                      pack=pack,
                      created_at=time.time(), approval=_level(approval), sign_ins=tuple(chosen))
    _seed(sandbox)
    _save(sandbox)
    data = _folder(sandbox.sandbox_id) / "data"
    try:
        for provider_id in chosen:
            if provider_id in PROVIDER_API_KEY_ENV:
                set_key_for_data_dir(data, PROVIDER_API_KEY_ENV[provider_id], get_provider_secret(provider_id))
        lent = {provider_id: _LENT_ENTRY[provider_id] for provider_id in chosen if provider_id in LENT}
        if lent:  # Its providers know these are signed in; the tokens are borrowed while it runs.
            write_provider_metadata(data / "providers.json", normalize_provider_config({"providers": lent}))
    except Exception:
        delete(sandbox.sandbox_id)
        raise SandboxError("Your sign-ins couldn't be copied to the sandbox: try again in a moment.") from None
    parsed = parse_model_ref(model)
    if not (parsed and (parsed[0] in chosen or str(model).startswith(LOCAL_MODEL_PREFIX))):
        model = _first_sign_in_model(chosen)
    if model:
        chosen_model = {**_read_object(data / "model_settings.json"), "model": model}
        (data / "model_settings.json").write_text(json.dumps(chosen_model), encoding="utf-8", newline="\n")
    logger.info("Sandbox created (%s, %d sign-ins)", pack, len(chosen))
    return sandbox


def _first_sign_in_model(sign_ins: list[str]) -> str:
    """The model the first of *sign_ins* that has one ready starts on (its provider's own pick), or ""."""
    from row_bot.application.client_first_run import suggested_model

    for provider_id in sign_ins:
        if provider_id == GITHUB:
            continue  # No model comes with it.
        try:
            chosen = suggested_model(provider_id)
        except Exception:
            logger.warning("A sandbox's sign-in model couldn't be read", exc_info=True)
            continue
        if chosen:
            return chosen
    return ""


# A lent sign-in as the sandbox's providers see it: signed in by Row-Bot, with no token of its own.
_LENT_ENTRY = {
    "codex": {"provider_id": "codex", "configured": True, "source": "oauth_device", "auth_method": "oauth_device"},
    "xai_oauth": {"provider_id": "xai_oauth", "configured": True, "source": "oauth_pkce", "auth_method": "oauth_pkce"},
}


def environment(sandbox: Sandbox, port: int, secret: str, base: dict[str, str] | None = None,
                lend: str = "") -> dict[str, str]:
    """The sandbox process's environment: this one's minus anything secret and Row-Bot's own settings, plus its
    own data folder, port, workspace and launch secret, updates and install counting off, its mark and the
    level its new chats start at, and this Row-Bot's models-and-runtimes location (SB1). The tools that sign in on
    this computer are given its own places instead of the person's (``sandbox_places``). Given a lending token,
    where it borrows its lent sign-ins. Without the Claude plan, the flag that keeps its Claude unavailable."""
    from row_bot.app_port import get_app_port
    from row_bot.approval_policy import SANDBOX_LEVEL_ENV
    from row_bot.data_paths import DOWNLOADS_DIR_ENV, downloads_dir, get_row_bot_data_dir
    from row_bot.providers.claude_subscription import NOT_OFFERED_ENV
    from row_bot.providers.lent_sign_ins import LENT_ENV

    source = dict(os.environ if base is None else base)
    kept = {name: value for name, value in source.items()
            if not name.upper().startswith("ROW_BOT_") and not _SECRET_NAME.search(name)
            and not sandbox_places.dropped(name)}
    folder = _folder(sandbox.sandbox_id)
    claude = CLAUDE_PLAN in sandbox.sign_ins
    kept.update(sandbox_places.variables(folder / sandbox_places.FOLDER, claude=claude))
    kept.update({
        "ROW_BOT_DATA_DIR": str(folder / "data"),
        "ROW_BOT_WORKSPACE": str(folder / "workspace"),
        "ROW_BOT_HOST": "127.0.0.1",
        "ROW_BOT_PORT": str(port),
        "ROW_BOT_LAUNCH_SECRET": secret,
        "ROW_BOT_UPDATES": "external",
        "ROW_BOT_UPDATES_DIR": str(folder / "updates"),
        "ROW_BOT_INSTALL_COUNT": "0",
        "ROW_BOT_AUTO_START_OLLAMA": "0",
        "ROW_BOT_NO_OPEN": "1",
        "ROW_BOT_DISABLE_TRAY": "1",
        "ROW_BOT_DISABLE_SPLASH": "1",
        SANDBOX_ENV: "1",
        SANDBOX_OF_ENV: str(get_row_bot_data_dir(create=False)),
        HOST_PORT_ENV: str(get_app_port()),
        # This Row-Bot's models and runtimes (SB1): nothing is downloaded twice, and no download stops it.
        DOWNLOADS_DIR_ENV: str(downloads_dir().absolute()),
    })
    if sandbox.approval:
        kept[SANDBOX_LEVEL_ENV] = sandbox.approval
    if not claude:
        kept[NOT_OFFERED_ENV] = "1"
    if lend:
        kept[LENT_ENV] = json.dumps({"url": f"http://127.0.0.1:{get_app_port()}{LEND_PATH}", "token": lend,
                                     "providers": [item for item in sandbox.sign_ins if item in LENT]})
    from row_bot import with_code_on_path

    return with_code_on_path(kept)  # It runs ``-m row_bot.app`` from its workspace.


def _free_port(preferred: int = 0) -> int:
    """*preferred* when nothing else listens there, else a free port."""
    for port in ((preferred, 0) if preferred else (0,)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name != "nt":  # As its server binds: a port its last run just let go of is free again.
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
            except OSError:
                continue
            return int(probe.getsockname()[1])
    raise SandboxError("No port is free on this computer for the sandbox.")


def _ping(port: int, secret: str) -> bool:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/api/launcher-ping",
                                     headers={"Authorization": f"Bearer {secret}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=2) as response:
            return response.status == 200
    except (OSError, urllib.error.URLError):
        return False


def start(sandbox_id: str) -> Sandbox:
    """Start its process; it's running once it answers (followed in the background)."""
    with _LOCK:
        sandbox = get(sandbox_id)
        if sandbox is None:
            raise SandboxError("That sandbox is no longer here.")
        if sandbox_id in _PROCESSES and _PROCESSES[sandbox_id].poll() is None:
            return sandbox
        _end_left_over(sandbox)  # Never two on one data folder.
        port, secret = _free_port(sandbox.home_port), secrets.token_urlsafe(32)
        # Always, whatever it's lent now: the person may lend it their GitHub sign-in while it runs.
        lend = secrets.token_urlsafe(32)
        folder = _folder(sandbox_id)
        sandbox_places.prepare(folder / sandbox_places.FOLDER)
        log = open(folder / "sandbox.log", "ab")  # noqa: SIM115 - the process writes to it while it runs.
        try:
            process = subprocess.Popen(  # noqa: S603 - this Python, Row-Bot's own app module
                [sys.executable, "-m", "row_bot.app"], cwd=str(folder / "workspace"),
                env=environment(sandbox, port, secret, lend=lend), stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        finally:
            log.close()
        _PROCESSES[sandbox_id], _SECRETS[sandbox_id], _LENDS[sandbox_id] = process, secret, lend
        from row_bot.background_processes import _birth

        sandbox.status, sandbox.port, sandbox.home_port, sandbox.problem = "starting", port, port, ""
        sandbox.used_at = time.time()
        sandbox.pid, sandbox.pid_birth = int(process.pid or 0), float(_birth(process.pid) or 0)
        _save(sandbox)
    threading.Thread(target=_follow, args=(sandbox_id, process, port, secret), daemon=True,
                     name=f"row-bot-{sandbox_id}").start()
    logger.info("Sandbox starting")
    return sandbox


def _follow(sandbox_id: str, process: subprocess.Popen, port: int, secret: str) -> None:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline and process.poll() is None:
        if _ping(port, secret):
            _set(sandbox_id, status="running")
            return
        time.sleep(1)
    problem = ("It stopped while starting: its log is in the sandbox's folder." if process.poll() is not None
               else "It didn't answer in time.")
    _end(sandbox_id)
    _set(sandbox_id, status="failed", port=0, problem=problem, pid=0, pid_birth=0.0)


def _set(sandbox_id: str, **changes: Any) -> None:
    with _LOCK:
        folder = _folder(sandbox_id)  # Written back where it was read, even if the data folder changes meanwhile.
        sandbox = _load(folder / "sandbox.json")
        if sandbox is None:
            return
        for name, value in changes.items():
            setattr(sandbox, name, value)
        _save(sandbox, folder)


def _end(sandbox_id: str) -> None:
    process = _PROCESSES.pop(sandbox_id, None)
    _SECRETS.pop(sandbox_id, None)
    _LENDS.pop(sandbox_id, None)  # Its lent sign-ins end with it.
    if process is None or process.poll() is not None:
        return
    import psutil

    from row_bot.process_cancellation import kill_process_tree

    try:
        family = psutil.Process(process.pid)
        started = family.children(recursive=True)
    except psutil.Error:
        family, started = None, []
    process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        pass
    # Its own browser and servers go with it.
    for member in ([family] if family is not None and process.poll() is None else []) + started:
        kill_process_tree(member)


def stop(sandbox_id: str) -> Sandbox:
    with _LOCK:
        if get(sandbox_id) is None:
            raise SandboxError("That sandbox is no longer here.")
        _end(sandbox_id)
        _set(sandbox_id, status="stopped", port=0, problem="", pid=0, pid_birth=0.0, used_at=time.time())
    return get(sandbox_id)  # type: ignore[return-value]


def reset(sandbox_id: str, *, to_pack: bool = False) -> Sandbox:
    """Stopped, and back to its saved starting point, else (or *to_pack*, which forgets that point) to its pack:
    its chats, settings and workspace changes since go; its sign-ins, keys and tokens stay."""
    sandbox = stop(sandbox_id)
    if to_pack and sandbox.saved_at:
        shutil.rmtree(_folder(sandbox_id) / _STARTING_POINT, ignore_errors=True)
        _set(sandbox_id, saved_at=0.0)
        sandbox.saved_at = 0.0
    _seed(sandbox, keep_sign_in=True)
    return sandbox


def save_starting_point(sandbox_id: str) -> Sandbox:
    """Kept as it is now (X3): its data folder and workspace, where Reset goes back to; one per sandbox, so saving
    again replaces it. Never its sign-in or any other secret (what a backup leaves out): a reset keeps the sign-in
    it has then. A running sandbox stops for the copy (its databases closed) and starts again. Refused, before
    anything stops, when the drive hasn't room for the copy."""
    sandbox = get(sandbox_id)
    if sandbox is None:
        raise SandboxError("That sandbox is no longer here.")
    folder = _folder(sandbox_id)
    left_out = _sign_ins()

    def kept(where: str, names: list[str]) -> list[str]:
        return [name for name in names if Path(where) == folder / "data" and name in left_out]

    needed = sum(path.stat().st_size for name in ("data", "workspace") for path in (folder / name).rglob("*")
                 if path.is_file() and not path.is_symlink()
                 and not (name == "data" and path.relative_to(folder / "data").parts[0] in left_out))
    from row_bot import disk_space

    missing = disk_space.shortfall(folder, needed)
    if missing is not None:
        raise SandboxError(f"There isn't room to save it. {missing.words()}")
    was_running = sandbox.status in {"running", "starting"}
    with _LOCK:
        stop(sandbox_id)
        point, partial = folder / _STARTING_POINT, folder / f"{_STARTING_POINT}.part"
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(folder / "data", partial / "data", symlinks=True, ignore=kept)
        shutil.copytree(folder / "workspace", partial / "workspace", symlinks=True)
        if (folder / _BROUGHT).is_file():
            shutil.copy2(folder / _BROUGHT, partial / _BROUGHT)
        shutil.rmtree(point, ignore_errors=True)
        _move_in(partial, point)
        _set(sandbox_id, saved_at=time.time())
    if was_running:
        start(sandbox_id)
    return get(sandbox_id)  # type: ignore[return-value]


def _keychain_entries(sandbox: Sandbox) -> set[tuple[str, str]]:
    """Its keychain entries, as (namespace, name): the person's keys copied into it, and those it saved itself."""
    from row_bot.providers.auth_store import PROVIDER_API_KEY_ENV

    found = {("api_keys", PROVIDER_API_KEY_ENV[item]) for item in sandbox.sign_ins if item in PROVIDER_API_KEY_ENV}
    try:
        lines = (_folder(sandbox.sandbox_id) / "data" / SANDBOX_ENTRIES).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            namespace, name = json.loads(line)
        except (ValueError, TypeError):
            continue  # A line cut short when it was written.
        if isinstance(namespace, str) and isinstance(name, str) and namespace and name:
            found.add((namespace, name))
    return found


def _finish_delete(sandbox_id: str, keys: list[tuple[str, str]], tries: int = 5) -> tuple[list[str], int]:
    """Delete a sandbox's keychain entries and folder, trying the folder again for a moment: another program (a virus
    scan, an editor) may hold one of its files. What stayed: files, relative to the folder, and how many keys. From here
    on it is a deleted sandbox, whatever stays: the note beside its folder says so, with the names of those keys."""
    from row_bot.secret_store import SecretStoreError, delete_secret

    folder, note = _folder(sandbox_id), _deleted_note(sandbox_id)

    def noted(names: list[tuple[str, str]]) -> None:
        try:
            note.write_text(json.dumps(names), encoding="utf-8")
        except OSError:
            logger.warning("A sandbox's deletion couldn't be noted", exc_info=True)

    noted(keys)
    kept = []
    for namespace, name in keys:
        try:
            delete_secret(name, namespace=namespace, service=_key_service(sandbox_id))
        except SecretStoreError:
            kept.append((namespace, name))
    if kept != keys:
        noted(kept)
    if kept:
        logger.warning("%d of a deleted sandbox's keychain entries could not be removed. Row-Bot tries again at its next "
                       "start", len(kept))

    def writable(function: Any, path: str, _error: Any) -> None:
        if sys.platform != "win32" or function not in (os.unlink, os.rmdir):
            return
        try:  # Windows deletes no read-only file, such as Git's own in a cloned folder.
            os.chmod(path, stat.S_IWRITE)
            function(path)
        except OSError:
            pass  # What stays is counted below.

    for attempt in range(tries):
        if attempt:
            _pause(0.1 * 2 ** attempt)
        shutil.rmtree(folder, onexc=writable)
        if not folder.exists():
            break
    left = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if not path.is_dir()) \
        or (["."] if folder.exists() else [])
    if left:
        logger.warning("%d file(s) of the deleted sandbox %s stayed: another program is using them. Row-Bot deletes them "
                       "at its next start", len(left), sandbox_id)
    elif not kept:
        note.unlink(missing_ok=True)
    return left, len(kept)


def finish_deletes() -> int:
    """At start-up: what stayed of a sandbox deleted while another program held its files, or the keychain refused, goes
    now. How many went. Only one whose deletion was asked for, which its note beside it says."""
    from row_bot.secret_store import opens_without_asking

    root = sandboxes_root()
    finished = 0
    for note in list(root.glob("box-*.deleted")) if root.is_dir() else []:
        if not SANDBOX_ID.fullmatch(note.stem):
            continue
        try:
            keys = [(str(namespace), str(name)) for namespace, name in json.loads(note.read_text(encoding="utf-8") or "[]")]
        except (OSError, ValueError, TypeError):
            continue
        if keys and not opens_without_asking():
            continue  # Nobody is asked to unlock a keychain at a start.
        if _finish_delete(note.stem, keys, tries=1) == ([], 0):
            logger.info("Deleted what had stayed of the sandbox %s", note.stem)
            finished += 1
    return finished


def stayed(sandbox_id: str, left: list[str], keys: int) -> str:
    """What the person reads when files or keys of a deleted sandbox stayed, "" when none did."""
    said = []
    if left:
        what = "its folder" if left == ["."] else left[0] if len(left) == 1 else f"{len(left)} files"
        said.append(f"The sandbox was deleted, but {what[:160]} stayed: another program is using "
                    f"{'it' if len(left) == 1 else 'them'}. Look in {_FOLDER}/{sandbox_id} in Row-Bot's data folder.")
    if keys:
        said.append(f"{'Its' if left else 'The sandbox was deleted, but its'} saved keys are still in your computer's "
                    "keychain, which refused to delete them.")
    return " ".join([*said, "Row-Bot tries again when it next starts."]) if said else ""


def delete(sandbox_id: str) -> tuple[list[str], int]:
    """Ended (its lent sign-ins with it), its keychain entries removed (the copies of the person's keys and any it
    saved itself), and its folder. The files that stayed, because another program holds them, and how many keys, because
    the keychain refused: the next start deletes them (``finish_deletes``)."""
    with _LOCK:
        sandbox = get(sandbox_id)
        if sandbox is None:
            raise SandboxError("That sandbox is no longer here.")
        _end(sandbox_id)
        stay = _finish_delete(sandbox_id, sorted(_keychain_entries(sandbox)))
    from row_bot import sandbox_use

    try:
        sandbox_use.forget(sandbox_id=sandbox_id)
    except sqlite3.Error:  # Its id is never used again.
        logger.warning("A deleted sandbox's permission couldn't be removed", exc_info=True)
    return stay


def _last_used(sandbox: Sandbox) -> float:
    return max(sandbox.used_at, sandbox.saved_at, sandbox.created_at)


def deletes_at(sandbox: Sandbox) -> float | None:
    """When the idle pass will delete it, once it has given notice (S4); None while it's in use or not noticed."""
    used = _last_used(sandbox)
    if not sandbox.noticed_at or sandbox.noticed_at < used:
        return None  # Starting it again since the notice keeps it.
    return max(used + IDLE_DAYS * _DAY, sandbox.noticed_at + NOTICE_DAYS * _DAY)


def sweep_idle(*, now: float | None = None) -> tuple[list[str], list[tuple[str, float]]]:
    """S4: a stopped sandbox unused for ``IDLE_DAYS - NOTICE_DAYS`` days is given notice; it's deleted once it has
    been unused for ``IDLE_DAYS`` and the notice is a week old, so a person away for a month still gets the week.
    Starting it cancels the notice. A running one is never touched. The names deleted, and those noticed with when
    they will go."""
    moment = time.time() if now is None else now
    deleted: list[str] = []
    noticed: list[tuple[str, float]] = []
    for sandbox in list_sandboxes():
        if sandbox.status in {"running", "starting"}:
            continue
        if moment - _last_used(sandbox) < (IDLE_DAYS - NOTICE_DAYS) * _DAY:
            continue
        when = deletes_at(sandbox)
        if when is None:
            _set(sandbox.sandbox_id, noticed_at=moment)
            noticed.append((sandbox.name, max(_last_used(sandbox) + IDLE_DAYS * _DAY, moment + NOTICE_DAYS * _DAY)))
        elif moment >= when:
            delete(sandbox.sandbox_id)
            deleted.append(sandbox.name)
    return deleted, noticed


def stop_all() -> int:
    """When Row-Bot quits, its sandboxes stop with it."""
    with _LOCK:
        ids = list(_PROCESSES)
        for sandbox_id in ids:
            _end(sandbox_id)
            _set(sandbox_id, status="stopped", port=0, pid=0, pid_birth=0.0)
    return len(ids)


def sign_in_url(sandbox_id: str) -> str:
    """The sandbox's address with a one-time sign-in, for a window, a browser or Row-Bot's browser to open."""
    from urllib.parse import quote

    sandbox, token = sign_in_token(sandbox_id)
    return f"{sandbox.url}#sign-in={quote(token, safe='')}"


def running_secret(sandbox_id: str) -> str:
    """The launch secret of the sandbox's current run: it changes with each start."""
    sandbox = get(sandbox_id)
    secret = _SECRETS.get(sandbox_id, "")
    if sandbox is None or sandbox.status != "running" or not secret:
        raise SandboxError("Start the sandbox first.")
    return secret


def sign_in_token(sandbox_id: str) -> tuple[Sandbox, str]:
    """A one-time sign-in the running sandbox gives its launcher (two minutes), with the sandbox."""
    secret = running_secret(sandbox_id)
    sandbox = get(sandbox_id)
    if sandbox is None:
        raise SandboxError("That sandbox is no longer here.")
    request = urllib.request.Request(f"http://127.0.0.1:{sandbox.port}/api/launcher/sign-in", data=b"",
                                     method="POST", headers={"Authorization": f"Bearer {secret}"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5) as response:
            answer = json.loads(response.read(4096).decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        raise SandboxError("The sandbox didn't give a sign-in: try again in a moment.") from None
    token = str(answer.get("invitation") or "") if isinstance(answer, dict) else ""
    if not token:
        raise SandboxError("The sandbox didn't give a sign-in: try again in a moment.")
    return sandbox, token


def running_ports() -> set[int]:
    """The ports of the sandboxes running now (this Row-Bot's own servers)."""
    with _LOCK:
        ids = [sandbox_id for sandbox_id, process in _PROCESSES.items() if process.poll() is None]
    return {sandbox.port for sandbox_id in ids if (sandbox := get(sandbox_id)) is not None and sandbox.port}


def end_left_overs() -> int:
    """At start-up: sandboxes a crash of this Row-Bot left running are ended. How many were."""
    ended = 0
    for sandbox in list_sandboxes():
        if sandbox.sandbox_id not in _PROCESSES and _end_left_over(sandbox):
            _set(sandbox.sandbox_id, status="stopped", port=0, problem="", pid=0, pid_birth=0.0)
            ended += 1
    return ended


def at(url: str) -> Sandbox | None:
    """The running sandbox serving *url*, known by the port of the process this Row-Bot started, never by what the
    page says. Only http://127.0.0.1, where it listens: ``localhost`` may reach another server on ::1."""
    from urllib.parse import urlsplit

    try:
        parsed = urlsplit(str(url or ""))
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not port:
        return None
    with _LOCK:
        ids = [sandbox_id for sandbox_id, process in _PROCESSES.items() if process.poll() is None]
    return next((sandbox for sandbox_id in ids
                 if (sandbox := get(sandbox_id)) is not None and sandbox.port == port), None)


def name_at(url: str) -> str:
    """The name of the running sandbox serving *url* (``at``), or ""."""
    sandbox = at(url)
    return sandbox.name if sandbox is not None else ""


def outside_ports() -> set[int]:
    """In a sandbox: the ports of the Row-Bot it was started from and of its other sandboxes, which it never opens or
    controls, whatever anyone approves there. Empty outside one."""
    from row_bot.app_port import get_app_port

    root = str(os.environ.get(SANDBOX_OF_ENV) or "").strip()
    if not is_sandbox() or not root:
        return set()
    ports = {int(value) for value in [str(os.environ.get(HOST_PORT_ENV) or "")] if value.isdigit()}
    for record in (Path(root) / _FOLDER).glob("box-*/sandbox.json"):
        try:
            found = json.loads(record.read_text(encoding="utf-8")).get("port")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(found, int) and found > 0:
            ports.add(found)
    return ports - {get_app_port()}


def wait_running(sandbox_id: str, seconds: float) -> Sandbox | None:
    """Wait while it starts; the sandbox as it is then."""
    deadline = time.monotonic() + seconds
    sandbox = get(sandbox_id)
    while sandbox is not None and sandbox.status == "starting" and time.monotonic() < deadline:
        time.sleep(0.5)
        sandbox = get(sandbox_id)
    return sandbox


def files_folder(sandbox_id: str) -> Path:
    """Its made-up files: its workspace, which the host's file tools read and copy from (SB6)."""
    return _folder(sandbox_id) / "workspace"


def model(sandbox_id: str) -> str:
    """The chat model the sandbox has chosen (it signs in to a provider of its own, decision 4), or ""."""
    try:
        saved = json.loads((_folder(sandbox_id) / "data" / "model_settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(saved.get("model") or "").strip() if isinstance(saved, dict) else ""


def has_model(sandbox_id: str) -> bool:
    return bool(model(sandbox_id))


# Copy diagnostics (X8): the end of its two logs and its preference files, without a key, a token, a long
# opaque string or the person's user folder name.
_LOG_LINES = 200
_HIDDEN_KEY = re.compile(r"key|token|secret|password|credential|authorization|cookie", re.IGNORECASE)
_HIDDEN_TEXT = re.compile(
    r"\b(?:api[_ -]?key|authorization|password|secret|token)\b\s*[:=]\s*\S+|\bbearer\s+\S+"
    r"|\b[A-Za-z0-9_-]{32,}\b", re.IGNORECASE)
_USER_FOLDER = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+|/(?:Users|home)/)[^\\/\s\"']+")


def _hidden(text: str) -> str:
    return _USER_FOLDER.sub(r"\1…", _HIDDEN_TEXT.sub("[hidden]", text))


def _without_keys(value: Any, key: str = "") -> Any:
    if key and _HIDDEN_KEY.search(key):
        return "[hidden]"
    if isinstance(value, dict):
        return {str(name): _without_keys(item, str(name)) for name, item in value.items()}
    if isinstance(value, list):
        return [_without_keys(item) for item in value]
    return value


def _tail(path: Path) -> list[str]:
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            return [line.rstrip()[:2000] for line in deque(lines, _LOG_LINES)]
    except OSError:
        return []


def diagnostics(sandbox_id: str) -> dict[str, Any]:
    """What "Copy diagnostics" copies (X8): its state, the end of its start-up and Row-Bot logs, and its
    settings files, with every key and token left out; and, for the toast, what that was."""
    from row_bot.brand import STRUCTURED_LOG_FILENAME

    sandbox = get(sandbox_id)
    if sandbox is None:
        raise SandboxError("That sandbox is no longer here.")
    folder = _folder(sandbox_id)
    data = folder / "data"
    parts = [f"Sandbox {sandbox.name} ({sandbox.pack}): {sandbox.status}, port {sandbox.home_port or 'none yet'}",
             f"Sign-ins: {', '.join(sandbox.sign_ins) or 'none'}"]
    if sandbox.problem:
        parts.append(f"Problem: {sandbox.problem}")
    copied = []
    for what, path in (("its start-up log", folder / "sandbox.log"),
                       ("its Row-Bot log", data / "logs" / STRUCTURED_LOG_FILENAME)):
        if lines := _tail(path):
            copied.append(what)
            parts += ["", f"== {what[4:].capitalize()}, last {len(lines)} lines ==", *lines]
    settings = {name: _without_keys(_read_object(data / name))
                for name in ("model_settings.json", "tools_config.json", *_PREFERENCES) if (data / name).is_file()}
    if settings:
        copied.append(f"{len(settings)} settings file{'s' if len(settings) > 1 else ''}")
        parts += ["", "== Its settings, without keys ==", json.dumps(settings, indent=2, sort_keys=True)]
    return {"text": _hidden("\n".join(parts)), "copied": copied}


def view(sandbox: Sandbox) -> dict[str, Any]:
    from row_bot import sandbox_use
    from row_bot.sandbox_packs import PACKS

    return {"sandbox_id": sandbox.sandbox_id, "name": sandbox.name, "pack": sandbox.pack,
            "pack_name": PACKS.get(sandbox.pack, sandbox.pack), "status": sandbox.status,
            "url": sandbox.url if sandbox.status == "running" else "", "problem": sandbox.problem,
            "needs_model": not has_model(sandbox.sandbox_id),
            "saved_at": sandbox.saved_at or None, "deletes_at": deletes_at(sandbox),
            "row_bot_use": sandbox_use.in_use(sandbox.sandbox_id),
            "sign_ins": ["Claude (your plan)" if item == CLAUDE_PLAN
                         else sign_in_name(item) + (" (lent)" if item in (*LENT, GITHUB) else "")
                         for item in sandbox.sign_ins],
            "github": ("on" if GITHUB in sandbox.sign_ins else "off" if sandbox_places.can_lend_github() else "none"),
            "sign_in_problems": [{"provider_id": item, "name": sign_in_name(item), "why": why}
                                 for item in sandbox.sign_ins
                                 if item in LENT and (why := sandbox_lending.why_not(item))]}


def called(name: str) -> str:
    """How a sentence names it: "Invoice trial sandbox", but "Sandbox" or "Test sandbox" as they are."""
    return name if name.casefold().endswith("sandbox") else f"{name} sandbox"


def is_sandbox(environ: dict[str, str] | None = None) -> bool:
    """True in a sandbox's own process."""
    return str((os.environ if environ is None else environ).get(SANDBOX_ENV) or "") == "1"
