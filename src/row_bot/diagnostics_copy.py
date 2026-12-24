"""Copy diagnostics (P2-10), for Settings › System › Logs: a short text a person can paste into a bug report.

It says which Row-Bot this is (version, system, how it runs), which model providers are on, a few switches, and
the last warnings and errors of ``row_bot.log`` and ``launcher.log``. It never reads chats, prompts, files or
memory. Every line goes through :func:`redact`: keys and tokens are hidden, the home folder is written ``~`` and
email addresses are masked. The person sees the exact text before it is copied, and Row-Bot only ever puts it on
their clipboard: nothing here sends it anywhere.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
from collections import deque
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# At most this many warnings and errors from each log.
LOG_LINES = 50
# Only the end of a log is read: a long one is never loaded whole.
_TAIL_BYTES = 4 * 1024 * 1024
_LINE_CHARS = 1000
_WARNINGS = frozenset({"WARNING", "ERROR", "CRITICAL"})
# launcher.log: "2026-12-24 00:10:00,123 WARNING message".
_LAUNCHER_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})[,.]\d+ (WARNING|ERROR|CRITICAL) (.*)$")

HIDDEN = "[hidden]"
_CREDENTIAL_NAME = (
    r"(?:api[_-]?key|apikey|access[_-]?key|secret|password|passwd|authorization|bearer|token"
    r"|private[_-]?key|session[_-]?key|credential|cookie)"
)
_SECRETS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
    re.compile(r"(?i)\bbearer\s+\S+"),
    # "api_key=…", "token: …", and the same quoted, as JSON or a Python dict prints it.
    re.compile(r"(?i)([\"']?\b\w*" + _CREDENTIAL_NAME + r"\w*[\"']?\s*[:=]\s*)(?!\[hidden\])(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;}\]]+)"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bxapp-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    # Anything long and key-like left over: 32 or more letters, digits, dashes or underscores in one run.
    re.compile(r"(?<![A-Za-z0-9_/\\.-])[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])"),
)
_EMAIL = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")
# Someone else's home folder, or this one's when Path.home() can't be read: the user name goes.
_USER_FOLDER = re.compile(r"(?i)\b[A-Z]:[\\/]+Users[\\/]+[^\\/\s\"']+|/(?:Users|home)/[^/\s\"']+")


def _homes() -> list[str]:
    try:
        home = str(Path.home())
    except (OSError, RuntimeError):
        return []
    if len(home) < 4:
        return []
    found = {home, home.replace("\\", "/"), home.replace("/", "\\")}
    return sorted(found, key=len, reverse=True)


def redact(text: str) -> str:
    """*text* with keys and tokens hidden, the home folder written ``~`` and email addresses masked."""

    value = str(text or "")
    for pattern in _SECRETS:
        if pattern.groups:
            value = pattern.sub(lambda match: f"{match.group(1)}{HIDDEN}", value)
        else:
            value = pattern.sub(HIDDEN, value)
    for home in _homes():
        value = re.sub(re.escape(home), "~", value, flags=re.IGNORECASE)
    value = _USER_FOLDER.sub("~", value)
    value = _EMAIL.sub("[email]", value)
    from row_bot.log_redaction import hide_cards

    return hide_cards(value)


def _tail(path: Path) -> list[str]:
    try:
        with path.open("rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - _TAIL_BYTES))
            data = handle.read()
    except OSError:
        return []
    lines = data.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if len(data) >= _TAIL_BYTES and lines else lines


def _short(text: str) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= _LINE_CHARS else text[: _LINE_CHARS - 1] + "…"


def _structured_warnings(path: Path) -> list[str]:
    """The last warnings and errors of row_bot.log, one line each: time, level, where and message."""

    kept: deque[str] = deque(maxlen=LOG_LINES)
    for line in _tail(path):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if not isinstance(entry, dict) or str(entry.get("level", "")).upper() not in _WARNINGS:
            continue
        message = str(entry.get("msg", ""))
        exception = str(entry.get("exc") or "").strip().splitlines()
        if exception:
            message = f"{message} ({exception[-1]})"
        kept.append(_short(f"{str(entry.get('ts', ''))[:19]} {entry.get('level')} {entry.get('logger', '')}: "
                           f"{message}"))
    return list(kept)


def _launcher_warnings(path: Path) -> list[str]:
    kept: deque[str] = deque(maxlen=LOG_LINES)
    for line in _tail(path):
        if match := _LAUNCHER_LINE.match(line):
            kept.append(_short(f"{match.group(1)} {match.group(2)} {match.group(3)}"))
    return list(kept)


def _run_mode() -> str:
    from row_bot.hosting import hosted_by
    from row_bot.runtime_paths import is_containerized_runtime

    host = hosted_by()
    if host is not None:
        return f"hosted by {host.name}"
    if is_containerized_runtime():
        return "Docker"
    return "on this computer"


def _short_commit(app: Path) -> str:
    """The checkout's commit, short, read from its .git (a folder, or a worktree's file naming one); "" if unclear."""

    try:
        git = app / ".git"
        if git.is_file():
            pointer = git.read_text(encoding="utf-8").strip()
            if not pointer.startswith("gitdir:"):
                return ""
            git = (app / pointer.removeprefix("gitdir:").strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head.removeprefix("ref:").strip()
            common = git
            if (git / "commondir").is_file():
                common = (git / (git / "commondir").read_text(encoding="utf-8").strip()).resolve()
            for folder in (git, common):
                if (folder / ref).is_file():
                    head = (folder / ref).read_text(encoding="utf-8").strip()
                    break
            else:
                packed = common / "packed-refs"
                found = [line.split()[0] for line in packed.read_text(encoding="utf-8").splitlines()
                         if line.endswith(" " + ref)] if packed.is_file() else []
                head = found[0] if found else ""
        return head[:7] if re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", head) else ""
    except (OSError, UnicodeDecodeError):
        return ""


def _version() -> str:
    """The version Settings › Updates shows; a run from a source checkout adds "dev" and its commit, as its
    version number is only the last release's."""

    from row_bot.install_layout import InstallKind, detect
    from row_bot.runtime_paths import app_root
    from row_bot.version import __version__

    try:
        if detect().kind is not InstallKind.DEV:
            return __version__
    except Exception:
        return __version__
    commit = _short_commit(app_root())
    return f"{__version__} (dev, {commit})" if commit else f"{__version__} (dev)"


def _system() -> str:
    name = {"Windows": "Windows", "Darwin": "macOS", "Linux": "Linux"}.get(platform.system(), platform.system())
    release = platform.mac_ver()[0] if name == "macOS" else platform.release()
    return " ".join(part for part in (name, release, platform.machine()) if part)


def _providers(chat: str) -> list[str]:
    """The providers the chat can use: each with models that nobody switched off ("enabled" stays unset until
    someone does), local ones included, and always the chat model's own."""

    found = {chat} if chat else set()
    try:
        from row_bot.providers.client_status import read_provider_snapshot

        found |= {row.provider_id for row in read_provider_snapshot().providers
                  if row.enabled is not False and (row.model_count or 0) > 0}
    except Exception:
        logger.debug("Copy diagnostics could not read the providers", exc_info=True)
    return sorted(found)


def _chat_provider() -> str:
    try:
        from row_bot.models import get_current_model
        from row_bot.providers.selection import provider_id_from_choice_value

        current = get_current_model()
        # A saved choice is a model ref ("model:ollama:qwen3:14b") or, from before refs, a bare name.
        return provider_id_from_choice_value(current) if current else ""
    except Exception:
        return ""


def _switches() -> list[tuple[str, str]]:
    """A few on/off switches that change what Row-Bot does by itself; each one that can't be read is left out."""

    found: list[tuple[str, str]] = []

    def add(label: str, read: Any) -> None:
        try:
            found.append((label, read()))
        except Exception:
            logger.debug("Copy diagnostics could not read %s", label, exc_info=True)

    def learning() -> str:
        from row_bot.learning import is_enabled

        return "on" if is_enabled() else "off"

    def proactive() -> str:
        from row_bot.proactive.settings import load

        return str(load().get("level") or "off")

    def install_count() -> str:
        from row_bot.install_count import view

        state = view()
        return "on" if state["available"] and state["enabled"] else "off"

    def log_detail() -> str:
        return logging.getLevelName(logging.getLogger().getEffectiveLevel())

    add("Learning", learning)
    add("Proactive", proactive)
    add("Install count", install_count)
    add("Log detail", log_detail)
    return found


def build() -> dict[str, Any]:
    """The text Copy diagnostics shows and copies, and how many log lines it holds."""

    from row_bot.brand import STRUCTURED_LOG_FILENAME
    from row_bot.data_paths import get_row_bot_data_dir
    from row_bot.logging_config import get_log_dir
    chat = _chat_provider()
    providers = _providers(chat)
    parts = [
        "Row-Bot diagnostics",
        f"Version: {_version()}",
        f"System: {_system()}",
        f"Runs: {_run_mode()}",
        f"Model providers in use: {', '.join(providers) or 'none'}",
        f"Chat model from: {chat or 'none chosen'}",
        *(f"{label}: {value}" for label, value in _switches()),
    ]
    lines = 0
    for title, found in (("row_bot.log", _structured_warnings(get_log_dir() / STRUCTURED_LOG_FILENAME)),
                         ("launcher.log", _launcher_warnings(get_row_bot_data_dir() / "launcher.log"))):
        lines += len(found)
        parts += ["", f"== {title}: last {len(found)} warnings and errors ==" if found
                  else f"== {title}: no warnings or errors =="]
        parts += found
    return {"text": redact("\n".join(parts)), "log_lines": lines}


__all__ = ["HIDDEN", "LOG_LINES", "build", "redact"]
