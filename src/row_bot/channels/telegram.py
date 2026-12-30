"""
Row-Bot – Telegram Channel Adapter
==================================
Long-polling Telegram bot that bridges messages to the Row-Bot agent.

Setup:
    1. Message @BotFather on Telegram → /newbot → copy the **Bot Token**
       (saving it asks Telegram's getMe once, and the field names the bot)
    2. Paste it in Settings › Apps, then get a pairing code there and send it to the bot (EC-T1)

Keys (stored via api_keys):
    TELEGRAM_BOT_TOKEN   – Bot token from @BotFather
    TELEGRAM_USER_ID     – Optional: your numeric Telegram user ID, approved without pairing
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    ReactionTypeEmoji,
    Update,
)
from telegram.error import InvalidToken, NetworkError
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    filters,
    ContextTypes,
)

from row_bot.brand import APP_DISPLAY_NAME
from row_bot.channels.approval import NO_LONGER_PENDING
from row_bot.channels import auth as ch_auth
from row_bot.channels import commands as ch_commands
from row_bot.channels import runtime as ch_runtime
from row_bot.channels.agent_output import break_before_tool, take_back_if_withdrawn
from row_bot.channels.base import Channel, ChannelCapabilities, ConfigField
from row_bot.channels.auth_store import get_channel_secret
from row_bot.channels.media import AttachmentCoalescer, InboundAttachment
from row_bot.channels.media_capture import grab_vision_capture as _grab_vision_capture
from row_bot.channels.media_capture import grab_generated_images as _grab_generated_images
from row_bot.channels.media_capture import grab_generated_videos as _grab_generated_videos
from row_bot.channels.thread_repair import is_corrupt_thread_error as _is_corrupt_thread_error
from row_bot.channels import voice_replies
from row_bot.channels.streaming import (
    ChannelDeliveryResult,
    ChannelDeliveryUncertain,
    confirmed_channel_effect,
    ChannelRateLimitError,
    ChannelStreamConfig,
    ChannelStreamConsumer,
    consume_channel_producer,
)
from row_bot.threads import _save_thread_meta, _list_threads, _thread_exists

log = logging.getLogger("row_bot.telegram")


def _agent_mod():
    import row_bot.agent as agent_mod

    return agent_mod


def _tool_registry():
    from row_bot.tools import registry as tool_registry

    return tool_registry

# ──────────────────────────────────────────────────────────────────────
# Constants
# ──────────────────────────────────────────────────────────────────────
MAX_TG_MESSAGE_LEN = 4096  # Telegram text message character limit

# Bot commands registered with BotFather
BOT_COMMANDS = [
    BotCommand("help", "Show available commands"),
    BotCommand("newthread", "Start a new conversation"),
    BotCommand("model", "Switch model (cloud/local)"),
    BotCommand("approval", "Switch approval mode"),
    BotCommand("reasoning", "Show or set model reasoning"),
    BotCommand("incognito", "Keep this chat out of memory (on or off)"),
    BotCommand("project", "Show or change this chat's project"),
    BotCommand("tools", "List enabled tools"),
    BotCommand("profiles", "List agents"),
    BotCommand("profile", "Show or set Agent Profile"),
    BotCommand("agents", "Show agent runs"),
    BotCommand("agent", "Start a child Agent"),
    BotCommand("keepgoing", "Keep going until it's done"),
    BotCommand("goal", "Same as /keepgoing"),
    BotCommand("stop", "Stop the current generation"),
    BotCommand("skill", "Use a skill in this conversation"),
    BotCommand("skills", "Show this conversation's skills"),
    BotCommand("noskill", "Disable a skill in this conversation"),
    BotCommand("skillreset", "Reset skills in this conversation"),
    BotCommand("status", "Check bot status"),
]

# ──────────────────────────────────────────────────────────────────────
# Module-level state
# ──────────────────────────────────────────────────────────────────────
_app: Application | None = None         # Telegram Application instance
_running = False                        # Whether the polling loop is active
_bot_loop: asyncio.AbstractEventLoop | None = None  # Loop the bot was started on
_pending_interrupts: dict[int, dict] = {}  # {chat_id: interrupt_data}
_pending_task_approvals: dict[int, dict] = {}  # {message_id: {resume_token, task_name}}
_pending_skill_choices: dict[str, dict] = {}  # {token: {thread_id, action, choices}}
_pending_lock = threading.Lock()  # Guards both _pending_interrupts and _pending_task_approvals
_PENDING_TTL_SECONDS = 3600  # 1 hour — entries older than this are cleaned up
_INITIALIZE_RETRY_DELAY_SECONDS = 1


def _cleanup_stale_pending() -> None:
    """Remove entries older than _PENDING_TTL_SECONDS from pending dicts."""
    import time as _time
    now = _time.time()
    with _pending_lock:
        stale_int = [k for k, v in _pending_interrupts.items()
                     if now - v.get("_ts", now) > _PENDING_TTL_SECONDS]
        for k in stale_int:
            _pending_interrupts.pop(k, None)
        stale_task = [k for k, v in _pending_task_approvals.items()
                      if now - v.get("_ts", now) > _PENDING_TTL_SECONDS]
        for k in stale_task:
            _pending_task_approvals.pop(k, None)
        stale_skills = [k for k, v in _pending_skill_choices.items()
                        if now - v.get("_ts", now) > 600]
        for k in stale_skills:
            _pending_skill_choices.pop(k, None)
    if stale_int or stale_task or stale_skills:
        log.info("Cleaned up %d stale interrupts, %d stale task approvals, %d stale skill choices",
                 len(stale_int), len(stale_task), len(stale_skills))


# ──────────────────────────────────────────────────────────────────────
# Helpers — credentials
# ──────────────────────────────────────────────────────────────────────
def _get_bot_token() -> str:
    return get_channel_secret("telegram", "TELEGRAM_BOT_TOKEN")


TELEGRAM_API = "https://api.telegram.org"
# What @BotFather gives: the bot's number, a colon, then its secret part.
_TOKEN_SHAPE = re.compile(r"\d{5,20}:[A-Za-z0-9_-]{30,64}")
_BOT_NAME = re.compile(r"[A-Za-z0-9_]{1,64}")


def check_bot_token(token: str) -> str:
    """Telegram's ``getMe`` for a bot token being saved (its one call, on Save): the bot's @name. Raises
    ``ChannelSecretRejected`` when Telegram refuses the token; any other failure leaves it unchecked."""
    from row_bot.channels.base import ChannelSecretRejected
    from row_bot.providers.transports.cancellable_http import cancellable_http_client

    # The token is in the path, as Telegram's Bot API has it: never logged, and no error here carries the URL.
    with cancellable_http_client(timeout=15, follow_redirects=False) as http:
        response = http.get(f"{TELEGRAM_API}/bot{token}/getMe")
    answer = response.json()
    if not isinstance(answer, dict):
        raise ValueError("getMe answered without an object")
    if answer.get("ok") is not True:
        if response.status_code in (401, 404):
            raise ChannelSecretRejected(
                "Telegram didn't accept this bot token. In @BotFather send /mybots, choose your bot, then API Token, "
                "and copy it again."
            )
        raise ValueError("getMe failed")
    result = answer.get("result")
    name = str(result.get("username") or "") if isinstance(result, dict) else ""
    return f"@{name}" if _BOT_NAME.fullmatch(name) else ""


def _get_allowed_user_id() -> int | None:
    """Return the authorised Telegram user ID, or None if not set."""
    raw = get_channel_secret("telegram", "TELEGRAM_USER_ID")
    if raw.strip().isdigit():
        return int(raw.strip())
    return None


def _owner_id() -> int | None:
    """The person's own Telegram account, where Row-Bot's own messages go: the user ID set in Settings, else the
    first account paired from Telegram (a private chat's ID is its user's)."""
    allowed = _get_allowed_user_id()
    if allowed is not None:
        return allowed
    paired = ch_auth.get_approved_users("telegram")
    return int(paired[0]) if paired and paired[0].isdigit() else None


def is_configured() -> bool:
    """Return True once the bot token is set: the person pairs from Telegram (or sets their user ID)."""
    return bool(_get_bot_token())


def is_running() -> bool:
    """Return True if the polling loop is currently active."""
    return _running


# ──────────────────────────────────────────────────────────────────────
# Access control
# ──────────────────────────────────────────────────────────────────────
def _is_authorised(update: Update) -> bool:
    """Check whether the sender is the person: the user ID set in Settings, or an account they paired."""
    user_id = update.effective_user.id if update.effective_user else None
    if user_id is None:
        return False
    return user_id == _get_allowed_user_id() or ch_auth.is_user_approved("telegram", str(user_id))


async def _pair_or_refuse(update: Update) -> None:
    """A message from someone not approved: in a private chat a pairing code from Settings approves them;
    anything else is refused. A group never pairs (everyone there would see the code)."""
    message = update.message
    if message is None:
        return
    text = (message.text or "").strip()
    private = getattr(update.effective_chat, "type", "") == "private"
    if private and text and ch_auth.verify_pairing_code("telegram", str(update.effective_user.id), text):
        await message.reply_text(f"✅ Paired. You can now chat with {APP_DISPLAY_NAME}.")
        return
    await message.reply_text(
        f"🔒 Not authorised. Get a pairing code in {APP_DISPLAY_NAME} › Settings › Apps › Telegram and send it "
        "here." if private else "🔒 Not authorised."
    )


# ──────────────────────────────────────────────────────────────────────
# Thread management
# ──────────────────────────────────────────────────────────────────────
def _is_group_chat(chat_id: int | str) -> bool:
    """A Telegram group or channel (a negative chat id) is shared with its members."""
    try:
        return int(chat_id) < 0
    except (TypeError, ValueError):
        return True


def _get_or_create_thread(chat_id: int) -> dict:
    """Get or create a LangGraph thread for a Telegram chat."""
    prefix = f"tg_{chat_id}"

    existing = _list_threads()
    for tid, name, _, _, *rest in existing:
        if tid == prefix or tid.startswith(prefix + "_"):
            _save_thread_meta(tid, name, allow_recreate=True)  # bump updated_at
            try:
                from row_bot.tasks import record_thread_channel_ref

                record_thread_channel_ref(
                    tid,
                    channel="telegram",
                    target=chat_id,
                    external_conversation_id=str(chat_id),
                    shared=_is_group_chat(chat_id),
                )
            except Exception:
                log.debug("Telegram thread channel ref skipped", exc_info=True)
            mo = rest[0] if rest else ""
            cfg = {"configurable": {"thread_id": tid}}
            if mo:
                cfg["configurable"]["model_override"] = mo
            return cfg

    import uuid
    suffix = uuid.uuid4().hex[:6]
    thread_id = f"tg_{chat_id}_{suffix}"
    name = f"✈️ Telegram – {chat_id}"
    _save_thread_meta(
        thread_id,
        name,
        seed_default_skills=True,
        allow_recreate=True,
    )
    try:
        from row_bot.tasks import record_thread_channel_ref

        record_thread_channel_ref(
            thread_id,
            channel="telegram",
            target=chat_id,
            external_conversation_id=str(chat_id),
            shared=_is_group_chat(chat_id),
        )
    except Exception:
        log.debug("Telegram thread channel ref skipped", exc_info=True)
    return {"configurable": {"thread_id": thread_id}}


def _new_thread(chat_id: int, earlier: str = "") -> dict:
    """Force-create a brand-new thread for the given chat; it stays in *earlier*'s project (5.6 P7)."""
    import uuid
    suffix = uuid.uuid4().hex[:6]
    thread_id = f"tg_{chat_id}_{suffix}"
    name = f"✈️ Telegram – {chat_id} ({suffix})"
    _save_thread_meta(
        thread_id,
        name,
        seed_default_skills=True,
        allow_recreate=True,
    )
    try:
        from row_bot.tasks import record_thread_channel_ref

        record_thread_channel_ref(
            thread_id,
            channel="telegram",
            target=chat_id,
            external_conversation_id=str(chat_id),
            shared=_is_group_chat(chat_id),
        )
    except Exception:
        log.debug("Telegram thread channel ref skipped", exc_info=True)
    if earlier:
        from row_bot.channels.conversations import keep_project

        keep_project(earlier, thread_id)
    return {"configurable": {"thread_id": thread_id}}


def _earlier_thread(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> str:
    """The chat's conversation before ``/new``, if it has one (never starts one)."""
    config = context.chat_data.get("thread_config") or {}
    thread_id = str((config.get("configurable") or {}).get("thread_id") or "")
    if thread_id:
        return thread_id
    prefix = f"tg_{chat_id}"
    return next((tid for tid, *_rest in _list_threads() if tid == prefix or tid.startswith(prefix + "_")), "")


# ──────────────────────────────────────────────────────────────────────
# Agent invocation (synchronous — runs in executor)
# ──────────────────────────────────────────────────────────────────────
def _refresh_thread_model_override(config: dict | None) -> dict:
    """Refresh a cached Telegram config's model override from thread metadata."""
    if not isinstance(config, dict):
        return {"configurable": {}}
    configurable = dict(config.get("configurable") or {})
    thread_id = str(configurable.get("thread_id") or "").strip()
    if not thread_id:
        return config
    try:
        from row_bot.threads import _get_thread_model_override

        model_override = _get_thread_model_override(thread_id)
    except Exception:
        log.debug("Could not refresh Telegram model override for %s", thread_id, exc_info=True)
        return config
    if model_override:
        configurable["model_override"] = model_override
    else:
        configurable.pop("model_override", None)
    return {**config, "configurable": configurable}




def build_channel_runtime_config(config: dict, purpose: str) -> dict:
    """Return a runtime config for Telegram message vs approval surfaces."""
    from row_bot.channels.runtime import level_for_config

    if purpose == "approval":
        runtime_surface = "approval"
        runtime_mode = "agent"
    else:
        runtime_surface = "channel"
        runtime_mode = "auto"
    return {
        **config,
        "configurable": {
            **(config.get("configurable") or {}),
            "runtime_surface": runtime_surface,
            "runtime_mode": runtime_mode,
            "channel_streaming": purpose != "approval",
            **level_for_config(config, purpose),
        },
    }


_SETTING_AUDIT_PREFIXES = (
    "Thread model override changed to:",
    "Thread model override cleared;",
    "Global default model changed to:",
    "Active model changed to:",
    "Thread model change cancelled.",
    "Default model change cancelled.",
    "Model change cancelled.",
    "Model scope is ambiguous",
)


def _setting_tool_audit_line(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    if str(payload.get("raw_name") or "").strip() != "row_bot_update_setting":
        return ""
    text = str(payload.get("content") or "").strip()
    if not text:
        return ""
    if any(text.startswith(prefix) for prefix in _SETTING_AUDIT_PREFIXES):
        return text
    return ""


def _assemble_telegram_agent_answer(model_text: str, tool_reports: list[str], setting_audits: list[str], *,
                                    paused: bool = False) -> str:
    from row_bot.channels.agent_output import assemble_agent_answer

    deduped_audits = list(dict.fromkeys(report for report in setting_audits if str(report).strip()))
    if deduped_audits:
        audit_text = "\n".join(deduped_audits)
        if str(model_text or "").strip():
            answer = assemble_agent_answer(model_text, tool_reports, paused=paused)
            if audit_text not in answer:
                return f"{answer.rstrip()}\n\n{audit_text}"
            return answer
        return audit_text
    return assemble_agent_answer(model_text, tool_reports, paused=paused)


def _run_agent_sync(user_text: str, config: dict,
                    event_queue=None) -> tuple[str, dict | None, list[bytes], list[str]]:
    """Run the agent synchronously, collecting the full response.

    Returns (answer_text, interrupt_data_or_None, captured_images, captured_video_paths).
    If *event_queue* is provided, also pushes (event_type, payload) tuples
    for live streaming.  Pushes ``None`` sentinel when done.
    """
    # Ensure recursion limit matches the web UI (default is too low)
    agent_mod = _agent_mod()
    config = build_channel_runtime_config(config, "message")
    from row_bot.channels.media_capture import forget_earlier_media

    forget_earlier_media(config)  # Only what this turn makes goes out with its reply (R17).
    from row_bot.channels import runtime as orchestration_runtime

    user_text = orchestration_runtime.inbound(user_text)  # Pasted keys kept out (V17b).
    config = orchestration_runtime.prepare_channel_turn_config(config, user_text)

    tool_registry = _tool_registry()
    enabled = [t.name for t in tool_registry.get_enabled_tools()]
    full_answer: list[str] = []
    tool_reports: list[str] = []
    setting_audits: list[str] = []
    interrupt_data: dict | None = None
    used_vision = False
    used_image_gen = False
    used_video_gen = False

    for event_type, payload in agent_mod.stream_agent(user_text, enabled, config):
        if event_type == "token":
            full_answer.append(payload)
        elif event_type == "tool_call":
            break_before_tool(full_answer)
            tool_reports.append(f"🔧 Using {payload}…")
        elif event_type == "tool_done":
            name = payload['name'] if isinstance(payload, dict) else payload
            raw_name = payload.get('raw_name', '') if isinstance(payload, dict) else ''
            audit_line = _setting_tool_audit_line(payload)
            if audit_line:
                setting_audits.append(audit_line)
            tool_reports.append(f"✅ {name} done")
            if name in ("analyze_image", "👁️ Vision"):
                used_vision = True
            if raw_name in ("generate_image", "edit_image"):
                used_image_gen = True
            if raw_name in ("generate_video", "animate_image"):
                used_video_gen = True
        elif event_type == "interrupt":
            interrupt_data = payload
        elif event_type == "reasoning_fallback":
            setting_audits.append(str((payload or {}).get("message") or "Provider default reasoning was used."))
        elif event_type == "provider_refusal":
            take_back_if_withdrawn(full_answer, payload)
        elif event_type == "error":
            full_answer.append(f"⚠️ Error: {payload}")
        elif event_type == "done":
            if payload and not full_answer:
                full_answer.append(payload)
        if event_queue is not None:
            event_queue.put((event_type, payload))

    from row_bot.channels.media_capture import note_left_out

    note_left_out(config, full_answer, event_queue)

    answer = _assemble_telegram_agent_answer("".join(full_answer), tool_reports, setting_audits,
                                             paused=interrupt_data is not None)

    if event_queue is not None:
        event_queue.put(None)  # sentinel

    captured_images: list[bytes] = []
    captured_video_paths: list[str] = []
    if used_vision:
        img = _grab_vision_capture(config)
        if img:
            captured_images.append(img)
    if used_image_gen:
        captured_images.extend(_grab_generated_images(config))
    if used_video_gen:
        captured_video_paths.extend(_grab_generated_videos(config))
    return answer or ("" if interrupt_data else "_(No response)_"), interrupt_data, captured_images, captured_video_paths


def _resume_agent_sync(
    config: dict,
    approved: bool,
    *,
    interrupt_ids: list[str] | None = None,
    resume_values: dict | None = None,
    event_queue=None,
) -> tuple[str, dict | None, list[bytes], list[str]]:
    """Resume a paused agent after interrupt approval/denial."""
    agent_mod = _agent_mod()
    config = build_channel_runtime_config(config, "approval")
    from row_bot.channels.media_capture import forget_earlier_media

    forget_earlier_media(config)  # Only what this turn makes goes out with its reply (R17).
    tool_registry = _tool_registry()
    enabled = [t.name for t in tool_registry.get_enabled_tools()]
    full_answer: list[str] = []
    tool_reports: list[str] = []
    setting_audits: list[str] = []
    interrupt_data: dict | None = None
    used_vision = False
    used_image_gen = False
    used_video_gen = False

    for event_type, payload in agent_mod.resume_stream_agent(
        enabled, config, approved, interrupt_ids=interrupt_ids,
        **({"resume_values": resume_values} if resume_values else {}),
    ):
        if event_type == "token":
            full_answer.append(payload)
        elif event_type == "tool_call":
            break_before_tool(full_answer)
            tool_reports.append(f"🔧 Using {payload}…")
        elif event_type == "tool_done":
            name = payload['name'] if isinstance(payload, dict) else payload
            raw_name = payload.get('raw_name', '') if isinstance(payload, dict) else ''
            tool_reports.append(f"✅ {name} done")
            if name in ("analyze_image", "👁️ Vision"):
                used_vision = True
            if raw_name in ("generate_image", "edit_image"):
                used_image_gen = True
            if raw_name in ("generate_video", "animate_image"):
                used_video_gen = True
            audit_line = _setting_tool_audit_line(payload)
            if audit_line:
                setting_audits.append(audit_line)
        elif event_type == "interrupt":
            interrupt_data = payload
        elif event_type == "reasoning_fallback":
            setting_audits.append(str((payload or {}).get("message") or "Provider default reasoning was used."))
        elif event_type == "provider_refusal":
            take_back_if_withdrawn(full_answer, payload)
        elif event_type == "error":
            full_answer.append(f"⚠️ Error: {payload}")
        elif event_type == "done":
            if payload and not full_answer:
                full_answer.append(payload)
        if event_queue is not None:
            event_queue.put((event_type, payload))

    from row_bot.channels.media_capture import note_left_out

    note_left_out(config, full_answer, event_queue)

    answer = _assemble_telegram_agent_answer("".join(full_answer), tool_reports, setting_audits,
                                             paused=interrupt_data is not None)

    if event_queue is not None:
        event_queue.put(None)

    captured_images: list[bytes] = []
    captured_video_paths: list[str] = []
    if used_vision:
        img = _grab_vision_capture(config)
        if img:
            captured_images.append(img)
    if used_image_gen:
        captured_images.extend(_grab_generated_images(config))
    if used_video_gen:
        captured_video_paths.extend(_grab_generated_videos(config))
    return answer or ("" if interrupt_data else "_(No response)_"), interrupt_data, captured_images, captured_video_paths


# ──────────────────────────────────────────────────────────────────────
# Message splitting
# ──────────────────────────────────────────────────────────────────────
def _telegram_text_units(text: str) -> int:
    """Return Telegram-relevant UTF-16 code units for *text*."""
    return len(str(text or "").encode("utf-16-le")) // 2


def _prefix_units_index(text: str, max_units: int) -> int:
    units = 0
    for index, char in enumerate(text):
        units += 2 if ord(char) > 0xFFFF else 1
        if units > max_units:
            return index
    return len(text)


def _split_message(text: str, max_len: int = MAX_TG_MESSAGE_LEN) -> list[str]:
    """Split long text at paragraph or line boundaries using UTF-16 units."""
    text = str(text or "")
    if _telegram_text_units(text) <= max_len:
        return [text] if text else []

    chunks: list[str] = []
    remaining = text

    while remaining:
        if _telegram_text_units(remaining) <= max_len:
            chunks.append(remaining)
            break

        hard_limit = max(1, _prefix_units_index(remaining, max_len))
        break_at = hard_limit
        para = remaining.rfind("\n\n", 0, hard_limit)
        if para > hard_limit // 2:
            break_at = para + 2
        else:
            line = remaining.rfind("\n", 0, hard_limit)
            if line > hard_limit // 2:
                break_at = line + 1
            else:
                space = remaining.rfind(" ", 0, hard_limit)
                if space > hard_limit // 2:
                    break_at = space + 1

        chunks.append(remaining[:break_at])
        remaining = remaining[break_at:].lstrip()

    return chunks


def _telegram_draft_id(seed: Any | None) -> int:
    """Return a deterministic non-zero Telegram draft id for one stream turn."""
    if seed is not None:
        try:
            value = abs(int(seed)) % 2_147_483_647
            return value or 1
        except Exception:
            pass
    text = str(seed or "telegram-stream")
    digest = hashlib.blake2s(
        text.encode("utf-8", errors="replace"),
        digest_size=4,
    ).digest()
    value = int.from_bytes(digest, "big") % 2_147_483_647
    return value or 1


def _telegram_suffix_units(text: str, max_units: int) -> str:
    """Return the longest suffix of *text* that fits within *max_units*."""
    if max_units <= 0:
        return ""
    value = str(text or "")
    units = 0
    for index in range(len(value) - 1, -1, -1):
        char = value[index]
        units += 2 if ord(char) > 0xFFFF else 1
        if units > max_units:
            return value[index + 1:]
    return value


def _telegram_overflow_preview_text(
    text: str,
    *,
    cursor: str = "...",
    max_units: int = MAX_TG_MESSAGE_LEN,
) -> str:
    note = "Streaming preview; final answer will be sent in parts.\n\n...\n"
    budget = max_units - _telegram_text_units(note) - _telegram_text_units(cursor)
    tail = _telegram_suffix_units(str(text or ""), budget).lstrip()
    candidate = f"{note}{tail}{cursor}"
    while _telegram_text_units(candidate) > max_units and tail:
        tail = tail[1:]
        candidate = f"{note}{tail.lstrip()}{cursor}"
    return candidate


def _is_message_not_modified(exc: Exception) -> bool:
    return "message is not modified" in str(exc).lower()


def _retry_after_from_exception(exc: Exception) -> float | None:
    for name in ("retry_after", "retry_after_seconds"):
        value = getattr(exc, name, None)
        if value is not None:
            try:
                return float(value)
            except Exception:
                pass
    return None


class TelegramStreamTransport:
    """Telegram transport for the shared channel streaming engine."""

    def __init__(
        self,
        chat,
        *,
        transport_mode: str = "auto",
        message_thread_id: int | None = None,
        draft_id: Any | None = None,
        cursor: str = "...",
    ) -> None:
        self.chat = chat
        self.requested_mode = str(transport_mode or "auto").lower()
        self.message_thread_id = message_thread_id
        draft_seed = (
            draft_id
            if draft_id is not None
            else f"{getattr(chat, 'id', '')}:{message_thread_id or ''}"
        )
        self.draft_id = _telegram_draft_id(draft_seed)
        self.cursor = cursor
        self.transport_name = f"telegram:{self.requested_mode}"
        self._selected_mode = "edit"
        self.freeze_overflow_preview = True

    @property
    def final_delivery(self) -> str:
        return "send" if self._selected_mode == "draft" else "update"

    def split_text(self, text: str) -> list[str]:
        return _split_message(str(text or ""))

    def build_overflow_preview(self, text: str, *, cursor: str = "...") -> str:
        return _telegram_overflow_preview_text(text, cursor=cursor)

    async def send_typing(self) -> None:
        try:
            await self.chat.send_action("typing")
            return
        except AttributeError:
            pass
        await self.chat.send_chat_action(action="typing")

    @confirmed_channel_effect
    async def start(self, text: str):
        mode = self._select_mode()
        self._selected_mode = mode
        self.transport_name = f"telegram:{mode}"
        self.freeze_overflow_preview = mode != "draft"
        if mode == "draft":
            try:
                await self._send_draft(text)
                return {"mode": "draft"}
            except (AttributeError, NotImplementedError):
                log.info(
                    "Telegram draft streaming failed; falling back to edit",
                    exc_info=True,
                )
                self._selected_mode = "edit"
                self.transport_name = "telegram:edit"
                self.freeze_overflow_preview = True
        return await self._send_message(text)

    @confirmed_channel_effect
    async def update(self, handle, text: str, *, final: bool = False):
        if self._selected_mode == "draft":
            await self._send_draft(text)
            return handle
        html = _md_to_html(str(text or ""))
        try:
            result = await self._edit_message(handle, html, parse_mode="HTML")
        except Exception as exc:
            if _is_message_not_modified(exc):
                return handle
            retry_after = _retry_after_from_exception(exc)
            if retry_after is not None:
                raise ChannelRateLimitError(str(exc), retry_after=retry_after) from exc
            if not _is_parse_rejection(exc):
                raise ChannelDeliveryUncertain("Telegram edit outcome unconfirmed") from exc
            try:
                result = await self._edit_message(handle, str(text or ""))
            except Exception as plain_exc:
                if _is_message_not_modified(plain_exc):
                    return handle
                retry_after = _retry_after_from_exception(plain_exc)
                if retry_after is not None:
                    raise ChannelRateLimitError(
                        str(plain_exc),
                        retry_after=retry_after,
                    ) from plain_exc
                raise
        if not final:
            try:
                await self.send_typing()
            except Exception:
                pass
        return result or handle

    @confirmed_channel_effect
    async def send_final(self, text: str) -> list[Any]:
        refs: list[Any] = []
        for chunk in self.split_text(str(text or "")):
            try:
                sent = await self._send_message_with_retry(chunk)
            except Exception as exc:
                if refs:
                    raise ChannelDeliveryUncertain("Telegram multipart delivery incomplete") from exc
                raise
            refs.append(getattr(sent, "message_id", sent))
        return refs

    async def cleanup_preview(self, handle) -> None:
        if self._selected_mode == "draft":
            return
        try:
            await handle.delete()
        except Exception:
            pass

    def _select_mode(self) -> str:
        if self.requested_mode == "off":
            return "off"
        if self.requested_mode in {"draft", "auto"}:
            if self._is_private_chat() and self._draft_method() is not None:
                return "draft"
            if self.requested_mode == "draft":
                log.info("Telegram draft streaming unavailable; falling back to edit")
        return "edit"

    def _is_private_chat(self) -> bool:
        chat_type = str(getattr(self.chat, "type", "") or "").lower()
        return chat_type == "private" or bool(getattr(self.chat, "is_private", False))

    def _draft_method(self):
        method = getattr(self.chat, "send_message_draft", None)
        if callable(method):
            return method
        bot = getattr(self.chat, "bot", None) or getattr(self.chat, "_bot", None)
        method = getattr(bot, "send_message_draft", None)
        return method if callable(method) else None

    async def _send_draft(self, text: str) -> Any:
        method = self._draft_method()
        if method is None:
            raise RuntimeError("Telegram draft streaming is unavailable")
        kwargs = self._thread_kwargs()
        value = str(text or "")
        try:
            params = inspect.signature(method).parameters
        except (TypeError, ValueError):
            params = {}
        if "draft_id" in params:
            if "chat_id" in params:
                return await method(
                    chat_id=getattr(self.chat, "id", None),
                    draft_id=self.draft_id,
                    text=value,
                    **kwargs,
                )
            return await method(self.draft_id, text=value, **kwargs)
        try:
            return await method(text=value, **kwargs)
        except TypeError:
            return await method(
                chat_id=getattr(self.chat, "id", None),
                text=value,
                **kwargs,
            )

    async def _send_message(self, text: str) -> Any:
        kwargs = self._thread_kwargs()
        html = _md_to_html(str(text or ""))
        try:
            return await self.chat.send_message(html, parse_mode="HTML", **kwargs)
        except Exception as exc:
            retry_after = _retry_after_from_exception(exc)
            if retry_after is not None:
                raise ChannelRateLimitError(str(exc), retry_after=retry_after) from exc
            if not _is_parse_rejection(exc):
                raise
            plain = re.sub(r"<[^>]+>", "", html).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            return await self.chat.send_message(plain, **kwargs)

    async def _send_message_with_retry(self, text: str) -> Any:
        attempts = 2
        last_error: Exception | None = None
        for attempt in range(attempts + 1):
            try:
                return await self._send_message(text)
            except ChannelRateLimitError as exc:
                last_error = exc
                if attempt >= attempts:
                    raise
                delay = max(
                    0.0,
                    float(
                        getattr(exc, "retry_after", 0.0)
                        or (0.25 * (2 ** attempt))
                    ),
                )
                await asyncio.sleep(delay)
        if last_error is not None:
            raise last_error
        return await self._send_message(text)

    async def _edit_message(self, handle, text: str, **kwargs) -> Any:
        return await handle.edit_text(text, **kwargs)

    def _thread_kwargs(self) -> dict[str, Any]:
        if self.message_thread_id:
            return {"message_thread_id": self.message_thread_id}
        return {}


# ──────────────────────────────────────────────────────────────────────
# Markdown → Telegram HTML converter
# ──────────────────────────────────────────────────────────────────────
# Code, kept as it is, or a named link [text](url) to an http or https address, which may hold balanced brackets
# (…/ISBN_(identifier)).
_LINK = re.compile(r"(<pre>[\s\S]*?</pre>|<code>[\s\S]*?</code>)|"
                   r"\[([^\]\n]+)\]\((https?://[^\s()]+(?:\([^\s()]*\)[^\s()]*)*)\)",
                   re.IGNORECASE)


def _md_to_html(text: str) -> str:
    """Convert common markdown to Telegram-compatible HTML.

    Handles: **bold**, *italic*, `code`, ```code blocks```, [text](https://…)
    links (http and https only; any other scheme stays as written),
    # headings → bold, and escapes <>&.
    """
    # Escape HTML entities first
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # Fenced code blocks (``` ... ```)
    text = re.sub(r"```(?:\w*\n)?([\s\S]*?)```", r"<pre>\1</pre>", text)
    # Inline code (`...`)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    # Named links outside code, set aside so bold and italic never reach their address.
    links: list[str] = []

    def _link(match: re.Match) -> str:
        if match.group(1):
            return match.group(1)
        href = match.group(3).replace('"', "&quot;")
        links.append(f'<a href="{href}">{match.group(2)}</a>')
        return f"\x00LINK{len(links) - 1}\x00"

    text = _LINK.sub(_link, text)
    # Bold (**...**)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
    # Italic (*...*) — but not inside <b> tags
    text = re.sub(r"(?<!\w)\*([^*]+?)\*(?!\w)", r"<i>\1</i>", text)
    # Headings (# ... at start of line) → bold
    text = re.sub(r"^#{1,6}\s+(.+)$", r"<b>\1</b>", text, flags=re.MULTILINE)
    for index, link in enumerate(links):
        text = text.replace(f"\x00LINK{index}\x00", link)
    return text


def _escape_html(text: str) -> str:
    """Escape only the characters required by Telegram HTML."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ──────────────────────────────────────────────────────────────────────
# Interrupt formatting
# ──────────────────────────────────────────────────────────────────────
def _format_interrupt(data) -> str:
    """All a waiting request says (single dict or list of dicts), as HTML."""
    from row_bot.channels.approval import asked_words

    return _approval_html(asked_words(data).text)


def _approval_html(text: str) -> str:
    """An approval's words as Telegram HTML: unchanged, with the line that says what asks in bold."""
    return re.sub(r"^(⚠️|⏸️) (.+ needs your approval:|Approval Required)$", r"\1 <b>\2</b>", _escape_html(text),
                  flags=re.MULTILINE)


async def _send_approval(send, words, keyboard: InlineKeyboardMarkup, deny: InlineKeyboardMarkup, *,
                         in_app: bool = False) -> tuple[Any, bool, Any]:
    """Send one approval, all of it, with its buttons under its last message only: that message, whether it may be
    approved there, and what was sent (``approval_messages``). ``send`` is the chat's own ``send_message``."""
    from row_bot.channels import approval as approval_helpers

    messages = approval_helpers.approval_messages(words.text, words.whole, limit=MAX_TG_MESSAGE_LEN - 16,
                                                  size=_telegram_text_units, in_app=in_app)

    async def one(text: str, **kwargs: Any) -> Any:
        try:
            return await send(text=_approval_html(text), parse_mode="HTML", **kwargs)
        except Exception as exc:
            if not _is_parse_rejection(exc):
                raise
            return await send(text=text, **kwargs)

    async def last(text: str, approve: bool) -> Any:
        return await one(text, reply_markup=keyboard if approve else deny)

    sent, approve = await approval_helpers.deliver_approval_async(messages, one, last)
    return sent, approve, messages


def _extract_interrupt_ids(data) -> list[str] | None:
    """Extract explicit interrupt IDs for identity-bound resume: those the answer goes to."""
    from row_bot.channels.approval import asked_now

    items = asked_now(data)
    ids = [item.get("__interrupt_id") for item in items
           if isinstance(item, dict) and item.get("__interrupt_id")]
    return ids or None


# ──────────────────────────────────────────────────────────────────────
# Telegram handlers
# ──────────────────────────────────────────────────────────────────────
async def _cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command."""
    if not _is_authorised(update):
        await _pair_or_refuse(update)
        return
    await _send_html(
        update.message,
        f"<b>{APP_DISPLAY_NAME}</b> is connected!\n\n"
        "Send me any message and I'll respond using your configured agent.\n\n"
        "Commands:\n"
        "/newthread — Start a fresh conversation\n"
        "/model — Switch model (cloud/local)\n"
        "/tools — List enabled tools\n"
        "/status — Check connection status\n"
        "/help — Show this message",
    )


async def _cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /help command."""
    if not _is_authorised(update):
        return
    await update.message.reply_text(ch_commands.cmd_help("telegram"))


async def _cmd_newthread(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /newthread — start a fresh conversation."""
    if not _is_authorised(update):
        return
    chat_id = update.effective_chat.id
    config = _new_thread(chat_id, _earlier_thread(chat_id, context))
    # Store the new thread config so subsequent messages use it
    context.chat_data["thread_config"] = config
    # Clear any pending interrupts
    with _pending_lock:
        _pending_interrupts.pop(chat_id, None)
    await update.message.reply_text("🆕 Started a new conversation thread.")


async def _cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /model — switch the model for this thread."""
    if not _is_authorised(update):
        return

    from row_bot.models import get_current_model, get_cloud_provider
    from row_bot.providers.selection import (
        ModelSelectionError,
        canonicalize_model_selection,
        list_model_choice_options,
    )
    from row_bot.threads import _set_thread_model_override

    args = (update.message.text or "").split(maxsplit=1)
    if len(args) < 2:
        # Show current model + your models
        config = context.chat_data.get("thread_config") or {}
        current_ov = (config.get("configurable") or {}).get("model_override", "")
        _def = get_current_model()
        if current_ov:
            _prov = get_cloud_provider(current_ov)
            _tag = "☁️" if _prov else "🖥️"
            current_display = f"{_tag} {current_ov}"
        else:
            _prov = get_cloud_provider(_def)
            _tag = "☁️" if _prov else "🖥️"
            current_display = f"{_tag} {_def} (default)"
        lines = [f"<b>Current model:</b> {_escape_html(current_display)}\n"]
        choices = list_model_choice_options(
            "channels",
            include_values=[get_current_model(), current_ov],
            include_inactive=True,
        )
        if choices:
            lines.append("<b>Your models:</b>")
            visible_choices = choices[:12]
            for choice in visible_choices:
                value = str(choice.get("value") or "")
                label = str(choice.get("label") or value)
                lines.append(f"• {_escape_html(label)} — <code>{_escape_html(value)}</code>")
            remaining = len(choices) - len(visible_choices)
            if remaining > 0:
                lines.append(f"...and {remaining} more in Row-Bot › Settings › Models.")
            lines.append("\nUsage: <code>/model model:provider:model-id</code>")
            lines.append("Reset to default: <code>/model default</code>")
        else:
            lines.append("No starred models yet. Star models in Row-Bot › Settings › Models.")
        await _send_html(update.message, "\n".join(lines))
        return

    model_id = args[1].strip()

    if model_id.lower() == "default":
        # Reset to global default
        config = context.chat_data.get("thread_config")
        if config:
            tid = (config.get("configurable") or {}).get("thread_id", "")
            config["configurable"]["model_override"] = ""
            _set_thread_model_override(tid, "")
            context.chat_data["thread_config"] = config
        await update.message.reply_text(f"✅ Switched to default: {get_current_model()}")
        return

    try:
        canonical = canonicalize_model_selection(model_id, "channels")
    except ModelSelectionError as exc:
        await update.message.reply_text(
            f"Unknown model choice: {model_id}\n{exc}\n"
            "Use /model to see available Quick Choices."
        )
        return

    # Set the model override
    config = context.chat_data.get("thread_config")
    if config is None:
        chat_id = update.effective_chat.id
        config = _get_or_create_thread(chat_id)
    tid = (config.get("configurable") or {}).get("thread_id", "")
    config["configurable"]["model_override"] = canonical.ref
    _set_thread_model_override(tid, canonical.ref)
    context.chat_data["thread_config"] = config

    await update.message.reply_text(f"Switched to {canonical.display_label or canonical.ref}")


async def _cmd_approval(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /approval for this Telegram conversation."""
    if not _is_authorised(update):
        return
    config = context.chat_data.get("thread_config")
    if config is None:
        chat_id = update.effective_chat.id
        config = _get_or_create_thread(chat_id)
        context.chat_data["thread_config"] = config
    thread_id = (config.get("configurable") or {}).get("thread_id", "")
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_approval("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


async def _cmd_reasoning(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /reasoning for this Telegram conversation."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_reasoning("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


async def _cmd_incognito(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /incognito for this Telegram conversation (N11)."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_incognito("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


async def _cmd_project(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /project for this Telegram conversation (5.6 P7)."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_project("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


def _thread_id_for_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> str:
    config = context.chat_data.get("thread_config")
    if config is None:
        chat_id = update.effective_chat.id
        config = _get_or_create_thread(chat_id)
        context.chat_data["thread_config"] = config
    return str((config.get("configurable") or {}).get("thread_id", ""))


async def _cmd_profiles(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /profiles for this Telegram conversation."""
    if not _is_authorised(update):
        return
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_profiles("telegram", arg)
    await update.message.reply_text(response)


async def _cmd_profile(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /profile for this Telegram conversation."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_profile("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


async def _cmd_agents(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /agents for this Telegram conversation."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    args = (update.message.text or "").split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_agents("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


async def _cmd_agent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /agent for this Telegram conversation."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    tool_registry = _tool_registry()
    enabled_tool_names = [tool.name for tool in tool_registry.get_enabled_tools()]
    response = ch_commands.cmd_agent(
        "telegram",
        update.message.text or "",
        thread_id=thread_id,
        enabled_tool_names=enabled_tool_names,
    )
    await update.message.reply_text(response)


async def _cmd_goal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /keepgoing (and /goal) for this Telegram conversation."""
    if not _is_authorised(update):
        return
    thread_id = _thread_id_for_command(update, context)
    text = update.message.text or ""
    goal_start = ch_runtime.prepare_channel_goal_start(text, thread_id)
    if goal_start is not None:
        chat_id = update.effective_chat.id
        config = {"configurable": {"thread_id": thread_id}}
        _goal_run_turn, _goal_send_text = _telegram_goal_callbacks(
            update.effective_chat,
            message_thread_id=_telegram_message_thread_id(update.message),
            draft_id_seed=getattr(update.message, "message_id", None),
        )

        await _send_telegram_safe_text(
            update.effective_chat,
            ch_runtime.format_goal_started_ack(goal_start),
            message_thread_id=_telegram_message_thread_id(update.message),
        )
        result = await ch_runtime.run_channel_goal_async(
            channel_name="telegram",
            thread_id=thread_id,
            config=config,
            first_prompt=goal_start.prompt,
            run_turn=_goal_run_turn,
            send_text=_goal_send_text,
        )
        if result.interrupt_data:
            await _send_interrupt_approval_card(
                update.effective_chat,
                chat_id,
                result.interrupt_data,
                config,
                message_thread_id=_telegram_message_thread_id(update.message),
            )
        return
    args = text.split(maxsplit=1)
    arg = args[1] if len(args) > 1 else ""
    response = ch_commands.cmd_goal("telegram", arg, thread_id=thread_id)
    await update.message.reply_text(response)


async def _cmd_tools(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /tools — list enabled tools."""
    if not _is_authorised(update):
        return
    tool_registry = _tool_registry()
    enabled = tool_registry.get_enabled_tools()
    if not enabled:
        await update.message.reply_text("No tools are currently enabled.")
        return
    lines = ["🔧 <b>Enabled tools:</b>\n"]
    for t in enabled:
        lines.append(f"• {_escape_html(t.name)}")
    await _send_html(update.message, "\n".join(lines))


async def _cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /status — show connection status."""
    if not _is_authorised(update):
        return
    tool_registry = _tool_registry()
    enabled_count = len(tool_registry.get_enabled_tools())
    await update.message.reply_text(
        f"✅ Row-Bot Telegram bot is running.\n"
        f"🔧 {enabled_count} tools enabled.\n"
        f"👤 Authorised user: {_owner_id()}"
    )


async def _cmd_stop(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /stop through the shared channel command path."""
    if not _is_authorised(update):
        return
    response = ch_commands.dispatch("telegram", "/stop")
    await update.message.reply_text(response or "Stop is not available in this context.")


def _skill_reply_markup(result, *, thread_id: str, action: str) -> InlineKeyboardMarkup | None:
    choices = list(getattr(result, "choices", ()) or ())
    if not choices:
        return None
    token = secrets.token_urlsafe(8)
    with _pending_lock:
        _pending_skill_choices[token] = {
            "thread_id": thread_id,
            "action": action,
            "choices": choices,
            "_ts": time.time(),
        }
    rows = []
    for index, choice in enumerate(choices[:10]):
        rows.append([
            InlineKeyboardButton(
                choice.display_name[:48],
                callback_data=f"skill_pick:{token}:{index}",
            )
        ])
    return InlineKeyboardMarkup(rows)


async def _reply_skill_result(message, result, *, thread_id: str, action: str) -> None:
    markup = _skill_reply_markup(result, thread_id=thread_id, action=action)
    if markup is not None:
        await message.reply_text(result.text, reply_markup=markup)
        return
    await message.reply_text(result.text)


async def _cmd_skill(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Smart Skills commands for the current Telegram thread."""
    if not _is_authorised(update):
        return
    chat_id = update.effective_chat.id
    config = context.chat_data.get("thread_config")
    if config is None:
        config = _get_or_create_thread(chat_id)
        context.chat_data["thread_config"] = config
    thread_id = (config.get("configurable") or {}).get("thread_id", "")
    text = update.message.text or ""
    result = ch_commands.cmd_skill_result(
        "telegram",
        text,
        thread_id=thread_id,
    )
    action = "disable" if ch_commands.command_token(text) == "/noskill" else "activate"
    await _reply_skill_result(update.message, result, thread_id=thread_id, action=action)


def _is_parse_rejection(error: Exception) -> bool:
    from telegram.error import BadRequest

    return isinstance(error, BadRequest) and any(
        marker in str(error).lower() for marker in (
            "can't parse entities", "can't find end tag", "unsupported start tag",
        )
    )


async def _send_html(target, text: str, **kwargs) -> None:
    """Send a message as HTML, falling back to plain text on parse errors."""
    for chunk in _split_message(text):
        try:
            await target.reply_text(chunk, parse_mode="HTML", **kwargs)
        except Exception as exc:
            if not _is_parse_rejection(exc):
                raise
            # Strip HTML tags and send as plain text.
            plain = re.sub(r"<[^>]+>", "", chunk).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            for plain_chunk in _split_message(plain):
                await target.reply_text(plain_chunk, **kwargs)


async def _send_html_msg(chat, text: str, **kwargs) -> None:
    """Send a message via chat.send_message as HTML with plain-text fallback."""
    for chunk in _split_message(text):
        try:
            await chat.send_message(chunk, parse_mode="HTML", **kwargs)
        except Exception as exc:
            if not _is_parse_rejection(exc):
                raise
            plain = re.sub(r"<[^>]+>", "", chunk).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            for plain_chunk in _split_message(plain):
                await chat.send_message(plain_chunk, **kwargs)




# ──────────────────────────────────────────────────────────────────────
# Reactions & shared response helpers
# ──────────────────────────────────────────────────────────────────────

async def _react(message, emoji: str) -> None:
    """Set an emoji reaction on *message*.  Fails silently."""
    try:
        await message.set_reaction(ReactionTypeEmoji(emoji))
    except Exception:
        log.debug("Could not set reaction %s: bot may lack permission", emoji)


async def _send_agent_response(
    chat, message, chat_id: int, config: dict,
    answer: str, interrupt_data: dict | None,
    captured_images: list[bytes],
    captured_video_paths: list[str] | None = None,
    message_thread_id: int | None = None,
) -> None:
    """Send agent output back to the user (shared by all handlers)."""
    # Send captured images (vision captures + generated images)
    for img_bytes in captured_images:
        try:
            import io
            await chat.send_photo(
                photo=io.BytesIO(img_bytes), caption="🖼️ Image"
            )
        except Exception as exc:
            log.warning("Failed to send image to Telegram: %s", exc)

    # Send captured videos
    for vpath in (captured_video_paths or []):
        try:
            await chat.send_document(
                document=open(vpath, "rb"), caption="🎬 Video",
                filename=os.path.basename(vpath),
            )
        except Exception as exc:
            log.warning("Failed to send video to Telegram: %s", exc)

    if interrupt_data:
        await _send_interrupt_approval_card(
            chat,
            chat_id,
            interrupt_data,
            config,
            message_thread_id=message_thread_id,
        )
    else:
        html = _md_to_html(answer)
        for chunk in _split_message(html):
            await _send_html_msg(chat, chunk)


def _surface_keyboards(thread_id: str) -> list[tuple[str, InlineKeyboardMarkup]]:
    """Each interface the latest reply drew, as its title and a button per action (G7): ``ui:<token>``."""
    from row_bot.channels import surface_buttons

    return [
        (f"<b>{_escape_html(offer.title)}</b>",
         InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=f"ui:{token}")]
                               for label, token in offer.buttons]))
        for offer in surface_buttons.offers("telegram", thread_id)
    ]


async def _send_surface_buttons(chat, thread_id: str, *, message_thread_id: int | None = None) -> None:
    """After a reply that drew an interface, the photos of the products it showed (an album, numbered as the
    words number them), then its buttons; nothing when it has neither."""
    from row_bot.channels import surface_buttons

    kwargs = {"message_thread_id": message_thread_id} if message_thread_id else {}
    for album in await asyncio.to_thread(surface_buttons.albums, thread_id):
        try:
            if len(album) == 1:
                await chat.send_photo(photo=album[0].data, caption=album[0].caption, **kwargs)
            else:
                await chat.send_media_group([InputMediaPhoto(media=photo.data, caption=photo.caption)
                                             for photo in album], **kwargs)
        except Exception:
            log.warning("A reply's product photos could not be sent to Telegram", exc_info=True)
    for text, keyboard in _surface_keyboards(thread_id):
        try:
            await chat.send_message(text, parse_mode="HTML", reply_markup=keyboard, **kwargs)
        except Exception:
            log.warning("An interface's buttons could not be sent to Telegram", exc_info=True)


async def _handle_surface_button(update: Update, context: ContextTypes.DEFAULT_TYPE, query, data: str) -> None:
    """A tap on an interface's button (G7): the person's press, answered in this chat's conversation."""
    from row_bot.channels import surface_buttons

    chat = update.effective_chat
    chat_id = chat.id
    message_thread_id = getattr(query.message, "message_thread_id", None)
    kwargs = {"message_thread_id": message_thread_id} if message_thread_id else {}
    if chat_id in _pending_interrupts:
        await chat.send_message("⏸️ Answer the waiting approval or question first.", **kwargs)
        return
    config = _refresh_thread_model_override(_current_thread_config(chat_id, context))
    thread_id = (config.get("configurable") or {}).get("thread_id", "")
    try:
        press = surface_buttons.take(data.removeprefix("ui:"), channel="telegram", thread_id=thread_id)
    except surface_buttons.Refused as refused:
        await chat.send_message(str(refused), **kwargs)
        return
    with surface_buttons.answering(thread_id) as free:
        if not free:
            await chat.send_message("Row-Bot is still answering your last press.", **kwargs)
            return
        await _send_html_msg(chat, f"👉 <b>{_escape_html(press.label)}</b>", **kwargs)
        await chat.send_action("typing")
        turn_config = surface_buttons.press_config(config, press)
        try:
            answer, interrupt_data, images, videos, delivery = await _stream_agent_turn_to_telegram(
                chat, press.model_text, turn_config, message_thread_id=message_thread_id,
                draft_id_seed=getattr(query.message, "message_id", None),
            )
        except Exception as exc:
            log.error("Agent error for an interface press in chat %s: %s", chat_id, exc)
            await chat.send_message(f"⚠️ Error: {exc}", **kwargs)
            return
        if ch_runtime.channel_turn_is_suspended(answer):
            return
        shown = "" if delivery.delivered or delivery.uncertain else answer
        await _send_agent_response(chat, query.message, chat_id, config, shown, interrupt_data, images, videos,
                                   message_thread_id=message_thread_id)
        if not interrupt_data:
            await _send_surface_buttons(chat, thread_id, message_thread_id=message_thread_id)


def _cfg_float(channel_config: dict, key: str, default: float) -> float:
    try:
        return float(channel_config.get(key, default))
    except Exception:
        return default


def _cfg_int(channel_config: dict, key: str, default: int) -> int:
    try:
        return int(channel_config.get(key, default))
    except Exception:
        return default


def _telegram_stream_config() -> ChannelStreamConfig:
    try:
        from row_bot.channels import config as channel_config_store

        channel_config = channel_config_store.get_all("telegram")
    except Exception:
        channel_config = {}
    enabled = bool(channel_config.get("streaming.enabled", True))
    return ChannelStreamConfig(
        channel="telegram",
        transport_mode=str(channel_config.get("streaming.transport", "auto") if enabled else "off"),
        update_interval_s=_cfg_float(channel_config, "streaming.update_interval_s", 0.8),
        max_stale_interval_s=_cfg_float(channel_config, "streaming.max_stale_interval_s", 3.0),
        min_update_chars=_cfg_int(channel_config, "streaming.min_update_chars", 24),
        typing_interval_s=_cfg_float(channel_config, "streaming.typing_interval_s", 4.0),
        cursor=str(channel_config.get("streaming.cursor", "...")),
        max_message_units=MAX_TG_MESSAGE_LEN,
        fresh_final_after_s=_cfg_float(channel_config, "streaming.fresh_final_after_s", 60.0),
        sparse_progress=bool(channel_config.get("streaming.sparse_progress", True)),
    )


def _telegram_message_thread_id(message) -> int | None:
    value = getattr(message, "message_thread_id", None)
    try:
        return int(value) if value else None
    except Exception:
        return None


async def _stream_agent_turn_to_telegram(
    chat,
    user_text: str,
    config: dict,
    *,
    message_thread_id: int | None = None,
    draft_id_seed: Any | None = None,
) -> tuple[str, dict | None, list[bytes], list[str], ChannelDeliveryResult]:
    stream_config = _telegram_stream_config()
    transport = TelegramStreamTransport(
        chat,
        transport_mode=stream_config.transport_mode,
        message_thread_id=message_thread_id,
        draft_id=draft_id_seed,
        cursor=stream_config.cursor,
    )
    consumer = ChannelStreamConsumer(transport, stream_config)
    result, delivery = await consume_channel_producer(
        consumer, lambda sink: _run_agent_sync(user_text, config, sink),
    )
    answer, interrupt_data, captured_images, captured_video_paths = result
    ch_runtime.persist_channel_assistant_message(
        config, answer or delivery.final_text, channel_name="telegram", delivery=delivery,
    )
    return answer, interrupt_data, captured_images, captured_video_paths, delivery


async def _stream_agent_resume_to_telegram(
    chat,
    config: dict,
    approved: bool,
    *,
    interrupt_ids: list[str] | None = None,
    resume_values: dict | None = None,
    message_thread_id: int | None = None,
    draft_id_seed: Any | None = None,
) -> tuple[str, dict | None, list[bytes], list[str], ChannelDeliveryResult]:
    stream_config = _telegram_stream_config()
    transport = TelegramStreamTransport(
        chat,
        transport_mode=stream_config.transport_mode,
        message_thread_id=message_thread_id,
        draft_id=draft_id_seed,
        cursor=stream_config.cursor,
    )
    consumer = ChannelStreamConsumer(transport, stream_config)
    result, delivery = await consume_channel_producer(
        consumer, lambda sink: _resume_agent_sync(
            config, approved, interrupt_ids=interrupt_ids, event_queue=sink,
            **({"resume_values": resume_values} if resume_values else {}),
        ),
    )
    answer, interrupt_data, captured_images, captured_video_paths = result
    ch_runtime.persist_channel_assistant_message(
        config, answer or delivery.final_text, channel_name="telegram", delivery=delivery,
    )
    return answer, interrupt_data, captured_images, captured_video_paths, delivery


async def _send_telegram_safe_text(
    chat,
    message: str,
    *,
    message_thread_id: int | None = None,
) -> None:
    kwargs = {"message_thread_id": message_thread_id} if message_thread_id else {}
    await _send_html_msg(chat, _md_to_html(str(message or "")), **kwargs)


async def _send_telegram_media(
    chat,
    captured_images: list[bytes],
    captured_video_paths: list[str] | None = None,
) -> None:
    for img_bytes in captured_images:
        try:
            import io
            await chat.send_photo(photo=io.BytesIO(img_bytes), caption="🖼️ Image")
        except Exception as exc:
            log.warning("Failed to send image to Telegram: %s", exc)
    for vpath in (captured_video_paths or []):
        try:
            await chat.send_document(
                document=open(vpath, "rb"),
                caption="🎬 Video",
                filename=os.path.basename(vpath),
            )
        except Exception as exc:
            log.warning("Failed to send video to Telegram: %s", exc)


def _question_html(item: dict, step: int) -> str:
    """One question of Row-Bot's card (N4) as Telegram HTML: the header, the question and what each option means."""
    questions = item["questions"]
    question = questions[step]
    count = f" ({step + 1} of {len(questions)})" if len(questions) > 1 else ""
    lines = [f"❓ <b>Row-Bot has a question</b>{count} · {_escape_html(question['header'])}",
             f"<b>{_escape_html(question['question'])}</b>"]
    for option in question["options"]:
        if option["description"]:
            lines.append(f"• {_escape_html(option['label'])}: {_escape_html(option['description'])}")
    lines.append("")
    lines.append("<i>Tap the ones you want, then Done, or reply with your own answer.</i>" if question["multi_select"]
                 else "<i>Tap one, or reply with your own answer.</i>")
    return "\n".join(lines)


def _question_keyboard(item: dict, progress: dict) -> InlineKeyboardMarkup:
    """A button per option (toggles for several), then Done and Skip on one row: ``q:<token>:<step>:<choice>``."""
    from row_bot.channels import approval as approval_helpers

    prefix = f"q:{progress['token']}:{progress['step']}:"
    buttons = [InlineKeyboardButton(label, callback_data=f"{prefix}{choice}")
               for label, choice in approval_helpers.question_buttons(item, progress)]
    options = [[button] for button in buttons if button.callback_data[len(prefix):].isdigit()]
    return InlineKeyboardMarkup([*options, buttons[len(options):]])


def _start_question(pending: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Begin a waiting question on its pending entry: the first step's text and buttons."""
    from row_bot.channels import approval as approval_helpers

    item = approval_helpers.question_of(pending["data"])
    progress = approval_helpers.start_question(pending)
    return _question_html(item, progress["step"]), _question_keyboard(item, progress)


def _interrupt_approval_keyboard(approve: bool = True) -> InlineKeyboardMarkup:
    """Approve and Deny, or Deny alone under a request that isn't shown whole."""
    deny = InlineKeyboardButton("❌ Deny", callback_data="interrupt_deny")
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Approve", callback_data="interrupt_approve"), deny] if approve else [deny]
    ])


async def _send_interrupt_approval_card(
    chat,
    chat_id: int,
    interrupt_data: Any,
    config: dict,
    *,
    message_thread_id: int | None = None,
) -> None:
    pending = {"data": interrupt_data, "config": config, "_ts": time.time()}
    from row_bot.channels import approval as approval_helpers

    if approval_helpers.question_of(interrupt_data) is not None:
        # Row-Bot's question (N4): a button per option, answered by tap or by reply.
        text, keyboard = _start_question(pending)
        with _pending_lock:
            _pending_interrupts[chat_id] = pending
        kwargs = {"message_thread_id": message_thread_id} if message_thread_id else {}
        await _send_html_msg(chat, text, reply_markup=keyboard, **kwargs)
        return
    # An approval waits from the start, so nothing else is asked meanwhile, but only its last message answers it.
    pending["sending"] = True
    with _pending_lock:
        _pending_interrupts[chat_id] = pending

    async def send(**kwargs: Any) -> Any:
        return await chat.send_message(kwargs.pop("text"), **kwargs,
                                       **({"message_thread_id": message_thread_id} if message_thread_id else {}))

    try:
        sent, approve, messages = await _send_approval(
            send, approval_helpers.asked_words(interrupt_data), _interrupt_approval_keyboard(),
            _interrupt_approval_keyboard(approve=False))
        pending.update(message_id=getattr(sent, "message_id", None), approve=approve, refusal=messages.refusal)
    except Exception:
        # Nothing got through. The turn still waits: the person's next message is answered with a card to deny it.
        pending.update(approve=False, unsent=True,
                       refusal=f"{approval_helpers.NOT_ALL_SENT} {approval_helpers.ASK_IN_APP}")
        log.error("An approval request couldn't be sent to Telegram", exc_info=True)
    finally:
        pending.pop("sending", None)


def _telegram_goal_callbacks(
    chat,
    *,
    message_thread_id: int | None = None,
    draft_id_seed: Any | None = None,
):
    state: dict[str, ChannelDeliveryResult | None] = {"delivery": None}
    turn_state: dict[str, int] = {"index": 0}

    async def _goal_run_turn(prompt: str, cfg: dict):
        turn_state["index"] += 1
        seed = (
            f"{draft_id_seed}:{turn_state['index']}"
            if draft_id_seed is not None
            else (
                f"{getattr(chat, 'id', '')}:{message_thread_id or ''}:goal:"
                f"{turn_state['index']}"
            )
        )
        (
            answer,
            interrupt_data,
            captured_images,
            captured_video_paths,
            delivery,
        ) = await _stream_agent_turn_to_telegram(
            chat,
            prompt,
            cfg,
            message_thread_id=message_thread_id,
            draft_id_seed=seed,
        )
        state["delivery"] = delivery
        await _send_telegram_media(chat, captured_images, captured_video_paths)
        return answer, interrupt_data

    async def _goal_send_text(message: str) -> None:
        delivery = state.get("delivery")
        if (
            delivery
            and (delivery.delivered or delivery.uncertain)
            and str(delivery.final_text or "").strip() == str(message or "").strip()
        ):
            state["delivery"] = None
            return
        state["delivery"] = None
        await _send_telegram_safe_text(chat, message, message_thread_id=message_thread_id)

    return _goal_run_turn, _goal_send_text


async def _run_agent_for_message(
    update: Update, context: ContextTypes.DEFAULT_TYPE,
    user_text: str,
    *,
    voice_reply: bool = False,
) -> None:
    """Shared flow: auth → interrupt check → agent → response.

    Used by text, voice, photo and document handlers. *voice_reply* (a voice note came in and the
    channel's switch is on) runs the turn spoken and sends the answer as a voice note after its text.
    """
    chat_id = update.effective_chat.id
    msg = update.message

    if await _answer_question_by_reply(update, context, user_text):
        return
    if await _deny_by_reply(update, context, user_text):
        return
    # Block while interrupt is pending
    if chat_id in _pending_interrupts:  # race-free: dict 'in' is atomic under GIL
        await _say_what_waits(msg, chat_id)
        return

    # Get or create thread config (validate cache against DB)
    config = context.chat_data.get("thread_config")
    if config is not None:
        cached_tid = (config.get("configurable") or {}).get("thread_id", "")
        if not cached_tid or not _thread_exists(cached_tid):
            config = None
            context.chat_data.pop("thread_config", None)
    if config is None:
        config = _get_or_create_thread(chat_id)
    config = _refresh_thread_model_override(config)
    context.chat_data["thread_config"] = config

    # React + typing
    await _react(msg, "👀")
    await update.effective_chat.send_action("typing")

    try:
        answer, interrupt_data, captured_images, captured_video_paths, delivery = await _stream_agent_turn_to_telegram(
            update.effective_chat,
            user_text,
            voice_replies.spoken_config(config) if voice_reply else config,
            message_thread_id=_telegram_message_thread_id(msg),
            draft_id_seed=getattr(msg, "message_id", None),
        )
    except Exception as exc:
        log.error("Agent error for chat %s: %s", chat_id, exc)
        if _is_corrupt_thread_error(exc):
            try:
                from row_bot.agent import repair_orphaned_tool_calls
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None, repair_orphaned_tool_calls, None, config
                )
                log.info("Repaired orphaned tool calls for chat %s, retrying", chat_id)
                answer, interrupt_data, captured_images, captured_video_paths = await loop.run_in_executor(
                    None, _run_agent_sync, user_text, config
                )
                delivery = ChannelDeliveryResult(
                    delivered=False,
                    streamed=False,
                    finalized=False,
                    fallback_sent=False,
                    transport="telegram:repair",
                    final_text=answer,
                    error="repair retry used non-streaming fallback",
                )
            except Exception as retry_exc:
                log.error("Retry after repair failed: %s", retry_exc)
                config = _new_thread(chat_id, str((config.get("configurable") or {}).get("thread_id") or ""))
                context.chat_data["thread_config"] = config
                await _react(msg, "💔")
                await msg.reply_text(
                    "⚠️ The previous conversation had a stuck tool call "
                    "and couldn't be repaired.\n"
                    "🆕 I've started a fresh thread — please resend your message."
                )
                return
        else:
            await _react(msg, "💔")
            await msg.reply_text(f"⚠️ Error: {exc}")
            return

    await _react(msg, "👍")

    # Extract YouTube URLs for separate messages (auto-preview)
    from row_bot.channels import extract_youtube_urls
    if ch_runtime.channel_turn_is_suspended(answer):
        return
    clean_answer, yt_urls = extract_youtube_urls(answer) if answer else ("", [])

    # If streaming/final delivery covered the response, skip re-sending text.
    if delivery.delivered and not interrupt_data:
        # Send YouTube URLs as separate messages for auto-preview
        for url in yt_urls:
            await update.effective_chat.send_message(url)
        # Still need to send images
        for img_bytes in captured_images:
            try:
                import io
                await update.effective_chat.send_photo(
                    photo=io.BytesIO(img_bytes), caption="🖼️ Image"
                )
            except Exception as exc_img:
                log.warning("Failed to send image to Telegram: %s", exc_img)
        # Send captured videos
        for vpath in captured_video_paths:
            try:
                await update.effective_chat.send_document(
                    document=open(vpath, "rb"), caption="🎬 Video",
                    filename=os.path.basename(vpath),
                )
            except Exception as exc_vid:
                log.warning("Failed to send video to Telegram: %s", exc_vid)
    else:
        # Streaming was unavailable or final delivery failed; send normally.
        await _send_agent_response(
            update.effective_chat, msg, chat_id, config,
            "" if delivery.uncertain else clean_answer, interrupt_data, captured_images,
            captured_video_paths,
            message_thread_id=_telegram_message_thread_id(msg),
        )
        for url in yt_urls:
            await update.effective_chat.send_message(url)
    if not interrupt_data:
        await _send_surface_buttons(update.effective_chat, (config.get("configurable") or {}).get("thread_id", ""),
                                    message_thread_id=_telegram_message_thread_id(msg))
    if voice_reply and clean_answer and not interrupt_data:
        await _send_voice_reply(
            update.effective_chat, clean_answer, message_thread_id=_telegram_message_thread_id(msg),
        )


async def _send_voice_reply(chat, answer: str, *, message_thread_id: int | None = None) -> None:
    """The answer as a native voice note, after its text (V9); nothing more when one can't be made."""
    try:
        await chat.send_action("record_voice")
    except Exception:
        log.debug("Telegram's recording indicator could not be shown", exc_info=True)
    note = await asyncio.get_running_loop().run_in_executor(
        None, lambda: voice_replies.make_voice_note(answer, max_bytes=voice_replies.TELEGRAM_MAX_BYTES),
    )
    if note is None:
        return
    kwargs = {"message_thread_id": message_thread_id} if message_thread_id else {}
    try:
        await chat.send_voice(
            voice=note.audio, duration=max(1, round(note.seconds)), filename="reply.ogg", **kwargs,
        )
    except Exception:
        log.warning("A Telegram voice-note reply could not be sent", exc_info=True)


async def _handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming text messages — route to agent."""
    if not _is_authorised(update):
        await _pair_or_refuse(update)
        return

    from row_bot.channels.base import record_activity
    record_activity("telegram")

    text = (update.message.text or "").strip()
    if not text:
        return

    await _run_agent_for_message(update, context, text)


async def _handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline keyboard button presses (interrupt approve/deny + task approvals)."""
    query = update.callback_query
    await query.answer()  # Acknowledge the button press

    if not _is_authorised(update):
        return

    # ── Task approval buttons (task_approve:<token> / task_deny:<token>) ──
    cb_data = query.data or ""
    if cb_data.startswith("skill_pick:"):
        parts = cb_data.split(":")
        if len(parts) != 3:
            await query.edit_message_text("Skill choice is no longer available.")
            return
        token, raw_index = parts[1], parts[2]
        try:
            index = int(raw_index)
        except ValueError:
            await query.edit_message_text("Skill choice is no longer available.")
            return
        with _pending_lock:
            pending = _pending_skill_choices.pop(token, None)
        if pending is None:
            await query.edit_message_text("Skill choice expired. Send /skills again.")
            return
        choices = list(pending.get("choices") or [])
        if index < 0 or index >= len(choices):
            await query.edit_message_text("Skill choice is no longer available.")
            return
        choice = choices[index]
        action = pending.get("action") or "activate"
        thread_id = pending.get("thread_id") or ""
        command_text = f"/noskill {choice.slug}" if action == "disable" else f"/skill {choice.slug}"
        result = ch_commands.cmd_skill_result(
            "telegram",
            command_text,
            thread_id=thread_id,
        )
        await query.edit_message_text(result.text)
        return

    if cb_data.startswith("task_approve:") or cb_data.startswith("task_deny:"):
        approved = cb_data.startswith("task_approve:")
        # Find full resume token from pending map
        msg_id = query.message.message_id
        with _pending_lock:
            info = _pending_task_approvals.get(msg_id)
            unread = info is not None and approved and info.get("approve") is False
            info = (_pending_task_approvals.pop(msg_id, None)
                    if info is not None and info.get("data") is None and not unread else None)
        if unread:
            from row_bot.channels.approval import READ_IN_APP

            await update.effective_chat.send_message(READ_IN_APP)
            return
        if info is None:
            await query.edit_message_text(NO_LONGER_PENDING)
            return
        from row_bot.channels import approval as approval_helpers

        task_name = _escape_html(info["task_name"])
        # The card says what happened only once the store answered (L2): a refused press never reads "Approved".
        # Respond to approval in a thread pool — respond_to_approval
        # calls _resolve_approval_on_channels which may block on
        # other channels' send_outbound (e.g. Slack's fut.result()).
        try:
            from row_bot.tasks import respond_to_approval
            loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                None,
                lambda: respond_to_approval(
                    info["resume_token"], approved,
                    note="Approved via Telegram" if approved else "Denied via Telegram",
                    source="telegram",
                ),
            )
            if result:
                words = approval_helpers.resolution_words("approved" if approved else "denied")
                await query.edit_message_text(f"{words} — {task_name}")
            else:
                reply = approval_helpers.not_taken_text(info["resume_token"])
                card = approval_helpers.card_after_refusal(info["resume_token"])
                if card is not None:
                    try:
                        await query.edit_message_text(
                            card if card == approval_helpers.PAYMENT_CARD_WAITS else f"{card} — {task_name}")
                    except Exception:
                        log.debug("Could not edit a Telegram approval card", exc_info=True)
                await update.effective_chat.send_message(reply)
        except Exception as exc:
            log.error("Task approval error: %s", exc)
            await update.effective_chat.send_message(f"⚠️ Error: {exc}")
        return

    if cb_data.startswith("q:"):
        await _handle_question_button(update, context, query, cb_data)
        return

    if cb_data.startswith("ui:"):
        await _handle_surface_button(update, context, query, cb_data)
        return

    # ── Live chat interrupt buttons (interrupt_approve / interrupt_deny) ──
    chat_id = update.effective_chat.id
    from row_bot.channels import approval as approval_helpers

    with _pending_lock:
        pending = _pending_interrupts.get(chat_id)
        # A question is answered on its own buttons; Approve / Deny never answer it (N4). A request is answered on
        # its own card only: another one's button, or one tapped while it is still being sent, does nothing to it.
        early = pending is not None and bool(pending.get("sending"))
        own = pending is not None and pending.get("message_id") in (None, query.message.message_id)
        unread = own and query.data == "interrupt_approve" and not approval_helpers.may_approve(pending)
        if (pending is not None and own and not early and not unread
                and approval_helpers.question_of(pending.get("data")) is None):
            _pending_interrupts.pop(chat_id, None)
        elif not unread:
            pending = None
    if early:
        await update.effective_chat.send_message(approval_helpers.STILL_SENDING)
        return
    if unread:
        await update.effective_chat.send_message(pending["refusal"])
        return
    if pending is None:
        await query.edit_message_text(NO_LONGER_PENDING)
        return

    approved = query.data == "interrupt_approve"
    action = "Approved ✅" if approved else "Denied ❌"
    await query.edit_message_text(f"{action} — processing…")
    await _continue_after_interrupt(update, context, chat_id, pending, approved, query.message)


async def _deny_by_reply(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> bool:
    """A plain "no" denies every approval that waits in this chat, each by its name; True when it was one. A yes is
    given only on the request's own button."""
    from row_bot.channels import approval as approval_helpers

    if approval_helpers.is_approval_text(text.strip().rstrip(".!")) is not False:
        return False
    chat_id, msg = update.effective_chat.id, update.message
    with _pending_lock:
        pending = _pending_interrupts.get(chat_id)
        if pending is not None and (pending.get("sending")
                                    or approval_helpers.question_of(pending.get("data")) is not None):
            return False
        _pending_interrupts.pop(chat_id, None)
        waiting = [(message_id, entry) for message_id, entry in _pending_task_approvals.items()
                   if entry.get("chat_id") == chat_id and entry.get("data") is None]
        for message_id, _entry in waiting:
            _pending_task_approvals.pop(message_id)
    if pending is None and not waiting:
        return False

    async def close(message_id: int | None, words: str) -> None:
        """The words where the person looks: on the request's own card, without its buttons, and as a reply."""
        if message_id is not None:
            try:
                await context.bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=words)
            except Exception:
                log.debug("Could not edit a Telegram approval card", exc_info=True)
        await msg.reply_text(words)

    for message_id, entry in waiting:
        try:
            from row_bot.tasks import respond_to_approval

            token = entry["resume_token"]
            result = await asyncio.get_event_loop().run_in_executor(
                None, lambda token=token: respond_to_approval(token, False, note="Denied via Telegram",
                                                              source="telegram"))
            await close(message_id, f"❌ Denied — {entry['task_name']}" if result
                        else approval_helpers.not_taken_text(token))
        except Exception as exc:
            log.error("Task approval error: %s", exc)
            await msg.reply_text(f"⚠️ Error: {exc}")
    if pending is not None:
        await close(pending.get("message_id"), f"❌ Denied — {approval_helpers.request_name(pending)}" if waiting
                    else "❌ Denied")
        await _continue_after_interrupt(update, context, chat_id, pending, False, msg)
    return True


async def _say_what_waits(msg, chat_id: int) -> None:
    """Tell the person which button the turn waits on; one whose card never got through comes with Deny here."""
    pending = _pending_interrupts.get(chat_id) or {}
    if pending.get("sending"):
        from row_bot.channels.approval import STILL_SENDING

        await msg.reply_text(STILL_SENDING)
        return
    if pending.get("approve") is not False:
        await msg.reply_text("⏸️ There's a pending approval — please tap ✅ Approve or ❌ Deny first.")
        return
    if not pending.get("unsent"):
        await msg.reply_text("⏸️ There's a pending approval — please tap ❌ Deny first.")
        return
    sent = await msg.reply_text(f"⏸️ {pending['refusal']}", reply_markup=_interrupt_approval_keyboard(approve=False))
    pending.update(message_id=getattr(sent, "message_id", None), unsent=False)


async def _answer_question_by_reply(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str) -> bool:
    """A reply while Row-Bot's question waits is the person's own answer (N4); True when it was one.

    In the chat where the turn waits, any message answers its question; a workflow's or a helper's
    question is answered by replying to its message.
    """
    from row_bot.channels import approval as approval_helpers

    chat_id = update.effective_chat.id
    msg = update.message
    replied = getattr(getattr(msg, "reply_to_message", None), "message_id", None)
    with _pending_lock:
        task = _pending_task_approvals.get(replied) if replied is not None else None
        pending = task if task is not None and task.get("data") is not None else _pending_interrupts.get(chat_id)
    if pending is None or approval_helpers.question_of(pending.get("data")) is None:
        return False
    state, value = approval_helpers.question_reply(pending, text, numbered=False)
    if state == "again":
        await msg.reply_text(value)
        return True
    if state == "next":
        item = approval_helpers.question_of(pending["data"])
        progress = approval_helpers.question_progress(pending)
        text, keyboard = _question_html(item, progress["step"]), _question_keyboard(item, progress)
        if pending is task:
            # A workflow's buttons are found by their message: its next question replaces it there.
            await context.bot.edit_message_text(chat_id=chat_id, message_id=replied, text=text, parse_mode="HTML",
                                                reply_markup=keyboard)
        else:
            await _send_html_msg(update.effective_chat, text, reply_markup=keyboard)
        return True
    await _finish_question(update, context, pending, state, value, msg, task_message_id=replied if pending is task else None)
    return True


async def _handle_question_button(update: Update, context: ContextTypes.DEFAULT_TYPE, query, data: str) -> None:
    """A tap on Row-Bot's question (N4): pick, toggle, Done or Skip, for the step the buttons belong to."""
    from row_bot.channels import approval as approval_helpers

    try:
        _prefix, token, step_text, choice = data.split(":")
        step = int(step_text)
    except ValueError:
        await query.edit_message_text("This question is no longer waiting.")
        return
    chat_id = update.effective_chat.id
    message_id = query.message.message_id
    with _pending_lock:
        task = _pending_task_approvals.get(message_id)
        pending = next((entry for entry in (task, _pending_interrupts.get(chat_id))
                        if entry is not None and entry.get("question_progress", {}).get("token") == token), None)
    if pending is None:
        await query.edit_message_text("This question is no longer waiting.")
        return
    item = approval_helpers.question_of(pending["data"])
    progress = approval_helpers.question_progress(pending)
    state, value = approval_helpers.question_tap(pending, step, choice)
    if state in {"stale", "ignored"}:
        return  # A second tap on a question already answered (its next one is showing), or Done with none picked.
    if state == "toggled":
        await query.edit_message_reply_markup(reply_markup=_question_keyboard(item, progress))
        return
    if state == "next":
        await query.edit_message_text(_question_html(item, value), parse_mode="HTML",
                                      reply_markup=_question_keyboard(item, progress))
        return
    await _finish_question(update, context, pending, state, value, query.message,
                           task_message_id=message_id if pending is task else None, edit=query)


async def _finish_question(update: Update, context: ContextTypes.DEFAULT_TYPE, pending: dict, state: str,
                           value: dict, message, *, task_message_id: int | None = None, edit=None) -> None:
    """The card is done: say what was chosen, then the waiting turn (or the workflow or helper) goes on."""
    from row_bot.channels import approval as approval_helpers

    chat_id = update.effective_chat.id
    with _pending_lock:
        if task_message_id is not None:
            taken = _pending_task_approvals.pop(task_message_id, None)
        else:
            taken = _pending_interrupts.pop(chat_id, None) if _pending_interrupts.get(chat_id) is pending else None
    if taken is None:
        await update.effective_chat.send_message("This question is no longer waiting.")
        return
    chosen = approval_helpers.answered_text(pending["data"], value)
    if edit is not None:
        await edit.edit_message_text(_escape_html(chosen), parse_mode="HTML")
    else:
        await update.effective_chat.send_message(chosen)
    if task_message_id is not None:
        from row_bot.tasks import respond_to_approval

        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(pending["resume_token"], state == "answered", answer=value,
                                              note="Answered via Telegram", source="telegram"))
        if not result:
            await update.effective_chat.send_message("This question can no longer be answered.")
        return
    await _continue_after_interrupt(update, context, chat_id, pending, True, message,
                                    resume_values=approval_helpers.question_resume(pending["data"], value))


async def _continue_after_interrupt(update: Update, context: ContextTypes.DEFAULT_TYPE, chat_id: int, pending: dict,
                                    approved: bool, message, *, resume_values: dict | None = None) -> None:
    """The waiting turn goes on after its approval (or, with ``resume_values``, its question's answer)."""
    config = _refresh_thread_model_override(pending["config"])
    context.chat_data["thread_config"] = config
    interrupt_ids = _extract_interrupt_ids(pending["data"])
    ch_runtime.resolve_goal_approval_for_config(config, approved)

    # Send typing indicator
    await update.effective_chat.send_action("typing")

    try:
        answer, new_interrupt, captured_images, captured_video_paths, delivery = await _stream_agent_resume_to_telegram(
            update.effective_chat,
            config,
            approved,
            interrupt_ids=interrupt_ids,
            resume_values=resume_values,
            message_thread_id=_telegram_message_thread_id(message),
            draft_id_seed=getattr(message, "message_id", None),
        )
    except Exception as exc:
        log.error("Agent resume error: %s", exc)
        if _is_corrupt_thread_error(exc):
            new_config = _new_thread(chat_id, str((config.get("configurable") or {}).get("thread_id") or ""))
            context.chat_data["thread_config"] = new_config
            await update.effective_chat.send_message(
                "⚠️ The conversation had a stuck tool call.\n"
                "🆕 Started a fresh thread — please resend your message."
            )
        else:
            await update.effective_chat.send_message(f"⚠️ Error: {exc}")
        return

    await _send_telegram_media(update.effective_chat, captured_images, captured_video_paths)

    if new_interrupt:
        await _send_interrupt_approval_card(
            update.effective_chat,
            chat_id,
            new_interrupt,
            config,
            message_thread_id=_telegram_message_thread_id(message),
        )
    else:
        if not delivery.delivered and not delivery.uncertain:
            await _send_telegram_safe_text(
                update.effective_chat,
                answer,
                message_thread_id=_telegram_message_thread_id(message),
            )
        thread_id = ch_runtime.thread_id_from_config(config)
        await _send_surface_buttons(update.effective_chat, thread_id,
                                    message_thread_id=_telegram_message_thread_id(message))
        if thread_id and answer:
            _goal_run_turn, _goal_send_text = _telegram_goal_callbacks(
                update.effective_chat,
                message_thread_id=_telegram_message_thread_id(message),
                draft_id_seed=getattr(message, "message_id", None),
            )

            goal_result = await ch_runtime.continue_channel_goal_after_turn_async(
                channel_name="telegram",
                thread_id=thread_id,
                config=config,
                assistant_text=answer,
                interrupt_data=None,
                run_turn=_goal_run_turn,
                send_text=_goal_send_text,
            )
            if goal_result.interrupt_data:
                await _send_interrupt_approval_card(
                    update.effective_chat,
                    chat_id,
                    goal_result.interrupt_data,
                    config,
                    message_thread_id=_telegram_message_thread_id(message),
                )


def _current_thread_config(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> dict:
    """The chat's thread config, as ``_run_agent_for_message`` will use it."""
    config = context.chat_data.get("thread_config")
    if config is not None:
        cached_tid = (config.get("configurable") or {}).get("thread_id", "")
        if not cached_tid or not _thread_exists(cached_tid):
            config = None
            context.chat_data.pop("thread_config", None)
    if config is None:
        config = _get_or_create_thread(chat_id)
        context.chat_data["thread_config"] = config
    return config


def _cache_telegram_image(thread_id: str, cache_name: str, data: bytes) -> str:
    """Make an inbound photo available to the image tools of this conversation."""
    try:
        import row_bot.tools.image_gen_tool as _igt_mod

        same_thread = (_igt_mod._image_cache_thread_id == thread_id)
        if not same_thread:
            _igt_mod._image_cache.clear()
        _igt_mod._image_cache_thread_id = thread_id
        _igt_mod._image_cache[cache_name] = bytes(data)
    except Exception:
        log.debug("Failed to cache inbound Telegram photo '%s'", cache_name, exc_info=True)
    return cache_name


# An album (media group) arrives as one update per item. Its items are read
# together and answered with one agent turn.
_ALBUM_SETTLE_S = 1.0


@dataclass(frozen=True)
class _AlbumItem:
    attachment: InboundAttachment
    caption: str
    update: Any
    context: Any


_albums: AttachmentCoalescer[_AlbumItem] | None = None


def _album_batches() -> AttachmentCoalescer[_AlbumItem]:
    global _albums
    if _albums is None:
        _albums = AttachmentCoalescer(_run_album, settle_s=_ALBUM_SETTLE_S, name="telegram-album")
    return _albums


def _album_key(update: Update) -> str:
    """The album an update belongs to, or ``""`` for a lone item."""
    group_id = getattr(update.message, "media_group_id", None) if update.message else None
    return f"{update.effective_chat.id}:{group_id}" if group_id else ""


async def _add_to_album(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    key: str,
    file_obj: Any,
    *,
    filename: str,
    content_type: str,
) -> None:
    batches = _album_batches()
    order = batches.begin(key)
    try:
        tg_file = await file_obj.get_file()
        data = await tg_file.download_as_bytearray()
    except Exception as exc:
        batches.cancel(key)
        log.error("Failed to download an album item: %s", exc)
        await update.message.reply_text("⚠️ Could not download one of the attachments.")
        return
    batches.add(key, order, _AlbumItem(
        attachment=InboundAttachment(filename=filename, data=bytes(data), content_type=content_type),
        caption=(update.message.caption or "").strip(),
        update=update,
        context=context,
    ))


def _run_album(_key: str, items: list[_AlbumItem]) -> None:
    loop = _bot_loop
    if loop is None or not loop.is_running():
        log.warning("A Telegram album arrived while the bot was stopping; it was not answered")
        return
    future = asyncio.run_coroutine_threadsafe(_answer_album(items), loop)

    def _log_failure(done) -> None:
        if not done.cancelled() and done.exception() is not None:
            log.warning("A Telegram album could not be answered", exc_info=done.exception())

    future.add_done_callback(_log_failure)


async def _answer_album(items: list[_AlbumItem]) -> None:
    """Read an album (vision pre-call per photo, transcription per audio) and
    answer it with one agent turn."""
    from row_bot.channels.media import build_attachment_turn

    first = items[0]
    update, context = first.update, first.context
    config = _current_thread_config(update.effective_chat.id, context)
    thread_id = (config.get("configurable") or {}).get("thread_id", "")
    caption = "\n\n".join(dict.fromkeys(item.caption for item in items if item.caption))
    turn = await asyncio.get_running_loop().run_in_executor(
        None,
        lambda: build_attachment_turn(
            [item.attachment for item in items],
            caption,
            cache_image=lambda name, data: _cache_telegram_image(thread_id, name, data),
        ),
    )
    if not turn.usable:
        await update.message.reply_text(turn.notice or "⚠️ Could not read those attachments.")
        return
    await _run_agent_for_message(update, context, turn.text)


async def _single_attachment_turn(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    attachment: InboundAttachment,
    *,
    unreadable: str,
) -> Any | None:
    """Read a lone photo, document or voice note into one turn.

    It uses the attachment block the desktop client sends (shown as badges in
    the app), as albums and the other channels do. Vision and transcription
    run off the bot's loop. Returns None, having told the person, when nothing
    could be read.
    """
    from row_bot.channels.media import build_attachment_turn

    # The same conversation _run_agent_for_message uses, so the image tools'
    # cache stays scoped to it.
    config = _current_thread_config(update.effective_chat.id, context)
    thread_id = (config.get("configurable") or {}).get("thread_id", "")
    caption = (update.message.caption or "").strip()
    turn = await asyncio.get_running_loop().run_in_executor(
        None,
        lambda: build_attachment_turn(
            [attachment],
            caption,
            cache_image=lambda name, data: _cache_telegram_image(thread_id, name, data),
        ),
    )
    if not turn.usable:
        await update.message.reply_text(turn.notice or unreadable)
        return None
    return turn


# ──────────────────────────────────────────────────────────────────────
# Inbound media handlers (voice, photo, document)
# ──────────────────────────────────────────────────────────────────────

async def _handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming voice notes / audio — transcribe and route to agent."""
    if not _is_authorised(update):
        await _pair_or_refuse(update)
        return

    voice = update.message.voice or update.message.audio
    if voice is None:
        return

    album = _album_key(update)
    if album:
        await _add_to_album(
            update,
            context,
            album,
            voice,
            filename=getattr(voice, "file_name", "") or "audio.ogg",
            content_type=getattr(voice, "mime_type", "") or "audio/ogg",
        )
        return

    await _react(update.message, "🎤")

    try:
        tg_file = await voice.get_file()
        data = await tg_file.download_as_bytearray()
    except Exception as exc:
        log.error("Failed to download voice file: %s", exc)
        await update.message.reply_text("⚠️ Could not download voice note.")
        return

    # Determine file extension
    mime = getattr(voice, "mime_type", "") or ""
    if "ogg" in mime:
        ext = ".ogg"
    elif "mp3" in mime or "mpeg" in mime:
        ext = ".mp3"
    elif "webm" in mime:
        ext = ".webm"
    elif "wav" in mime:
        ext = ".wav"
    else:
        ext = ".ogg"  # Telegram default

    # The extension tells the transcriber which decoder to use.
    filename = getattr(voice, "file_name", "") or f"voice{ext}"
    turn = await _single_attachment_turn(
        update,
        context,
        InboundAttachment(
            filename=filename, data=bytes(data), content_type=mime or "audio/ogg",
            voice_note=update.message.voice is not None,
        ),
        unreadable="⚠️ Could not transcribe your voice note.",
    )
    if turn is None:
        return

    if turn.transcripts:
        await update.message.reply_text(f"🎤 _{turn.transcripts[0]}_", parse_mode="Markdown")
    await _run_agent_for_message(
        update, context, turn.text,
        voice_reply=voice_replies.reply_by_voice("telegram", voice_note_in=turn.voice_note),
    )


async def _handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming photos — analyse via vision and route to agent."""
    if not _is_authorised(update):
        await _pair_or_refuse(update)
        return

    photos = update.message.photo
    if not photos:
        return

    # Take highest resolution
    photo = photos[-1]
    cache_name = f"telegram_photo_{getattr(photo, 'file_unique_id', '') or 'image'}.jpg"

    album = _album_key(update)
    if album:
        await _add_to_album(
            update, context, album, photo, filename=cache_name, content_type="image/jpeg",
        )
        return

    try:
        tg_file = await photo.get_file()
        data = await tg_file.download_as_bytearray()
    except Exception as exc:
        log.error("Failed to download photo: %s", exc)
        await update.message.reply_text("⚠️ Could not download the photo.")
        return

    turn = await _single_attachment_turn(
        update,
        context,
        InboundAttachment(filename=cache_name, data=bytes(data), content_type="image/jpeg"),
        unreadable="⚠️ Could not analyse the photo.",
    )
    if turn is not None:
        await _run_agent_for_message(update, context, turn.text)


async def _handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming documents/files — save to inbox, extract text, and route to agent."""
    if not _is_authorised(update):
        await _pair_or_refuse(update)
        return

    doc = update.message.document
    if doc is None:
        return

    filename = doc.file_name or "unknown_file"

    album = _album_key(update)
    if album:
        await _add_to_album(
            update,
            context,
            album,
            doc,
            filename=filename,
            content_type=getattr(doc, "mime_type", "") or "",
        )
        return

    try:
        tg_file = await doc.get_file()
        data = await tg_file.download_as_bytearray()
    except Exception as exc:
        log.error("Failed to download document: %s", exc)
        await update.message.reply_text("⚠️ Could not download the document.")
        return

    # Saved, its text extracted and copied to the workspace, as in an album.
    turn = await _single_attachment_turn(
        update,
        context,
        InboundAttachment(filename=filename, data=bytes(data), content_type=getattr(doc, "mime_type", "") or ""),
        unreadable="⚠️ Could not read the document.",
    )
    if turn is not None:
        await _run_agent_for_message(update, context, turn.text)


# ──────────────────────────────────────────────────────────────────────
# Lifecycle: start / stop the polling bot
# ──────────────────────────────────────────────────────────────────────
async def _cleanup_failed_start(application: Application) -> None:
    """Best-effort cleanup for a partially started Telegram application."""
    updater = application.updater
    cleanup_steps = (
        ("updater stop", updater.stop if updater and updater.running else None),
        ("application stop", application.stop if application.running else None),
        ("application shutdown", application.shutdown),
        ("bot shutdown", application.bot.shutdown),
    )
    for step, operation in cleanup_steps:
        if operation is None:
            continue
        try:
            await operation()
        except Exception as exc:
            log.warning(
                "Telegram startup cleanup failed during %s (%s)",
                step,
                type(exc).__name__,
            )


async def _register_bot_commands(application: Application) -> None:
    """Register Telegram commands without affecting the live polling bot."""
    try:
        await application.bot.set_my_commands(BOT_COMMANDS)
    except Exception as exc:
        log.warning("Could not register bot commands (%s)", type(exc).__name__)


async def start_bot() -> bool:
    """Initialise and start the Telegram bot (long polling).

    Returns True on success, False if not configured or already running.
    """
    global _app, _running, _bot_loop

    if _running:
        log.info("Telegram bot is already running")
        return True

    if not is_configured():
        log.info("Telegram bot not configured — skipping start")
        return False

    token = _get_bot_token()

    _app = Application.builder().token(token).build()

    # Register handlers
    _app.add_handler(CommandHandler("start", _cmd_start))
    _app.add_handler(CommandHandler("help", _cmd_help))
    _app.add_handler(CommandHandler("newthread", _cmd_newthread))
    # /new is the command every channel's /help lists (D6).
    _app.add_handler(CommandHandler("new", _cmd_newthread))
    _app.add_handler(CommandHandler("model", _cmd_model))
    _app.add_handler(CommandHandler("approval", _cmd_approval))
    _app.add_handler(CommandHandler("reasoning", _cmd_reasoning))
    _app.add_handler(CommandHandler("incognito", _cmd_incognito))
    _app.add_handler(CommandHandler("project", _cmd_project))
    _app.add_handler(CommandHandler("tools", _cmd_tools))
    _app.add_handler(CommandHandler("profiles", _cmd_profiles))
    _app.add_handler(CommandHandler("profile", _cmd_profile))
    _app.add_handler(CommandHandler("agents", _cmd_agents))
    _app.add_handler(CommandHandler("agent", _cmd_agent))
    _app.add_handler(CommandHandler(["keepgoing", "goal"], _cmd_goal))
    _app.add_handler(CommandHandler("status", _cmd_status))
    _app.add_handler(CommandHandler("stop", _cmd_stop))
    _app.add_handler(CommandHandler("skill", _cmd_skill))
    _app.add_handler(CommandHandler("skills", _cmd_skill))
    _app.add_handler(CommandHandler("noskill", _cmd_skill))
    _app.add_handler(CommandHandler("skillreset", _cmd_skill))
    _app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, _handle_message))
    _app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, _handle_voice))
    _app.add_handler(MessageHandler(filters.PHOTO, _handle_photo))
    _app.add_handler(MessageHandler(filters.Document.ALL, _handle_document))
    _app.add_handler(CallbackQueryHandler(_handle_callback))

    # Initialise and start polling
    try:
        for attempt in range(2):
            try:
                await _app.initialize()
                break
            except NetworkError as exc:
                if attempt == 1:
                    raise
                log.warning(
                    "Telegram initialization failed (%s); retrying once in one second",
                    type(exc).__name__,
                )
                await asyncio.sleep(_INITIALIZE_RETRY_DELAY_SECONDS)
        await _app.start()
        await _app.updater.start_polling(
            drop_pending_updates=True,
            bootstrap_retries=1,
        )
    except InvalidToken:
        await _cleanup_failed_start(_app)
        _app = None
        _running = False
        _bot_loop = None
        raise RuntimeError(
            "Telegram rejected the configured bot token; update it in Settings."
        ) from None
    except Exception:
        await _cleanup_failed_start(_app)
        _app = None
        _running = False
        _bot_loop = None
        raise

    _bot_loop = asyncio.get_running_loop()
    _running = True
    asyncio.create_task(
        _register_bot_commands(_app),
        name="telegram-register-commands",
    )

    # Periodic cleanup of stale pending dicts (every 10 minutes)
    async def _periodic_cleanup():
        while _running:
            await asyncio.sleep(600)
            try:
                _cleanup_stale_pending()
            except Exception as exc:
                log.warning("Pending cleanup error: %s", exc)
    asyncio.ensure_future(_periodic_cleanup())

    log.info("Telegram bot started (polling)")
    return True


async def stop_bot() -> None:
    """Stop the Telegram bot gracefully."""
    global _app, _running, _bot_loop

    if not _running or _app is None:
        return

    try:
        await _app.updater.stop()
        await _app.stop()
        await _app.shutdown()
    except Exception as exc:
        log.warning("Error stopping Telegram bot: %s", exc)
    finally:
        _running = False
        _app = None
        _bot_loop = None
        log.info("Telegram bot stopped")


# ──────────────────────────────────────────────────────────────────────
# Outbound messages (called by the task engine)
# ──────────────────────────────────────────────────────────────────────
def send_outbound(chat_id: int, text: str) -> None:
    """Send a message to a Telegram chat from *outside* the handler context.

    Called synchronously by ``tasks._deliver_to_channel()``.
    The bot's httpx HTTP client is bound to the loop it was created on,
    so we schedule the send on that same loop via *run_coroutine_threadsafe*.
    """
    if not _running or _app is None:
        raise RuntimeError("Telegram bot is not running — cannot deliver message")
    if _bot_loop is None or not _bot_loop.is_running():
        raise RuntimeError("Telegram bot event loop is not available")

    async def _send():
        html = _md_to_html(text)
        for chunk in _split_message(html):
            try:
                await _app.bot.send_message(chat_id=chat_id, text=chunk, parse_mode="HTML")
            except Exception as exc:
                if not _is_parse_rejection(exc):
                    raise
                plain = re.sub(r"<[^>]+>", "", chunk).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
                await _app.bot.send_message(chat_id=chat_id, text=plain)

    future = asyncio.run_coroutine_threadsafe(_send(), _bot_loop)
    future.result(timeout=30)


def send_task_approval(chat_id: int, resume_token: str,
                       task_name: str, message: str, question: dict | None = None, *,
                       whole: bool = True) -> str | None:
    """Send a task approval request with inline ✅/❌ buttons: all of *message*, in as many messages as it needs,
    or with ❌ alone when it can't be (or isn't, ``whole``) all there.

    Called synchronously from ``tasks.py`` after pausing a pipeline.
    Returns the message_id as a string (for cross-channel resolution),
    or ``None`` on failure.
    """
    if not _running or _app is None:
        raise RuntimeError("Telegram bot is not running — cannot send approval")
    if _bot_loop is None or not _bot_loop.is_running():
        raise RuntimeError("Telegram bot event loop is not available")

    _sent_msg_id: list[int | None] = [None]

    async def _send():
        if question is not None:
            # Row-Bot's question (N4): its own buttons; a reply to this message is the person's own answer.
            pending = {"resume_token": resume_token, "task_name": task_name, "data": question, "_ts": time.time()}
            text, keyboard = _start_question(pending)
            sent = await _app.bot.send_message(chat_id=chat_id, text=f"<b>{_escape_html(task_name)}</b>\n{text}",
                                               parse_mode="HTML", reply_markup=keyboard)
            with _pending_lock:
                _pending_task_approvals[sent.message_id] = pending
            _sent_msg_id[0] = sent.message_id
            return
        from row_bot.channels.approval import pushed_words

        approve = InlineKeyboardButton("✅ Approve", callback_data=f"task_approve:{resume_token[:48]}")
        deny = InlineKeyboardButton("❌ Deny", callback_data=f"task_deny:{resume_token[:48]}")

        async def to_owner(**kwargs: Any) -> Any:
            return await _app.bot.send_message(chat_id=chat_id, **kwargs)

        sent, may_approve, _messages = await _send_approval(
            to_owner, pushed_words(f"⏸️ Approval Required\n\n{task_name}", {"message": message, "whole": whole}),
            InlineKeyboardMarkup([[approve, deny]]), InlineKeyboardMarkup([[deny]]), in_app=True)
        import time as _time
        with _pending_lock:
            _pending_task_approvals[sent.message_id] = {
                "resume_token": resume_token,
                "task_name": task_name,
                "approve": may_approve,
                "chat_id": int(chat_id),
                "_ts": _time.time(),
            }
        _sent_msg_id[0] = sent.message_id

    future = asyncio.run_coroutine_threadsafe(_send(), _bot_loop)
    future.result(timeout=120)  # A long request is several messages.
    return str(_sent_msg_id[0]) if _sent_msg_id[0] is not None else None


def _update_approval_msg(message_id: int, status: str,
                         source: str = "") -> None:
    """Edit a Telegram approval message to show it's resolved."""
    if not _running or _app is None or _bot_loop is None:
        return

    from row_bot.channels.approval import resolution_words

    icon, _space, label = resolution_words(status).partition(" ")
    source_txt = f" (from {source})" if source else ""

    async def _edit():
        from row_bot.channels.telegram import _owner_id
        chat_id = _owner_id()
        if chat_id is None:
            return
        try:
            await _app.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=f"{icon} <b>{label}</b>{source_txt}",
                parse_mode="HTML",
            )
        except Exception as exc:
            log.warning("Could not edit approval message %d: %s", message_id, exc)
        with _pending_lock:
            _pending_task_approvals.pop(message_id, None)

    future = asyncio.run_coroutine_threadsafe(_edit(), _bot_loop)
    try:
        future.result(timeout=15)
    except Exception:
        pass


def send_photo(chat_id: int, file_path: str, *, caption: str | None = None) -> None:
    """Send a photo to a Telegram chat from *outside* the handler context.

    Parameters
    ----------
    chat_id : int
        Telegram chat / user ID.
    file_path : str
        Absolute path to a local image file (PNG, JPG, etc.).
    caption : str, optional
        Optional caption text displayed below the photo.
    """
    if not _running or _app is None:
        raise RuntimeError("Telegram bot is not running — cannot send photo")
    if _bot_loop is None or not _bot_loop.is_running():
        raise RuntimeError("Telegram bot event loop is not available")

    async def _send():
        with open(file_path, "rb") as f:
            await _app.bot.send_photo(chat_id=chat_id, photo=f, caption=caption)

    future = asyncio.run_coroutine_threadsafe(_send(), _bot_loop)
    future.result(timeout=60)


def send_document(chat_id: int, file_path: str, *, caption: str | None = None) -> None:
    """Send a document/file to a Telegram chat from *outside* the handler context.

    Parameters
    ----------
    chat_id : int
        Telegram chat / user ID.
    file_path : str
        Absolute path to the file to send.
    caption : str, optional
        Optional caption text displayed with the document.
    """
    if not _running or _app is None:
        raise RuntimeError("Telegram bot is not running — cannot send document")
    if _bot_loop is None or not _bot_loop.is_running():
        raise RuntimeError("Telegram bot event loop is not available")

    import os as _os
    filename = _os.path.basename(file_path)

    async def _send():
        with open(file_path, "rb") as f:
            await _app.bot.send_document(
                chat_id=chat_id, document=f, filename=filename, caption=caption,
            )

    future = asyncio.run_coroutine_threadsafe(_send(), _bot_loop)
    future.result(timeout=60)


# ──────────────────────────────────────────────────────────────────────
# Channel ABC implementation
# ──────────────────────────────────────────────────────────────────────

# Alias to avoid name collision with class methods
_send_photo_fn = send_photo
_send_document_fn = send_document


class TelegramChannel(Channel):
    """Telegram channel adapter implementing the Channel ABC.

    Delegates to the module-level functions above for full backward compat.
    """

    @property
    def name(self) -> str:
        return "telegram"

    @property
    def display_name(self) -> str:
        return "Telegram"

    @property
    def icon(self) -> str:
        return "send"

    @property
    def setup_guide(self) -> str:
        return (
            "### Quick Setup\n"
            "1. Message [@BotFather](https://t.me/BotFather) → `/newbot`\n"
            "2. Copy the **Bot Token** and paste it: Row-Bot checks it with Telegram and names the bot\n"
            "3. Click **Connect Telegram**\n"
            "4. Choose **Get pairing code** and send the code to your bot, so it answers only you"
        )

    @property
    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            photo_in=True,
            voice_in=True,
            document_in=True,
            photo_out=True,
            document_out=True,
            buttons=True,
            streaming=True,
            typing=True,
            reactions=True,
            slash_commands=False,
        )

    @property
    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(
                key="bot_token",
                label="Bot token",
                field_type="password",
                storage="env",
                env_key="TELEGRAM_BOT_TOKEN",
                # No helper: the connect guide's step says it comes from @BotFather.
                help_text="",
            ),
            ConfigField(
                key="user_id",
                label="Your Telegram user ID",
                field_type="text",
                storage="env",
                env_key="TELEGRAM_USER_ID",
                # No helper: the connect guide's step says it is optional, instead of pairing.
                help_text="",
            ),
            voice_replies.voice_replies_field(),
        ]

    def check_secret(self, key: str, value: str) -> str | None:
        from row_bot.channels.base import ChannelSecretRejected

        value = value.strip()
        if key == "bot_token":
            if not _TOKEN_SHAPE.fullmatch(value):
                raise ChannelSecretRejected(
                    "A bot token is a number, a colon, then letters (123456789:AAE…). Copy all of it from "
                    "@BotFather's message."
                )
            return check_bot_token(value)
        if key == "user_id" and not (value.isdigit() and len(value) <= 20):
            raise ChannelSecretRejected("Your user ID is a number, like 123456789.")
        return None

    async def start(self) -> bool:
        return await start_bot()

    async def stop(self) -> None:
        await stop_bot()

    def is_configured(self) -> bool:
        return is_configured()

    def is_running(self) -> bool:
        return is_running()

    def get_default_target(self) -> int:
        uid = _owner_id()
        if uid is None:
            raise RuntimeError("No Telegram account yet: pair from Telegram or set TELEGRAM_USER_ID")
        return uid

    def send_message(self, target: str | int, text: str) -> None:
        send_outbound(int(target), text)

    def send_photo(self, target: str | int, file_path: str,
                   caption: str | None = None) -> None:
        _send_photo_fn(int(target), file_path, caption=caption)

    def send_document(self, target: str | int, file_path: str,
                      caption: str | None = None) -> None:
        _send_document_fn(int(target), file_path, caption=caption)

    def send_approval_request(self, target: str | int,
                              interrupt_data: Any,
                              config: dict) -> str | None:
        """Send a task approval request with inline buttons to Telegram."""
        task_name = config.get("task_name", "Unknown task")
        resume_token = config.get("resume_token", "")
        message = config.get("message", "Approval required to continue.")
        from row_bot.channels.approval import question_of

        msg_ref = send_task_approval(int(target), resume_token, task_name, message,
                                     question=question_of(interrupt_data), whole=config.get("whole") is not False)
        return msg_ref

    def update_approval_message(self, message_ref: str,
                                status: str,
                                source: str = "") -> None:
        """Edit the Telegram approval message to show resolution."""
        try:
            _update_approval_msg(int(message_ref), status, source)
        except Exception as exc:
            log.warning("Failed to update Telegram approval message: %s", exc)


# ──────────────────────────────────────────────────────────────────────
# Register with channel registry
# ──────────────────────────────────────────────────────────────────────
_tg_channel = TelegramChannel()

try:
    from row_bot.channels import registry as _ch_registry
    _ch_registry.register(_tg_channel)
except Exception:
    pass  # registry not yet available (shouldn't happen)
