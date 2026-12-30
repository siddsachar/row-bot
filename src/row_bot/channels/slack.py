"""
Row-Bot – Slack Channel Adapter
================================
Socket Mode Slack bot that bridges messages to the Row-Bot agent.

Setup (Settings › Apps › Slack, S1):
    1. **Create the Slack app** from Row-Bot's manifest (the bot scopes
       ``app_mentions:read``, ``chat:write``, ``im:history``, ``im:read``,
       ``files:read``, ``files:write``, ``reactions:write``, ``users:read``;
       Socket Mode; the ``app_mention`` and ``message.im`` events; the App
       Home messages tab; interactivity for approval buttons)
    2. Install it to the workspace and paste the **Bot Token** (``xoxb-…``);
       Row-Bot checks it with Slack's ``auth.test`` on Save
    3. Generate an App-Level Token with ``connections:write`` and paste it
       (``xapp-…``)

Required keys (stored via api_keys):
    SLACK_BOT_TOKEN  – Bot user OAuth token (xoxb-…)
    SLACK_APP_TOKEN  – App-level token for Socket Mode (xapp-…)
"""

from __future__ import annotations

import asyncio
import logging
import re as _re
import threading
from pathlib import Path
from typing import Any

from row_bot.channels.agent_output import break_before_tool, take_back_if_withdrawn
from row_bot.channels.approval import NO_LONGER_PENDING
from row_bot.channels.base import Channel, ChannelCapabilities, ConfigField
from row_bot.channels.auth_store import get_channel_secret
from row_bot.channels import commands as ch_commands
from row_bot.channels import auth as ch_auth
from row_bot.channels import conversations as ch_conversations
from row_bot.channels import runtime as ch_runtime
from row_bot.channels.streaming import (
    ChannelDeliveryRejected,
    ChannelDeliveryResult,
    ChannelDeliveryUncertain,
    confirmed_channel_effect,
    ChannelRateLimitError,
    ChannelStreamConfig,
    ChannelStreamConsumer,
    consume_channel_producer,
    default_split_text,
)

log = logging.getLogger("row_bot.slack")

SLACK_API = "https://slack.com/api"
_SLACK_ERROR = _re.compile(r"[a-z_]{1,64}")


def check_bot_token(token: str) -> str:
    """Slack's ``auth.test`` for a bot token being saved (its one call, on Save): who it signs in as, in which
    workspace ("@row_bot in Acme"). Raises ``ChannelSecretRejected`` when Slack refuses it."""
    from row_bot.channels.base import ChannelSecretRejected
    from row_bot.providers.transports.cancellable_http import cancellable_http_client

    with cancellable_http_client(timeout=15, follow_redirects=False) as http:
        response = http.post(f"{SLACK_API}/auth.test", headers={"Authorization": f"Bearer {token}"})
    answer = response.json()
    if not isinstance(answer, dict):
        raise ValueError("auth.test answered without an object")
    if answer.get("ok") is not True:
        error = str(answer.get("error") or "")
        why = f" ({error})" if _SLACK_ERROR.fullmatch(error) else ""
        raise ChannelSecretRejected(
            f"Slack didn't accept this bot token{why}. Copy the Bot User OAuth Token again from your app's "
            "OAuth & Permissions page."
        )
    user, team = str(answer.get("user") or "")[:80], str(answer.get("team") or "")[:80]
    return f"@{user} in {team}" if user and team else ""


def _agent_mod():
    import row_bot.agent as agent_mod

    return agent_mod


# ──────────────────────────────────────────────────────────────────────
# Markdown → Slack mrkdwn converter
# ──────────────────────────────────────────────────────────────────────
def _md_to_mrkdwn(text: str) -> str:
    """Convert standard Markdown to Slack mrkdwn format.

    Handles: **bold**→*bold*, *italic*→_italic_, headings→bold,
    [text](url)→<url|text>.  Code blocks/inline code unchanged
    (Slack uses backticks too).
    """
    # Protect fenced code blocks from further transforms
    blocks: list[str] = []
    def _stash_block(m):
        blocks.append(m.group(0))
        return f"\x00CODE{len(blocks) - 1}\x00"
    text = _re.sub(r"```[\s\S]*?```", _stash_block, text)

    # Protect inline code
    inlines: list[str] = []
    def _stash_inline(m):
        inlines.append(m.group(0))
        return f"\x00INLINE{len(inlines) - 1}\x00"
    text = _re.sub(r"`[^`]+`", _stash_inline, text)

    # Markdown links [text](url) → <url|text>; the url may hold balanced brackets (…/ISBN_(identifier))
    text = _re.sub(r"\[([^\]]+)\]\((?!\))([^()]*(?:\([^()]*\)[^()]*)*)\)", r"<\2|\1>", text)
    # Bold **text** → *text*, held aside until italic is done: the italic rule would read *text* as italic.
    bolds: list[str] = []
    def _stash_bold(m):
        bolds.append(m.group(1))
        return f"\x00BOLD{len(bolds) - 1}\x00"
    text = _re.sub(r"\*\*(.+?)\*\*", _stash_bold, text)
    # Italic *text* → _text_  (only standalone)
    text = _re.sub(r"(?<!\w)\*([^*]+?)\*(?!\w)", r"_\1_", text)
    # Headings (# ... at start of line) → bold
    text = _re.sub(r"^#{1,6}\s+(.+)$", r"*\1*", text, flags=_re.MULTILINE)
    for i, bold in enumerate(bolds):
        text = text.replace(f"\x00BOLD{i}\x00", f"*{bold}*")

    # Restore code
    for i, blk in enumerate(blocks):
        text = text.replace(f"\x00CODE{i}\x00", blk)
    for i, inl in enumerate(inlines):
        text = text.replace(f"\x00INLINE{i}\x00", inl)

    return text


# ──────────────────────────────────────────────────────────────────────
# Module-level state
# ──────────────────────────────────────────────────────────────────────
_app = None                             # slack_bolt.async_app.AsyncApp
_handler = None                         # AsyncSocketModeHandler
_running = False
_bot_loop: asyncio.AbstractEventLoop | None = None
_bot_user_id: str | None = None         # Bot's own user ID (to ignore own msgs)
_pending_interrupts: dict[str, dict] = {}   # context_key -> interrupt_data
_interrupt_by_message: dict[str, str] = {}   # approval message ts -> context_key
_interrupt_by_channel: dict[str, str] = {}   # channel_id -> latest context_key
_pending_task_approvals: dict[str, dict] = {}  # message_ts → {resume_token, task_name, dm_channel_id, _ts}
_approval_by_channel: dict[str, str] = {}        # dm_channel_id → message_ts (secondary index)
_thread_status_refused = False  # Slack refused a thread's working status once: the 👀 alone shows it (S19)
_pending_lock = threading.Lock()


# ──────────────────────────────────────────────────────────────────────
# Helpers — credentials
# ──────────────────────────────────────────────────────────────────────
def _get_bot_token() -> str:
    return get_channel_secret("slack", "SLACK_BOT_TOKEN")


def _get_app_token() -> str:
    return get_channel_secret("slack", "SLACK_APP_TOKEN")


# ──────────────────────────────────────────────────────────────────────
# Configuration & lifecycle helpers
# ──────────────────────────────────────────────────────────────────────
def is_configured() -> bool:
    return bool(_get_bot_token()) and bool(_get_app_token())


def is_running() -> bool:
    return _running


# ──────────────────────────────────────────────────────────────────────
# Thread management (decision D6)
# ──────────────────────────────────────────────────────────────────────
# In a channel, each Slack thread is its own Row-Bot conversation, keyed by
# (channel, thread_ts): a mention outside a thread starts one, and Row-Bot
# replies under that message, so the message's ts becomes the thread_ts. A DM
# keeps one rolling conversation, and /new moves it to a fresh one.
_THREAD_TS_RE = _re.compile(r"^\d+\.\d+$")


def _make_thread_id(channel_id: str, thread_ts: str | None = None) -> str:
    if thread_ts:
        return f"slack_{channel_id}_{str(thread_ts).replace('.', '_')}"
    return f"slack_{channel_id}"


def _is_dm_channel(channel_id: str, channel_type: str = "") -> bool:
    if channel_type:
        return channel_type == "im"
    return str(channel_id or "").startswith("D")


def _slack_target(channel_id: str, thread_ts: str | None = None) -> str:
    """A delivery target: the channel, plus the Slack thread for a channel conversation."""
    return f"{channel_id}:{thread_ts}" if thread_ts else str(channel_id)


def _split_slack_target(target: str | int) -> tuple[str, str | None]:
    """``"C123:1700000000.000100"`` → ``("C123", "1700000000.000100")``; a plain id has no thread."""
    text = str(target or "").strip()
    channel_id, separator, thread_ts = text.rpartition(":")
    if separator and channel_id and _THREAD_TS_RE.match(thread_ts):
        return channel_id, thread_ts
    return text, None


def _conversation_thread_ts(event: dict) -> str | None:
    """The Slack thread a channel conversation lives in; ``None`` in a DM."""
    if _is_dm_channel(str(event.get("channel") or ""), str(event.get("channel_type") or "")):
        return None
    return str(event.get("thread_ts") or event.get("ts") or "") or None


def _conversation(
    channel_id: str,
    thread_ts: str | None = None,
    *,
    first_text: str = "",
) -> ch_conversations.ChannelConversation:
    name = f"💬 Slack – {channel_id}"
    if thread_ts:
        words = ch_conversations.first_words(first_text)
        if words:
            name = f"💬 Slack – {words}"
    target = _slack_target(channel_id, thread_ts)
    return ch_conversations.ChannelConversation(
        channel="slack",
        key=target,
        default_thread_id=_make_thread_id(channel_id, thread_ts),
        name=name,
        target=target,
        # A thread in a channel (or a group DM) is shared with the people there.
        shared=bool(thread_ts) or not _is_dm_channel(channel_id),
    )


def _get_or_create_thread(
    channel_id: str,
    thread_ts: str | None = None,
    *,
    first_text: str = "",
) -> str:
    """Return the Row-Bot thread for a DM, or for a Slack thread in a channel."""
    return ch_conversations.current_thread(
        _conversation(channel_id, thread_ts, first_text=first_text)
    )


def _new_thread(channel_id: str, thread_ts: str | None = None) -> str:
    """Move a DM, or a Slack thread, to a fresh Row-Bot conversation."""
    return ch_conversations.start_new_thread(_conversation(channel_id, thread_ts))


def _mentions_bot(text: str) -> bool:
    return bool(_bot_user_id) and f"<@{_bot_user_id}>" in str(text or "")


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
                    event_queue=None) -> tuple[str, dict | None, list[bytes], list[str]]:
    """Run the agent synchronously, returning (answer, interrupt_data, images, video_paths)."""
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


SLACK_MAX_MSG_LEN = 4000


def _slack_retry_after(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if isinstance(headers, dict):
        value = headers.get("Retry-After") or headers.get("retry-after")
        if value is not None:
            try:
                return float(value)
            except Exception:
                pass
    value = getattr(exc, "retry_after", None)
    if value is not None:
        try:
            return float(value)
        except Exception:
            pass
    if "ratelimited" in str(exc).lower() or "rate_limited" in str(exc).lower():
        return 1.0
    return None


def _response_ts(response) -> str:
    """The message ts in a Slack answer: slack_sdk's (Async)SlackResponse keeps it in ``.data``, a fake or older
    handle may be a dict, a ts may be given as it is. Never the response's text (S17: appendStream got it)."""
    data = response if isinstance(response, dict) else getattr(response, "data", None)
    if isinstance(data, dict):
        return str(data.get("ts") or data.get("stream_ts") or (data.get("message") or {}).get("ts") or "")
    return response if isinstance(response, str) else ""


def _slack_refused(exc: Exception) -> bool:
    """Slack answered the call with ``ok: false`` (a SlackApiError): nothing was posted by it."""
    response = getattr(exc, "response", None)
    data = response if isinstance(response, dict) else getattr(response, "data", None)
    return isinstance(data, dict) and data.get("ok") is False


class SlackStreamTransport:
    """Slack native-stream/edit transport for the shared streaming engine."""

    def __init__(
        self,
        client,
        *,
        channel_id: str,
        transport_mode: str = "auto",
        thread_ts: str | None = None,
    ) -> None:
        self.client = client
        self.channel_id = str(channel_id)
        self.thread_ts = str(thread_ts or "") or None
        self.requested_mode = str(transport_mode or "auto").lower()
        self._selected_mode = "edit"
        self._native_text = ""
        self.transport_name = f"slack:{self.requested_mode}"

    async def send_typing(self) -> None:
        return None

    @confirmed_channel_effect
    async def start(self, text: str):
        mode = self._select_mode()
        self._selected_mode = mode
        self.transport_name = f"slack:{mode}"
        if mode == "native":
            try:
                handle = await self._native_start(text)
                self._native_text = str(text or "")
                return handle
            except NotImplementedError:
                log.info("Slack native stream failed; falling back to edit", exc_info=True)
                self._selected_mode = "edit"
                self.transport_name = "slack:edit"
            except Exception as exc:
                if _slack_refused(exc):
                    raise ChannelDeliveryRejected(str(exc)) from exc  # The reply is posted instead.
                raise
        return await self._edit_start(text)

    @confirmed_channel_effect
    async def update(self, handle, text: str, *, final: bool = False):
        try:
            if self._selected_mode == "native":
                return await self._native_update(handle, text, final=final)
            return await self.client.chat_update(
                channel=self.channel_id,
                ts=self._handle_ts(handle),
                text=_md_to_mrkdwn(str(text or "")),
            )
        except Exception as exc:
            retry_after = _slack_retry_after(exc)
            if retry_after is not None:
                raise ChannelRateLimitError(str(exc), retry_after=retry_after) from exc
            if _slack_refused(exc):
                # Slack refused it (a stream it can't find, say): the reply is posted instead (S17).
                raise ChannelDeliveryRejected(str(exc)) from exc
            raise

    @confirmed_channel_effect
    async def send_final(self, text: str) -> list[Any]:
        refs: list[Any] = []
        for chunk in self.split_text(str(text or "")):
            try:
                resp = await self.client.chat_postMessage(
                    channel=self.channel_id,
                    text=_md_to_mrkdwn(chunk),
                    **self._thread_kwargs(),
                )
            except Exception as exc:
                if refs:
                    raise ChannelDeliveryUncertain("Slack multipart delivery incomplete") from exc
                retry_after = _slack_retry_after(exc)
                if retry_after is not None:
                    raise ChannelRateLimitError(str(exc), retry_after=retry_after) from exc
                raise
            refs.append(_response_ts(resp) or resp)
        return refs

    async def cleanup_preview(self, handle) -> None:
        if self._selected_mode == "native":
            return
        try:
            await self.client.chat_delete(channel=self.channel_id, ts=self._handle_ts(handle))
        except Exception:
            pass

    def split_text(self, text: str) -> list[str]:
        return default_split_text(str(text or ""), SLACK_MAX_MSG_LEN)

    def _select_mode(self) -> str:
        if self.requested_mode == "off":
            return "off"
        native_capable = all(
            callable(getattr(self.client, name, None))
            for name in ("chat_startStream", "chat_appendStream", "chat_stopStream")
        )
        if self.requested_mode in {"auto", "native"} and native_capable and self.thread_ts:
            return "native"
        return "edit"

    async def _edit_start(self, text: str):
        return await self.client.chat_postMessage(
            channel=self.channel_id,
            text=_md_to_mrkdwn(str(text or "")),
            **self._thread_kwargs(),
        )

    async def _native_start(self, text: str):
        return await self.client.chat_startStream(
            channel=self.channel_id,
            thread_ts=self.thread_ts,
            markdown_text=_md_to_mrkdwn(str(text or "")),
        )

    async def _native_update(self, handle, text: str, *, final: bool = False):
        clean_text = str(text or "")
        delta = clean_text[len(self._native_text):] if clean_text.startswith(self._native_text) else clean_text
        if delta and not final:
            await self.client.chat_appendStream(
                channel=self.channel_id,
                ts=self._handle_ts(handle),
                markdown_text=_md_to_mrkdwn(delta),
            )
            self._native_text = clean_text
            return handle
        if final:
            if delta:
                await self.client.chat_appendStream(
                    channel=self.channel_id,
                    ts=self._handle_ts(handle),
                    markdown_text=_md_to_mrkdwn(delta),
                )
            await self.client.chat_stopStream(
                channel=self.channel_id,
                ts=self._handle_ts(handle),
                markdown_text=_md_to_mrkdwn(clean_text),
            )
            self._native_text = clean_text
        return handle

    def _thread_kwargs(self) -> dict[str, str]:
        return {"thread_ts": self.thread_ts} if self.thread_ts else {}

    def _handle_ts(self, handle) -> str:
        return _response_ts(handle)


# ──────────────────────────────────────────────────────────────────────
# Message sending
# ──────────────────────────────────────────────────────────────────────
def _schedule_coro(coro):
    """Schedule a coroutine on the bot's event loop."""
    if _bot_loop and _bot_loop.is_running():
        return asyncio.run_coroutine_threadsafe(coro, _bot_loop)
    raise RuntimeError("Slack bot loop not running")


def send_outbound(channel_id: str, text: str) -> None:
    """Send a text message to a Slack channel/DM, or into a Slack thread.

    *channel_id* may name a thread as ``"C123:1700000000.000100"`` (the target
    a channel conversation records), so late messages land in that thread.
    """
    if not _running or _app is None:
        raise RuntimeError("Slack bot is not running")
    channel, thread_ts = _split_slack_target(channel_id)

    async def _send():
        await _app.client.chat_postMessage(
            channel=channel,
            text=text,
            **({"thread_ts": thread_ts} if thread_ts else {}),
        )

    fut = _schedule_coro(_send())
    fut.result(timeout=30)


def _resolve_dm_channel(user_or_channel_id: str) -> str:
    """Return the DM channel ID for a user ID.

    If *user_or_channel_id* already looks like a channel/DM ID (starts
    with ``C`` or ``D``) it is returned as-is.  Otherwise we send a
    message via ``chat_postMessage`` and capture the channel from the
    response.  This relies on Slack auto-opening the DM — no extra
    OAuth scopes needed beyond ``chat:write``.

    In practice this helper is unused because ``send_approval_request``
    uses ``_send_and_capture_channel`` directly.  Kept for other
    ad-hoc resolution needs.
    """
    if user_or_channel_id.startswith(("C", "D", "G")):
        return user_or_channel_id
    return user_or_channel_id  # fall through — let chat_postMessage resolve


def _send_and_capture_channel(target: str, text: str,
                              blocks: list | None = None) -> tuple[str, str]:
    """Send a message and return ``(dm_channel_id, message_ts)``.

    ``chat_postMessage(channel=<user_id>)`` auto-opens the DM and the
    response contains the actual ``channel`` ID (``D…``) along with the
    message ``ts``.  This avoids needing the ``im:write`` scope that
    ``conversations.open`` requires.
    """
    if not _running or _app is None:
        raise RuntimeError("Slack bot is not running")
    channel, thread_ts = _split_slack_target(target)

    async def _send():
        kwargs: dict[str, Any] = {"channel": channel, "text": text}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        if blocks:
            kwargs["blocks"] = blocks
        resp = await _app.client.chat_postMessage(**kwargs)
        return resp["channel"], resp["ts"]

    fut = _schedule_coro(_send())
    return fut.result(timeout=30)


def send_photo(channel_id: str, file_path: str,
               caption: str | None = None) -> None:
    """Upload and send a photo to a Slack channel/DM, or into a Slack thread."""
    if not _running or _app is None:
        raise RuntimeError("Slack bot is not running")
    channel, thread_ts = _split_slack_target(channel_id)

    async def _send():
        await _app.client.files_upload_v2(
            channel=channel,
            file=file_path,
            title=caption or Path(file_path).name,
            initial_comment=caption or "",
            **({"thread_ts": thread_ts} if thread_ts else {}),
        )

    fut = _schedule_coro(_send())
    fut.result(timeout=60)


def send_document(channel_id: str, file_path: str,
                  caption: str | None = None) -> None:
    """Upload and send a document to a Slack channel/DM."""
    send_photo(channel_id, file_path, caption)  # Same API for files


def _update_message_blocks(channel_id: str, message_ts: str,
                           new_text: str) -> None:
    """Edit an existing message, replacing blocks with plain text."""
    if not _running or _app is None:
        raise RuntimeError("Slack bot is not running")

    async def _update():
        await _app.client.chat_update(
            channel=channel_id, ts=message_ts,
            text=new_text, blocks=[],
        )

    fut = _schedule_coro(_update())
    fut.result(timeout=30)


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


def _slack_stream_config() -> ChannelStreamConfig:
    try:
        from row_bot.channels import config as channel_config_store

        channel_config = channel_config_store.get_all("slack")
    except Exception:
        channel_config = {}
    enabled = bool(channel_config.get("streaming.enabled", True))
    return ChannelStreamConfig(
        channel="slack",
        transport_mode=str(channel_config.get("streaming.transport", "auto") if enabled else "off"),
        update_interval_s=_cfg_float(channel_config, "streaming.update_interval_s", 0.8),
        max_stale_interval_s=_cfg_float(channel_config, "streaming.max_stale_interval_s", 3.0),
        min_update_chars=_cfg_int(channel_config, "streaming.min_update_chars", 32),
        typing_interval_s=None,
        cursor=str(channel_config.get("streaming.cursor", "...")),
        max_message_units=SLACK_MAX_MSG_LEN,
        fresh_final_after_s=_cfg_float(channel_config, "streaming.fresh_final_after_s", 60.0),
        sparse_progress=bool(channel_config.get("streaming.sparse_progress", True)),
    )


async def _stream_agent_turn_to_slack(
    client,
    channel_id: str,
    user_text: str,
    config: dict,
    *,
    thread_ts: str | None = None,
) -> tuple[str, dict | None, list[bytes], list[str], ChannelDeliveryResult]:
    stream_config = _slack_stream_config()
    transport = SlackStreamTransport(
        client,
        channel_id=channel_id,
        transport_mode=stream_config.transport_mode,
        thread_ts=thread_ts,
    )
    consumer = ChannelStreamConsumer(transport, stream_config)
    result, delivery = await consume_channel_producer(
        consumer, lambda sink: _run_agent_sync(user_text, config, sink),
    )
    answer, interrupt_data, captured_images, captured_video_paths = result
    ch_runtime.persist_channel_assistant_message(
        config, answer or delivery.final_text, channel_name="slack", delivery=delivery,
    )
    return answer, interrupt_data, captured_images, captured_video_paths, delivery


async def _stream_agent_resume_to_slack(
    client,
    channel_id: str,
    config: dict,
    approved: bool,
    *,
    interrupt_ids: list[str] | None = None,
    resume_values: dict | None = None,
    thread_ts: str | None = None,
) -> tuple[str, dict | None, list[bytes], list[str], ChannelDeliveryResult]:
    stream_config = _slack_stream_config()
    transport = SlackStreamTransport(
        client,
        channel_id=channel_id,
        transport_mode=stream_config.transport_mode,
        thread_ts=thread_ts,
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
        config, answer or delivery.final_text, channel_name="slack", delivery=delivery,
    )
    return answer, interrupt_data, captured_images, captured_video_paths, delivery


async def _send_slack_safe_text(
    say,
    channel_id: str,
    message: str,
    *,
    thread_ts: str | None = None,
) -> None:
    for chunk in default_split_text(str(message or ""), SLACK_MAX_MSG_LEN):
        kwargs: dict[str, Any] = {"channel": channel_id}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        await say(_md_to_mrkdwn(chunk), **kwargs)


async def _post_slack_safe_text(
    client,
    channel_id: str,
    message: str,
    *,
    thread_ts: str | None = None,
) -> None:
    for chunk in default_split_text(str(message or ""), SLACK_MAX_MSG_LEN):
        kwargs: dict[str, Any] = {
            "channel": channel_id,
            "text": _md_to_mrkdwn(chunk),
        }
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        await client.chat_postMessage(**kwargs)


def _slack_interrupt_context_key(channel_id: str, thread_ts: str | None = None) -> str:
    suffix = str(thread_ts or "")
    return f"{channel_id}:{suffix}" if suffix else str(channel_id)


SLACK_BLOCK_LEN = 2900  # Slack refuses a block's text past 3,000 characters.


def _slack_approval_blocks(text: str, *, approve: bool, kind: str = "interrupt",
                           value: str = "") -> list[dict[str, Any]]:
    """An approval's words as Slack shows them unchanged (plain text, never its Markdown), over Approve and Deny, or
    Deny alone under a request that isn't shown whole."""
    def button(label: str, style: str, answer: str) -> dict[str, Any]:
        return {"type": "button", "text": {"type": "plain_text", "text": label}, "style": style,
                "action_id": f"{kind}_{answer}", "value": value or answer}

    return [*_slack_plain_blocks(text), {"type": "actions", "elements": [
        *([button("✅ Approve", "primary", "approve")] if approve else []), button("❌ Deny", "danger", "deny")]}]


def _slack_plain_blocks(text: str) -> list[dict[str, Any]]:
    return [{"type": "section", "text": {"type": "plain_text", "text": text, "emoji": False}}]


def _slack_literal(text: str) -> str:
    """Words for a message's own text (its notification), with the signs Slack reads as links and mentions escaped."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _show_slack_working(client, channel_id: str, thread_ts: str | None, status: str) -> None:
    """In a channel's Slack thread, Slack's own working status under the thread while a turn runs (S19): *status*
    ("is working…"), or "" to clear it (a reply clears it too). A DM keeps its 👀 alone: Row-Bot answers a DM
    outside any thread, and the status would open one. Once Slack refuses it, it isn't asked for again."""
    global _thread_status_refused
    if _thread_status_refused or not thread_ts or _is_dm_channel(channel_id):
        return
    try:
        await client.assistant_threads_setStatus(channel_id=channel_id, thread_ts=thread_ts, status=status)
    except Exception as exc:
        _thread_status_refused = True
        log.info("Slack shows no working status in this workspace's threads (%s); the 👀 shows it instead", exc)


def _slack_question_blocks(item: dict, progress: dict) -> list[dict[str, Any]]:
    """Row-Bot's question (S19) as Block Kit: the question, then a button per option (toggles for several), Done
    and Skip, each ``rowbot_q_<n>`` carrying ``<token>:<step>:<choice>``. Done is the primary button, so the
    finish step stands out from the options."""
    from row_bot.channels import approval as approval_helpers

    text = _md_to_mrkdwn(approval_helpers.question_card_text(item, progress["step"]))
    prefix = f"{progress['token']}:{progress['step']}:"
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": text[:2900]}},
        {"type": "actions", "elements": [
            {"type": "button", "text": {"type": "plain_text", "text": label[:75]},
             "action_id": f"rowbot_q_{index}", "value": prefix + choice, **({"style": "primary"} if choice == "d" else {})}
            for index, (label, choice) in enumerate(approval_helpers.question_buttons(item, progress))
        ]},
    ]


def _slack_question_text(item: dict, step: int) -> str:
    """A question card's notification text: the question, with its options."""
    from row_bot.channels import approval as approval_helpers

    return _md_to_mrkdwn(approval_helpers.question_prompt(item, step, numbered=False))


async def _show_slack_question(client, entry: dict, channel_id: str, message_ts: str) -> None:
    """The card moves on to its question's next step (or shows a toggle), in place."""
    from row_bot.channels import approval as approval_helpers

    item = approval_helpers.question_of(entry["data"])
    progress = approval_helpers.question_progress(entry)
    try:
        await client.chat_update(channel=channel_id, ts=message_ts, text=_slack_question_text(item, progress["step"]),
                                 blocks=_slack_question_blocks(item, progress))
    except Exception:
        log.warning("A Slack question card could not be updated", exc_info=True)


async def _close_slack_card(client, channel_id: str, message_ts: str, text: str) -> None:
    """A card is done: it shows *text*, with no buttons left to tap."""
    try:
        await client.chat_update(channel=channel_id, ts=message_ts, text=text, blocks=[])
    except Exception:
        log.debug("A Slack card could not be closed", exc_info=True)


def _store_slack_interrupt(
    *,
    channel_id: str,
    interrupt_data: Any,
    config: dict,
    thread_ts: str | None = None,
    message_ts: str | None = None,
    question_progress: dict | None = None,
    how: dict | None = None,
) -> str:
    """Keep a waiting request; ``how`` it may be answered comes from ``approval.answerable``."""
    import time as _time

    context_key = _slack_interrupt_context_key(channel_id, thread_ts)
    with _pending_lock:
        _pending_interrupts[context_key] = {
            **(how or {}),
            "data": interrupt_data,
            "config": config,
            "channel_id": channel_id,
            "thread_ts": thread_ts,
            "message_ts": message_ts,
            "_ts": _time.time(),
            **({"question_progress": question_progress} if question_progress is not None else {}),
        }
        _interrupt_by_channel[str(channel_id)] = context_key
        for older in [ts for ts, key in _interrupt_by_message.items() if key == context_key]:
            _interrupt_by_message.pop(older)  # An earlier card's buttons never answer this request.
        if message_ts:
            _interrupt_by_message[str(message_ts)] = context_key
    return context_key


def _pop_slack_interrupt(
    *,
    channel_id: str,
    thread_ts: str | None = None,
    message_ts: str | None = None,
    exact: bool = False,
) -> dict | None:
    """Take a pending approval. ``exact`` keeps a channel's other threads out of it. ``message_ts``: the card whose
    button was pressed, which answers only its own request."""
    with _pending_lock:
        context_key = None
        if message_ts:
            context_key = _interrupt_by_message.pop(str(message_ts), None)
            if context_key is None:
                return None
        if context_key is None:
            exact_key = _slack_interrupt_context_key(channel_id, thread_ts)
            if exact_key in _pending_interrupts:
                context_key = exact_key
        if context_key is None and not exact:
            context_key = _interrupt_by_channel.get(str(channel_id))
        if context_key is None:
            return None
        pending = _pending_interrupts.pop(context_key, None)
        if pending:
            _interrupt_by_channel.pop(str(pending.get("channel_id") or channel_id), None)
            for msg_ts, mapped_key in list(_interrupt_by_message.items()):
                if mapped_key == context_key:
                    _interrupt_by_message.pop(msg_ts, None)
        return pending


def _peek_slack_interrupt(
    *,
    channel_id: str,
    thread_ts: str | None = None,
    exact: bool = False,
) -> dict | None:
    """A pending approval for this place. In a channel each Slack thread has its own
    (``exact``); in a DM a reply anywhere answers the DM's latest one."""
    with _pending_lock:
        exact_key = _slack_interrupt_context_key(channel_id, thread_ts)
        pending = _pending_interrupts.get(exact_key)
        if pending is not None or exact:
            return pending
        context_key = _interrupt_by_channel.get(str(channel_id))
        return _pending_interrupts.get(context_key) if context_key else None


def _drop_slack_interrupts(channel_id: str, thread_ts: str | None = None) -> None:
    """Forget the approvals a conversation was waiting on once /new leaves it.

    A Slack thread drops its own; a DM drops every one it has.
    """
    with _pending_lock:
        if thread_ts:
            keys = [_slack_interrupt_context_key(channel_id, thread_ts)]
        else:
            keys = [
                key for key, pending in _pending_interrupts.items()
                if str(pending.get("channel_id") or "") == str(channel_id)
            ]
        for key in keys:
            if _pending_interrupts.pop(key, None) is None:
                continue
            if _interrupt_by_channel.get(str(channel_id)) == key:
                _interrupt_by_channel.pop(str(channel_id), None)
            for msg_ts, mapped_key in list(_interrupt_by_message.items()):
                if mapped_key == key:
                    _interrupt_by_message.pop(msg_ts, None)


async def _send_slack_interrupt_approval_card(
    client,
    say,
    *,
    channel_id: str,
    interrupt_data: Any,
    config: dict,
    thread_ts: str | None = None,
) -> str | None:
    from row_bot.channels import approval as approval_helpers

    item = approval_helpers.question_of(interrupt_data)
    # Row-Bot's question (N4) has a button per option (S19); an approval has Approve and Deny.
    progress = approval_helpers.start_question({}) if item is not None else None
    if item is None:
        return await _send_slack_approval_card(client, channel_id=channel_id, interrupt_data=interrupt_data,
                                               config=config, thread_ts=thread_ts)
    try:
        resp = await client.chat_postMessage(
            channel=channel_id,
            text=_slack_question_text(item, 0),
            blocks=_slack_question_blocks(item, progress),
            **({"thread_ts": thread_ts} if thread_ts else {}),
        )
        msg_ts = _response_ts(resp)
        _store_slack_interrupt(
            channel_id=channel_id,
            interrupt_data=interrupt_data,
            config=config,
            thread_ts=thread_ts,
            message_ts=msg_ts or None,
            question_progress=progress if msg_ts else None,
        )
        return msg_ts or None
    except Exception:
        log.warning("Failed to send Slack question card", exc_info=True)
        _store_slack_interrupt(
            channel_id=channel_id,
            interrupt_data=interrupt_data,
            config=config,
            thread_ts=thread_ts,
        )
        # With no card, the question is numbered text, answered by reply.
        await say(_md_to_mrkdwn(approval_helpers.interrupt_prompt(interrupt_data, "")), channel=channel_id,
                  **({"thread_ts": thread_ts} if thread_ts else {}))
        return None


async def _send_slack_approval_card(client, *, channel_id: str, interrupt_data: Any, config: dict,
                                    thread_ts: str | None) -> str | None:
    """Ask for a turn's approval, all of it, with the buttons on its last message."""
    from row_bot.channels import approval as approval_helpers

    words = approval_helpers.asked_words(interrupt_data)
    messages = approval_helpers.approval_messages(words.text, words.whole, limit=SLACK_BLOCK_LEN)
    place = {"channel": channel_id, **({"thread_ts": thread_ts} if thread_ts else {})}
    key = _slack_interrupt_context_key(channel_id, thread_ts)

    async def send(text: str) -> Any:
        return await client.chat_postMessage(**place, text=_slack_literal(text), blocks=_slack_plain_blocks(text))

    async def last(text: str, approve: bool) -> Any:
        return await client.chat_postMessage(**place, text=_slack_literal(text),
                                             blocks=_slack_approval_blocks(text, approve=approve))

    with approval_helpers.sending("slack", key):
        with _pending_lock:
            # With the one this replaces, if any: a yes may still be on its way for that.
            others = [_pending_interrupts.pop(key, None), _waiting_task_approval(_slack_target(channel_id, thread_ts)), _waiting_task_approval(channel_id)]
        how = approval_helpers.answerable(messages, others, ("slack", channel_id))
        try:
            resp, how["approve"] = await approval_helpers.deliver_approval_async(messages, send, last)
            msg_ts = _response_ts(resp) or None
        except Exception:
            # Nothing got through. It still waits, so the person's next message is told about it, with only no.
            how.update(approve=False, refusal=f"{approval_helpers.NOT_ALL_SENT} {approval_helpers.ASK_IN_APP}")
            msg_ts = None
            log.error("An approval request couldn't be sent to Slack", exc_info=True)
        _store_slack_interrupt(channel_id=channel_id, interrupt_data=interrupt_data, config=config,
                               thread_ts=thread_ts, message_ts=msg_ts, how=how)
    return msg_ts


def _waiting_task_approval(place: str) -> dict | None:
    """The newest helper's request waiting in a DM or Slack thread (call with the lock held)."""
    return next((entry for entry in reversed(_pending_task_approvals.values())
                 if entry.get("lookup_key", entry.get("dm_channel_id")) == place), None)


async def _upload_captured_media(
    client,
    channel_id: str,
    images: list[bytes],
    video_paths: list[str],
    *,
    thread_ts: str | None = None,
    image_title: str = "🖼️ Image",
    video_title: str = "🎬 Video",
) -> None:
    """Upload a turn's images and videos; into the Slack thread for a channel conversation."""
    thread_kwargs = {"thread_ts": thread_ts} if thread_ts else {}
    for img_bytes in images:
        try:
            import io
            await client.files_upload_v2(
                channel=channel_id,
                file=io.BytesIO(img_bytes),
                filename="image.png",
                title=image_title,
                **thread_kwargs,
            )
        except Exception as exc:
            log.warning("Failed to send Slack image: %s", exc)
    for vpath in video_paths:
        try:
            await client.files_upload_v2(
                channel=channel_id,
                file=vpath,
                filename="video.mp4",
                title=video_title,
                **thread_kwargs,
            )
        except Exception as exc:
            log.warning("Failed to send Slack video: %s", exc)


def _media_thread_ts(channel_id: str, thread_ts: str | None) -> str | None:
    """Media joins the Slack thread of a channel conversation; a DM keeps it at the top."""
    return None if _is_dm_channel(channel_id) else thread_ts


def _slack_goal_callbacks(client, say, *, channel_id: str, thread_ts: str | None = None):
    state: dict[str, ChannelDeliveryResult | None] = {"delivery": None}

    async def _goal_run_turn(prompt: str, cfg: dict):
        answer, interrupt_data, captured_images, captured_video_paths, delivery = await _stream_agent_turn_to_slack(
            client,
            channel_id,
            prompt,
            cfg,
            thread_ts=thread_ts,
        )
        state["delivery"] = delivery
        await _upload_captured_media(
            client,
            channel_id,
            captured_images,
            captured_video_paths,
            thread_ts=_media_thread_ts(channel_id, thread_ts),
        )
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
        await _send_slack_safe_text(say, channel_id, message, thread_ts=thread_ts)

    return _goal_run_turn, _goal_send_text


# ──────────────────────────────────────────────────────────────────────
# Inbound message handling
# ──────────────────────────────────────────────────────────────────────
async def _handle_dm(
    event: dict,
    say,
    client,
    *,
    from_attachments: bool = False,
    name_text: str | None = None,
) -> None:
    """Handle a message for Row-Bot: a DM, a mention, or a thread reply.

    A DM has one rolling conversation; in a channel, each Slack thread is its
    own (decision D6). ``from_attachments`` marks text built from a message's
    files, which is never read as a command; ``name_text`` is what names a
    conversation it starts.
    """
    global _pending_interrupts

    user_id = event.get("user", "")
    channel_id = event.get("channel", "")
    text = event.get("text", "").strip()

    # Ignore bot's own messages
    if user_id == _bot_user_id:
        return

    if not text:
        return

    # A channel conversation lives in its Slack thread; a DM's replies stay
    # where they always were.
    conv_ts = _conversation_thread_ts(event)
    reply_kwargs: dict[str, Any] = {"channel": channel_id}
    if conv_ts:
        reply_kwargs["thread_ts"] = conv_ts
    first_text = text if name_text is None else name_text

    # Auth check — approve via DM pairing or user_id config
    if not _is_authorised(user_id):
        # Check if it's a pairing code
        if ch_auth.verify_pairing_code("slack", user_id, text):
            await say("✅ Paired successfully! You can now chat with Row-Bot.",
                       **reply_kwargs)
            return
        await say("🔒 Not authorised. Send your pairing code to get started.",
                   **reply_kwargs)
        return

    from row_bot.channels.base import record_activity
    record_activity("slack")

    # Slash command dispatch
    if not from_attachments:
        _cmd_thread_id = (
            _get_or_create_thread(channel_id, conv_ts, first_text=first_text)
            if ch_commands.is_thread_scoped_command(text)
            else None
        )
        goal_start = ch_runtime.prepare_channel_goal_start(text, _cmd_thread_id)
        if goal_start is not None and _cmd_thread_id:
            config = {"configurable": {"thread_id": _cmd_thread_id}}
            thread_ts = event.get("thread_ts") or event.get("ts")
            _goal_run_turn, _goal_send_text = _slack_goal_callbacks(
                client,
                say,
                channel_id=channel_id,
                thread_ts=thread_ts,
            )

            await _send_slack_safe_text(
                say,
                channel_id,
                ch_runtime.format_goal_started_ack(goal_start),
                thread_ts=thread_ts,
            )
            result = await ch_runtime.run_channel_goal_async(
                channel_name="slack",
                thread_id=_cmd_thread_id,
                config=config,
                first_prompt=goal_start.prompt,
                run_turn=_goal_run_turn,
                send_text=_goal_send_text,
            )
            if result.interrupt_data:
                await _send_slack_interrupt_approval_card(
                    client,
                    say,
                    channel_id=channel_id,
                    interrupt_data=result.interrupt_data,
                    config=config,
                    thread_ts=thread_ts,
                )
            return

        def _new_conversation() -> str | None:
            _new_thread(channel_id, conv_ts)
            _drop_slack_interrupts(channel_id, conv_ts)
            if conv_ts is None:
                return None
            if event.get("thread_ts") and event.get("thread_ts") != event.get("ts"):
                return (
                    "🆕 This thread now continues in a new conversation. "
                    "The earlier one stays in Row-Bot."
                )
            return "🆕 Started a new conversation. Reply in this thread to continue it."

        cmd_response = ch_commands.dispatch(
            "slack",
            text,
            thread_id=_cmd_thread_id,
            new_conversation=_new_conversation,
        )
        if cmd_response is not None:
            await say(_md_to_mrkdwn(cmd_response), **reply_kwargs)
            return

    # Check pending task approvals first (background workflows)
    from row_bot.channels import approval as approval_helpers
    approval_key = _slack_target(channel_id, conv_ts)
    with _pending_lock:
        _ts_key = _approval_by_channel.get(approval_key)
        task_approval = _pending_task_approvals.get(_ts_key) if _ts_key else None
        waiting = [(ts, entry) for ts, entry in reversed(_pending_task_approvals.items())
                   if entry.get("lookup_key", entry.get("dm_channel_id")) == approval_key and entry.get("data") is None]
    # In a channel only this Slack thread's own approval counts; another thread's is not answered here.
    incoming_thread_ts = event.get("thread_ts") or event.get("ts")
    interrupt = _peek_slack_interrupt(
        channel_id=channel_id,
        thread_ts=incoming_thread_ts,
        exact=conv_ts is not None,
    )
    asks_approval = interrupt is not None and approval_helpers.question_of(interrupt.get("data")) is None
    # A reply with a waiting approval's code is for that one, also while a question waits.
    coded = approval_helpers.names_one(
        text, [*([interrupt] if asks_approval else []), *(entry for _ts, entry in waiting)])
    if task_approval and task_approval.get("data") is not None and not coded:
        # Row-Bot's question from a workflow or a helper (N4): one reply per question, then it goes on.
        buttons = bool(approval_helpers.question_progress(task_approval).get("token"))
        state, value = approval_helpers.question_reply(task_approval, text, numbered=not buttons)
        if state == "next" and buttons:
            await _show_slack_question(client, task_approval, task_approval["dm_channel_id"], _ts_key)
            return
        if state in {"again", "next"}:
            await say(_md_to_mrkdwn(value), **reply_kwargs)
            return
        with _pending_lock:
            _pending_task_approvals.pop(_ts_key, None)
            _approval_by_channel.pop(approval_key, None)
        from row_bot.tasks import respond_to_approval
        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(task_approval["resume_token"], state == "answered", answer=value,
                                              note="Answered via Slack", source="slack"))
        done = (approval_helpers.answered_text(task_approval["data"], value) if result
                else "This question can no longer be answered.")
        if buttons:
            await _close_slack_card(client, task_approval["dm_channel_id"], _ts_key, done)
        else:
            await say(done, **reply_kwargs)
        return
    if any(approval_helpers.said_while_sending(text, "slack", place)
           for place in {"", _slack_interrupt_context_key(channel_id, incoming_thread_ts), str(channel_id)}):
        await say(approval_helpers.STILL_SENDING, **reply_kwargs)
        return
    decision = None
    if not waiting and interrupt is None and (gone := approval_helpers.old_code(text, "slack", channel_id)):
        await say(gone, **reply_kwargs)
        return
    if waiting or asks_approval:
        decision, answered, reply = approval_helpers.answer_in_words(
            text, [*([interrupt] if asks_approval else []), *(entry for _ts, entry in waiting)],
            ask="There's a pending approval - use the buttons, or reply yes/no.")
        where = {"channel": channel_id, "thread_ts": interrupt["thread_ts"]} if (
            asks_approval and not waiting and interrupt.get("thread_ts")) else reply_kwargs
        if not answered:
            await say(reply, **where)
            return
        if len(answered) > 1 and asks_approval:
            await say(f"❌ Denied — {approval_helpers.request_name(interrupt)}", **where)
        for ts, entry in waiting:
            if any(entry is one for one in answered):
                await _answer_slack_task_in_words(say, channel_id, ts, entry, decision, reply_kwargs)
        if not any(entry is interrupt for entry in answered):
            return

    # Check pending live-chat interrupts
    if interrupt:
        resume_values = None
        where = {"channel": channel_id,
                 **({"thread_ts": interrupt.get("thread_ts")} if interrupt.get("thread_ts") else {})}
        if approval_helpers.question_of(interrupt.get("data")) is not None:
            # Row-Bot's question (N4): one reply per question; only the question goes on with the answer.
            card_ts = interrupt.get("message_ts") if approval_helpers.question_progress(interrupt).get("token") else None
            state, value = approval_helpers.question_reply(interrupt, text, numbered=not card_ts)
            if state == "next" and card_ts:
                await _show_slack_question(client, interrupt, channel_id, card_ts)
                return
            if state in {"again", "next"}:
                await say(_md_to_mrkdwn(value), **where)
                return
            resume_values = approval_helpers.question_resume(interrupt.get("data"), value)
            chosen = approval_helpers.answered_text(interrupt.get("data"), value)
            decision = True
        if _pop_slack_interrupt(
            channel_id=channel_id,
            thread_ts=interrupt.get("thread_ts") or incoming_thread_ts,
            exact=conv_ts is not None,
        ) is not interrupt:
            await say(NO_LONGER_PENDING, **reply_kwargs)
            return
        if resume_values is not None and card_ts:
            await _close_slack_card(client, channel_id, card_ts, chosen)
        elif resume_values is not None:
            await say(chosen, **where)
        approved = bool(decision)
        config = interrupt.get("config", {})
        interrupt_ids = approval_helpers.extract_interrupt_ids(
            interrupt.get("data")
        )
        ch_runtime.resolve_goal_approval_for_config(config, approved)

        thread_ts = interrupt.get("thread_ts") or event.get("thread_ts") or event.get("ts")
        answer, new_interrupt, captured, captured_vids, delivery = await _stream_agent_resume_to_slack(
            client,
            channel_id,
            config,
            approved,
            interrupt_ids=interrupt_ids,
            resume_values=resume_values,
            thread_ts=thread_ts,
        )
        if answer and not delivery.delivered and not delivery.uncertain:
            await _send_slack_safe_text(say, channel_id, answer, thread_ts=thread_ts)
        await _upload_captured_media(
            client,
            channel_id,
            captured,
            captured_vids,
            thread_ts=_media_thread_ts(channel_id, thread_ts),
        )
        if new_interrupt:
            await _send_slack_interrupt_approval_card(
                client,
                say,
                channel_id=channel_id,
                interrupt_data=new_interrupt,
                config=config,
                thread_ts=thread_ts,
            )
        elif answer and not ch_runtime.channel_turn_is_suspended(answer):
            thread_id = ch_runtime.thread_id_from_config(config)
            if thread_id:
                await _send_slack_surface_buttons(client, channel_id, thread_id, thread_ts=thread_ts)
                _goal_run_turn, _goal_send_text = _slack_goal_callbacks(
                    client,
                    say,
                    channel_id=channel_id,
                    thread_ts=thread_ts,
                )

                goal_result = await ch_runtime.continue_channel_goal_after_turn_async(
                    channel_name="slack",
                    thread_id=thread_id,
                    config=config,
                    assistant_text=answer,
                    interrupt_data=None,
                    run_turn=_goal_run_turn,
                    send_text=_goal_send_text,
                )
                if goal_result.interrupt_data:
                    await _send_slack_interrupt_approval_card(
                        client,
                        say,
                        channel_id=channel_id,
                        interrupt_data=goal_result.interrupt_data,
                        config=config,
                        thread_ts=thread_ts,
                    )
        return

    # Normal message — run agent
    thread_id = _get_or_create_thread(channel_id, conv_ts, first_text=first_text)
    config = {"configurable": {"thread_id": thread_id}}
    # Learning (preview) tells the owner's own DM by its sender (O3); off: one check.
    from row_bot import learning
    learning.note_channel_sender(thread_id, user_id)

    # Add typing reaction
    ts = event.get("ts", "")
    reply_ts = event.get("thread_ts") or ts
    media_ts = _media_thread_ts(channel_id, reply_ts)
    try:
        if ts:
            await client.reactions_add(channel=channel_id, name="eyes",
                                        timestamp=ts)
    except Exception:
        pass
    await _show_slack_working(client, channel_id, reply_ts, "is working…")

    try:
        answer, interrupt_data, captured_images, captured_video_paths, delivery = await _stream_agent_turn_to_slack(
            client,
            channel_id,
            text,
            config,
            thread_ts=reply_ts,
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
                    transport="slack:repair",
                    final_text=answer,
                    error="repair retry used non-streaming fallback",
                )
            except Exception as retry_exc:
                log.error("Retry after repair failed: %s", retry_exc)
                # The stuck conversation stays in Row-Bot; this DM or Slack
                # thread moves to a fresh one, so the next message works.
                _new_thread(channel_id, conv_ts)
                try:
                    if ts:
                        await client.reactions_remove(channel=channel_id,
                                                       name="eyes", timestamp=ts)
                        await client.reactions_add(channel=channel_id,
                                                    name="x", timestamp=ts)
                except Exception:
                    pass
                await say("⚠️ The previous conversation had a stuck tool call "
                          "and couldn't be repaired.\n"
                          "🆕 I've started a fresh thread — please resend your message.",
                          **reply_kwargs)
                return
            # Repair succeeded — send answer normally
            try:
                if ts:
                    await client.reactions_remove(channel=channel_id,
                                                   name="eyes", timestamp=ts)
                    await client.reactions_add(channel=channel_id,
                                                name="thumbsup", timestamp=ts)
            except Exception:
                pass
            if answer and not ch_runtime.channel_turn_is_suspended(answer):
                await say(_md_to_mrkdwn(answer), **reply_kwargs)
            await _upload_captured_media(
                client, channel_id, captured_images, captured_video_paths, thread_ts=media_ts,
            )
            if interrupt_data:
                await _send_slack_interrupt_approval_card(
                    client,
                    say,
                    channel_id=channel_id,
                    interrupt_data=interrupt_data,
                    config=config,
                    thread_ts=reply_ts,
                )
            return
        else:
            try:
                if ts:
                    await client.reactions_remove(channel=channel_id,
                                                   name="eyes", timestamp=ts)
                    await client.reactions_add(channel=channel_id,
                                                name="x", timestamp=ts)
            except Exception:
                pass
            await say(f"⚠️ Error: {exc}", **reply_kwargs)
            return

    # Success — update reaction
    await _show_slack_working(client, channel_id, reply_ts, "")
    try:
        if ts:
            await client.reactions_remove(channel=channel_id, name="eyes",
                                           timestamp=ts)
            await client.reactions_add(channel=channel_id, name="thumbsup",
                                        timestamp=ts)
    except Exception:
        pass

    # Extract YouTube URLs for separate messages (auto-preview)
    from row_bot.channels import extract_youtube_urls
    if ch_runtime.channel_turn_is_suspended(answer):
        return
    clean_answer, yt_urls = extract_youtube_urls(answer) if answer else ("", [])

    # If streaming/final delivery covered the response, just send images/URLs.
    if delivery.delivered and not interrupt_data:
        for url in yt_urls:
            await say(url, **reply_kwargs)
        await _upload_captured_media(
            client, channel_id, captured_images, captured_video_paths, thread_ts=media_ts,
        )
        await _send_slack_surface_buttons(client, channel_id, thread_id, thread_ts=conv_ts)
        return

    if clean_answer and not delivery.uncertain:
        await say(_md_to_mrkdwn(clean_answer), **reply_kwargs)
    for url in yt_urls:
        await say(url, **reply_kwargs)

    await _upload_captured_media(
        client, channel_id, captured_images, captured_video_paths, thread_ts=media_ts,
    )

    if interrupt_data:
        await _send_slack_interrupt_approval_card(
            client,
            say,
            channel_id=channel_id,
            interrupt_data=interrupt_data,
            config=config,
            thread_ts=reply_ts,
        )
    else:
        await _send_slack_surface_buttons(client, channel_id, thread_id, thread_ts=conv_ts)



def _surface_button_messages(thread_id: str) -> list[dict[str, Any]]:
    """Each interface the latest reply drew, as a Block Kit message: its title and a button per action (G7)."""
    from row_bot.channels import surface_buttons

    return [
        {"text": offer.title, "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*{offer.title}*"}},
            {"type": "actions", "elements": [
                {"type": "button", "text": {"type": "plain_text", "text": label[:75]},
                 "action_id": f"rowbot_ui_{index}", "value": token}
                for index, (label, token) in enumerate(offer.buttons)]},
        ]}
        for offer in surface_buttons.offers("slack", thread_id)
    ]


async def _send_slack_surface_buttons(client, channel_id: str, thread_id: str, *,
                                      thread_ts: str | None = None) -> None:
    """After a reply that drew an interface, the photos of the products it showed (one upload, numbered as the
    words number them), then its buttons; nothing when it has neither."""
    from row_bot.channels import surface_buttons

    for album in await asyncio.to_thread(surface_buttons.albums, thread_id):
        try:
            await client.files_upload_v2(
                channel=channel_id,
                file_uploads=[{"content": photo.data, "filename": photo.filename, "title": photo.caption}
                              for photo in album],
                **({"thread_ts": thread_ts} if thread_ts else {}),
            )
        except Exception:
            log.warning("A reply's product photos could not be sent to Slack", exc_info=True)
    for message in _surface_button_messages(thread_id):
        try:
            await client.chat_postMessage(channel=channel_id, **message,
                                          **({"thread_ts": thread_ts} if thread_ts else {}))
        except Exception:
            log.warning("An interface's buttons could not be sent to Slack", exc_info=True)


async def _handle_surface_button(body: dict, client) -> None:
    """A tap on an interface's button (G7): the person's press, answered in this place's conversation."""
    from row_bot.channels import surface_buttons

    if not _clicked_by_owner(body):
        return
    message = body.get("message", {}) or {}
    channel_id = str((body.get("channel") or {}).get("id") or message.get("channel") or "")
    action = next(iter(body.get("actions") or []), {}) or {}
    conv_ts = None if _is_dm_channel(channel_id) else (str(message.get("thread_ts") or "") or None)
    where: dict[str, Any] = {"channel": channel_id, **({"thread_ts": conv_ts} if conv_ts else {})}

    async def say(text: str, **kwargs: Any) -> None:
        await client.chat_postMessage(text=text, **kwargs)

    if _peek_slack_interrupt(channel_id=channel_id, thread_ts=conv_ts, exact=conv_ts is not None):
        await say("Answer the waiting approval or question first.", **where)
        return
    thread_id = _get_or_create_thread(channel_id, conv_ts)
    try:
        press = surface_buttons.take(str(action.get("value") or ""), channel="slack", thread_id=thread_id)
    except surface_buttons.Refused as refused:
        await say(str(refused), **where)
        return
    with surface_buttons.answering(thread_id) as free:
        if not free:
            await say("Row-Bot is still answering your last press.", **where)
            return
        await say(f"👉 *{press.label}*", **where)
        config = {"configurable": {"thread_id": thread_id}}
        try:
            answer, interrupt_data, images, videos, delivery = await _stream_agent_turn_to_slack(
                client, channel_id, press.model_text, surface_buttons.press_config(config, press), thread_ts=conv_ts,
            )
        except Exception as exc:
            log.error("Agent error for an interface press in %s: %s", channel_id, exc)
            await say(f"⚠️ Error: {exc}", **where)
            return
        if ch_runtime.channel_turn_is_suspended(answer):
            return
        if answer and not delivery.delivered and not delivery.uncertain:
            await _send_slack_safe_text(say, channel_id, answer, thread_ts=conv_ts)
        await _upload_captured_media(client, channel_id, images, videos,
                                     thread_ts=_media_thread_ts(channel_id, conv_ts))
        if interrupt_data:
            await _send_slack_interrupt_approval_card(client, say, channel_id=channel_id,
                                                      interrupt_data=interrupt_data, config=config,
                                                      thread_ts=conv_ts)
        else:
            await _send_slack_surface_buttons(client, channel_id, thread_id, thread_ts=conv_ts)


def _clicked_by_owner(body: dict) -> bool:
    """Whether the person who pressed a button may answer it: the paired owner, as for messages.

    Anyone in a channel can press a button the bot posted, so a press by anyone else is ignored and leaves
    the approval pending.
    """
    user_id = str((body.get("user") or {}).get("id") or "")
    if user_id and _is_authorised(user_id):
        return True
    log.warning("Ignored a Slack approval button pressed by someone other than the paired owner")
    return False


async def _answer_slack_task_in_words(say, channel_id: str, ts: str, entry: dict, decision: bool,
                                      reply_kwargs: dict) -> None:
    """A helper's request answered by a reply: its card says how it ended."""
    from row_bot.channels import approval as approval_helpers

    with _pending_lock:
        _pending_task_approvals.pop(ts, None)
        _forget_slack_lookup(entry, ts)
    try:
        from row_bot.tasks import respond_to_approval

        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(entry["resume_token"], decision, source="slack",
                                              note=f"{'Approved' if decision else 'Denied'} via Slack"))
        if not result:
            await say(approval_helpers.not_taken_text(entry["resume_token"]), **reply_kwargs)
            return
        done = f"{'✅ Approved' if decision else '❌ Denied'} — {entry['task_name']}"
        try:
            _update_message_blocks(channel_id, ts, done)
        except Exception:
            await say(done, **reply_kwargs)
    except Exception as exc:
        log.error("Task approval error: %s", exc)
        await say(f"⚠️ Error processing approval: {exc}", **reply_kwargs)


def _forget_slack_lookup(info: dict, msg_ts: str) -> None:
    """A helper's request is done: a reply no longer finds it. A newer one asked there meanwhile still is found."""
    lookup_key = info.get("lookup_key") or info.get("dm_channel_id", "")
    if _approval_by_channel.get(lookup_key) in (None, msg_ts):
        _approval_by_channel.pop(lookup_key, None)


async def _handle_approval_button(body: dict, client, *, approved: bool) -> None:
    """Handle a Block Kit approval button press (task_approve / task_deny)."""
    if not _clicked_by_owner(body):
        return
    message = body.get("message", {})
    msg_ts = message.get("ts", "")
    channel_id = body.get("channel", {}).get("id", "")

    from row_bot.channels import approval as approval_helpers

    with _pending_lock:
        info = _pending_task_approvals.get(msg_ts)
        unread = approved and not approval_helpers.may_approve(info)
        if info and not unread:
            _pending_task_approvals.pop(msg_ts, None)
            _forget_slack_lookup(info, msg_ts)

    if unread:
        await _post_slack_safe_text(client, channel_id, approval_helpers.READ_IN_APP, thread_ts=info.get("thread_ts"))
        return
    if info is None:
        # Already handled (e.g. via text reply or another channel)
        try:
            await client.chat_update(
                channel=channel_id, ts=msg_ts,
                text=NO_LONGER_PENDING,
                blocks=[],
            )
        except Exception:
            pass
        return

    task_name = info.get("task_name", "Task")

    async def show(text: str) -> None:
        # The card's buttons go and it says how the request ended.
        try:
            await client.chat_update(channel=channel_id, ts=msg_ts, text=text, blocks=[])
        except Exception as exc:
            log.warning("Failed to update Slack approval message: %s", exc)

    # The card says what happened only once the store answered (L2): a refused press never reads "Approved".
    # Run respond_to_approval in executor to avoid blocking
    try:
        from row_bot.tasks import respond_to_approval
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: respond_to_approval(
                info["resume_token"], approved,
                note=f"{'Approved' if approved else 'Denied'} via Slack",
                source="slack",
            ),
        )
        if result:
            await show(f"{approval_helpers.resolution_words('approved' if approved else 'denied')} — {task_name}")
        else:
            reply = approval_helpers.not_taken_text(info["resume_token"])
            card = approval_helpers.card_after_refusal(info["resume_token"])
            if card is not None:
                await show(card if card == approval_helpers.PAYMENT_CARD_WAITS else f"{card} — {task_name}")
            try:
                await client.chat_postMessage(
                    channel=channel_id,
                    text=reply,
                    **({"thread_ts": info["thread_ts"]} if info.get("thread_ts") else {}),
                )
            except Exception:
                pass
    except Exception as exc:
        log.error("Task approval error (button): %s", exc)
        try:
            await client.chat_postMessage(
                channel=channel_id, text=f"⚠️ Error: {exc}",
                **({"thread_ts": info["thread_ts"]} if info.get("thread_ts") else {}),
            )
        except Exception:
            pass


async def _handle_interrupt_button(body: dict, client, *, approved: bool) -> None:
    """Handle a Block Kit button press for a live/goal agent interrupt."""
    if not _clicked_by_owner(body):
        return
    message = body.get("message", {}) or {}
    msg_ts = str(message.get("ts") or "")
    channel_id = str(
        (body.get("channel") or {}).get("id")
        or message.get("channel")
        or ""
    )
    thread_ts = str(message.get("thread_ts") or "") or None

    from row_bot.channels import approval as approval_helpers

    with _pending_lock:
        waits = _pending_interrupts.get(_interrupt_by_message.get(msg_ts, ""))
    if approved and not approval_helpers.may_approve(waits):
        await _post_slack_safe_text(client, channel_id, waits["refusal"], thread_ts=waits.get("thread_ts"))
        return
    pending = _pop_slack_interrupt(
        channel_id=channel_id,
        thread_ts=thread_ts,
        message_ts=msg_ts,
    )
    if pending is None:
        try:
            await client.chat_update(
                channel=channel_id,
                ts=msg_ts,
                text=NO_LONGER_PENDING,
                blocks=[],
            )
        except Exception:
            pass
        return

    action = "Approved" if approved else "Denied"
    try:
        await client.chat_update(
            channel=channel_id,
            ts=msg_ts,
            text=f"{action} - processing...",
            blocks=[],
        )
    except Exception:
        log.debug("Failed to update Slack interrupt approval message", exc_info=True)
    await _resume_slack_interrupt(client, channel_id, pending, approved, thread_ts)


async def _handle_question_button(body: dict, client) -> None:
    """A tap on Row-Bot's question card (S19): pick, toggle, Done or Skip, for the step its buttons belong to."""
    from row_bot.channels import approval as approval_helpers

    if not _clicked_by_owner(body):
        return
    message = body.get("message", {}) or {}
    msg_ts = str(message.get("ts") or "")
    channel_id = str((body.get("channel") or {}).get("id") or message.get("channel") or "")
    action = next(iter(body.get("actions") or []), {}) or {}
    try:
        token, step_text, choice = str(action.get("value") or "").split(":")
        step = int(step_text)
    except ValueError:
        return
    with _pending_lock:
        task = _pending_task_approvals.get(msg_ts)
        interrupt = _pending_interrupts.get(_interrupt_by_message.get(msg_ts, ""))
        pending = next((entry for entry in (task, interrupt)
                        if entry is not None and entry.get("question_progress", {}).get("token") == token), None)
    if pending is None:
        await _close_slack_card(client, channel_id, msg_ts, "This question is no longer waiting.")
        return
    state, value = approval_helpers.question_tap(pending, step, choice)
    if state in {"stale", "ignored"}:
        return  # A second tap on a step already answered (its next one is showing), or Done with none picked.
    if state in {"toggled", "next"}:
        await _show_slack_question(client, pending, channel_id, msg_ts)
        return
    chosen = approval_helpers.answered_text(pending["data"], value)
    if pending is task:
        with _pending_lock:
            taken = _pending_task_approvals.pop(msg_ts, None)
            if taken is not None:
                _approval_by_channel.pop(taken.get("lookup_key") or taken.get("dm_channel_id", ""), None)
        if taken is None:
            await _close_slack_card(client, channel_id, msg_ts, "This question is no longer waiting.")
            return
        from row_bot.tasks import respond_to_approval

        result = await asyncio.get_event_loop().run_in_executor(
            None, lambda: respond_to_approval(task["resume_token"], state == "answered", answer=value,
                                              note="Answered via Slack", source="slack"))
        await _close_slack_card(client, channel_id, msg_ts,
                                chosen if result else "This question can no longer be answered.")
        return
    thread_ts = str(message.get("thread_ts") or "") or None
    if _pop_slack_interrupt(channel_id=channel_id, thread_ts=thread_ts, message_ts=msg_ts) is not pending:
        await _close_slack_card(client, channel_id, msg_ts, "This question is no longer waiting.")
        return
    await _close_slack_card(client, channel_id, msg_ts, chosen)
    await _resume_slack_interrupt(client, channel_id, pending, True, thread_ts,
                                  resume_values=approval_helpers.question_resume(pending["data"], value))


async def _resume_slack_interrupt(client, channel_id: str, pending: dict, approved: bool, thread_ts: str | None, *,
                                  resume_values: dict | None = None) -> None:
    """The turn that waited on an approval or a question goes on, and its reply (and any next card) is posted."""

    async def _say(text: str, **kwargs: Any) -> None:
        await client.chat_postMessage(text=text, **kwargs)

    config = pending.get("config", {})
    interrupt_ids = None
    try:
        from row_bot.channels import approval as approval_helpers

        interrupt_ids = approval_helpers.extract_interrupt_ids(pending.get("data"))
        ch_runtime.resolve_goal_approval_for_config(config, approved)
        resume_thread_ts = str(pending.get("thread_ts") or thread_ts or "") or None
        (
            answer,
            new_interrupt,
            captured_images,
            captured_video_paths,
            delivery,
        ) = await _stream_agent_resume_to_slack(
            client,
            channel_id,
            config,
            approved,
            interrupt_ids=interrupt_ids,
            thread_ts=resume_thread_ts,
            **({"resume_values": resume_values} if resume_values is not None else {}),
        )
    except Exception as exc:
        log.error("Slack interrupt resume error: %s", exc)
        await _post_slack_safe_text(
            client,
            channel_id,
            f"Error processing approval: {exc}",
            thread_ts=thread_ts,
        )
        return

    if answer and not delivery.delivered and not delivery.uncertain:
        await _post_slack_safe_text(client, channel_id, answer, thread_ts=thread_ts)

    resume_thread_ts = str(pending.get("thread_ts") or thread_ts or "") or None
    await _upload_captured_media(
        client,
        channel_id,
        captured_images,
        captured_video_paths,
        thread_ts=_media_thread_ts(channel_id, resume_thread_ts),
        image_title="Image",
        video_title="Video",
    )

    if new_interrupt:
        await _send_slack_interrupt_approval_card(
            client,
            _say,
            channel_id=channel_id,
            interrupt_data=new_interrupt,
            config=config,
            thread_ts=resume_thread_ts,
        )
        return

    thread_id = ch_runtime.thread_id_from_config(config)
    await _send_slack_surface_buttons(client, channel_id, thread_id, thread_ts=resume_thread_ts)
    if thread_id and answer:
        _goal_run_turn, _goal_send_text = _slack_goal_callbacks(
            client,
            _say,
            channel_id=channel_id,
            thread_ts=resume_thread_ts,
        )
        goal_result = await ch_runtime.continue_channel_goal_after_turn_async(
            channel_name="slack",
            thread_id=thread_id,
            config=config,
            assistant_text=answer,
            interrupt_data=None,
            run_turn=_goal_run_turn,
            send_text=_goal_send_text,
        )
        if goal_result.interrupt_data:
            await _send_slack_interrupt_approval_card(
                client,
                _say,
                channel_id=channel_id,
                interrupt_data=goal_result.interrupt_data,
                config=config,
                thread_ts=resume_thread_ts,
            )


async def _route_message_event(event: dict, say, client) -> None:
    """Route a Slack ``message`` event.

    - A DM always reaches Row-Bot.
    - In a channel, a mention arrives as ``app_mention`` instead. A reply that
      doesn't mention Row-Bot continues a Slack thread Row-Bot is already part
      of (Slack sends these only with the optional ``message.channels`` /
      ``message.groups`` events); anything else in a channel isn't for Row-Bot.
    """
    subtype = event.get("subtype", "")
    # Skip message_changed, message_deleted, etc.
    if subtype and subtype not in ("file_share",):
        return
    user_id = str(event.get("user") or "")
    if event.get("bot_id") or (user_id and user_id == _bot_user_id):
        return
    channel_id = str(event.get("channel") or "")
    if not _is_dm_channel(channel_id, str(event.get("channel_type") or "")):
        thread_ts = str(event.get("thread_ts") or "")
        if not thread_ts or _mentions_bot(event.get("text", "")):
            return
        if not ch_conversations.known_thread("slack", _slack_target(channel_id, thread_ts)):
            return
        if not _is_authorised(user_id):
            return  # someone else talking in the thread
    if subtype == "file_share" or event.get("files"):
        await _handle_file(event, say, client)
    else:
        await _handle_dm(event, say, client)


async def _handle_mention(event: dict, say, client) -> None:
    """Handle @mention of the bot in a channel.

    Outside a Slack thread the mention starts a new conversation, and Row-Bot
    replies in a thread under it; inside a thread it continues that thread's.
    """
    text = event.get("text", "")
    # Remove <@BOT_ID> mentions
    if _bot_user_id:
        text = _re.sub(rf"<@{_bot_user_id}>", "", text).strip()

    # Create a synthetic event with cleaned text
    clean_event = dict(event)
    clean_event["text"] = text
    if clean_event.get("files"):
        await _handle_file(clean_event, say, client)
        return
    await _handle_dm(clean_event, say, client)


async def _download_slack_file(client, file_info: dict, url: str) -> bytes:
    await client.api_call(
        "files.info",
        params={"file": file_info["id"]}
    )
    import httpx
    async with httpx.AsyncClient() as http:
        dl_resp = await http.get(
            url,
            headers={"Authorization": f"Bearer {_get_bot_token()}"},
        )
        dl_resp.raise_for_status()
        return dl_resp.content


async def _handle_file(event: dict, say, client) -> None:
    """Handle a message with files (images, documents, voice memos).

    Every file of the message goes into one agent turn: each image still gets
    its vision pre-call and each voice memo its transcription, and their text
    results join the message's own words.
    """
    user_id = event.get("user", "")
    channel_id = event.get("channel", "")

    if user_id == _bot_user_id:
        return

    if not _is_authorised(user_id):
        return

    files = event.get("files", [])
    if not files:
        return

    from row_bot.channels.media import InboundAttachment, build_attachment_turn

    attachments: list[InboundAttachment] = []
    for file_info in files:
        mimetype = file_info.get("mimetype", "")
        filename = file_info.get("name", "file")
        url = file_info.get("url_private_download", "")

        if not url:
            continue

        # Download the file
        try:
            file_data = await _download_slack_file(client, file_info, url)
        except Exception as exc:
            log.warning("Failed to download Slack file %s: %s", filename, exc)
            continue
        attachments.append(
            InboundAttachment(filename=filename, data=file_data, content_type=mimetype)
        )
    if not attachments:
        return

    caption = event.get("text", "").strip()
    loop = asyncio.get_event_loop()
    turn = await loop.run_in_executor(
        None, lambda: build_attachment_turn(attachments, caption)
    )
    if not turn.usable:
        conv_ts = _conversation_thread_ts(event)
        await say(
            turn.notice or "⚠️ I couldn't read that attachment.",
            channel=channel_id,
            **({"thread_ts": conv_ts} if conv_ts else {}),
        )
        return
    await _handle_dm(
        {**event, "text": turn.text},
        say,
        client,
        from_attachments=True,
        name_text=caption,
    )


# ──────────────────────────────────────────────────────────────────────
# Auth
# ──────────────────────────────────────────────────────────────────────
def _is_authorised(user_id: str) -> bool:
    """Check if a Slack user is authorised."""
    # Check config-based user ID
    allowed = get_channel_secret("slack", "SLACK_USER_ID").strip()
    if allowed and user_id == allowed:
        return True
    # Check DM pairing approved list
    return ch_auth.is_user_approved("slack", user_id)


# ──────────────────────────────────────────────────────────────────────
# Bot lifecycle
# ──────────────────────────────────────────────────────────────────────
async def start_bot() -> bool:
    """Start the Slack bot with Socket Mode."""
    global _app, _handler, _running, _bot_loop, _bot_user_id

    if _running:
        log.info("Slack bot already running")
        return True

    bot_token = _get_bot_token()
    app_token = _get_app_token()

    if not bot_token or not app_token:
        log.info("Slack bot token or app token not configured")
        return False

    try:
        from slack_bolt.async_app import AsyncApp
        from slack_bolt.adapter.socket_mode.async_handler import (
            AsyncSocketModeHandler,
        )

        _app = AsyncApp(token=bot_token)

        # Register action handlers for Block Kit approval buttons
        @_app.action("task_approve")
        async def _on_task_approve(ack, body, client):
            await ack()
            await _handle_approval_button(body, client, approved=True)

        @_app.action("task_deny")
        async def _on_task_deny(ack, body, client):
            await ack()
            await _handle_approval_button(body, client, approved=False)

        @_app.action("interrupt_approve")
        async def _on_interrupt_approve(ack, body, client):
            await ack()
            await _handle_interrupt_button(body, client, approved=True)

        @_app.action("interrupt_deny")
        async def _on_interrupt_deny(ack, body, client):
            await ack()
            await _handle_interrupt_button(body, client, approved=False)

        # Row-Bot's question card (S19): one action id per button in its message.
        @_app.action(_re.compile(r"^rowbot_q_\d+$"))
        async def _on_question_button(ack, body, client):
            await ack()
            await _handle_question_button(body, client)

        # An interface's buttons (generative UI): one action id per button in its message.
        @_app.action(_re.compile(r"^rowbot_ui_\d+$"))
        async def _on_surface_button(ack, body, client):
            await ack()
            await _handle_surface_button(body, client)

        # Register event handlers
        @_app.event("message")
        async def _on_message(event, say, client):
            await _route_message_event(event, say, client)

        @_app.event("app_mention")
        async def _on_mention(event, say, client):
            await _handle_mention(event, say, client)

        # Get bot's own user ID
        try:
            auth_resp = await _app.client.auth_test()
            _bot_user_id = auth_resp.get("user_id")
            log.info("Slack bot user ID: %s", _bot_user_id)
        except Exception as exc:
            log.warning("Could not determine bot user ID: %s", exc)

        _handler = AsyncSocketModeHandler(_app, app_token)
        _bot_loop = asyncio.get_event_loop()

        # Connect without blocking (start_async sleeps forever)
        await _handler.connect_async()
        _running = True
        log.info("Slack bot started (Socket Mode)")
        return True

    except ImportError:
        log.error("slack-bolt not installed. Run: pip install slack-bolt")
        return False
    except Exception as exc:
        log.error("Failed to start Slack bot: %s", exc)
        _running = False
        return False


async def stop_bot() -> None:
    """Stop the Slack bot gracefully."""
    global _app, _handler, _running, _bot_loop, _bot_user_id

    if not _running:
        return

    try:
        if _handler:
            await _handler.close_async()
    except Exception as exc:
        log.warning("Error stopping Slack handler: %s", exc)

    _app = None
    _handler = None
    _running = False
    _bot_loop = None
    _bot_user_id = None
    log.info("Slack bot stopped")


# ──────────────────────────────────────────────────────────────────────
# Outbound helpers (used by tool_factory)
# ──────────────────────────────────────────────────────────────────────
_send_photo_fn = send_photo
_send_document_fn = send_document


class SlackChannel(Channel):
    """Slack channel adapter implementing the Channel ABC.

    Uses slack-bolt with Socket Mode — no public URL required.
    """

    @property
    def name(self) -> str:
        return "slack"

    @property
    def display_name(self) -> str:
        return "Slack"

    @property
    def icon(self) -> str:
        return "tag"  # Slack-like icon from Material Design

    @property
    def setup_guide(self) -> str:
        return (
            "### Quick Setup\n"
            "1. In Settings › Apps › Slack, choose **Create the Slack app**: "
            "Slack opens with Row-Bot's manifest. Pick the workspace and "
            "choose **Create**.\n"
            "2. **Install to Workspace**, then paste the **Bot User OAuth "
            "Token** (`xoxb-…`) from OAuth & Permissions.\n"
            "3. Under **Basic Information › App-Level Tokens**, generate a "
            "token with `connections:write` and paste it (`xapp-…`).\n"
            "4. Choose **Connect**.\n\n"
            "In a channel, each Slack thread is its own conversation: mention "
            "the bot to start one, and mention it in the thread to continue. "
            "To continue a thread without mentioning the bot, tick that "
            "option before creating the app: it adds the `channels:history` "
            "and `groups:history` scopes and their message events. "
            "A DM is one conversation; send `/new` to start a fresh one."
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
            typing=False,        # Slack bot typing indicator is limited
            reactions=True,
            slash_commands=True,
        )

    @property
    def config_fields(self) -> list[ConfigField]:
        return [
            ConfigField(
                key="bot_token",
                label="Bot token (starts xoxb-)",
                field_type="password",
                storage="env",
                env_key="SLACK_BOT_TOKEN",
                help_text="From your Slack app's OAuth & Permissions page.",
            ),
            ConfigField(
                key="app_token",
                label="App token (starts xapp-)",
                field_type="password",
                storage="env",
                env_key="SLACK_APP_TOKEN",
                help_text="From your Slack app's Basic Information page, with Socket Mode on.",
            ),
            ConfigField(
                key="user_id",
                label="Your Slack user ID (optional)",
                field_type="text",
                storage="env",
                env_key="SLACK_USER_ID",
                help_text="Lets Row-Bot recognise you straight away. Or pair by sending the bot a direct message.",
            ),
        ]

    def check_secret(self, key: str, value: str) -> str | None:
        from row_bot.channels.base import ChannelSecretRejected

        if key == "bot_token":
            if not value.startswith("xoxb-"):
                raise ChannelSecretRejected(
                    "A bot token starts xoxb-: it is the Bot User OAuth Token on your app's OAuth & Permissions page."
                )
            return check_bot_token(value)
        if key == "app_token" and not value.startswith("xapp-"):
            raise ChannelSecretRejected(
                "An app token starts xapp-: generate it under Basic Information › App-Level Tokens, with "
                "connections:write."
            )
        return None

    async def start(self) -> bool:
        return await start_bot()

    async def stop(self) -> None:
        await stop_bot()

    def is_configured(self) -> bool:
        return is_configured()

    def is_running(self) -> bool:
        return is_running()

    def get_default_target(self) -> str:
        uid = get_channel_secret("slack", "SLACK_USER_ID").strip()
        if uid:
            return uid
        # Fall back to first approved user
        approved = ch_auth.get_approved_users("slack")
        if approved:
            return approved[0]
        raise RuntimeError("No Slack user configured — set SLACK_USER_ID or pair via DM")

    def send_message(self, target: str | int, text: str) -> None:
        send_outbound(str(target), text)

    def send_photo(self, target: str | int, file_path: str,
                   caption: str | None = None) -> None:
        _send_photo_fn(str(target), file_path, caption=caption)

    def send_document(self, target: str | int, file_path: str,
                      caption: str | None = None) -> None:
        _send_document_fn(str(target), file_path, caption=caption)

    def send_approval_request(self, target: str | int,
                              interrupt_data: Any,
                              config: dict) -> str | None:
        """Send a task-approval prompt with Block Kit buttons.

        *target* is typically a user ID (from ``get_default_target``).
        We use ``chat_postMessage`` with blocks containing ✅/❌ buttons.
        The pending approval is stored keyed by ``message_ts`` (for
        button clicks) with a secondary index by channel (for text
        fallback "yes"/"no" replies).
        """
        approval_kind = str(config.get("approval_kind") or "task")
        subject_label = "Agent" if approval_kind == "agent_run" else "Task"
        task_name = config.get("task_name", "Unknown task")
        resume_token = config.get("resume_token", "")
        from row_bot.channels import approval as approval_helpers

        question = approval_helpers.question_of(interrupt_data)
        import time as _time

        entry: dict[str, Any] = {"resume_token": resume_token, "task_name": task_name, "_ts": _time.time()}
        try:
            # A channel conversation's approval waits in its Slack thread, and
            # a yes/no reply is read there; a DM's anywhere in the DM.
            _channel, thread_ts = _split_slack_target(target)
            entry["thread_ts"] = thread_ts
            if question:
                # Row-Bot's question (N4): a button per option (S19), or a reply in the same place.
                progress = approval_helpers.start_question({})
                entry.update(data=question, question_progress=progress)
                dm_channel_id, msg_ts = _send_and_capture_channel(
                    str(target), f"{subject_label}: {task_name}\n{_slack_question_text(question, 0)}",
                    blocks=_slack_question_blocks(question, progress))
            else:
                words = approval_helpers.pushed_words(f"⚠️ Approval Required\n\n{subject_label}: {task_name}", config)
                messages = approval_helpers.approval_messages(words.text, words.whole, limit=SLACK_BLOCK_LEN,
                                                              in_app=True)
                with approval_helpers.sending("slack", ""):  # A person's id doesn't name their DM yet.
                    (dm_channel_id, msg_ts), approve = approval_helpers.deliver_approval(
                        messages,
                        lambda text: _send_and_capture_channel(str(target), _slack_literal(text),
                                                               blocks=_slack_plain_blocks(text)),
                        lambda text, approve: _send_and_capture_channel(
                            str(target), _slack_literal(text),
                            blocks=_slack_approval_blocks(text, approve=approve, kind="task", value=resume_token)))
                with _pending_lock:
                    others = [_waiting_task_approval(_slack_target(dm_channel_id, thread_ts)),
                              _pending_interrupts.get(_slack_interrupt_context_key(dm_channel_id, thread_ts)),
                              _pending_interrupts.get(_interrupt_by_channel.get(dm_channel_id, ""))]
                entry.update(approval_helpers.answerable(messages, others, ("slack", dm_channel_id)), approve=approve)
            entry["dm_channel_id"] = dm_channel_id
            entry["lookup_key"] = lookup_key = _slack_target(dm_channel_id, thread_ts)
            with _pending_lock:
                _pending_task_approvals[msg_ts] = entry
                _approval_by_channel[lookup_key] = msg_ts
            return msg_ts
        except Exception as exc:
            log.warning("Failed to send Slack approval: %s", exc)
            return None

    def update_approval_message(self, message_ref: str,
                                status: str,
                                source: str = "") -> None:
        """Edit the original Block Kit message to show resolution status."""
        with _pending_lock:
            info = _pending_task_approvals.pop(message_ref, None)
            if info:
                _forget_slack_lookup(info, message_ref)
        from row_bot.channels.approval import resolution_words

        action = resolution_words(status)
        task_name = info["task_name"] if info else "Task"
        msg = f"{action} — {task_name}"
        if source:
            msg += f" (via {source})"
        dm_channel = info.get("dm_channel_id") if info else None
        if dm_channel and message_ref:
            try:
                _update_message_blocks(dm_channel, message_ref, msg)
                return
            except Exception:
                pass
        # Fallback: send a new message
        if dm_channel:
            try:
                send_outbound(_slack_target(dm_channel, info.get("thread_ts")), msg)
            except Exception:
                pass


# ──────────────────────────────────────────────────────────────────────
# Register with channel registry
# ──────────────────────────────────────────────────────────────────────
_slack_channel = SlackChannel()

try:
    from row_bot.channels import registry as _ch_registry
    _ch_registry.register(_slack_channel)
except Exception:
    pass
