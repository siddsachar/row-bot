"""Hands-off: the approval level a person turns on, never Row-Bot.

- The first time on this install, turning it on needs the person's confirmation
  after a dialog that lists what it skips; after that it never asks again
  (``is_confirmed`` / ``confirm``).
- A conversation other people share (a Slack or Discord channel thread, a group
  chat), or one an editor made or continued (``row-bot mcp``), runs on reviewed
  Auto at most: Hands-off is only for the person's own chats in Row-Bot
  (``is_shared_conversation``, ``reached_from_editor``, ``cap_for_conversation``).
- Agent-facing tools never set it (``AGENT_SETTABLE_MODES``).

The same file keeps the level new conversations, workflows and Developer
workspaces start at: the last one the person chose for a conversation, Auto
until then, and never Hands-off (``new_level`` / ``remember_level``).
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from row_bot import file_replace
from row_bot.approval_policy import ApprovalMode, known_approval_mode, normalize_approval_mode, starting_level

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
# Bump when what Hands-off skips changes enough to ask again.
NOTICE_VERSION = 1
# The levels an agent may choose for a workflow or profile it saves: never Hands-off.
AGENT_SETTABLE_MODES: tuple[ApprovalMode, ...] = ("block", "approve", "auto")

SHARED_CONVERSATION_CAP: ApprovalMode = "auto"


class FullAutonomyError(ValueError):
    """Hands-off can't be turned on here; ``code`` says why in a stable, client-safe word."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _settings_path() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir

    return get_row_bot_data_dir() / "approval_settings.json"


def _read() -> dict[str, Any]:
    try:
        data = json.loads(_settings_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write(settings: dict[str, Any]) -> None:
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(settings, handle, indent=2)
        file_replace.replace(Path(name), path)
    finally:
        Path(name).unlink(missing_ok=True)


def is_confirmed() -> bool:
    """Whether the person turned Hands-off on once on this install (no dialog again)."""

    with _LOCK:
        return int(_read().get("full_autonomy_confirmed_version") or 0) >= NOTICE_VERSION


def confirm() -> None:
    """Remember that the person read what Hands-off skips and turned it on."""

    with _LOCK:
        settings = _read()
        if int(settings.get("full_autonomy_confirmed_version") or 0) >= NOTICE_VERSION:
            return
        settings["full_autonomy_confirmed_version"] = NOTICE_VERSION
        _write(settings)
    logger.info("Hands-off confirmed on this install")


def require_choice(mode: object, *, confirmed: bool = False) -> ApprovalMode:
    """The level a person chose, checked: Hands-off needs the one-time confirmation.

    ``confirmed``: the person just turned it on in the dialog (remembered from now on).
    Raises ``FullAutonomyError("full_autonomy_unconfirmed")`` when it was never confirmed.
    """

    normalized = normalize_approval_mode(mode)
    if normalized != "full":
        return normalized
    if confirmed:
        confirm()
    elif not is_confirmed():
        raise FullAutonomyError("full_autonomy_unconfirmed")
    return normalized


def new_level() -> ApprovalMode:
    """The level a new conversation, workflow or Developer workspace starts at.

    The last level the person chose for a conversation (Hands-off counts as Auto: they turn
    it on in each conversation), Auto until they choose one. In a sandbox, the level of the
    chat that made it.
    """

    if os.environ.get("ROW_BOT_SANDBOX") == "1":
        return starting_level()
    with _LOCK:
        saved = known_approval_mode(_read().get("new_level"))
    return saved if saved in AGENT_SETTABLE_MODES else "auto"


def remember_level(mode: object) -> None:
    """The person chose *mode* for a conversation: new ones start there (Hands-off as Auto)."""

    level = normalize_approval_mode(mode)
    level = "auto" if level == "full" else level
    with _LOCK:
        settings = _read()
        if settings.get("new_level") == level:
            return
        settings["new_level"] = level
        _write(settings)


def is_shared_conversation(thread_id: str) -> bool:
    """Whether other people share this conversation (a channel thread or group chat).

    Only channel conversations can be shared; Row-Bot's own chats never are.
    """

    clean = str(thread_id or "").strip()
    if not clean:
        return False
    try:
        from row_bot.tasks import get_thread_channel_ref

        ref = get_thread_channel_ref(clean)
    except Exception:
        logger.debug("Channel origin of %s unavailable", clean[:8], exc_info=True)
        return False
    return bool(ref and int(ref.get("shared") or 0))


def reached_from_editor(thread_id: str) -> bool:
    """Whether an editor made or continued this conversation (``row-bot mcp``).

    Fails closed: when the editors' record can't be read, the conversation counts as reached.
    """

    clean = str(thread_id or "").strip()
    if not clean:
        return False
    try:
        from row_bot.editors.store import reached_from_editor as reached

        return reached(clean)
    except Exception:
        logger.warning("Whether an editor reached %s is unknown; it runs on Auto at most", clean[:8])
        return True


def hands_off_available(thread_id: str) -> bool:
    """Whether the person may turn Hands-off on in this conversation."""

    return not is_shared_conversation(thread_id) and not reached_from_editor(thread_id)


def cap_for_conversation(thread_id: str, mode: object) -> ApprovalMode:
    """The level a conversation runs at: Hands-off becomes Auto where others share it or an editor reached it."""

    normalized = normalize_approval_mode(mode)
    if normalized == "full" and not hands_off_available(thread_id):
        return SHARED_CONVERSATION_CAP
    return normalized


def agent_settable(mode: object) -> ApprovalMode:
    """A level an agent asked for, for a workflow or profile it saves: Hands-off is refused."""

    normalized = normalize_approval_mode(mode)
    if normalized not in AGENT_SETTABLE_MODES:
        raise FullAutonomyError("full_autonomy_person_only")
    return normalized
