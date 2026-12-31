"""
Row-Bot – Discord Channel Adapter
===================================
Discord bot using discord.py with Gateway Intents (WebSocket).

Setup:
    1. Go to https://discord.com/developers/applications → **New Application**
    2. Under **Bot**, turn on **Message Content Intent**, choose **Reset Token** and copy it
    3. Paste the **Bot Token** in Settings › Apps › Discord
    4. Row-Bot builds the invite link from the token (its first part is the application ID), with the bot and
       slash-command scopes and the permissions it uses (``INVITE_PERMISSIONS``); open it to add the bot
    5. (Optional) Set your Discord User ID for DM-only access control

Required keys (stored via api_keys):
    DISCORD_BOT_TOKEN  – Bot token from Developer Portal
    DISCORD_USER_ID    – Your Discord user ID (optional, for access control)
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import queue
import threading
import time
from pathlib import Path
from typing import Any

from row_bot.channels.agent_output import break_before_tool, take_back_if_withdrawn
from row_bot.channels.approval import NO_LONGER_PENDING
from row_bot.channels.base import (
    Channel,
    ChannelCapabilities,
    ChannelSecretRejected,
    ChannelStartRefused,
    ConfigField,
)
from row_bot.channels.auth_store import get_channel_secret
from row_bot.channels import commands as ch_commands
from row_bot.channels import auth as ch_auth
from row_bot.channels import conversations as ch_conversations
from row_bot.channels import runtime as ch_runtime
from row_bot.channels.streaming import (
    ChannelDeliveryResult,
    confirmed_channel_effect,
    ChannelStreamConfig,
    ChannelStreamConsumer,
    consume_channel_producer,
)

log = logging.getLogger("row_bot.discord")


def _agent_mod():
    import row_bot.agent as agent_mod

    return agent_mod

# ──────────────────────────────────────────────────────────────────────
# Module-level state
# ──────────────────────────────────────────────────────────────────────
_client = None                          # discord.Client
_running = False
_bot_loop: asyncio.AbstractEventLoop | None = None
_bot_thread: threading.Thread | None = None
_start_refusal = ""                     # why Discord refused the last start, said as its fix
_pending_interrupts: dict[str, dict] = {}   # context_key -> interrupt_data
_interrupt_by_message: dict[int, str] = {}   # approval message id -> context_key
_interrupt_by_channel: dict[int, str] = {}   # channel_id -> latest context_key
_pending_task_approvals: dict[int, dict] = {}  # message_id -> {resume_token, task_name, _ts}
_task_approval_by_channel: dict[int, int] = {}  # dm_channel_id -> message_id
_pending_lock = threading.Lock()

DISCORD_MAX_LEN = 2000  # Discord message character limit


# ──────────────────────────────────────────────────────────────────────
# Helpers — credentials
# ──────────────────────────────────────────────────────────────────────
def _get_bot_token() -> str:
    return get_channel_secret("discord", "DISCORD_BOT_TOKEN")


# What the bot asks for when it is invited: Send Messages, Attach Files, Read Message History, Add Reactions,
# Create Public Threads and Send Messages in Threads (a mention opens a thread, replies continue it).
INVITE_PERMISSIONS = (1 << 6) | (1 << 11) | (1 << 15) | (1 << 16) | (1 << 35) | (1 << 38)

_INTENT_FIX = (
    "Discord refused the Message Content intent. In the developer portal, open your app's Bot page, turn on "
    "Message Content Intent, save, then connect again."
)
_TOKEN_FIX = "Discord didn't accept this bot token. On your app's Bot page choose Reset Token, then paste the new one."


def application_id(token: str) -> str | None:
    """The application a bot token belongs to: its first part is the bot's ID, which is the application's.
    None when it isn't shaped like a bot token."""
    parts = token.strip().split(".")
    if len(parts) != 3 or not all(parts):
        return None
    try:
        decoded = base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)).decode("ascii")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    return decoded if decoded.isdigit() and 15 <= len(decoded) <= 21 else None


def invite_url(app_id: str) -> str:
    """Discord's page that adds the bot to a server the person picks, with the permissions Row-Bot uses."""
    return (
        f"https://discord.com/oauth2/authorize?client_id={app_id}"
        f"&scope=bot+applications.commands&permissions={INVITE_PERMISSIONS}"
    )


def _refusal_fix(exc: BaseException) -> str:
    """Discord's refusal to start, said as what fixes it; empty for anything else."""
    import discord

    if isinstance(exc, discord.errors.PrivilegedIntentsRequired):
        return _INTENT_FIX
    if isinstance(exc, discord.errors.LoginFailure):
        return _TOKEN_FIX
    return ""


def _get_allowed_user_id() -> int | None:
    raw = get_channel_secret("discord", "DISCORD_USER_ID")
    if raw.strip().isdigit():
        return int(raw.strip())
    return None


# ──────────────────────────────────────────────────────────────────────
# Configuration & lifecycle helpers
# ──────────────────────────────────────────────────────────────────────
def is_configured() -> bool:
    return bool(_get_bot_token())


def is_running() -> bool:
    return _running


# ──────────────────────────────────────────────────────────────────────
# Thread management
# ──────────────────────────────────────────────────────────────────────
# In a server, each Discord thread is its own Row-Bot conversation. A mention
# in a channel starts one: Row-Bot opens a thread from the message and replies
# there. Where it can't (no permission, or a channel type without threads), the
# channel keeps one rolling conversation that /new moves to a fresh one. A DM
# has one rolling conversation too.
_DEFAULT_CONVERSATION_NAME = "🎮 Discord conversation"
_THREAD_NAME_LIMIT = 90  # Discord allows 100
_thread_fallback_logged: set[int] = set()
_thread_creation_failed: set[int] = set()


def _make_thread_id(channel_id: int | str) -> str:
    return f"discord_{channel_id}"


def _conversation(
    channel_id: int | str,
    *,
    name: str = _DEFAULT_CONVERSATION_NAME,
    shared: bool = True,
) -> ch_conversations.ChannelConversation:
    return ch_conversations.ChannelConversation(
        channel="discord",
        key=str(channel_id),
        default_thread_id=_make_thread_id(channel_id),
        name=name,
        target=str(channel_id),
        shared=shared,
    )


def _get_or_create_thread(
    channel_id: int | str, *, name: str = _DEFAULT_CONVERSATION_NAME, shared: bool = True,
) -> str:
    """Return the Row-Bot thread for a DM, a Discord thread, or a channel without threads.

    ``shared``: anything but a DM is shared with the people in the server (Auto at most).
    """
    return ch_conversations.current_thread(_conversation(channel_id, name=name, shared=shared))


def _new_thread(channel_id: int | str, *, shared: bool = True) -> str:
    """Move a DM, a Discord thread or a channel to a fresh Row-Bot conversation."""
    return ch_conversations.start_new_thread(_conversation(channel_id, shared=shared))


def _channel_kind(channel) -> str:
    """``"dm"``, ``"thread"`` or ``"guild"`` (a server channel)."""
    try:
        import discord
    except Exception:
        return "guild"
    channel_type = getattr(channel, "type", None)
    if isinstance(channel, discord.DMChannel) or channel_type == discord.ChannelType.private:
        return "dm"
    thread_types = {
        discord.ChannelType.public_thread,
        discord.ChannelType.private_thread,
        discord.ChannelType.news_thread,
    }
    if isinstance(channel, discord.Thread) or channel_type in thread_types:
        return "thread"
    return "guild"


def _conversation_name(channel, text: str = "") -> str:
    if _channel_kind(channel) == "thread":
        label = str(getattr(channel, "name", "") or "").strip() or ch_conversations.first_words(text)
        if label:
            return f"🎮 Discord – {label}"
    return _DEFAULT_CONVERSATION_NAME


def _thread_title(text: str) -> str:
    words = ch_conversations.first_words(text, limit=_THREAD_NAME_LIMIT)
    return words or "Row-Bot conversation"


def _can_start_threads(channel) -> bool:
    """Whether a server channel takes threads and Row-Bot may start them there."""
    try:
        import discord

        if getattr(channel, "type", None) not in {discord.ChannelType.text, discord.ChannelType.news}:
            return False
    except Exception:
        return False
    permissions_for = getattr(channel, "permissions_for", None)
    me = getattr(getattr(channel, "guild", None), "me", None)
    if me is None or not callable(permissions_for):
        return True  # unknown: try, and fall back if Discord refuses
    try:
        permissions = permissions_for(me)
    except Exception:
        return True
    return bool(getattr(permissions, "create_public_threads", True)) and bool(
        getattr(permissions, "send_messages_in_threads", True)
    )


async def _conversation_channel(message, text: str):
    """Where a message's conversation lives.

    A mention in a server channel opens a Discord thread from the message when
    it can; otherwise (and in a DM or a thread) it is the message's channel.
    """
    channel = message.channel
    if _channel_kind(channel) != "guild":
        return channel
    channel_id = int(getattr(channel, "id", 0) or 0)
    if channel_id in _thread_creation_failed:
        reason = "Discord refused before"
    elif not _can_start_threads(channel):
        reason = "no permission to start threads, or the channel has none"
    else:
        try:
            return await message.create_thread(name=_thread_title(text))
        except Exception as exc:
            _thread_creation_failed.add(channel_id)
            reason = type(exc).__name__
    if channel_id not in _thread_fallback_logged:
        _thread_fallback_logged.add(channel_id)
        log.info(
            "Discord channel %s keeps one rolling conversation (%s); /new starts a fresh one",
            channel_id,
            reason,
        )
    return channel


def _drop_discord_interrupts(channel_id: int) -> None:
    """Forget the approvals a conversation was waiting on once /new leaves it."""
    with _pending_lock:
        keys = [
            key for key, pending in _pending_interrupts.items()
            if int(pending.get("channel_id") or 0) == int(channel_id)
        ]
        for key in keys:
            _pending_interrupts.pop(key, None)
            if _interrupt_by_channel.get(int(channel_id)) == key:
                _interrupt_by_channel.pop(int(channel_id), None)
            for msg_id, mapped_key in list(_interrupt_by_message.items()):
                if mapped_key == key:
                    _interrupt_by_message.pop(msg_id, None)


# ──────────────────────────────────────────────────────────────────────
# Agent execution
# ──────────────────────────────────────────────────────────────────────
def build_channel_runtime_config(config: dict, purpose: str) -> dict:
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


def _run_agent_sync(user_text: str, config: dict,
                    event_queue=None) -> tuple[str, dict | None, list[bytes]]:
    from row_bot.tools import registry as tool_registry
    from row_bot.channels.media_capture import grab_vision_capture, grab_generated_images, grab_generated_videos

    agent_mod = _agent_mod()
    config = build_channel_runtime_config(config, "message")
    from row_bot.channels.media_capture import forget_earlier_media

    forget_earlier_media(config)  # Only what this turn makes goes out with its reply (R17).
    from row_bot.channels import runtime as orchestration_runtime

    user_text = orchestration_runtime.inbound(user_text)  # Pasted keys kept out (V17b).
    config = orchestration_runtime.prepare_channel_turn_config(config, user_text)
    enabled = [t.name for t in tool_registry.get_enabled_tools()]
    full_answer: list[str] = []
    tool_reports: list[str] = []
    reasoning_notices: list[str] = []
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
            reasoning_notices.append(str((payload or {}).get("message") or "Provider default reasoning was used."))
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

    from row_bot.channels.agent_output import assemble_agent_answer

    answer = assemble_agent_answer("".join(full_answer), tool_reports, reasoning_notices,
                                   paused=interrupt_data is not None)

    if event_queue is not None:
        event_queue.put(None)  # sentinel

    captured_images: list[bytes] = []
    captured_video_paths: list[str] = []
    if used_vision:
        img = grab_vision_capture(config)
        if img:
            captured_images.append(img)
    if used_image_gen:
        captured_images.extend(grab_generated_images(config))
    if used_video_gen:
        captured_video_paths.extend(grab_generated_videos(config))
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
    from row_bot.tools import registry as tool_registry
    from row_bot.channels.media_capture import grab_vision_capture, grab_generated_images, grab_generated_videos

    enabled = [t.name for t in tool_registry.get_enabled_tools()]
    full_answer: list[str] = []
    tool_reports: list[str] = []
    reasoning_notices: list[str] = []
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
        elif event_type == "interrupt":
            interrupt_data = payload
        elif event_type == "reasoning_fallback":
            reasoning_notices.append(str((payload or {}).get("message") or "Provider default reasoning was used."))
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

    from row_bot.channels.agent_output import assemble_agent_answer

    answer = assemble_agent_answer("".join(full_answer), tool_reports, reasoning_notices,
                                   paused=interrupt_data is not None)

    if event_queue is not None:
        event_queue.put(None)

    captured_images: list[bytes] = []
    captured_video_paths: list[str] = []
    if used_vision:
        img = grab_vision_capture(config)
        if img:
            captured_images.append(img)
    if used_image_gen:
        captured_images.extend(grab_generated_images(config))
    if used_video_gen:
        captured_video_paths.extend(grab_generated_videos(config))
    return answer or ("" if interrupt_data else "_(No response)_"), interrupt_data, captured_images, captured_video_paths


# ──────────────────────────────────────────────────────────────────────
# Message sending
# ──────────────────────────────────────────────────────────────────────
def _split_message(text: str, max_len: int = DISCORD_MAX_LEN) -> list[str]:
    """Split text into Discord-friendly chunks."""
    if len(text) <= max_len:
        return [text]

    parts = []
    while text:
        if len(text) <= max_len:
            parts.append(text)
            break
        # Try to split at code block first, then paragraph, then line
        idx = text.rfind("\n\n", 0, max_len)
        if idx < max_len // 3:
            idx = text.rfind("\n", 0, max_len)
        if idx < max_len // 4:
            idx = text.rfind(" ", 0, max_len)
        if idx < max_len // 4:
            idx = max_len
        parts.append(text[:idx])
        text = text[idx:].lstrip()
    return parts


class DiscordStreamTransport:
    """Discord edit-stream transport for the shared channel streaming engine."""

    transport_name = "discord:edit"

    def __init__(self, channel) -> None:
        self.channel = channel

    async def send_typing(self) -> None:
        try:
            await self.channel.typing()  # discord.py 2 has no trigger_typing(); awaiting typing() shows it once (S18).
        except Exception:
            pass

    @confirmed_channel_effect
    async def start(self, text: str):
        return await self.channel.send(str(text or ""))

    @confirmed_channel_effect
    async def update(self, handle, text: str, *, final: bool = False):
        return await handle.edit(content=str(text or ""))

    @confirmed_channel_effect
    async def send_final(self, text: str) -> list[Any]:
        refs: list[Any] = []
        for chunk in self.split_text(str(text or "")):
            sent = await self.channel.send(chunk)
            refs.append(getattr(sent, "id", sent))
        return refs

    async def cleanup_preview(self, handle) -> None:
        try:
            await handle.delete()
        except Exception:
            pass

    def split_text(self, text: str) -> list[str]:
        return _split_message(str(text or ""))


def _discord_context_key(channel_id: int, thread_id: int | None = None) -> str:
    suffix = str(thread_id or "")
    return f"{int(channel_id)}:{suffix}" if suffix else str(int(channel_id))


def _store_discord_interrupt(
    *,
    channel_id: int,
    interrupt_data: Any,
    config: dict,
    thread_id: int | None = None,
    message_id: int | None = None,
    question_progress: dict | None = None,
    how: dict | None = None,
) -> str:
    """Keep a waiting request; ``how`` it may be answered comes from ``approval.answerable``."""
    import time as _time

    context_key = _discord_context_key(channel_id, thread_id)
    with _pending_lock:
        _pending_interrupts[context_key] = {
            **(how or {}),
            "data": interrupt_data,
            "config": config,
            "channel_id": int(channel_id),
            "thread_id": thread_id,
            "message_id": message_id,
            "_ts": _time.time(),
            **({"question_progress": question_progress} if question_progress is not None else {}),
        }
        _interrupt_by_channel[int(channel_id)] = context_key
        for older in [ident for ident, key in _interrupt_by_message.items() if key == context_key]:
            _interrupt_by_message.pop(older)  # An earlier card's buttons never answer this request.
        if message_id is not None:
            _interrupt_by_message[int(message_id)] = context_key
    return context_key


def _peek_discord_interrupt(channel_id: int, thread_id: int | None = None) -> dict | None:
    with _pending_lock:
        exact_key = _discord_context_key(channel_id, thread_id)
        pending = _pending_interrupts.get(exact_key)
        if pending is not None:
            return pending
        context_key = _interrupt_by_channel.get(int(channel_id))
        return _pending_interrupts.get(context_key) if context_key else None


def _pop_discord_interrupt(
    *,
    channel_id: int,
    thread_id: int | None = None,
    message_id: int | None = None,
) -> dict | None:
    """Take a pending approval. ``message_id``: the card whose button was pressed, which answers only its own."""
    with _pending_lock:
        context_key = None
        if message_id is not None:
            context_key = _interrupt_by_message.pop(int(message_id), None)
            if context_key is None:
                return None
        if context_key is None:
            exact_key = _discord_context_key(channel_id, thread_id)
            if exact_key in _pending_interrupts:
                context_key = exact_key
        if context_key is None:
            context_key = _interrupt_by_channel.get(int(channel_id))
        if context_key is None:
            return None
        pending = _pending_interrupts.pop(context_key, None)
        if pending:
            _interrupt_by_channel.pop(int(pending.get("channel_id") or channel_id), None)
            for msg_id, mapped_key in list(_interrupt_by_message.items()):
                if mapped_key == context_key:
                    _interrupt_by_message.pop(msg_id, None)
        return pending


def _discord_literal(text: str) -> str:
    """*text* as Discord shows it unchanged: its Markdown signs escaped, so none formats or hides a word, and the "<"
    of what it draws as something else (a person, a channel, a time)."""
    try:
        from discord.utils import escape_markdown
    except ImportError:
        return text
    return escape_markdown(text).replace("<", "\\<")


async def _send_discord_approval(channel, words, make_view, *, in_app: bool = False) -> tuple[Any, bool, Any]:
    """Send one approval, all of it, with its buttons under its last message only: that message, whether it may be
    approved there, and what was sent. ``make_view(approve)``: its buttons, or None without discord.py's views."""
    from row_bot.channels import approval as approval_helpers

    how = "\n\nReply yes or no."
    messages = approval_helpers.approval_messages(words.text, words.whole, limit=DISCORD_MAX_LEN - len(how),
                                                  size=lambda text: len(_discord_literal(text)), in_app=in_app)

    async def last(text: str, approve: bool) -> Any:
        view = make_view(approve)
        words_shown = _discord_literal(text) + ("" if view is not None else how if approve else "\n\nReply no.")
        return await channel.send(words_shown, **({"view": view} if view is not None else {}))

    sent, approve = await approval_helpers.deliver_approval_async(
        messages, lambda text: channel.send(_discord_literal(text)), last)
    return sent, approve, messages


def _discord_channel_thread_id(channel) -> int | None:
    return int(getattr(channel, "id", 0) or 0) if getattr(channel, "type", None) else None


def _make_discord_interrupt_view(approve: bool = True):
    """Approve and Deny, or Deny alone under a request that isn't shown whole."""
    try:
        import discord
    except Exception:
        return None
    ui = getattr(discord, "ui", None)
    if ui is None or not hasattr(ui, "View") or not hasattr(ui, "button"):
        return None

    class InterruptApprovalView(ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=3600)

        @ui.button(
            label="Approve",
            style=discord.ButtonStyle.success,
            custom_id="rowbot_interrupt_approve",
        )
        async def approve(self, interaction, _button) -> None:
            try:
                await interaction.response.defer()
            except Exception:
                pass
            await _handle_discord_interrupt_button(
                interaction.channel,
                interaction.message,
                approved=True,
                user_id=getattr(interaction.user, "id", None),
            )

        @ui.button(
            label="Deny",
            style=discord.ButtonStyle.danger,
            custom_id="rowbot_interrupt_deny",
        )
        async def deny(self, interaction, _button) -> None:
            try:
                await interaction.response.defer()
            except Exception:
                pass
            await _handle_discord_interrupt_button(
                interaction.channel,
                interaction.message,
                approved=False,
                user_id=getattr(interaction.user, "id", None),
            )

    return _deny_only(InterruptApprovalView(), approve)


def _make_discord_task_approval_view(approve: bool = True):
    """Approve and Deny, or Deny alone under a request that isn't shown whole."""
    try:
        import discord
    except Exception:
        return None
    ui = getattr(discord, "ui", None)
    if ui is None or not hasattr(ui, "View") or not hasattr(ui, "button"):
        return None

    class TaskApprovalView(ui.View):
        def __init__(self) -> None:
            super().__init__(timeout=3600)

        @ui.button(
            label="Approve",
            style=discord.ButtonStyle.success,
            custom_id="rowbot_task_approve",
        )
        async def approve(self, interaction, _button) -> None:
            try:
                await interaction.response.defer()
            except Exception:
                pass
            await _handle_discord_task_approval_button(
                interaction.channel,
                interaction.message,
                approved=True,
                user_id=getattr(interaction.user, "id", None),
            )

        @ui.button(
            label="Deny",
            style=discord.ButtonStyle.danger,
            custom_id="rowbot_task_deny",
        )
        async def deny(self, interaction, _button) -> None:
            try:
                await interaction.response.defer()
            except Exception:
                pass
            await _handle_discord_task_approval_button(
                interaction.channel,
                interaction.message,
                approved=False,
                user_id=getattr(interaction.user, "id", None),
            )

    return _deny_only(TaskApprovalView(), approve)


def _deny_only(view, approve: bool):
    if not approve:
        view.remove_item(next(item for item in view.children if item.custom_id.endswith("_approve")))
    return view


def _make_discord_question_view(item: dict, progress: dict):
    """Row-Bot's question (S19) as Discord buttons: one per option (toggles for several) on the first row, then
    Done and Skip, each ``rowbot_q:<token>:<step>:<choice>``. ``None`` without discord.py's views."""
    try:
        import discord
    except Exception:
        return None
    ui = getattr(discord, "ui", None)
    if ui is None or not hasattr(ui, "View") or not hasattr(ui, "Button"):
        return None
    from row_bot.channels import approval as approval_helpers

    view = ui.View(timeout=None)
    prefix = f"{progress['token']}:{progress['step']}:"
    for label, choice in approval_helpers.question_buttons(item, progress):
        style = discord.ButtonStyle.primary if choice == "d" else discord.ButtonStyle.secondary  # Done stands out.
        button = ui.Button(label=label[:80], style=style, custom_id=f"rowbot_q:{prefix}{choice}",
                           row=0 if choice.isdigit() else 1)

        async def pressed(interaction, value: str = prefix + choice) -> None:
            try:
                await interaction.response.defer()
            except Exception:
                pass
            await _handle_discord_question_button(interaction.channel, interaction.message, value,
                                                  user_id=getattr(interaction.user, "id", None))

        button.callback = pressed
        view.add_item(button)
    return view


async def _show_discord_question(channel, entry: dict, message_id: int) -> None:
    """The card moves on to its question's next step (or shows a toggle), in place."""
    from row_bot.channels import approval as approval_helpers

    item = approval_helpers.question_of(entry["data"])
    progress = approval_helpers.question_progress(entry)
    try:
        await channel.get_partial_message(int(message_id)).edit(
            content=approval_helpers.question_card_text(item, progress["step"]),
            view=_make_discord_question_view(item, progress))
    except Exception:
        log.warning("A Discord question card could not be updated", exc_info=True)


async def _close_discord_card(channel, message_id: int, text: str) -> None:
    """A card is done: it shows *text*, with no buttons left to tap."""
    try:
        await channel.get_partial_message(int(message_id)).edit(content=text, view=None)
    except Exception:
        log.debug("A Discord card could not be closed", exc_info=True)


async def _handle_discord_question_button(channel, message, value: str, *, user_id: int | None) -> None:
    """A tap on Row-Bot's question card (S19): pick, toggle, Done or Skip, for the step its buttons belong to."""
    from row_bot.channels import approval as approval_helpers

    if not _pressed_by_owner(user_id):
        return
    try:
        token, step_text, choice = value.split(":")
        step = int(step_text)
    except ValueError:
        return
    message_id = int(getattr(message, "id", 0))
    with _pending_lock:
        task = _pending_task_approvals.get(message_id)
        interrupt = _pending_interrupts.get(_interrupt_by_message.get(message_id, ""))
        pending = next((entry for entry in (task, interrupt)
                        if entry is not None and entry.get("question_progress", {}).get("token") == token), None)
    if pending is None:
        await _close_discord_card(channel, message_id, "This question is no longer waiting.")
        return
    state, value = approval_helpers.question_tap(pending, step, choice)
    if state in {"stale", "ignored"}:
        return  # A second tap on a step already answered (its next one is showing), or Done with none picked.
    if state in {"toggled", "next"}:
        await _show_discord_question(channel, pending, message_id)
        return
    chosen = approval_helpers.answered_text(pending["data"], value)
    if pending is task:
        with _pending_lock:
            taken = _pending_task_approvals.pop(message_id, None)
            if taken is not None:
                _task_approval_by_channel.pop(int(taken.get("dm_channel_id") or getattr(channel, "id", 0)), None)
        if taken is None:
            await _close_discord_card(channel, message_id, "This question is no longer waiting.")
            return
        from row_bot.tasks import respond_to_approval

        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(task["resume_token"], state == "answered", answer=value,
                                              note="Answered via Discord", source="discord"))
        await _close_discord_card(channel, message_id, chosen if result else "This question can no longer be answered.")
        return
    if _pop_discord_interrupt(channel_id=int(getattr(channel, "id", 0)), message_id=message_id) is not pending:
        await _close_discord_card(channel, message_id, "This question is no longer waiting.")
        return
    await _close_discord_card(channel, message_id, chosen)
    await _resume_discord_interrupt(channel, pending, True,
                                    resume_values=approval_helpers.question_resume(pending["data"], value))


async def _send_discord_interrupt_approval_card(
    channel,
    interrupt_data: Any,
    config: dict,
) -> int | None:
    from row_bot.channels import approval as approval_helpers

    item = approval_helpers.question_of(interrupt_data)
    channel_id = int(getattr(channel, "id", 0))
    if item is None:
        return await _send_discord_turn_approval(channel, channel_id, interrupt_data, config)
    # Row-Bot's question (N4): a button per option (S19), or numbered text answered by reply.
    progress = approval_helpers.start_question({})
    view = _make_discord_question_view(item, progress)
    if view is None:
        progress = None
    text = (approval_helpers.question_card_text(item, 0) if view is not None
            else approval_helpers.interrupt_prompt(interrupt_data, ""))
    sent = await channel.send(text, **({"view": view} if view is not None else {}))
    message_id = getattr(sent, "id", None)
    _store_discord_interrupt(
        channel_id=channel_id,
        interrupt_data=interrupt_data,
        config=config,
        thread_id=None,
        message_id=int(message_id) if message_id is not None else None,
        question_progress=progress if message_id is not None else None,
    )
    return int(message_id) if message_id is not None else None


async def _send_discord_turn_approval(channel, channel_id: int, interrupt_data: Any, config: dict) -> int | None:
    """Ask for a turn's approval, all of it, with the buttons on its last message."""
    from row_bot.channels import approval as approval_helpers

    with approval_helpers.sending("discord", channel_id):
        with _pending_lock:
            # With the one this replaces, if any: a yes may still be on its way for that.
            others = [_pending_interrupts.pop(_discord_context_key(channel_id), None),
                      _waiting_task_approval(channel_id)]
        try:
            sent, approve, messages = await _send_discord_approval(
                channel, approval_helpers.asked_words(interrupt_data), _make_discord_interrupt_view)
            how = {**approval_helpers.answerable(messages, others, ("discord", channel_id)), "approve": approve}
            message_id = getattr(sent, "id", None)
        except Exception:
            # Nothing got through. It still waits, so the person's next message is told about it, with only no.
            messages = approval_helpers.approval_messages("", False, limit=DISCORD_MAX_LEN)
            how = {**approval_helpers.answerable(messages, others, ("discord", channel_id)),
                   "refusal": f"{approval_helpers.NOT_ALL_SENT} {approval_helpers.ASK_IN_APP}"}
            message_id = None
            log.error("An approval request couldn't be sent to Discord", exc_info=True)
        _store_discord_interrupt(channel_id=channel_id, interrupt_data=interrupt_data, config=config, thread_id=None,
                                 message_id=int(message_id) if message_id is not None else None, how=how)
    return int(message_id) if message_id is not None else None


def _make_discord_surface_view(buttons: list[tuple[str, str]]):
    """An interface's buttons as a Discord view (G7): one button per action, ``rowbot_ui:<token>``."""
    try:
        import discord
    except Exception:
        return None
    ui = getattr(discord, "ui", None)
    if ui is None or not hasattr(ui, "View") or not hasattr(ui, "Button"):
        return None
    from row_bot.channels import surface_buttons

    view = ui.View(timeout=surface_buttons.TOKEN_SECONDS)
    for label, token in buttons:
        button = ui.Button(label=label[:80], style=discord.ButtonStyle.secondary, custom_id=f"rowbot_ui:{token}")

        async def pressed(interaction, token: str = token) -> None:
            try:
                await interaction.response.defer()
            except Exception:
                pass
            await _handle_discord_surface_button(interaction.channel, token,
                                                 user_id=getattr(interaction.user, "id", None))

        button.callback = pressed
        view.add_item(button)
    return view


async def _send_discord_surface_buttons(channel, thread_id: str) -> None:
    """After a reply that drew an interface, the photos of the products it showed (one message, numbered as the
    words number them), then its buttons; nothing when it has neither."""
    import io

    from row_bot.channels import surface_buttons

    try:
        import discord
    except Exception:
        discord = None
    for album in await asyncio.to_thread(surface_buttons.albums, thread_id) if discord is not None else []:
        try:
            await channel.send(" · ".join(photo.caption for photo in album), files=[
                discord.File(io.BytesIO(photo.data), filename=photo.filename, description=photo.caption)
                for photo in album])
        except Exception:
            log.warning("A reply's product photos could not be sent to Discord", exc_info=True)
    for offer in surface_buttons.offers("discord", thread_id):
        view = _make_discord_surface_view(offer.buttons)
        if view is None:
            return
        try:
            await channel.send(f"**{offer.title}**", view=view)
        except Exception:
            log.warning("An interface's buttons could not be sent to Discord", exc_info=True)


async def _handle_discord_surface_button(channel, token: str, *, user_id: int | None) -> None:
    """A tap on an interface's button (G7): the person's press, answered in this channel's conversation."""
    from row_bot.channels import surface_buttons

    if not _pressed_by_owner(user_id):
        return
    if _peek_discord_interrupt(int(getattr(channel, "id", 0))) is not None:
        await channel.send("Answer the waiting approval or question first.")
        return
    thread_id = _get_or_create_thread(channel.id, shared=_channel_kind(channel) != "dm")
    try:
        press = surface_buttons.take(token, channel="discord", thread_id=thread_id)
    except surface_buttons.Refused as refused:
        await channel.send(str(refused))
        return
    with surface_buttons.answering(thread_id) as free:
        if not free:
            await channel.send("Row-Bot is still answering your last press.")
            return
        await channel.send(f"👉 **{press.label}**")
        config = {"configurable": {"thread_id": thread_id}}
        try:
            answer, interrupt_data, images, videos, delivery = await _stream_agent_turn_to_discord(
                channel, press.model_text, surface_buttons.press_config(config, press),
            )
        except Exception as exc:
            log.error("Agent error for an interface press in %s: %s", getattr(channel, "id", ""), exc)
            await channel.send(f"⚠️ Error: {exc}")
            return
        if ch_runtime.channel_turn_is_suspended(answer):
            return
        if answer and not delivery.delivered and not delivery.uncertain:
            for part in _split_message(answer):
                await channel.send(part)
        await _send_captured_media(channel, images, videos)
        if interrupt_data:
            await _send_discord_interrupt_approval_card(channel, interrupt_data, config)
        else:
            await _send_discord_surface_buttons(channel, thread_id)


def _pressed_by_owner(user_id: int | None) -> bool:
    """Whether the person who pressed a button may answer it: the paired owner, as for messages.

    Anyone in a server channel can press a button the bot posted, so a press by anyone else is ignored and
    leaves the approval pending.
    """
    if user_id is not None and _is_authorised(int(user_id)):
        return True
    log.warning("Ignored a Discord approval button pressed by someone other than the paired owner")
    return False


async def _handle_discord_interrupt_button(channel, message, *, approved: bool, user_id: int | None) -> None:
    if not _pressed_by_owner(user_id):
        return
    channel_id = int(getattr(channel, "id", 0))
    message_id = getattr(message, "id", None)
    from row_bot.channels import approval as approval_helpers

    with _pending_lock:
        waits = _pending_interrupts.get(_interrupt_by_message.get(int(message_id or 0), ""))
    if approved and not approval_helpers.may_approve(waits):
        await channel.send(waits["refusal"])
        return
    pending = _pop_discord_interrupt(
        channel_id=channel_id,
        message_id=int(message_id) if message_id is not None else None,
    )
    if pending is None:
        try:
            await message.edit(content=NO_LONGER_PENDING, view=None)
        except Exception:
            pass
        return

    action = "Approved" if approved else "Denied"
    try:
        await message.edit(content=f"{action} - processing...", view=None)
    except Exception:
        log.debug("Failed to update Discord interrupt approval message", exc_info=True)
    await _resume_discord_interrupt(channel, pending, approved)


async def _resume_discord_interrupt(channel, pending: dict, approved: bool, *,
                                    resume_values: dict | None = None) -> None:
    """The turn that waited on an approval or a question goes on, and its reply (and any next card) is sent."""
    try:
        from row_bot.channels import approval as approval_helpers

        config = pending.get("config", {})
        interrupt_ids = approval_helpers.extract_interrupt_ids(pending.get("data"))
        ch_runtime.resolve_goal_approval_for_config(config, approved)
        (
            answer,
            new_interrupt,
            captured_images,
            captured_video_paths,
            delivery,
        ) = await _stream_agent_resume_to_discord(
            channel,
            config,
            approved,
            interrupt_ids=interrupt_ids,
            **({"resume_values": resume_values} if resume_values is not None else {}),
        )
    except Exception as exc:
        log.error("Discord interrupt resume error: %s", exc)
        await channel.send(f"Error processing approval: {exc}")
        return

    if answer and not delivery.delivered and not delivery.uncertain:
        await _send_discord_safe_text(channel, answer)

    try:
        import discord
    except Exception:
        discord = None
    for img_bytes in captured_images:
        try:
            import io

            if discord is not None:
                f = discord.File(io.BytesIO(img_bytes), filename="image.png")
                await channel.send(file=f)
        except Exception as exc:
            log.warning("Failed to send Discord image: %s", exc)
    for vpath in captured_video_paths:
        try:
            if discord is not None:
                f = discord.File(vpath, filename="video.mp4")
                await channel.send(file=f)
        except Exception as exc:
            log.warning("Failed to send Discord video: %s", exc)

    config = pending.get("config", {})
    if new_interrupt:
        await _send_discord_interrupt_approval_card(channel, new_interrupt, config)
        return

    thread_id = ch_runtime.thread_id_from_config(config)
    await _send_discord_surface_buttons(channel, thread_id)
    if thread_id and answer:
        _goal_run_turn, _goal_send_text = _discord_goal_callbacks(channel)
        goal_result = await ch_runtime.continue_channel_goal_after_turn_async(
            channel_name="discord",
            thread_id=thread_id,
            config=config,
            assistant_text=answer,
            interrupt_data=None,
            run_turn=_goal_run_turn,
            send_text=_goal_send_text,
        )
        if goal_result.interrupt_data:
            await _send_discord_interrupt_approval_card(
                channel,
                goal_result.interrupt_data,
                config,
            )


async def _answer_discord_task_in_words(channel, message_id: int, entry: dict, decision: bool) -> None:
    from row_bot.channels import approval as approval_helpers

    with _pending_lock:
        _pending_task_approvals.pop(message_id, None)
        _forget_discord_lookup(entry, message_id, int(getattr(channel, "id", 0)))
    try:
        from row_bot.tasks import respond_to_approval

        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(entry["resume_token"], decision, source="discord",
                                              note=f"{'Approved' if decision else 'Denied'} via Discord"))
        await channel.send(f"{'✅ Approved' if decision else '❌ Denied'} — {entry['task_name']}" if result
                           else approval_helpers.not_taken_text(entry["resume_token"]))
    except Exception as exc:
        log.error("Task approval error: %s", exc)
        await channel.send(f"⚠️ Error processing approval: {exc}")


def _waiting_task_approval(channel_id: int) -> dict | None:
    """The newest helper's request waiting in a channel or DM (call with the lock held)."""
    return next((entry for key, entry in reversed(_pending_task_approvals.items())
                 if int(entry.get("dm_channel_id") or key) == channel_id), None)


def _forget_discord_lookup(info: dict, message_id: int, channel_id: int) -> None:
    """A helper's request is done: a reply no longer finds it. A newer one asked there meanwhile still is found."""
    place = int(info.get("dm_channel_id") or channel_id)
    if _task_approval_by_channel.get(place) in (None, message_id):
        _task_approval_by_channel.pop(place, None)


async def _handle_discord_task_approval_button(channel, message, *, approved: bool, user_id: int | None) -> None:
    from row_bot.channels import approval as approval_helpers

    if not _pressed_by_owner(user_id):
        return
    channel_id = int(getattr(channel, "id", 0))
    message_id = getattr(message, "id", None)
    with _pending_lock:
        # A button answers its own card's request, never another one waiting in the same place.
        info = _pending_task_approvals.get(int(message_id or 0))
        unread = approved and not approval_helpers.may_approve(info)
        if info and not unread:
            _pending_task_approvals.pop(int(message_id), None)
            _forget_discord_lookup(info, int(message_id), channel_id)
    if unread:
        await channel.send(approval_helpers.READ_IN_APP)
        return
    if info is None:
        try:
            await message.edit(content=NO_LONGER_PENDING, view=None)
        except Exception:
            pass
        return

    task_name = info.get("task_name", "Task")

    async def show(text: str) -> None:
        # The card's buttons go and it says how the request ended.
        try:
            await message.edit(content=text, view=None)
        except Exception:
            log.debug("Failed to update Discord task approval message", exc_info=True)

    # The card says what happened only once the store answered (L2): a refused press never reads "Approved".
    try:
        from row_bot.tasks import respond_to_approval

        result = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: respond_to_approval(
                info["resume_token"],
                approved,
                note=f"{'Approved' if approved else 'Denied'} via Discord",
                source="discord",
            ),
        )
        if result:
            await show(f"{approval_helpers.resolution_words('approved' if approved else 'denied')} - {task_name}")
        else:
            reply = approval_helpers.not_taken_text(info["resume_token"])
            card = approval_helpers.card_after_refusal(info["resume_token"])
            if card is not None:
                await show(card if card == approval_helpers.PAYMENT_CARD_WAITS else f"{card} - {task_name}")
            await channel.send(reply)
    except Exception as exc:
        log.error("Task approval error (button): %s", exc)
        await channel.send(f"Error processing approval: {exc}")


def _schedule_coro(coro):
    """Schedule a coroutine on the bot's event loop."""
    if _bot_loop and _bot_loop.is_running():
        return asyncio.run_coroutine_threadsafe(coro, _bot_loop)
    raise RuntimeError("Discord bot loop not running")


async def _resolve_send_channel(channel_or_user_id: int):
    """The channel, Discord thread or DM an id names (a user id opens their DM)."""
    channel = _client.get_channel(channel_or_user_id)
    if channel is not None:
        return channel
    try:
        user = await _client.fetch_user(channel_or_user_id)
        return await user.create_dm()
    except Exception:
        pass
    try:
        # A Discord thread Row-Bot hasn't seen since it started.
        return await _client.fetch_channel(channel_or_user_id)
    except Exception:
        raise RuntimeError(f"Cannot find Discord channel {channel_or_user_id}")


def send_outbound(channel_id: int, text: str) -> None:
    """Send a text message to a Discord channel, thread or DM."""
    if not _running or _client is None:
        raise RuntimeError("Discord bot is not running")

    async def _send():
        channel = await _resolve_send_channel(channel_id)

        parts = _split_message(text)
        for part in parts:
            await channel.send(part)

    fut = _schedule_coro(_send())
    fut.result(timeout=30)


def send_photo(channel_id: int, file_path: str,
               caption: str | None = None) -> None:
    """Send a photo as a file attachment in Discord."""
    if not _running or _client is None:
        raise RuntimeError("Discord bot is not running")

    async def _send():
        import discord
        channel = await _resolve_send_channel(channel_id)

        f = discord.File(file_path, filename=Path(file_path).name)
        await channel.send(content=caption or "", file=f)

    fut = _schedule_coro(_send())
    fut.result(timeout=60)


def send_document(channel_id: int, file_path: str,
                  caption: str | None = None) -> None:
    """Send a document as a file attachment in Discord."""
    send_photo(channel_id, file_path, caption)  # Same API for Discord files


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


def _discord_stream_config() -> ChannelStreamConfig:
    try:
        from row_bot.channels import config as channel_config_store

        channel_config = channel_config_store.get_all("discord")
    except Exception:
        channel_config = {}
    enabled = bool(channel_config.get("streaming.enabled", True))
    return ChannelStreamConfig(
        channel="discord",
        transport_mode=str(channel_config.get("streaming.transport", "edit") if enabled else "off"),
        update_interval_s=_cfg_float(channel_config, "streaming.update_interval_s", 1.0),
        max_stale_interval_s=_cfg_float(channel_config, "streaming.max_stale_interval_s", 4.0),
        min_update_chars=_cfg_int(channel_config, "streaming.min_update_chars", 32),
        typing_interval_s=_cfg_float(channel_config, "streaming.typing_interval_s", 8.0),
        cursor=str(channel_config.get("streaming.cursor", "...")),
        max_message_units=DISCORD_MAX_LEN,
        fresh_final_after_s=_cfg_float(channel_config, "streaming.fresh_final_after_s", 60.0),
        sparse_progress=bool(channel_config.get("streaming.sparse_progress", True)),
    )


async def _stream_agent_turn_to_discord(
    channel,
    user_text: str,
    config: dict,
) -> tuple[str, dict | None, list[bytes], list[str], ChannelDeliveryResult]:
    stream_config = _discord_stream_config()
    consumer = ChannelStreamConsumer(DiscordStreamTransport(channel), stream_config)
    result, delivery = await consume_channel_producer(
        consumer, lambda sink: _run_agent_sync(user_text, config, sink),
    )
    answer, interrupt_data, captured_images, captured_video_paths = result
    ch_runtime.persist_channel_assistant_message(
        config, answer or delivery.final_text, channel_name="discord", delivery=delivery,
    )
    return answer, interrupt_data, captured_images, captured_video_paths, delivery


async def _stream_agent_resume_to_discord(
    channel,
    config: dict,
    approved: bool,
    *,
    interrupt_ids: list[str] | None = None,
    resume_values: dict | None = None,
) -> tuple[str, dict | None, list[bytes], list[str], ChannelDeliveryResult]:
    stream_config = _discord_stream_config()
    consumer = ChannelStreamConsumer(DiscordStreamTransport(channel), stream_config)
    result, delivery = await consume_channel_producer(
        consumer, lambda sink: _resume_agent_sync(
            config, approved, interrupt_ids=interrupt_ids, event_queue=sink,
            **({"resume_values": resume_values} if resume_values else {}),
        ),
    )
    answer, interrupt_data, captured_images, captured_video_paths = result
    ch_runtime.persist_channel_assistant_message(
        config, answer or delivery.final_text, channel_name="discord", delivery=delivery,
    )
    return answer, interrupt_data, captured_images, captured_video_paths, delivery


async def _send_discord_safe_text(channel, text: str) -> None:
    for part in _split_message(str(text or "")):
        await channel.send(part)


def _discord_goal_callbacks(channel):
    state: dict[str, ChannelDeliveryResult | None] = {"delivery": None}

    async def _goal_run_turn(prompt: str, cfg: dict):
        answer, interrupt_data, captured_images, captured_video_paths, delivery = await _stream_agent_turn_to_discord(
            channel,
            prompt,
            cfg,
        )
        state["delivery"] = delivery
        try:
            import discord
        except Exception:
            discord = None
        for img_bytes in captured_images:
            try:
                import io
                if discord is not None:
                    f = discord.File(io.BytesIO(img_bytes), filename="image.png")
                    await channel.send(file=f)
            except Exception as exc:
                log.warning("Failed to send Discord image: %s", exc)
        for vpath in captured_video_paths:
            try:
                if discord is not None:
                    f = discord.File(vpath, filename="video.mp4")
                    await channel.send(file=f)
            except Exception as exc:
                log.warning("Failed to send Discord video: %s", exc)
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
        await _send_discord_safe_text(channel, message)

    return _goal_run_turn, _goal_send_text


# ──────────────────────────────────────────────────────────────────────
# Auth
# ──────────────────────────────────────────────────────────────────────
def _is_authorised(user_id: int) -> bool:
    """Check if a Discord user is authorised."""
    allowed = _get_allowed_user_id()
    if allowed is not None and user_id == allowed:
        return True
    return ch_auth.is_user_approved("discord", str(user_id))


# ──────────────────────────────────────────────────────────────────────
# Inbound message handling
# ──────────────────────────────────────────────────────────────────────
async def _on_discord_message(client, message) -> None:
    """Route a Discord message: a DM, a mention, or a reply in a thread Row-Bot is part of."""
    # Ignore bot's own messages
    if message.author == client.user:
        return

    kind = _channel_kind(message.channel)
    # Handle DMs
    if kind == "dm":
        await _process_message(client, message)
        return

    # Handle mentions in servers
    if client.user in message.mentions:
        await _process_message(client, message, is_mention=True)
        return

    # A reply in a Discord thread that is a Row-Bot conversation continues it
    # without a mention; other people talking there are left alone.
    if (
        kind == "thread"
        and not getattr(message.author, "bot", False)
        and ch_conversations.known_thread("discord", str(message.channel.id))
        and _is_authorised(message.author.id)
    ):
        await _process_message(client, message)


async def _send_captured_media(channel, images: list[bytes], video_paths: list[str]) -> None:
    try:
        import discord
    except Exception:
        return
    for img_bytes in images:
        try:
            import io
            f = discord.File(io.BytesIO(img_bytes), filename="image.png")
            await channel.send(file=f)
        except Exception as exc:
            log.warning("Failed to send Discord image: %s", exc)
    for vpath in video_paths:
        try:
            f = discord.File(vpath, filename="video.mp4")
            await channel.send(file=f)
        except Exception as exc:
            log.warning("Failed to send Discord video: %s", exc)


async def _attachment_turn_text(message, caption: str, channel) -> str | None:
    """All of a message's attachments as one user message, or ``None`` when unreadable.

    Each image still gets its vision pre-call and each voice note its
    transcription; their text results go into one agent turn.
    """
    from row_bot.channels.media import InboundAttachment, build_attachment_turn

    attachments: list[InboundAttachment] = []
    for attachment in message.attachments:
        filename = attachment.filename
        try:
            file_data = await attachment.read()
        except Exception as exc:
            log.warning("Failed to download Discord attachment %s: %s",
                         filename, exc)
            continue
        attachments.append(InboundAttachment(
            filename=filename,
            data=file_data,
            content_type=attachment.content_type or "",
        ))
    if not attachments:
        return None
    turn = await asyncio.get_event_loop().run_in_executor(
        None, lambda: build_attachment_turn(attachments, caption)
    )
    if not turn.usable:
        await channel.send(turn.notice or "⚠️ I couldn't read that attachment.")
        return None
    return turn.text


async def _process_message(client, message, is_mention: bool = False) -> None:
    user_id = message.author.id
    channel_id = message.channel.id
    text = message.content.strip()

    # Strip bot mention
    if is_mention and client.user:
        text = text.replace(f"<@{client.user.id}>", "").replace(f"<@!{client.user.id}>", "").strip()

    if not text and not message.attachments:
        return

    # Auth check
    if not _is_authorised(user_id):
        if text and ch_auth.verify_pairing_code("discord", str(user_id), text):
            await message.channel.send(
                "✅ Paired successfully! You can now chat with Row-Bot."
            )
            return
        await message.channel.send(
            "🔒 Not authorised. Send your pairing code to get started."
        )
        return

    from row_bot.channels.base import record_activity
    record_activity("discord")

    # The conversation's channel: in a server, a mention opens a Discord
    # thread for it, so it is only worked out once something needs it.
    conversation: dict[str, Any] = {}

    async def _conversation_here():
        if "channel" not in conversation:
            conversation["channel"] = await _conversation_channel(message, text)
        return conversation["channel"]

    # Slash command dispatch
    if text:
        needs_conversation = (
            ch_commands.is_thread_scoped_command(text)
            or ch_commands.command_token(text) in ch_commands.NEW_COMMAND_TOKENS
        )
        command_channel = await _conversation_here() if needs_conversation else message.channel
        _cmd_thread_id = (
            _get_or_create_thread(command_channel.id, name=_conversation_name(command_channel, text),
                                  shared=_channel_kind(command_channel) != "dm")
            if ch_commands.is_thread_scoped_command(text)
            else None
        )
        goal_start = ch_runtime.prepare_channel_goal_start(text, _cmd_thread_id)
        if goal_start is not None and _cmd_thread_id:
            config = {"configurable": {"thread_id": _cmd_thread_id}}
            _goal_run_turn, _goal_send_text = _discord_goal_callbacks(command_channel)

            await _send_discord_safe_text(command_channel, ch_runtime.format_goal_started_ack(goal_start))
            result = await ch_runtime.run_channel_goal_async(
                channel_name="discord",
                thread_id=_cmd_thread_id,
                config=config,
                first_prompt=goal_start.prompt,
                run_turn=_goal_run_turn,
                send_text=_goal_send_text,
            )
            if result.interrupt_data:
                await _send_discord_interrupt_approval_card(
                    command_channel,
                    result.interrupt_data,
                    config,
                )
            return

        def _new_conversation() -> str | None:
            _new_thread(command_channel.id, shared=_channel_kind(command_channel) != "dm")
            _drop_discord_interrupts(int(command_channel.id))
            if command_channel is not message.channel:
                return "🆕 Started a new conversation. Reply in this thread to continue it."
            if _channel_kind(command_channel) == "thread":
                return (
                    "🆕 This thread now continues in a new conversation. "
                    "The earlier one stays in Row-Bot."
                )
            return None

        cmd_response = ch_commands.dispatch(
            "discord",
            text,
            thread_id=_cmd_thread_id,
            new_conversation=_new_conversation if needs_conversation else None,
        )
        if cmd_response is not None:
            await command_channel.send(cmd_response)
            return

    # Attachments (images, files, audio) become one turn with the message's text
    name_text = text
    if message.attachments:
        attachment_text = await _attachment_turn_text(message, text, await _conversation_here())
        if attachment_text is None:
            return
        text = attachment_text

    # Check pending task approvals first (background workflows)
    from row_bot.channels import approval as approval_helpers
    with _pending_lock:
        _msg_key = _task_approval_by_channel.get(channel_id)
        task_approval = _pending_task_approvals.get(_msg_key) if _msg_key else None
        waiting = [(key, entry) for key, entry in reversed(_pending_task_approvals.items())
                   if int(entry.get("dm_channel_id") or key) == channel_id and entry.get("data") is None]
    interrupt = _peek_discord_interrupt(channel_id)
    asks_approval = interrupt is not None and approval_helpers.question_of(interrupt.get("data")) is None
    # A reply with a waiting approval's code is for that one, also while a question waits.
    coded = approval_helpers.names_one(
        text, [*([interrupt] if asks_approval else []), *(entry for _key, entry in waiting)])
    if task_approval and task_approval.get("data") is not None and not coded:
        # Row-Bot's question from a workflow or a helper (N4): one reply per question, then it goes on.
        buttons = bool(approval_helpers.question_progress(task_approval).get("token"))
        state, value = approval_helpers.question_reply(task_approval, text, numbered=not buttons)
        if state == "next" and buttons:
            await _show_discord_question(message.channel, task_approval, _msg_key)
            return
        if state in {"again", "next"}:
            await message.channel.send(value)
            return
        with _pending_lock:
            _pending_task_approvals.pop(_msg_key, None)
            _task_approval_by_channel.pop(channel_id, None)
        from row_bot.tasks import respond_to_approval
        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(task_approval["resume_token"], state == "answered", answer=value,
                                              note="Answered via Discord", source="discord"))
        done = (approval_helpers.answered_text(task_approval["data"], value) if result
                else "This question can no longer be answered.")
        if buttons:
            await _close_discord_card(message.channel, _msg_key, done)
        else:
            await message.channel.send(done)
        return
    if any(approval_helpers.said_while_sending(text, "discord", place) for place in ("", channel_id)):
        await message.channel.send(approval_helpers.STILL_SENDING)
        return
    decision = None
    if not waiting and interrupt is None and (gone := approval_helpers.old_code(text, "discord", channel_id)):
        await message.channel.send(gone)
        return
    if waiting or asks_approval:
        decision, answered, reply = approval_helpers.answer_in_words(
            text, [*([interrupt] if asks_approval else []), *(entry for _key, entry in waiting)],
            ask="There's a pending approval - use the buttons, or reply yes/no.")
        if not answered:
            await message.channel.send(reply)
            return
        if len(answered) > 1 and asks_approval:
            await message.channel.send(f"❌ Denied — {approval_helpers.request_name(interrupt)}")
        for key, entry in waiting:
            if any(entry is one for one in answered):
                await _answer_discord_task_in_words(message.channel, key, entry, decision)
        if not any(entry is interrupt for entry in answered):
            return

    # Check pending live-chat interrupts
    if interrupt:
        resume_values = None
        if approval_helpers.question_of(interrupt.get("data")) is not None:
            # Row-Bot's question (N4): one reply per question; only the question goes on with the answer.
            card_id = interrupt.get("message_id") if approval_helpers.question_progress(interrupt).get("token") else None
            state, value = approval_helpers.question_reply(interrupt, text, numbered=not card_id)
            if state == "next" and card_id:
                await _show_discord_question(message.channel, interrupt, card_id)
                return
            if state in {"again", "next"}:
                await message.channel.send(value)
                return
            resume_values = approval_helpers.question_resume(interrupt.get("data"), value)
            chosen = approval_helpers.answered_text(interrupt.get("data"), value)
            decision = True
        if _pop_discord_interrupt(channel_id=channel_id) is not interrupt:
            await message.channel.send(NO_LONGER_PENDING)
            return
        if resume_values is not None and card_id:
            await _close_discord_card(message.channel, card_id, chosen)
        elif resume_values is not None:
            await message.channel.send(chosen)
        approved = bool(decision)
        config = interrupt.get("config", {})
        interrupt_ids = approval_helpers.extract_interrupt_ids(
            interrupt.get("data")
        )
        ch_runtime.resolve_goal_approval_for_config(config, approved)

        answer, new_interrupt, captured, vid_paths, delivery = await _stream_agent_resume_to_discord(
            message.channel,
            config,
            approved,
            interrupt_ids=interrupt_ids,
            resume_values=resume_values,
        )
        if answer and not delivery.delivered and not delivery.uncertain:
            await _send_discord_safe_text(message.channel, answer)
        await _send_captured_media(message.channel, captured, vid_paths)
        if new_interrupt:
            await _send_discord_interrupt_approval_card(
                message.channel,
                new_interrupt,
                config,
            )
        elif answer and not ch_runtime.channel_turn_is_suspended(answer):
            thread_id = ch_runtime.thread_id_from_config(config)
            if thread_id:
                await _send_discord_surface_buttons(message.channel, thread_id)
                _goal_run_turn, _goal_send_text = _discord_goal_callbacks(message.channel)

                goal_result = await ch_runtime.continue_channel_goal_after_turn_async(
                    channel_name="discord",
                    thread_id=thread_id,
                    config=config,
                    assistant_text=answer,
                    interrupt_data=None,
                    run_turn=_goal_run_turn,
                    send_text=_goal_send_text,
                )
                if goal_result.interrupt_data:
                    await _send_discord_interrupt_approval_card(
                        message.channel,
                        goal_result.interrupt_data,
                        config,
                    )
        return

    # Normal message
    channel = await _conversation_here()
    thread_id = _get_or_create_thread(channel.id, name=_conversation_name(channel, name_text),
                                      shared=_channel_kind(channel) != "dm")
    config = {"configurable": {"thread_id": thread_id}}
    # Learning (preview) tells the owner's own DM by its sender (O3); off: one check.
    from row_bot import learning
    learning.note_channel_sender(thread_id, user_id)

    # Add reaction to show processing + typing indicator
    try:
        await message.add_reaction("👀")
    except Exception:
        pass
    try:
        await channel.typing()
    except Exception:
        pass

    try:
        answer, interrupt_data, captured_images, captured_video_paths, delivery = await _stream_agent_turn_to_discord(
            channel,
            text,
            config,
        )
    except Exception as exc:
        log.error("Agent error for channel %s: %s", channel_id, exc)
        from row_bot.channels.thread_repair import is_corrupt_thread_error
        if is_corrupt_thread_error(exc):
            try:
                from row_bot.agent import repair_orphaned_tool_calls
                loop = asyncio.get_event_loop()
                await loop.run_in_executor(
                    None, repair_orphaned_tool_calls, None, config
                )
                log.info("Repaired orphaned tool calls for %s, retrying", channel_id)
                answer, interrupt_data, captured_images, captured_video_paths = await loop.run_in_executor(
                    None, _run_agent_sync, text, config
                )
                delivery = ChannelDeliveryResult(
                    delivered=False,
                    streamed=False,
                    finalized=False,
                    fallback_sent=False,
                    transport="discord:repair",
                    final_text=answer,
                    error="repair retry used non-streaming fallback",
                )
            except Exception as retry_exc:
                log.error("Retry after repair failed: %s", retry_exc)
                # The stuck conversation stays in Row-Bot; this chat moves on.
                _new_thread(channel.id, shared=_channel_kind(channel) != "dm")
                try:
                    await message.remove_reaction("👀", client.user)
                    await message.add_reaction("💔")
                except Exception:
                    pass
                await channel.send(
                    "⚠️ The previous conversation had a stuck tool call "
                    "and couldn't be repaired.\n"
                    "🆕 I've started a fresh thread — please resend your message.")
                return
        else:
            try:
                await message.remove_reaction("👀", client.user)
                await message.add_reaction("💔")
            except Exception:
                pass
            await channel.send(f"⚠️ Error: {exc}")
            return

    # Update reaction
    try:
        await message.remove_reaction("👀", client.user)
        await message.add_reaction("👍")
    except Exception:
        pass

    # Extract YouTube URLs for separate messages (auto-preview)
    from row_bot.channels import extract_youtube_urls
    if ch_runtime.channel_turn_is_suspended(answer):
        return
    clean_answer, yt_urls = extract_youtube_urls(answer) if answer else ("", [])

    # If streaming/final delivery covered the response, skip re-sending.
    if delivery.delivered and not interrupt_data:
        for url in yt_urls:
            await channel.send(url)
        await _send_captured_media(channel, captured_images, captured_video_paths)
    else:
        if clean_answer and not delivery.uncertain:
            for part in _split_message(clean_answer):
                await channel.send(part)
        for url in yt_urls:
            await channel.send(url)
        await _send_captured_media(channel, captured_images, captured_video_paths)

    # Store interrupt
    if interrupt_data:
        await _send_discord_interrupt_approval_card(
            channel,
            interrupt_data,
            config,
        )
    else:
        await _send_discord_surface_buttons(channel, thread_id)


# ──────────────────────────────────────────────────────────────────────
# Bot lifecycle
# ──────────────────────────────────────────────────────────────────────
async def start_bot() -> bool:
    """Start the Discord bot. Raises ``ChannelStartRefused`` when Discord refuses it for a reason the person
    can fix (the Message Content intent off, or a token it doesn't accept)."""
    global _client, _running, _bot_loop, _bot_thread, _start_refusal

    if _running:
        log.info("Discord bot already running")
        return True

    bot_token = _get_bot_token()
    if not bot_token:
        log.info("Discord bot token not configured")
        return False

    try:
        import discord

        intents = discord.Intents.default()
        intents.message_content = True
        intents.dm_messages = True
        intents.guild_messages = True
        intents.reactions = True

        client = discord.Client(intents=intents)
        # A permission granted since the last start gets a fresh try.
        _thread_creation_failed.clear()
        _thread_fallback_logged.clear()
        _start_refusal = ""

        @client.event
        async def on_ready():
            global _running
            _running = True
            log.info("Discord bot ready as %s", client.user)

        @client.event
        async def on_message(message):
            await _on_discord_message(client, message)

        # Run bot in background thread
        _client = client

        def _run():
            global _bot_loop, _start_refusal
            loop = asyncio.new_event_loop()
            _bot_loop = loop
            asyncio.set_event_loop(loop)
            try:
                from row_bot.stability import install_asyncio_exception_handler

                install_asyncio_exception_handler(loop)
            except Exception:
                pass
            try:
                loop.run_until_complete(client.start(bot_token))
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                _start_refusal = _refusal_fix(exc)
                log.error("Discord bot error: %s", exc)
            finally:
                try:
                    if not client.is_closed():
                        loop.run_until_complete(client.close())
                    loop.run_until_complete(loop.shutdown_asyncgens())
                except Exception as exc:
                    log.debug("Discord bot loop cleanup failed: %s", exc, exc_info=True)
                loop.close()

        _bot_thread = threading.Thread(target=_run, daemon=True,
                                        name="discord-bot")
        _bot_thread.start()

        # Wait briefly for connection without blocking the app event loop.
        for _ in range(30):
            if _running:
                return True
            if _start_refusal:
                raise ChannelStartRefused(_start_refusal)
            await asyncio.sleep(0.5)

        if not _running:
            log.warning("Discord bot did not connect within 15s")
            return False

        return True

    except ChannelStartRefused:
        raise
    except ImportError:
        log.error("discord.py not installed. Run: pip install discord.py")
        return False
    except Exception as exc:
        log.error("Failed to start Discord bot: %s", exc)
        _running = False
        return False


async def stop_bot() -> None:
    """Stop the Discord bot gracefully."""
    global _client, _running, _bot_loop, _bot_thread

    if not _running:
        return

    try:
        if _client and _bot_loop and _bot_loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(_client.close(), _bot_loop)
            fut.result(timeout=10)
    except Exception as exc:
        log.warning("Error stopping Discord bot: %s", exc)

    _client = None
    _running = False
    _bot_loop = None
    _bot_thread = None
    log.info("Discord bot stopped")


# ──────────────────────────────────────────────────────────────────────
# Outbound helpers (used by tool_factory)
# ──────────────────────────────────────────────────────────────────────
_send_photo_fn = send_photo
_send_document_fn = send_document


class DiscordChannel(Channel):
    """Discord channel adapter implementing the Channel ABC.

    Uses discord.py with Gateway Intents — WebSocket-based.
    """

    @property
    def name(self) -> str:
        return "discord"

    @property
    def display_name(self) -> str:
        return "Discord"

    @property
    def icon(self) -> str:
        return "forum"  # Discord-like icon

    @property
    def setup_guide(self) -> str:
        return (
            "### Quick Setup\n"
            "1. Go to [discord.com/developers](https://discord.com/developers/applications) "
            "→ **New Application**\n"
            "2. Under **Bot**, turn on **Message Content Intent**, then **Reset Token** and copy it\n"
            "3. Paste the **Bot Token** below and save it\n"
            "4. Open **Invite the bot**: Row-Bot builds the link with every permission it uses, "
            "including the thread ones\n"
            "5. Connect\n\n"
            "In a server, mention the bot to start a conversation: it opens a "
            "thread for it, and replies there continue it. Without the thread "
            "permissions, a channel keeps one conversation; send `/new` to "
            "start a fresh one. A DM is one conversation too."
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
            slash_commands=True,
        )

    @property
    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(
                key="bot_token",
                label="Bot token",
                field_type="password",
                storage="env",
                env_key="DISCORD_BOT_TOKEN",
                help_text="From your app's Bot page in the Discord developer portal.",
            ),
            ConfigField(
                key="user_id",
                label="Your Discord user ID (optional)",
                field_type="text",
                storage="env",
                env_key="DISCORD_USER_ID",
                help_text="Lets Row-Bot recognise you straight away. Or pair by sending the bot a direct message.",
            ),
        ]

    def check_secret(self, key: str, value: str) -> str | None:
        # No network: a bot token's shape says whether it is one; Discord checks it when the bot connects.
        if key == "bot_token" and application_id(value) is None:
            raise ChannelSecretRejected(
                "That isn't shaped like a Discord bot token. On your app's Bot page choose Reset Token and copy it."
            )
        return None

    def setup_link(self, key: str, value: str) -> str | None:
        app_id = application_id(value) if key == "bot_token" else None
        return invite_url(app_id) if app_id else None

    async def start(self) -> bool:
        return await start_bot()

    async def stop(self) -> None:
        await stop_bot()

    def is_configured(self) -> bool:
        return is_configured()

    def is_running(self) -> bool:
        return is_running()

    def get_default_target(self) -> int:
        uid = _get_allowed_user_id()
        if uid is not None:
            return uid
        approved = ch_auth.get_approved_users("discord")
        if approved:
            return int(approved[0])
        raise RuntimeError(
            "No Discord user configured — set DISCORD_USER_ID or pair via DM"
        )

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
        """Send a task-approval prompt and store pending state.

        *target* is typically a user ID (from ``get_default_target``).
        We resolve the DM channel ID so the pending lookup matches
        the ``channel_id`` in ``on_message``.
        """
        approval_kind = str(config.get("approval_kind") or "task")
        subject_label = "Agent" if approval_kind == "agent_run" else "Task"
        task_name = config.get("task_name", "Unknown task")
        resume_token = config.get("resume_token", "")
        from row_bot.channels import approval as approval_helpers

        question = approval_helpers.question_of(interrupt_data)
        progress = approval_helpers.start_question({}) if question else None

        async def _send() -> tuple[int, int, dict]:
            # A user id opens their DM; a conversation's channel or
            # Discord thread (a parent thread's target) is used as is.
            channel = await _resolve_send_channel(int(target))
            if question:
                # A question has a button per option (S19), never Approve / Deny.
                view = _make_discord_question_view(question, progress)
                sent = await channel.send(
                    f"**{subject_label}:** {task_name}\n{approval_helpers.question_card_text(question, 0)}",
                    **({"view": view} if view is not None else {}))
                how: dict = {"data": question, "question_progress": progress}
            else:
                sent, approve, messages = await _send_discord_approval(
                    channel, approval_helpers.pushed_words(f"Approval Required\n{subject_label}: {task_name}", config),
                    _make_discord_task_approval_view, in_app=True)
                with _pending_lock:
                    others = [_waiting_task_approval(int(channel.id)),
                              _pending_interrupts.get(_discord_context_key(int(channel.id)))]
                how = {**approval_helpers.answerable(messages, others, ("discord", channel.id)), "approve": approve}
            return int(channel.id), int(getattr(sent, "id", channel.id)), how

        try:
            if not _running or _client is None:
                raise RuntimeError("Discord bot is not running")
            import time as _time

            with approval_helpers.sending("discord", ""):  # A person's id doesn't name their DM yet.
                dm_channel_id, msg_id, how = _schedule_coro(_send()).result(timeout=120)
                with _pending_lock:
                    _pending_task_approvals[msg_id] = {**how, "resume_token": resume_token, "task_name": task_name,
                                                       "dm_channel_id": dm_channel_id, "_ts": _time.time()}
                    _task_approval_by_channel[dm_channel_id] = msg_id
            return str(msg_id)
        except Exception as exc:
            log.warning("Failed to send Discord approval: %s", exc)
            return None

    def update_approval_message(self, message_ref: str,
                                status: str,
                                source: str = "") -> None:
        """Clear pending task approval and notify that it was resolved elsewhere."""
        try:
            ref_int = int(message_ref)
        except (ValueError, TypeError):
            return
        with _pending_lock:
            info = _pending_task_approvals.pop(ref_int, None)
            if info:
                _forget_discord_lookup(info, ref_int, ref_int)
        from row_bot.channels.approval import resolution_words

        action = resolution_words(status)
        target = int(info.get("dm_channel_id", ref_int)) if info else ref_int
        try:
            send_outbound(target,
                          f"{action} (via {source})" if source else action)
        except Exception:
            pass
        return
        with _pending_lock:
            _pending_task_approvals.pop(ref_int, None)
        action = "Approved ✅" if status == "approved" else "Denied ❌"
        try:
            send_outbound(ref_int,
                          f"{action} (via {source})" if source else action)
        except Exception:
            pass


# ──────────────────────────────────────────────────────────────────────
# Register with channel registry
# ──────────────────────────────────────────────────────────────────────
_discord_channel = DiscordChannel()

try:
    from row_bot.channels import registry as _ch_registry
    _ch_registry.register(_discord_channel)
except Exception:
    pass
